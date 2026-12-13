"""Extract a three-view visual hull on CPU using the existing 3D runtime."""

import argparse
import sys
from pathlib import Path

import numpy as np
import trimesh
from scipy.ndimage import distance_transform_edt, gaussian_filter
from skimage.measure import marching_cubes

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import hull


def event(step):
    print(f"FORMA_EVENT hull {step} 8", flush=True)


def reconstruct(folder: Path, resolution: int):
    views, _ = hull.prepare(
        {name: folder / file for name, file in zip(hull.NAMES, hull.FILES, strict=True)}, resolution
    )
    event(1)
    fields, colors = [], []
    for rgba in views:
        mask = rgba[:, :, 3] >= 128
        distance, nearest = distance_transform_edt(~mask, return_indices=True)
        colors.append(rgba[nearest[0], nearest[1], :3])
        fields.append((distance_transform_edt(mask) - distance).astype(np.float32))
        event(1 + len(fields))
    # Intersection of three infinite columns. A small blur removes quantization
    # ridges without making an unsupported inference about hidden concavities.
    volume = np.minimum(fields[0][:, None, :], fields[1][None, :, :])
    np.minimum(volume, fields[2][:, :, None], out=volume)
    gaussian_filter(volume, sigma=0.65, output=volume, mode="constant", cval=-2)
    event(5)
    if volume.max() <= 0.01:
        raise ValueError("没有形成实体，请检查三张图的方向或提高分辨率。")
    vertices, faces, normals, _ = marching_cubes(
        volume, level=0.01, gradient_direction="ascent", allow_degenerate=False
    )
    if len(vertices) > 600_000 or len(faces) > 1_200_000:
        raise ValueError("网格过大，请降低分辨率。")
    event(6)
    # Blend the RGB from each view according to surface orientation. Opposite
    # sides share samples, so hidden surfaces are approximate.
    idx = np.rint(vertices).astype(int)
    rgb = np.stack(
        [image[idx[:, a], idx[:, b]] for (a, b), image in zip(hull.AXES, colors, strict=True)],
        axis=1,
    )
    weights = normals[:, hull.MISSING] ** 4
    weights /= np.maximum(weights.sum(axis=1, keepdims=True), 1e-8)
    color = np.einsum("ij,ijk->ik", weights, rgb).round().clip(0, 255).astype(np.uint8)
    mesh = trimesh.Trimesh(vertices=vertices, faces=faces, vertex_colors=color, process=False)
    if not mesh.is_watertight or not mesh.is_winding_consistent or mesh.volume <= 0:
        raise ValueError("轮廓交界处未形成闭合网格，请提高分辨率或修整抠图。")
    event(7)
    mesh.export(folder / ".hull.ply")
    event(8)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("resolution", type=int, choices=hull.RESOLUTIONS)
    args = parser.parse_args()
    reconstruct(args.folder, args.resolution)
