"""H3 is an optional local dependency. Use the saved worker for SD or explicit TripoSR uploads."""

from __future__ import annotations

import hashlib
import os
import ssl
import sys
import time
import uuid
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from . import recovery
from .mesh_input import MAX_BYTES, import_mesh
from .prepare import ROOT
from .progress import activity

H3_ROOT = Path(os.environ.get("H3_STUDIO_ROOT") or ROOT.parent / "h3-colab-studio").resolve()
MODELS = {"sdxl": "SDXL", "sd15": "SD 1.5"}
DISCONNECTED = "连不上 Colab。请在 H3 工作台更新算力地址和访问令牌，再点「检测连接」。"
POLL_SECONDS = 2
TIMEOUT = 20 * 60
# Sanitize errors from H3, including transport, invalid API responses and storage errors.
H3_ERRORS = (RuntimeError, OSError, ValueError, KeyError, AttributeError, TypeError, IndexError)


class ColabError(RuntimeError):
    """Only these messages, never an upstream traceback or URL, reach the user."""


@lru_cache(maxsize=1)
def _h3():
    if not (H3_ROOT / "h3_studio/jobs.py").is_file():
        raise ColabError("没有找到 H3 Colab Studio。请设置 H3_STUDIO_ROOT，或下载独立笔记本。")
    if str(H3_ROOT) not in sys.path:
        sys.path.insert(0, str(H3_ROOT))
    try:
        from h3_studio import config, jobs
        from h3_studio.comfy_client import COMFY
    except (ImportError, OSError, SyntaxError):
        raise ColabError("无法加载 H3，请检查 H3_STUDIO_ROOT 及其依赖。") from None
    return config, jobs, COMFY


def target() -> str:
    """Bind the request to H3's saved address. Do not persist it in a Forma job."""
    config, _, _ = _h3()
    try:
        url = config.load_config().get("colab_url")
    except (ValueError, OSError, TypeError, KeyError):
        raise ColabError("无法读取 H3 配置，请先在 H3 工作台保存连接。") from None
    if not url:
        raise ColabError("H3 尚未配置 Colab，请先在 H3 工作台保存连接。")
    return url


def _explain(exc, engine=None):
    # An upstream exception can contain the tunnel URL, request or response body.
    if getattr(exc, "status", None) in (401, 403):
        return ColabError("Colab 鉴权失败，请在 H3 工作台更新当前地址的访问令牌。")
    if engine and "当前 Colab 未找到" in str(exc):
        return ColabError(
            f"Colab 缺少 {MODELS[engine]}，请在 H3 笔记本勾选 INSTALL_{engine.upper()}。"
        )
    if "提交结果待确认" in str(exc):
        return ColabError("H3 未确认提交结果，请先查看 H3 任务记录，避免重复提交。")
    if "缺少 CheckpointLoaderSimple" in str(exc):
        return ColabError("Colab 缺少模型加载节点，请检查 H3 的 ComfyUI 安装。")
    if getattr(exc, "status", None) in (400, 422, 429):
        return ColabError("Colab 未接受请求，请在 H3 检查模型、队列和采样参数。")
    reason = exc
    for _ in range(8):
        if isinstance(reason, ssl.SSLError):
            return ColabError(
                "与 Colab 建立加密连接时中断。请确认原运行时和隧道仍在线，再检测 H3 地址。"
            )
        reason = (
            getattr(reason, "__cause__", None)
            or getattr(reason, "__context__", None)
            or getattr(reason, "reason", None)
        )
        if not reason:
            break
    return ColabError(DISCONNECTED)


def check() -> dict:
    """Explicit, read-only connectivity check. Never expose H3 config in the browser."""
    url = target()
    _, _, client = _h3()
    try:
        info = client.check_connection(url)
        caps = info["capabilities"]
        try:
            require_tripo(url)
            tripo = True
        except ColabError:
            tripo = False
        return {
            "ok": True,
            "tripo": tripo,
            "engines": {key: bool(caps.get(key)) for key in MODELS},
            "vram_gb": float(info.get("vram_total_gb") or 0),
            "pending": info.get("queue", {}).get("pending"),
        }
    except H3_ERRORS as exc:
        raise _explain(exc) from None


