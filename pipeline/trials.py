"""Private print observations and local estimates, bound to a single finished mesh."""

import json
import os
import re
import stat
import tempfile
import time
from pathlib import Path

from .library import Conflict

NAME = ".print-trials.json"
MAX_SIZE = 1024 * 1024
MAX_ENTRIES = 500
FORMAT = "forma-print-trials-v1"
BASE = {"machine", "material", "support", "plate", "nozzle_mm", "layer_mm"}
ACTUAL = BASE | {"outcome", "note", "measured_mm"}
OBSERVATIONS = {"elapsed_seconds", "used_g", "slice_number"}
ESTIMATE = BASE | {
    "layers",
    "seconds",
    "filament_mm",
    "profile_sha256",
    "filament_g",
    "infill_percent",
    "warning",
    "stl_sha256",
    "engine",
    "used_support",
}
STAMP = {"kind", "created", "updated"}
INVALID = "试印记录格式无效或与成品不符。"


def number(value, maximum=10_000):
    return type(value) in (int, float) and 0 < value <= maximum


def _sha(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def _text(value, size, *, required=True):
    if (
        not isinstance(value, str)
        or (required and not value.strip())
        or len(value) > size
        or not value.isprintable()
    ):
        raise ValueError(f"请填写有效的单行文字，最多 {size} 字。")
    return value.strip()


def _settings(data):
    if (
        not number(data["nozzle_mm"], 5)
        or not number(data["layer_mm"], 5)
        or data["support"] not in ("none", "tree", "normal", "other")
    ):
        raise ValueError("请检查喷嘴直径、层高和支撑方式。")
    return {
        **data,
        "machine": _text(data["machine"], 60),
        "material": _text(data["material"], 60),
        "plate": _text(data["plate"], 60, required=False),
    }


def actual(data):
    if not isinstance(data, dict) or not ACTUAL <= data.keys() <= ACTUAL | OBSERVATIONS:
        raise ValueError("请填写本次试印信息。")
    if data["outcome"] not in ("finished", "failed"):
        raise ValueError("请标记实物试印结果。")
    measured = data["measured_mm"]
    if (
        not isinstance(measured, list)
        or len(measured) != 3
        or any(v is not None and not number(v) for v in measured)
    ):
        raise ValueError("实测尺寸应为正数，未测的轴请留空。")
    elapsed, used, link = (data.get(k) for k in ("elapsed_seconds", "used_g", "slice_number"))
    if elapsed is not None and (type(elapsed) is not int or not 0 < elapsed <= 31_536_000):
        raise ValueError("请核对实际用时。")
    if used is not None and not number(used, 1_000_000):
        raise ValueError("实际耗材应为正数，未测请留空。")
    if link is not None and (type(link) is not int or not 1 <= link <= MAX_ENTRIES):
        raise ValueError("请选择本版的试切记录。")
    if data["outcome"] == "finished" and not (any(measured) or elapsed or used):
        raise ValueError("请填写至少一项实测尺寸、实际用时或耗材。")
    if data["outcome"] == "failed" and any(v is not None for v in measured):
        raise ValueError("未完成的试印请填写原因，不计入尺寸对照。")
    return {
        **_settings(data),
        "note": _text(data["note"], 320, required=data["outcome"] == "failed"),
    }


def _estimate(data):
    if (
        data.keys() != ESTIMATE
        or data["nozzle_mm"] != 0.4
        or data["layer_mm"] != 0.2
        or data["support"] not in ("none", "tree")
        or type(data["layers"]) is not int
        or not 0 < data["layers"] < 100_000
        or type(data["seconds"]) is not int
        or not 0 < data["seconds"] < 31_536_000
        or not number(data["filament_mm"], 100_000_000)
        or not number(data["filament_g"], 1_000_000)
        or type(data["infill_percent"]) not in (int, float)
        or not 0 <= data["infill_percent"] <= 100
        or data["plate"] != "Textured PEI Plate"
        or not _sha(data["profile_sha256"])
        or type(data["used_support"]) is not bool
        or data["support"] == "none"
        and data["used_support"]
        or not _sha(data["stl_sha256"])
        or not isinstance(data["engine"], str)
        or not re.fullmatch(r"Bambu Studio \d{1,3}(?:\.\d{1,3}){3}", data["engine"])
    ):
        raise ValueError(INVALID)
    _text(data["warning"], 320, required=False)
    return _settings(data)


def empty(job):
    result = job.get("result") or {}
    dims = result.get("dimensions_mm")
    if (
        job.get("status") != "done"
        or "model.stl" not in job.get("files", [])
        or result.get("closed") is not True
        or not _sha(result.get("digest"))
        or not isinstance(dims, list)
        or len(dims) != 3
        or not all(number(x) for x in dims)
    ):
        raise ValueError("请先在「修整与打印」中生成带打印文件的成品版本。")
    return {
        "format": FORMAT,
        "job": job["id"],
        "digest": result["digest"],
        "dimensions_mm": dims,
        "revision": 0,
        "entries": [],
    }


def validate(doc, job):
    target = empty(job)
    if (
        not isinstance(doc, dict)
        or doc.keys() != target.keys()
        or any(doc[k] != target[k] for k in ("format", "job", "digest", "dimensions_mm"))
        or not isinstance(doc["entries"], list)
        or len(doc["entries"]) > MAX_ENTRIES
        or type(doc["revision"]) is not int
        or not len(doc["entries"]) <= doc["revision"] < 2**53
    ):
        raise ValueError(INVALID)
    for row in doc["entries"]:
        if (
            not isinstance(row, dict)
            or not row.keys() >= STAMP
            or row["kind"] not in ("slice", "actual")
            or type(row["created"]) is not int
            or type(row["updated"]) is not int
            or not 0 < row["created"] <= row["updated"] < 8640000000000
        ):
            raise ValueError(INVALID)
        payload = {k: v for k, v in row.items() if k not in STAMP}
        if row["kind"] == "slice":
            _estimate(payload)
        else:
            actual(payload)
    # Slice rows cannot change or be removed. Keep a one-based link to that
    # row in this version, never to a different model or different setup.
    for row in doc["entries"]:
        number_ = row.get("slice_number")
        if number_ is None:
            continue
        if number_ > len(doc["entries"]):
            raise ValueError("请选择本版的试切记录。")
        estimate = doc["entries"][number_ - 1]
        if (
            estimate["kind"] != "slice"
            or any(row[k] != estimate[k] for k in BASE - {"plate"})
            or row["plate"] not in (estimate["plate"], "纹理 PEI 板")
        ):
            raise ValueError("实印设置与关联试切不符，请核对参数或取消关联。")
    return doc


def read(folder, job):
    path = folder / NAME
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_SIZE:
            raise ValueError
        return validate(json.loads(path.read_bytes()), job)
    except FileNotFoundError:
        return empty(job)
    except (ValueError, RecursionError, OSError) as exc:
        raise Conflict("试印记录无法读取或与成品不符，已保留原文件。请检查备份。") from exc


def summary(folder, job):
    try:
        items = read(folder, job)["entries"]
    except (Conflict, ValueError):
        return {"unreadable": True}
    return {
        "slices": sum(x["kind"] == "slice" for x in items),
        "actual": sum(x["kind"] == "actual" for x in items),
    }


def save(folder, job, entry, *, revision, index=None):
    """Call under the workspace lock, with a fresh compare-and-swap revision."""
    doc = read(folder, job)
    if type(revision) is not int or doc["revision"] != revision:
        raise Conflict("其他页面已更新试印记录，请刷新后再保存。")
    rows = doc["entries"]
    now = int(time.time())
    if index is None:
        if len(rows) >= MAX_ENTRIES:
            raise ValueError("此版本的试印记录已达 500 条，请导出记录并另存新版本。")
        rows.append({**entry, "created": now, "updated": now})
    elif (
        type(index) is not int
        or not 0 <= index < len(rows)
        or entry.get("kind") != "actual"
        or rows[index]["kind"] != "actual"
    ):
        raise ValueError("只能修订当前版本的实物试印记录。")
    else:
        created = rows[index]["created"]
        rows[index] = {**entry, "created": created, "updated": max(now, created)}
    doc["revision"] += 1
    validate(doc, job)
    data = json.dumps(doc, ensure_ascii=False, allow_nan=False).encode()
    if len(data) > MAX_SIZE:
        raise ValueError("试印记录超过单版本大小限制。")
    with tempfile.NamedTemporaryFile(dir=folder, delete_on_close=False) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
        tmp.close()
        Path(tmp.name).replace(folder / NAME)
    return doc
