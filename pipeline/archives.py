"""Local history backups for trusted owners. Do not import arbitrary third-party ZIPs."""

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import zipfile
import zlib
from collections import defaultdict
from contextlib import nullcontext
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path

from . import candidates, canvas, hull, library, trials
from .workflow import FINISH_MEDIA, ID_RE, MEDIA, STAGES, read_job

FORMAT = "forma-history-v1"
MANIFEST = "forma-backup.json"
ARTIFACTS = frozenset(MEDIA + FINISH_MEDIA + hull.FILES) | {
    f"candidate-{i}.png" for i in range(2, 5)
}
PRIVATE_LIMITS = {library.ANNOTATION: library.MAX_ANNOTATION, trials.NAME: trials.MAX_SIZE}
EXTRAS = {"job.json", "mask.png", *PRIVATE_LIMITS, "stats.json"}
CHUNK = 1024**2
# Browser downloads are buffered in memory. Use the CLI for large libraries.
BROWSER_LIMIT = 512 * CHUNK
METADATA_LIMIT = 16 * CHUNK
MAX_UNPACKED = 32 * 1024 * CHUNK


def _unique(pairs):
    doc = dict(pairs)
    if len(doc) != len(pairs):
        raise ValueError("备份中存在重复字段。")
    return doc


def _metadata(value):
    if len(value) > METADATA_LIMIT:
        raise ValueError("备份元数据过大。")
    record = json.loads(value, object_pairs_hook=_unique)
    if type(record) is not dict:
        raise ValueError("备份元数据无效。")
    return record


def _validate(job, key):
    status = job.get("status")
    if status in ("queued", "running"):
        raise ValueError(f"任务 {key} 还在运行或排队，请完成或停止后再备份。")
    parent = job.get("parent", "")
    names = job.get("files")
    steps = job.get("stages")
    reused = job.get("reused", [])
    if (
        not steps
        or not isinstance(steps, list)
        or not isinstance(reused, list)
        or any(not isinstance(s, str) or s not in STAGES and s != "mesh" for s in steps + reused)
        or not isinstance(job.get("seconds"), dict)
        or job.get("activity") is not None
        and not isinstance(job.get("activity"), dict)
    ):
        raise ValueError(f"任务 {key} 的工作流不完整。")
    if (
        key != job.get("id")
        or not isinstance(parent, str)
        or (parent and not ID_RE.fullmatch(parent))
        or status not in ("done", "failed", "cancelled", "review")
        or not isinstance(job.get("options"), dict)
        or job["options"].get("mode") not in ("image", "mesh", "tripo", "quick", "finish", "hull")
        or type(job.get("created")) not in (float, int)
        or not isinstance(job.get("title"), str)
        or not isinstance(names, list)
        or not all(isinstance(name, str) and name in ARTIFACTS for name in names)
        or len(set(names)) != len(names)
    ):
        raise ValueError(f"任务记录或文件列表异常，{key}。")
    if "canvas" in job:
        canvas.parse(
            json.dumps(job["canvas"], ensure_ascii=False),
            [*reused, *steps],
            handoff="blender" in steps and job["options"]["mode"] != "finish",
        )
    if job["options"]["mode"] == "hull":
        info = job.get("hull")
        if (
            not set(hull.FILES).issubset(names)
            or not isinstance(info, dict)
            or not isinstance(info.get("grid"), list)
            or len(info["grid"]) != 3
            or any(type(v) is not int or not 6 <= v <= 192 for v in info["grid"])
            or max(info["grid"]) not in hull.RESOLUTIONS
            or max(info["grid"]) != job["options"].get("resolution")
            or not isinstance(info.get("coverage"), list)
            or len(info["coverage"]) != 3
            or any(type(v) not in (int, float) or not 0.82 <= v <= 1 for v in info["coverage"])
            or type(info.get("correction")) not in (int, float)
            or not 0 <= info["correction"] <= 0.08
        ):
            raise ValueError("三视图记录或输入不完整。")
    elif "hull" in job or set(names).intersection(hull.FILES[1:]):
        raise ValueError("记录包含不匹配的三视图。")
    count = job["options"].get("candidates", 1)
    if type(count) is not int or not 1 <= count <= 4:
        raise ValueError("候选图数量无效。")
    if count > 1 or "candidates" in job:
        planned = candidates.plan(job["options"].get("seed"), count)
        items = job.get("candidates")
        if (
            job["options"]["mode"] != "image"
            or not isinstance(items, list)
            or len(items) != count
            or any(
                not isinstance(c, dict) or any(c.get(k) != v for k, v in p.items())
                for p, c in zip(planned, items, strict=True)
            )
            or names != [c["file"] for c in planned[: len(names)]]
        ):
            raise ValueError("候选图与记录不匹配。")
    required = {"job.json", *names}
    if job.get("mask_ready"):
        required.add("mask.png")
    return required


def _origins(records):
    origins = {}
    for key in records:
        current = key
        path = set()
        while current not in origins:
            if current in path or current not in records:
                raise ValueError(f"来源链不完整或循环，无法还原 {key}。")
            path.add(current)
            parent = records[current].get("parent")
            if not parent:
                break
            current = parent
        for member in path:
            origins[member] = origins.get(current, current)
    return origins


