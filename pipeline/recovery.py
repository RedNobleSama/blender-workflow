"""Keep just enough private, local evidence to retrieve one confirmed Colab result."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import candidates

RECEIPT = ".cloud-receipt.json"
KEY = re.compile(r"[A-Za-z0-9_-]{1,128}")
MARKER = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
DIGEST = re.compile(r"[0-9a-f]{64}")
UNAVAILABLE = "没有可核对的取回记录。请在 H3 或原算力端查看任务，避免重复提交。"


def endpoint(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def save(folder: Path, receipt: dict):
    """Called before reporting the remote id, even if local cancellation is pending."""
    with NamedTemporaryFile(dir=folder, delete=False, mode="w") as f:
        tmp = Path(f.name)
        try:
            json.dump({**receipt, "owner": folder.name}, f)
            f.flush()
            tmp.replace(folder / RECEIPT)
        finally:
            tmp.unlink(missing_ok=True)


def remember(folder: Path, kind: str, url: str, key: str, marker: str, **details):
    if (
        not (folder / "job.json").is_file()
        or not isinstance(marker, str)
        or not MARKER.fullmatch(marker)
    ):
        # Older H3 releases may lack request markers. Normal generation can still finish.
        return
    save(folder, dict(kind=kind, endpoint=endpoint(url), key=key, marker=marker, **details))


def _matches(data, job):
    files = job["files"]
    opts = job["options"]
    if (
        data["owner"] != job["id"]
        or not KEY.fullmatch(data["key"])
        or not MARKER.fullmatch(data["marker"])
        or not DIGEST.fullmatch(data["endpoint"])
        or job["stage"] in job["seconds"]
    ):
        return False
    if data["kind"] == "image":
        count = opts.get("candidates", 1)
        if count == 1:
            expected = {"file": "source.png", "seed": opts["seed"]}
            receipt_id = job.get("h3_job_id")
        else:
            plan = candidates.plan(opts["seed"], count)
            expected = plan[len(files)]
            if files != [p["file"] for p in plan[: len(files)]]:
                return False
            receipt_id = job["candidates"][len(files)].get("h3_job_id")
        return (
            job["stage"] == "generate"
            and opts["provider"] == "colab"
            and opts["engine"] == data["engine"]
            and expected["file"] == data["file"]
            and expected["file"] not in files
            and type(data["seed"]) is int
            and expected["seed"] == data["seed"]
            and receipt_id in (None, data["key"])
        )
    return (
        data["kind"] == "mesh"
        and job["stage"] == "reconstruct"
        and opts["mode"] == "tripo"
        and opts["reconstruction"] == "colab"
        and type(data["resolution"]) is int
        and opts["resolution"] == data["resolution"]
        and "cutout.png" in files
        and "raw.ply" not in files
        and job.get("mesh_job_id") in (None, data["key"])
        and DIGEST.fullmatch(data["cutout"])
        and re.fullmatch(r"forma-[0-9a-f]{32}\.png", data["file"])
    )


def load(folder: Path, job: dict) -> dict | None:
    if job["status"] not in ("failed", "cancelled") or job.get("stage") not in (
        "generate",
        "reconstruct",
    ):
        return None
    path = folder / RECEIPT
    try:
        if (
            folder.name != job["id"]
            or folder.is_symlink()
            or path.is_symlink()
            or not path.is_file()
            or path.stat().st_size > 2048
        ):
            return None
        data = json.loads(path.read_bytes())
        if _matches(data, job):
            return data
    except (OSError, KeyError, ValueError, TypeError, IndexError, AttributeError, RecursionError):
        pass
    return None


def public(data, job):
    info = {"kind": data["kind"]}
    if data["kind"] == "image" and job.get("candidates"):
        info["index"] = len(job["files"]) + 1
    return info