def _image_record(entries, key, receipt):
    matches = [entry for entry in entries if entry.get("id") == key]
    if len(matches) != 1:
        raise ColabError("没有找到唯一的 H3 原任务，请先检查 H3 生成记录。")
    item = matches[0]
    if receipt and (
        item.get("mode") != "image"
        or item.get("task") != "T2I"
        or item.get("segmented")
        or item.get("submission_id")
        or item.get("submission_uncertain")
        or item.get("request_marker") != receipt["marker"]
        or item.get("engine") != receipt["engine"]
        or item.get("seed") != receipt["seed"]
        or recovery.endpoint(item.get("colab_url", "")) != receipt["endpoint"]
    ):
        raise ColabError("H3 记录与原生图回执不符，已停止取回。")
    return item


def _image_activity(job, phase):
    # H3's estimated percentage and upstream labels are deliberately ignored.
    detail = job.get("progress")
    if not job.get("sync_error") and isinstance(detail, dict) and detail.get("live") is True:
        download = detail.get("download")
        if job["status"] == "downloading" and isinstance(download, dict):
            received, total = download.get("received"), download.get("total")
            if type(received) is type(total) is int and 0 <= received <= total and total > 0:
                return activity(phase, current=received, total=total, unit="字节")
        elif job["status"] == "running" and detail.get("stage") in {"draw", "decode"}:
            step, limit = detail.get("step"), detail.get("max")
            if type(step) is type(limit) is int and 0 <= step <= limit <= 100 and limit > 0:
                return activity(phase, step / (limit + 1), current=step, total=limit, unit="步")
    return activity(phase)


def _wait(jobs, key, progress, receipt=None):
    deadline = time.monotonic() + TIMEOUT
    last = None
    while time.monotonic() < deadline:
        progress()
        try:
            if receipt:
                # H3 may have completed the download while Forma was closed. A cached
                # result can be used even after the original tunnel has disappeared.
                saved = _image_record(jobs.list_jobs(), key, receipt)
                if saved["status"] == "done":
                    return saved
                if saved["status"] not in ("queued", "running", "downloading"):
                    raise ColabError("H3 原任务未完成或已停止，请在 H3 检查原记录。")
                _original_target(receipt)
            job = _image_record(jobs.refresh_jobs(job_id=key), key, receipt)
            state = job["status"]
        except ColabError:
            raise
        except H3_ERRORS:
            raise ColabError("H3 任务同步中断，请在 H3 查看原任务，避免重复提交。") from None
        if state == "done":
            return job
        if state in {"cancelled", "error", "unconfirmed", "review"}:
            raise ColabError("H3 任务已中止或等待确认，请查看 H3 任务记录，避免重复提交。")
        phase = {"queued": "H3 排队中", "downloading": "正在取回参考图"}.get(
            state, "Colab 正在生图"
        )
        if job.get("sync_error"):
            phase = "H3 连接中断，正在重试同步"
        event = _image_activity(job, phase)
        if last and (last["portion"] or 0) > (event["portion"] or 0):
            event["portion"] = last["portion"]
        if event != last:
            progress(colab_phase=phase, activity=event)
            last = event
        time.sleep(POLL_SECONDS)
    raise ColabError("等待 Colab 超过 20 分钟。请到 H3 查看原任务并取回图片，避免重复提交。")


def generate(recipe: dict, output: Path, url: str, progress):
    config, jobs, _ = _h3()
    if target() != url:
        raise ColabError("排队期间 H3 算力地址已变化，任务未发出。请检测新连接后再试。")
    progress(colab_phase="正在提交到 H3")
    try:
        submitted = jobs.submit_image_job(
            {
                **recipe,
                "mode": "image",
                "aspect": "1:1",
                "tray": [],
                "colab_url": url,
            }
        )
    except H3_ERRORS as exc:
        raise _explain(exc, recipe["engine"]) from None
    key = submitted.get("id")
    if not isinstance(key, str) or not recovery.KEY.fullmatch(key):
        raise ColabError("H3 回执缺少有效编号，请在 H3 检查任务。")
    recovery.remember(
        output.parent,
        "image",
        url,
        key,
        submitted.get("request_marker"),
        file=output.name,
        seed=recipe["seed"],
        engine=recipe["engine"],
    )
    progress(h3_job_id=key)
    job = _wait(jobs, key, progress)
    _save_image(config, job, output, progress)


