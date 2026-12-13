"""Verify portable texture exports without using UV seams for topology checks."""

import io

import numpy as np
from PIL import Image

from .geometry import read_glb


def verify(folder, size):
    ref = read_glb(folder / "model.glb")
    asset = read_glb(folder / "textured.glb")
    if (
        ref.colors is None
        or asset.uv is None
        or asset.colors is not None
        or len(ref.faces) != len(asset.faces)
        or not asset.image
        or asset.image != (folder / "basecolor.png").read_bytes()
    ):
        raise ValueError("贴图模型、独立 PNG 或三角面数量不匹配。")
    if asset.uv.min() < -1e-5 or asset.uv.max() > 1 + 1e-5:
        raise ValueError("UV 超出贴图范围，请保留顶点色或调整面数。")
    with Image.open(io.BytesIO(asset.image)) as image:
        if image.format != "PNG" or image.size != (size, size):
            raise ValueError("基础色贴图尺寸不匹配。")
        pixels = np.asarray(image.convert("RGB"))
    # Bilinearly sample sRGB texels in linear space at triangle centres. This
    # measures appearance separately from the exact 3D position/face check.
    srgb = np.arange(256) / 255
    lut = np.where(srgb <= 0.04045, srgb / 12.92, ((srgb + 0.055) / 1.055) ** 2.4)
    errors = []
    for start in range(0, len(ref.faces), 32768):
        source = ref.faces[start : start + 32768]
        faces = asset.faces[start : start + 32768]
        if not np.array_equal(ref.points[source], asset.points[faces]):
            raise ValueError("UV 展开改变了网格位置或三角面顺序，已停止发布。")
        uv = asset.uv[faces].mean(axis=1)
        x, y = (uv[:, 0] * size - 0.5, (1 - uv[:, 1]) * size - 0.5)
        u, v = np.floor(x).astype(int), np.floor(y).astype(int)
        fx, fy = x - u, y - v
        sample = np.zeros((len(faces), 3))
        for i, j in ((0, 0), (1, 0), (1, 1), (0, 1)):
            indices = pixels[(v + j).clip(0, size - 1), (u + i).clip(0, size - 1)]
            weights = (fx if i else 1 - fx) * (fy if j else 1 - fy)
            sample += lut[indices] * weights[:, None]
        errors.append(np.abs(sample - ref.colors[source].mean(axis=1)).mean(axis=1))
    delta = np.concatenate(errors)
    return {
        "digest": asset.digest,
        "vertices": len(asset.points),
        "mean_color_error": round(float(delta.mean()), 6),
        "p95_color_error": round(float(np.percentile(delta, 95)), 6),
        "large_color_errors": int(np.count_nonzero(delta > 0.1)),
    }