def _snapshot(runs, key):
    records = {}
    if not runs.is_dir():
        raise ValueError("没有找到记录库。")
    for folder in sorted(runs.iterdir()):
        if not ID_RE.fullmatch(folder.name):
            continue
        path = folder / "job.json"
        if folder.is_symlink() or path.is_symlink():
            raise ValueError(f"无法备份链接目录或记录，{folder.name}。")
        if not path.is_file():
            continue
        if path.stat().st_size > METADATA_LIMIT:
            raise ValueError(f"记录过大，{folder.name}。")
        try:
            job = read_job(folder)
            if job.get("id") != folder.name or not isinstance(job.get("parent", ""), str):
                raise ValueError
        except (ValueError, KeyError, AttributeError, TypeError, RecursionError) as exc:
            raise ValueError(f"任务 {folder.name} 无法读取。") from exc
        records[folder.name] = job
    if not records or key is not None and key not in records:
        raise ValueError("找不到要备份的任务。")
    roots = _origins(records)
    return {k: j for k, j in records.items() if key is None or roots[k] == roots[key]}


def _payload(folder, job):
    # Never walk the folder recursively. Logs, uncommitted outputs and unrelated
    # user files may contain private paths or secrets and are not work products.
    names = _validate(job, folder.name)
    for extra in ("stats.json", *PRIVATE_LIMITS):
        if (folder / extra).exists() or (folder / extra).is_symlink():
            names.add(extra)
    for name in sorted(names):
        if name == "job.json":
            frozen = job.copy()
            frozen.pop("owner_pid", None)
            yield name, json.dumps(frozen, ensure_ascii=False, indent=2).encode() + b"\n"
        else:
            yield name, folder / name


def _open_file(path):
    # Inspect the descriptor itself so a replaced symlink cannot be followed.
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"文件缺失或无效，{path.parent.name}/{path.name}。")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise ValueError("仅可备份普通文件。")
    return os.fdopen(fd, "rb")


def _transfer(source, target=None, *, limit, collect=False):
    digest = hashlib.sha256()
    size = 0
    data = bytearray()
    while chunk := source.read(CHUNK):
        size += len(chunk)
        if size > limit or collect and size > METADATA_LIMIT:
            raise ValueError("备份内容超出标明的大小。")
        digest.update(chunk)
        if target is not None:
            target.write(chunk)
        if collect:
            data.extend(chunk)
    return {"size": size, "sha256": digest.hexdigest()}, data


def _check_trial_geometry(doc, entries):
    if doc is None:
        return
    key = doc["job"]
    if entries.get(f"{key}/model.glb", {}).get("sha256") != doc["digest"]:
        raise ValueError("试印记录与成品 GLB 不匹配。")
    stl = entries.get(f"{key}/model.stl", {}).get("sha256")
    if not stl or any(
        row["kind"] == "slice" and row["stl_sha256"] != stl for row in doc["entries"]
    ):
        raise ValueError("试切记录与当前 STL 不匹配。")


def write(runs, stream, *, key=None, limit=MAX_UNPACKED):
    jobs = _snapshot(runs, key)
    entries = {}
    total = 0
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED, compresslevel=2) as archive:
        for jid, job in jobs.items():
            book = None
            for name, item in _payload(runs / jid, job):
                member = f"{jid}/{name}"
                with BytesIO(item) if isinstance(item, bytes) else _open_file(item) as source:
                    size = (
                        len(item) if isinstance(item, bytes) else os.fstat(source.fileno()).st_size
                    )
                    if name in PRIVATE_LIMITS and size > PRIVATE_LIMITS[name]:
                        raise ValueError("版本备注或试印记录过大。")
                    if total + size > limit:
                        if limit == BROWSER_LIMIT:
                            raise ValueError("同源文件超过 512 MiB，请使用命令行按来源备份。")
                        raise ValueError("本次备份超过 32 GiB，请按来源分别备份。")
                    with archive.open(member, "w", force_zip64=size >= zipfile.ZIP64_LIMIT) as out:
                        entry, data = _transfer(
                            source, out, limit=size, collect=name in PRIVATE_LIMITS
                        )
                    if entry["size"] != size:
                        raise ValueError(f"备份期间文件发生变化，请重试，{member}。")
                    if name == library.ANNOTATION:
                        library.validate_annotation(_metadata(data))
                    elif name == trials.NAME:
                        book = trials.validate(_metadata(data), job)
                    entries[member] = entry
                    total += size
            _check_trial_geometry(book, entries)
        manifest = json.dumps(
            {"format": FORMAT, "created": datetime.now(UTC).isoformat(), "files": entries},
            indent=2,
        ).encode()
        if len(manifest) > METADATA_LIMIT:
            raise ValueError("文件清单过大，请按来源分别备份。")
        archive.writestr(MANIFEST, manifest)
    return {"jobs": len(jobs), "files": len(entries), "bytes": total}