def _original_target(receipt):
    url = target()
    if recovery.endpoint(url) != receipt["endpoint"]:
        raise ColabError("H3 地址已变化。请连接原算力端后再取回，未发送新任务。")
    return url


def retrieve_image(receipt, output: Path, progress):
    config, jobs, _ = _h3()
    key = receipt["key"]
    progress(h3_job_id=key, colab_phase="正在查找已提交的参考图")
    job = _wait(jobs, key, progress, receipt)
    _save_image(config, job, output, progress, key=key)


def _save_image(config, job, output, progress, *, key=None):
    # Only read image files in H3's output root. Strip metadata from model inputs.
    name = job.get("local_file")
    if (
        not isinstance(name, str)
        or not name
        or Path(name).name != name
        or (key and Path(name).stem != key)
    ):
        raise ColabError("H3 图片文件与原任务不符，请在 H3 检查下载结果。")
    path = config.OUTPUTS_DIR / name
    if path.is_symlink() or not path.is_file():
        raise ColabError("没找到 H3 下载的图片，请在 H3 检查该任务的下载状态。")
    tmp = output.with_suffix(".part")
    try:
        with Image.open(path, formats=("PNG", "JPEG", "WEBP")) as image:
            if (
                getattr(image, "is_animated", False)
                or min(image.size) < 32
                or max(image.size) > 4096
            ):
                raise ColabError("H3 返回的图像尺寸异常。")
            rgb = image.convert("RGB")
            rgb.info.clear()
            rgb.save(tmp, format="PNG")
        tmp.replace(output)
    except (OSError, Image.DecompressionBombError, ValueError):
        raise ColabError("H3 图片读取失败，请在 H3 重新下载后用参考图片建模。") from None
    finally:
        tmp.unlink(missing_ok=True)
    progress(colab_phase="参考图已回传", image_size=list(rgb.size))


def require_tripo(url: str) -> None:
    """Do not send image content until a configured authenticated node is available."""
    config, _, client = _h3()
    if target() != url:
        raise ColabError("排队期间 H3 算力地址已变化，请检测连接后重试。")
    try:
        if not config.worker_token(url):
            raise ColabError("Colab 重建需要访问令牌。请在 H3 保存令牌后再试。")
        nodes = client.request_json(url, "/object_info/FormaTripoSR", timeout=12)
        if isinstance(nodes, dict) and isinstance(nodes.get("FormaTripoSR"), dict):
            return
    except ColabError:
        raise
    except H3_ERRORS as exc:
        if getattr(exc, "status", None) != 404:
            raise _explain(exc) from None
    raise ColabError("未发现 FormaTripoSR 节点。请使用 H3_Forma 笔记本，或选择本机重建。")


def _mesh_result(client, url, key, marker, graph, progress):
    deadline = time.monotonic() + TIMEOUT
    errors = 0
    while time.monotonic() < deadline:
        progress()
        try:
            row = client.get_history(url, key)
        except H3_ERRORS as exc:
            errors += 1
            if errors >= 4 or getattr(exc, "status", None) in (401, 403):
                raise ColabError("重建任务同步中断，请在算力端检查原任务，避免重复提交。") from None
            progress(mesh_phase="正在重新连接 Colab")
        else:
            if errors:
                progress(mesh_phase="正在等待 Colab 重建")
                errors = 0
            if row is not None:
                prompt = row["prompt"]
                if (
                    prompt[1] != key
                    or prompt[3].get("h3_request_id") != marker
                    or prompt[2].get("forma", {}).get("class_type") != "FormaTripoSR"
                    or prompt[2].get("forma", {}).get("inputs") != graph["forma"]["inputs"]
                ):
                    raise ColabError("Colab 返回的重建任务编号或输入不符，已停止下载。")
                status = row["status"]
                if status.get("status_str") != "success" or not status.get("completed"):
                    raise ColabError("Colab 三维重建失败，请检查显存和节点日志，或降低分辨率。")
                items = row["outputs"]["forma"]["forma_mesh"]
                if not isinstance(items, list) or len(items) != 1:
                    raise ColabError("Colab 没有返回唯一的网格。")
                return items[0]
        time.sleep(POLL_SECONDS)
    raise ColabError("等待 Colab 重建超过 20 分钟，请先检查算力端队列。")


