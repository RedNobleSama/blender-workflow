"""Validate orthographic cutouts and intersect their silhouettes in Blender axes."""

from __future__ import annotations

import base64
import io
import math
import struct
import zlib
from pathlib import Path

import numpy as np
from PIL import Image

NAMES = ("front", "right", "top")
LABELS = ("正面", "右侧", "俯视")
FILES = ("source.png", "right.png", "top.png")
RESOLUTIONS = (96, 128, 192)
AXES = ((0, 2), (1, 2), (0, 1))
MISSING = (1, 0, 2)


def example(view: str) -> Image.Image:
    """Projections of a stepped solid with an asymmetric notch and a through-hole."""
    if view == "front":
        x, z = np.ogrid[:240, :192]
        inside = (z < 48) | (x < 80)
    elif view == "right":
        y, z = np.ogrid[:168, :192]
        inside = (z < 48) | (y >= 24)
    elif view == "top":
        x, y = np.ogrid[:240, :168]
        inside = ((x >= 40) | (y >= 54)) & ((x - 169) ** 2 + (y - 76) ** 2 >= 32**2)
    else:
        raise ValueError("未知三视图方向。")
    colors = ((61, 202, 227), (64, 158, 236), (232, 193, 105))
    mask = np.pad(inside.T[::-1], 20)
    pixels = np.zeros((*mask.shape, 4), dtype=np.uint8)
    pixels[mask] = (*colors[NAMES.index(view)], 255)
    return Image.fromarray(pixels)


def _read(stream, label):
    try:
        if stream.seek(0, 2) > 6 * 1024**2:
            raise ValueError(f"{label}抠图超过 6 MiB。")
        stream.seek(0)
        with Image.open(stream, formats=("PNG",)) as source:
            if source.is_animated or max(source.size) > 1024:
                raise ValueError(f"{label}需要 1024 像素以内的单帧抠图。")
            image = source.convert("RGBA")
            image.info.clear()
            alpha = image.getchannel("A")
            if alpha.getextrema()[0] >= 128:
                raise ValueError(f"{label}缺少透明背景，请先抠图。")
            box = alpha.point(lambda n: 255 if n >= 128 else 0).getbbox()
            if not box or min(box[2] - box[0], box[3] - box[1]) < 8:
                raise ValueError(f"{label}主体太小或完全透明，请更换图片。")
            image.paste((0, 0, 0, 0), mask=alpha.point([255] + [0] * 255))
            return image, image.crop(box), box
    except (
        Image.DecompressionBombError,
        OSError,
        SyntaxError,
        OverflowError,
        EOFError,
        struct.error,
        zlib.error,
    ) as exc:
        raise ValueError(f"{label}抠图损坏，请重新选择图片。") from exc


def _dimensions(crops, resolution):
    # A = log(X/Z), B = log(Y/Z), C = log(X/Y). Project the three measured
    # log ratios onto A-B-C=0, giving equal weight to each of the three views.
    a, b, c = (math.log(img.width / img.height) for img in crops)
    residual = (a - b - c) / 3
    correction = math.expm1(abs(residual))
    if correction > 0.08:
        # A 90° turn inverts a single aspect ratio. Only suggest a direction
        # if the best fit is clearly distinguishable from the other two.
        candidates = sorted(
            (abs(residual - 2 * term / 3), label)
            for term, label in zip((a, -b, -c), LABELS, strict=True)
        )
        best, label = candidates[0]
        hint = (
            f"可尝试将{label}图旋转 90°，再核对朝向。"
            if best < 0.04 and candidates[1][0] - best > 0.015
            else "请核对方向和主体是否完整，俯视图的正面应朝下。"
        )
        raise ValueError("三面宽高比例不一致。" + hint)
    span = np.exp([a - residual, b + residual, 0])
    shape = np.rint(span * resolution / span.max()).astype(int).tolist()
    if min(shape) < 6:
        raise ValueError("有一条轴过薄，请提高分辨率或换用轮廓更明显的物体。")
    return shape, correction