def backup(runs, destination, *, key=None):
    if destination.exists() or destination.is_symlink():
        raise ValueError("目标文件已存在，请另选名称。")
    with tempfile.NamedTemporaryFile(dir=destination.parent, mode="w+b") as stream:
        result = write(runs, stream, key=key)
        stream.flush()
        os.fsync(stream.fileno())
        # Same directory, atomic no-replace even when another write races us.
        os.link(stream.name, destination)
    return result


def _members(archive):
    infos = archive.infolist()
    names = set(archive.namelist())
    if len(infos) != len(names) or MANIFEST not in names:
        raise ValueError("备份清单缺失或 ZIP 中有重名文件。")
    for info in infos:
        mode = stat.S_IFMT(info.external_attr >> 16)
        if (
            info.is_dir()
            or info.filename != info.orig_filename
            or mode not in (0, stat.S_IFREG)
            or info.flag_bits & 1
            or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
        ):
            raise ValueError("备份含有不支持的条目。")
    if archive.getinfo(MANIFEST).file_size > METADATA_LIMIT:
        raise ValueError("备份清单过大。")
    doc = _metadata(archive.read(MANIFEST))
    entries = doc.get("files")
    if (
        doc.get("format") != FORMAT
        or type(entries) is not dict
        or not entries
        or set(entries) != names - {MANIFEST}
    ):
        raise ValueError("不是有效的 Forma 记录备份，或文件与清单不符。")
    total = 0
    grouped = defaultdict(set)
    for member, entry in entries.items():
        key, _, name = member.partition("/")
        if (
            not ID_RE.fullmatch(key)
            or name not in ARTIFACTS | EXTRAS
            or type(entry) is not dict
            or set(entry) != {"size", "sha256"}
            or type(entry["size"]) is not int
            or entry["size"] != archive.getinfo(member).file_size
            or not isinstance(entry["sha256"], str)
            or not re.fullmatch("[a-f0-9]{64}", entry["sha256"])
        ):
            raise ValueError("文件路径、大小或摘要无效。")
        if name in PRIVATE_LIMITS and entry["size"] > PRIVATE_LIMITS[name]:
            raise ValueError("版本备注或试印记录过大。")
        if name == "job.json" and entry["size"] > METADATA_LIMIT:
            raise ValueError("任务文件过大。")
        total += entry["size"]
        grouped[key].add(name)
    if total > MAX_UNPACKED or any("job.json" not in names for names in grouped.values()):
        raise ValueError("任务记录缺失或总文件大小超限。")
    return entries, grouped, total


def _unpack(archive, root):
    entries, groups, total = _members(archive)
    if root is not None and total > shutil.disk_usage(root).free:
        raise ValueError("磁盘剩余空间不足。")
    jobs = {}
    for key, names in groups.items():
        if root is not None:
            (root / key).mkdir(mode=0o700)
        # Parse the task before allowing any linked artifacts to be restored.
        for name in ["job.json", *sorted(names - {"job.json"})]:
            member = f"{key}/{name}"
            expected = entries[member]
            with archive.open(member) as src:
                check = name == "job.json" or name in PRIVATE_LIMITS
                with (
                    (root / key / name).open("xb") if root is not None else nullcontext() as output
                ):
                    actual, data = _transfer(
                        src,
                        output,
                        limit=expected["size"],
                        collect=check,
                    )
            if actual != expected:
                raise ValueError(f"文件校验失败，{member}。")
            if name == library.ANNOTATION:
                library.validate_annotation(_metadata(data))
            if name == trials.NAME:
                _check_trial_geometry(trials.validate(_metadata(data), jobs[key]), entries)
            if name == "job.json":
                jobs[key] = _metadata(data)
                required = _validate(jobs[key], key)
                if names - {*PRIVATE_LIMITS, "stats.json"} != required:
                    raise ValueError(f"文件清单与任务 {key} 的已发布结果不符。")
        if root is not None:
            (root / key / "run.log").write_text(
                "此记录从本地备份恢复，备份不包含原运行日志。\n", encoding="utf-8"
            )
    _origins(jobs)
    return {"jobs": len(jobs), "files": len(entries), "bytes": total}


def _read(source, root=None):
    try:
        with zipfile.ZipFile(source, "r") as archive:
            return _unpack(archive, root)
    except (
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
        EOFError,
        zlib.error,
        RecursionError,
        RuntimeError,
        UnicodeError,
        json.JSONDecodeError,
    ) as exc:
        raise ValueError("备份损坏或文件格式不受支持。") from exc


def verify(source):
    """Read every stream and validate the complete parent graph without extracting it."""
    return _read(source)


def restore(source, destination: Path):
    """Only publish a new library, never merge into or replace a running workspace."""
    if destination.exists() or destination.is_symlink():
        raise ValueError("恢复目录已存在。请指定一个新目录，原有数据不会被覆盖。")
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".forma-restore-") as tmp:
        root = Path(tmp) / "library"
        root.mkdir(mode=0o700)
        result = _read(source, root)
        # Backups and restored workspaces should stay out of source control.
        (root / ".gitignore").write_text("*\n", encoding="utf-8")
        if destination.exists() or destination.is_symlink():
            raise ValueError("恢复目录已存在，未覆盖任何内容。")
        root.rename(destination)
    return result