def reconstruct(cutout: Path, raw: Path, resolution: int, url: str, progress) -> dict:
    require_tripo(url)
    _, _, client = _h3()
    marker = str(uuid.uuid4())
    filename = "forma-" + uuid.uuid4().hex + ".png"
    graph = _mesh_graph(filename, resolution)
    cutout_hash = recovery.digest(cutout)
    try:
        with TemporaryDirectory(dir=raw.parent) as tmp:
            upload = Path(tmp) / filename
            with Image.open(cutout, formats=("PNG",)) as image:
                foreground = image.convert("RGBA")
                foreground.info.clear()
                # A transparent pixel can still carry its original RGB background.
                foreground.paste(
                    (0, 0, 0, 0), mask=foreground.getchannel("A").point([255] + [0] * 255)
                )
                foreground.save(upload)
            progress(mesh_phase="正在上传抠图")
            if client.upload_file(url, upload, remote_name=filename, force=True) != filename:
                raise ColabError("上传回执与抠图不符，重建未提交。")
            progress(mesh_phase="正在提交重建")
            try:
                key = client.queue_prompt(url, graph, "forma-" + marker, request_id=marker)
            except H3_ERRORS as exc:
                if getattr(exc, "status", None) in (400, 401, 403, 422, 429):
                    raise _explain(exc) from None
                raise ColabError("未收到重建回执，请先检查算力端队列，避免重复提交。") from None
            if not isinstance(key, str) or not recovery.KEY.fullmatch(key):
                raise ColabError("重建回执编号无效，请在原算力端检查任务。")
            recovery.remember(
                raw.parent,
                "mesh",
                url,
                key,
                marker,
                file=filename,
                resolution=resolution,
                cutout=cutout_hash,
            )
    except ColabError:
        raise
    except H3_ERRORS as exc:
        raise _explain(exc) from None
    return _download_mesh(client, url, key, marker, filename, resolution, raw, progress)


def _mesh_graph(filename, resolution):
    return {
        "forma": {
            "class_type": "FormaTripoSR",
            "inputs": {"filename": filename, "resolution": resolution},
        }
    }


def retrieve_mesh(receipt, raw: Path, progress):
    url = _original_target(receipt)
    config, _, client = _h3()
    try:
        authenticated = config.worker_token(url)
    except H3_ERRORS as exc:
        raise _explain(exc) from None
    if not authenticated:
        raise ColabError("请在 H3 保存原算力端的访问令牌后再取回。")
    return _download_mesh(
        client,
        url,
        receipt["key"],
        receipt["marker"],
        receipt["file"],
        receipt["resolution"],
        raw,
        progress,
    )


def _download_mesh(client, url, key, marker, filename, resolution, raw, progress):
    graph = _mesh_graph(filename, resolution)
    progress(mesh_phase="正在等待 Colab 重建", mesh_job_id=key)
    try:
        with TemporaryDirectory(dir=raw.parent) as tmp:
            item = _mesh_result(client, url, key, marker, graph, progress)
            expected = {"filename": Path(filename).stem + ".ply", "subfolder": "", "type": "output"}
            if any(item.get(k) != v for k, v in expected.items()):
                raise ColabError("返回的网格文件名或目录不符，已停止下载。")
            progress(mesh_phase="正在取回并验证网格")
            dest = Path(tmp) / expected["filename"]
            client.download_view(url, expected, dest, max_bytes=MAX_BYTES)
            with dest.open("rb") as stream:
                if stream.read(4) not in (b"ply\n", b"ply\r"):
                    raise ColabError("算力端返回的文件不是 PLY。")
                stream.seek(0)
                if hashlib.file_digest(stream, "sha256").hexdigest() != item.get("sha256"):
                    raise ColabError("网格 SHA-256 校验失败，请重新获取文件。")
                try:
                    info = import_mesh(stream, raw.parent)
                except ValueError as exc:
                    raise ColabError("网格校验失败，请检查算力端输出。") from exc
            info["resolution"] = resolution
            progress(mesh_phase="网格已回传")
            return info
    except ColabError:
        raise
    except H3_ERRORS as exc:
        raise _explain(exc) from None
