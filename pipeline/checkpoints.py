"""Create independent versions from the last *published* files of an earlier run."""

from __future__ import annotations

import shutil
import struct
import zlib
from pathlib import Path

from PIL import Image

from .mesh_input import import_mesh

PNG_ERRORS = (
    OSError,
    Image.DecompressionBombError,
    SyntaxError,
    EOFError,
    struct.error,
    zlib.error,
    OverflowError,
    RuntimeError,
)


def _picture(path: Path, *, cutout=False):
    try:
        if path.stat().st_size > 20 * 1024**2:
            raise ValueError("图片体积超限。")
        with Image.open(path, formats=("PNG",)) as im:
            if im.is_animated or max(im.size) > 4096:
                raise ValueError("图片尺寸超限。")
            if cutout and (im.mode != "RGBA" or max(im.size) > 2048 or im.width != im.height):
                raise ValueError("需要居中的透明方形抠图。")
            im.load()
            if cutout and not im.getchannel("A").getbbox():
                raise ValueError("未找到可见主体。")
            return im.size
    except (*PNG_ERRORS, ValueError) as exc:
        raise ValueError("原任务的图片不完整，请从更早的步骤继续。") from exc


def _read_mask(stream, size, out):
    if not size:
        raise ValueError("需要原始参考图才能编辑蒙版。")
    try:
        if stream.seek(0, 2) > 18 * 1024**2:
            raise ValueError("蒙版文件过大。")
        stream.seek(0)
        with Image.open(stream, formats=("PNG",)) as image:
            if image.is_animated or image.size != size:
                raise ValueError("请使用与原图尺寸一致的单帧 PNG 蒙版。")
            matte = image.convert("L")
            if matte.getextrema()[1] <= 100:
                raise ValueError("蒙版中没有可见主体，请先补回主体。")
            matte.info.clear()
            matte.save(out, format="PNG")
    except PNG_ERRORS as exc:
        raise ValueError("无法读取 PNG 蒙版。") from exc


def restore(previous: dict, folder: Path, start: str, mode: str, mask=None, choice=None) -> dict:
    """Caller validated the job ID. Never take paths or stage lists from the browser."""
    if previous["status"] in {"queued", "running"}:
        raise ValueError("任务还在运行，请在停止或完成后再继续。")
    if start not in {"cutout", "reconstruct", "blender"}:
        raise ValueError("请选择抠图、三维重建或 Blender 导出。")
    if start == "cutout" and mode not in {"quick", "tripo"}:
        raise ValueError("抠图后请选择建模方式。")
    if start == "reconstruct" and mode != "tripo":
        raise ValueError("三维重建需要 TripoSR 模式。")
    if start == "blender" and mode not in {"quick", "tripo", "mesh"}:
        raise ValueError("缺少待导出的模型。")
    if mask is not None and start != "cutout":
        raise ValueError("只有抠图步骤可以修改蒙版。")

    old = folder.parent / previous["id"]

    def published(name):
        p = old / name
        return name in previous["files"] and not p.is_symlink() and p.is_file()

    stages = ["blender"]
    if start != "blender":
        if mode == "tripo":
            stages.insert(0, "reconstruct")
        if start == "cutout":
            stages.insert(0, "cutout")
    source = choice["file"] if choice else "source.png"
    cut = "cutout.png"
    raw = "raw.ply"
    required = (
        source if start == "cutout" else cut if start == "reconstruct" or mode == "quick" else raw
    )
    if not published(required):
        raise ValueError(f"原任务缺少已完成的 {required}，请从更早的步骤继续。")
    info = {"stages": stages, "reused": [], "resume_from": start}
    if choice:
        info["choice"] = choice
    if required == raw:
        # Do not let a renamed ZIP reintroduce its own reference images.
        with (old / raw).open("rb") as stream:
            if stream.read(4) not in (b"ply\n", b"ply\r"):
                raise ValueError("网格文件损坏，请从抠图重新建模。")
            mesh = import_mesh(stream, folder)
        mesh["resolution"] = previous["options"].get("resolution")
        info["mesh"] = mesh

    def copy_image(name):
        if not published(name):
            return None
        try:
            # Keep useful previews, but never block a valid PLY on unrelated artwork.
            size = _picture(old / name, cutout=name == cut)
        except ValueError:
            if name == required:
                raise
            return None
        shutil.copyfile(old / name, folder / ("source.png" if name == source else name))
        return size

    size = copy_image(source)
    if size:
        info["reused"].append("source")
    if start != "cutout" and copy_image(cut):
        info["reused"].append("cutout")
        info["mask"] = previous.get("mask", "import")
        info["fill"] = previous.get("fill", 85)
        alpha = old / "mask.png"
        if previous.get("mask_ready") and size and alpha.is_file() and not alpha.is_symlink():
            try:
                with alpha.open("rb") as matte:
                    _read_mask(matte, size, folder / "mask.png")
            except ValueError:
                (folder / "mask.png").unlink(missing_ok=True)
            else:
                info["mask_ready"] = True
    if required == raw:
        info["reused"].append("mesh" if mode == "mesh" else "reconstruct")
    if mask is not None:
        _read_mask(mask, size, folder / ".edit.png")
    return info