def _overlay(rejected, size, box):
    """Only the discarded pixels, aligned to the form's original input frame."""
    if not rejected.any():
        return None
    missing = Image.fromarray(rejected[2:-2, 2:-2].T[::-1])
    missing = missing.resize((box[2] - box[0], box[3] - box[1]), Image.Resampling.NEAREST)
    tint = Image.new("RGBA", size)
    tint.paste((255, 68, 99, 225), box, missing)
    buf = io.BytesIO()
    tint.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def prepare(sources, resolution: int, *, folder: Path | None = None, preview=False):
    """No network or model runtime. All orientation and consistency checks run before enqueue."""
    if type(resolution) is not int or resolution not in RESOLUTIONS:
        raise ValueError("三视图分辨率支持 96、128 或 192。")
    if not isinstance(sources, dict) or set(sources) != set(NAMES):
        raise ValueError("请选择同一物体的正面、右侧和俯视三张抠图。")
    images, crops, boxes = [], [], []
    for name, label in zip(NAMES, LABELS, strict=True):
        stream = sources[name]
        if isinstance(stream, Path):
            with stream.open("rb") as f:
                image, crop, box = _read(f, label)
        elif hasattr(stream, "seek") and hasattr(stream, "read"):
            image, crop, box = _read(stream, label)
        else:
            raise ValueError(f"无效的{label}图。")
        images.append(image)
        crops.append(crop)
        boxes.append(box)
    shape, correction = _dimensions(crops, resolution)
    # Image coordinates point down. Front sees +X/+Z, right sees +Y/+Z,
    # top sees +X/+Y. Pad all sides so the zero set cannot touch the grid boundary.
    views = []
    for (a, b), img in zip(AXES, crops, strict=True):
        aligned = img.resize((shape[a], shape[b]), Image.Resampling.LANCZOS)
        pixels = np.asarray(aligned)[::-1].transpose(1, 0, 2)
        views.append(np.pad(pixels, ((2, 2), (2, 2), (0, 0))))
    masks = [v[:, :, 3] >= 128 for v in views]
    solid = masks[0][:, None, :] & masks[1][None, :, :] & masks[2][:, :, None]
    if not solid.any():
        raise ValueError("三个方向没有共同体积，请核对主体和朝向。")
    rejected = [mask & ~solid.any(axis=axis) for axis, mask in zip(MISSING, masks, strict=True)]
    coverage = [
        1 - float(lost.sum() / mask.sum()) for lost, mask in zip(rejected, masks, strict=True)
    ]
    report = {"grid": shape, "coverage": coverage, "correction": correction}
    if min(coverage) < 0.82:
        which = LABELS[coverage.index(min(coverage))]
        problem = f"{which}仅有 {min(coverage):.1%} 相容。红色部分无法保留，请调整方向或更换图片。"
        if not preview or folder:
            raise ValueError(problem.replace("红色部分无法保留，", ""))
        report["blocked"] = problem
    if preview:
        report["overlays"] = [
            _overlay(lost, image.size, box)
            for lost, image, box in zip(rejected, images, boxes, strict=True)
        ]
    # Estimate surface complexity from axis crossings before allocating triangle arrays.
    crossings = sum(int(np.count_nonzero(np.diff(solid, axis=i))) for i in range(3))
    if crossings > 480_000:
        raise ValueError("轮廓过于复杂，请降低分辨率或去除小块噪点。")
    if folder:
        for image, filename in zip(images, FILES, strict=True):
            image.save(folder / filename, format="PNG")
    return views, report


def cutouts(paths):
    """The CLI accepts the same photos as the browser's temporary mask route."""
    from .prepare import cutout, save_input

    result = {}
    for name, path in zip(NAMES, paths, strict=True):
        source, cut = io.BytesIO(), io.BytesIO()
        save_input(path, source)
        source.seek(0)
        cutout(source, cut)
        result[name] = cut
    return result
