"""User annotations and portable design files, kept separate from job state."""

import json
import os
import stat
import tempfile
import unicodedata
import zipfile
from pathlib import Path

ANNOTATION = ".version.json"
DEFAULTS = {"name": "", "note": "", "favorite": False, "revision": 0, "tags": []}
MAX_ANNOTATION = 8192
# Only finished assets. Source images, notes and run logs are not attachments.
DESIGN_FILES = (
    "model.blend",
    "model.glb",
    "textured.glb",
    "basecolor.png",
    "preview.png",
    "model.3mf",
    "model.stl",
    "mesh-report.json",
    "repair-report.json",
    "recipe.json",
)


class Conflict(ValueError):
    """Another browser has saved this version, or metadata cannot be read."""


def check_record(job):
    """Require the fields shared by the history list and the workspace."""
    files = job.get("files")
    stages = job.get("stages")
    optional = ("stats", "result", "finish", "canvas", "hull", "choice")
    if (
        type(job.get("created")) not in (float, int)
        or not 0 <= job["created"] < 8640000000000  # JavaScript Date range in seconds
        or not isinstance(job.get("parent", ""), str)
        or not isinstance(job.get("title"), str)
        or not isinstance(job.get("options"), dict)
        or not isinstance(job["options"].get("mode"), str)
        or not isinstance(job.get("seconds"), dict)
        or not isinstance(files, list)
        or not all(isinstance(f, str) for f in files)
        or not isinstance(stages, list)
        or not all(isinstance(s, str) for s in stages)
        or any(k in job and not isinstance(job[k], dict) for k in optional)
        or "hull" in job
        and not isinstance(job["hull"].get("grid"), list)
    ):
        raise ValueError("任务记录不完整。")
    # A single NaN or Infinity would make the full API response invalid JSON.
    json.dumps(job, allow_nan=False)


def _text(value, limit, multiline=False):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(f"请使用不超过 {limit} 字的{'备注' if multiline else '名称'}。")
    if multiline:
        value = value.replace("\r\n", "\n")
    for c in value:
        if c == "\n" and multiline:
            continue
        if unicodedata.category(c) in {"Cc", "Cs", "Zl", "Zp"}:
            raise ValueError("名称或备注包含无效字符。")
    return value.strip()


def _tags(items):
    if type(items) is not list or len(items) > 10:
        raise ValueError("每个版本最多设置 10 个标签。")
    result = []
    seen = set()
    for item in items:
        if not isinstance(item, str) or len(item) > 48 or not item.isprintable():
            raise ValueError("标签须为可显示的单行文字。")
        tag = item.strip()
        if not tag or len(tag) > 24 or any(c in tag for c in (",", "，", "、")):
            raise ValueError("单个标签请填写 1 至 24 字，用逗号分隔标签。")
        key = unicodedata.normalize("NFKC", tag).casefold()
        if key not in seen:
            seen.add(key)
            result.append(tag)
    return result


def validate_annotation(values):
    if (
        type(values) is not dict
        or values.keys() | {"tags"} != DEFAULTS.keys()
        or type(values["revision"]) is not int
        or not 0 <= values["revision"] < 2**53 - 1
        or type(values["favorite"]) is not bool
    ):
        raise ValueError("请检查版本名称、备注、收藏状态和修订号。")
    return {
        **values,
        "tags": _tags(values.get("tags", [])),
        "name": _text(values["name"], 60),
        "note": _text(values["note"], 500, True),
    }


def annotation(folder: Path):
    path = folder / ANNOTATION
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_ANNOTATION:
            raise ValueError
        return validate_annotation(json.loads(path.read_bytes()))
    except FileNotFoundError:
        return {**DEFAULTS, "tags": []}
    except (OSError, ValueError, RecursionError):
        # One malformed annotation must not hide a valid model from history.
        return {**DEFAULTS, "tags": [], "unreadable": True}


def update(folder: Path, values):
    """Caller serializes the read/check/replace sequence for this local server."""
    data = validate_annotation(values)
    old = annotation(folder)
    if old.get("unreadable"):
        raise Conflict("版本备注文件不可读，已保留原文件。")
    if data["revision"] != old["revision"]:
        raise Conflict("其他页面已修改这个版本。请重新打开生成记录，再保存。")
    if "tags" not in values:
        # Clients already open before the upgrade only send name, note and star.
        data["tags"] = old["tags"]
    if old == data:
        return old
    if data["revision"] >= 2**53 - 2:
        raise Conflict("修订号超出可用范围，请检查版本记录。")
    data["revision"] += 1
    with tempfile.NamedTemporaryFile(
        dir=folder, delete_on_close=False, mode="w", encoding="utf-8"
    ) as temp:
        json.dump(data, temp, ensure_ascii=False)
        temp.flush()
        os.fsync(temp.fileno())
        temp.close()
        Path(temp.name).replace(folder / ANNOTATION)
    return data


def inventory(folder, published):
    """Count regular files once. Only report individual names for published assets."""
    visible = set(published)
    sizes = {}
    total = 0
    with os.scandir(folder) as files:
        for entry in files:
            try:
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISREG(info.st_mode):
                    total += info.st_size
                    if entry.name in visible and info.st_size:
                        sizes[entry.name] = info.st_size
            except FileNotFoundError:
                # Temporary files may disappear during a worker's atomic update.
                continue
    return total, sizes


def size_bytes(folder):
    return inventory(folder, ())[0]


def design_archive(folder, job):
    if job["status"] != "done" or not {"model.blend", "model.glb"} <= set(job["files"]):
        raise ValueError("请等待模型和工程导出完成。")
    names = [name for name in DESIGN_FILES if name in job["files"]]
    for name in names:
        path = folder / name
        if path.is_symlink() or not path.is_file() or not path.stat().st_size:
            raise ValueError(f"无法打包 {name}，请检查本地版本文件。")
    # Spill larger models to disk. The HTTP response closes the handle on exit.
    bundle = tempfile.SpooledTemporaryFile(max_size=8 * 1024**2, mode="w+b")  # noqa: SIM115
    try:
        with zipfile.ZipFile(bundle, "w", zipfile.ZIP_DEFLATED, compresslevel=2) as archive:
            for name in names:
                archive.write(folder / name, name)
        bundle.seek(0)
        return bundle
    except BaseException:
        bundle.close()
        raise
