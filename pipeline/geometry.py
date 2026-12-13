"""Read the one-mesh, indexed GLB exported by Forma. No external URIs or scripts.

Coordinates are always Z-up on the Python side. Vertices retain their exact
GLB order so a preview selection and the offline Blender edit refer to the
same connected components. This module is also imported by Blender's Python.
"""

from __future__ import annotations

import base64
import hashlib
import json
import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np

MAX_GLB = 96 * 1024**2
MAX_PARTS = 4096


@dataclass
class Mesh:
    points: np.ndarray
    faces: np.ndarray
    colors: np.ndarray | None = None
    uv: np.ndarray | None = None
    image: bytes | None = None
    digest: str = ""


def _check(ok):
    if not ok:
        raise ValueError("不是完整的 Forma 单物体 GLB，请从原任务重新导出。")


def _parse(data: bytes) -> Mesh:
    magic, version, length, size, kind = struct.unpack_from("<4sIII4s", data)
    _check((magic, version, length, kind) == (b"glTF", 2, len(data), b"JSON") and 0 < size <= 2**20)
    doc = json.loads(data[20 : 20 + size])
    n, kind = struct.unpack_from("<I4s", data, 20 + size)
    raw = memoryview(data)[28 + size :]
    _check(kind == b"BIN\x00" and len(raw) == n)
    _check("2.0" == doc["asset"]["version"])
    (buf,) = doc["buffers"]
    _check("uri" not in buf and 0 <= n - buf["byteLength"] <= 3)
    (node,) = doc["nodes"]
    _check(
        node["mesh"] == 0
        and not set(node) & {"matrix", "rotation", "scale", "translation", "skin", "children"}
    )
    (mesh,) = doc["meshes"]
    (primitive,) = mesh["primitives"]
    _check(
        primitive.get("mode", 4) == 4
        and "targets" not in primitive
        and "extensions" not in primitive
    )

    def view(i):
        _check(type(i) is int and i >= 0)
        meta = doc["bufferViews"][i]
        size = meta["byteLength"]
        start = meta.get("byteOffset", 0)
        _check(
            meta["buffer"] == 0
            and "byteStride" not in meta
            and size > 0
            and start >= 0
            and start + size <= len(raw)
        )
        return raw[start : start + size]

    def array(i, comps, types):
        _check(type(i) is int and i >= 0)
        a = doc["accessors"][i]
        _check("sparse" not in a and not a.get("normalized") and a["type"] in comps)
        width = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[a["type"]]
        _check(
            a["componentType"] in types and type(a["count"]) is int and 0 < a["count"] <= 3_600_000
        )
        _check(type(a.get("byteOffset", 0)) is int and a.get("byteOffset", 0) >= 0)
        fmt = {5121: "u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}[a["componentType"]]
        out = np.frombuffer(
            view(a["bufferView"]),
            dtype=fmt,
            count=a["count"] * width,
            offset=a.get("byteOffset", 0),
        )
        _check(np.isfinite(out).all())
        return out.reshape(-1, width)

    attr = primitive["attributes"]
    gltf = array(attr["POSITION"], {"VEC3"}, {5126})
    _check(3 <= len(gltf) <= 1_200_000 and np.abs(gltf).max() <= 10000)
    points = gltf[:, [0, 2, 1]].copy()
    points[:, 1] *= -1
    faces = array(primitive["indices"], {"SCALAR"}, {5121, 5123, 5125}).reshape(-1, 3)
    _check(faces.max() < len(points) and np.ptp(points, axis=0).max() > 1e-8)
    _check(np.bincount(faces.ravel().astype(np.int32), minlength=len(points)).min() > 0)
    result = Mesh(points, faces.astype(np.int32), digest=hashlib.sha256(data).hexdigest())
    if "COLOR_0" in attr:
        result.colors = array(attr["COLOR_0"], {"VEC3", "VEC4"}, {5126})[:, :3]
        _check(len(result.colors) == len(points))
    _check(all("uri" not in image for image in doc.get("images", [])))
    if "TEXCOORD_0" in attr:
        uvs = array(attr["TEXCOORD_0"], {"VEC2"}, {5126}).copy()
        _check(len(uvs) == len(points) and np.abs(uvs).max() < 1e5)
        uvs[:, 1] = 1 - uvs[:, 1]
        result.uv = uvs
        (image,) = doc["images"]
        _check(image["mimeType"] == "image/png" and "uri" not in image)
        result.image = bytes(view(image["bufferView"]))
        _check(result.image.startswith(b"\x89PNG\r\n\x1a\n"))
        w, h = struct.unpack_from(">II", result.image, 16)
        _check(0 < w <= 4096 and 0 < h <= 4096)
    return result


def read_glb(path: Path) -> Mesh:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_GLB:
        raise ValueError("缺少可用的本地模型，或 GLB 超过 96 MiB。")
    try:
        return _parse(path.read_bytes())
    except (
        KeyError,
        ValueError,
        IndexError,
        OverflowError,
        TypeError,
        AttributeError,
        RecursionError,
        struct.error,
        OSError,
    ) as exc:
        raise ValueError("无法读取模型几何，请在原任务中重新导出 GLB。") from exc


def labels(count, left, right):
    """Sparse connected components with vectorised root hooking and path compression."""
    parent = np.arange(count, dtype=np.int32)
    while True:
        a = parent[left]
        b = parent[right]
        diff = a != b
        if not diff.any():
            return parent
        a, b = a[diff], b[diff]
        np.minimum.at(parent, np.maximum(a, b), np.minimum(a, b))
        while not np.array_equal(parent, parent[parent]):
            parent = parent[parent]
        left, right = a, b


def components(mesh: Mesh):
    a, b, c = mesh.faces.T
    roots = labels(len(mesh.points), np.concatenate([a, b]), np.concatenate([b, c]))
    counts = np.bincount(roots[a], minlength=len(roots))
    active = np.flatnonzero(counts)
    if len(active) > MAX_PARTS:
        raise ValueError("分离部件超过 4096 个，请先在 Blender 中清理碎片。")
    order = active[np.argsort(-counts[active], kind="stable")]
    renumber = np.zeros(len(roots), dtype=np.int32)
    renumber[order] = np.arange(len(order))
    return renumber[roots]


def _edge_defects(faces, groups, n, issues=None):
    """Check closedness, winding and vertex fans on the actual indexed triangles."""
    count = len(faces)
    first = faces.ravel().astype(np.int64)
    second = faces[:, [1, 2, 0]].ravel().astype(np.int64)
    keys = (np.minimum(first, second) << 32) | np.maximum(first, second)
    order = np.argsort(keys, kind="stable")
    sorted_keys = keys[order]
    starts = np.flatnonzero(np.r_[True, sorted_keys[1:] != sorted_keys[:-1]])
    sizes = np.diff(np.r_[starts, len(order)])
    pos = order[starts]
    part = groups[first[pos]]
    paired = sizes == 2
    i = pos[paired]
    j = order[starts[paired] + 1]
    flipped = first[i] == first[j]

    # Each face corner is a node. Walking across its two incident edges
    # should reach every other corner at that vertex (one fan, no bow ties).
    def next_corner(v):
        return v - v % 3 + (v + 1) % 3

    left = np.concatenate([i, next_corner(i)]).astype(np.int32)
    right = np.concatenate(
        [np.where(flipped, j, next_corner(j)), np.where(flipped, next_corner(j), j)]
    ).astype(np.int32)
    corner = labels(count * 3, left, right)
    nverts = len(groups)
    fan_root = np.full(nverts, len(corner), np.int32)
    np.minimum.at(fan_root, first, corner)
    defects = np.unique(first[fan_root[first] != corner])
    if issues is not None:
        # Mask original triangle indices, without joining duplicates or sorting
        # vertices. The browser and Blender use exactly the same triangle IDs.
        issues[order[np.repeat(~paired, sizes)] // 3] = True
        issues[i[flipped] // 3] = True
        issues[j[flipped] // 3] = True
        if len(defects):
            issues[np.isin(faces, defects).any(axis=1)] = True
    return {
        "boundary_edges": np.bincount(part[sizes == 1], minlength=n),
        "non_manifold_edges": np.bincount(part[sizes != 2], minlength=n),
        "inconsistent_edges": np.bincount(part[paired][flipped], minlength=n),
        "split_vertices": np.bincount(groups[defects], minlength=n),
    }


def analyze(mesh: Mesh, *, preview=False, issues=None):
    xyz, faces = mesh.points, mesh.faces
    groups = components(mesh)
    n = int(groups.max()) + 1
    which = groups[faces[:, 0]]
    sizes = np.bincount(groups)
    totals = np.bincount(which)
    lows = np.full((n, 3), np.inf)
    highs = -lows
    np.minimum.at(lows, groups, xyz)
    np.maximum.at(highs, groups, xyz)
    checks = _edge_defects(faces, groups, n, issues)
    area = np.zeros(n)
    volume = np.zeros(n)
    degenerate = np.zeros(n, np.int64)
    for start in range(0, len(faces), 65536):
        chunk = slice(start, start + 65536)
        a, b, c = xyz[faces[chunk].T].astype(np.float64)
        normal = np.cross(b - a, c - a)
        twice_area = np.linalg.norm(normal, axis=1)
        ids = which[chunk]
        area += np.bincount(ids, twice_area / 2, minlength=n)
        volume += np.bincount(ids, np.einsum("ij,ij->i", a, normal) / 6, minlength=n)
        degenerate += np.bincount(ids[twice_area <= 1e-20], minlength=n)
        if issues is not None:
            issues[chunk] |= twice_area <= 1e-20
    if issues is not None:
        # For a fully closed but inward-facing shell, indicate its whole surface.
        issues |= (volume[which] <= 0) & (checks["boundary_edges"][which] == 0)
    checks["degenerate_faces"] = degenerate
    parts = []
    for i in range(n):
        faults = {k: int(v[i]) for k, v in checks.items()}
        parts.append(
            {
                "id": i,
                "vertices": int(sizes[i]),
                "triangles": int(totals[i]),
                "low": lows[i].tolist(),
                "high": highs[i].tolist(),
                "volume": float(volume[i]),
                "area": float(area[i]),
                **faults,
                "closed": not any(faults.values()) and bool(volume[i] > 0),
            }
        )
    out = {
        "digest": mesh.digest,
        "vertices": len(xyz),
        "triangles": len(faces),
        "dimensions": np.ptp(xyz, axis=0).tolist(),
        "parts": parts,
        "colors": mesh.colors is not None,
        "texture": mesh.image is not None,
        "closed": all(p["closed"] for p in parts),
        **{key: int(v.sum()) for key, v in checks.items()},
    }
    if preview and n > 1:
        out["vertex_parts"] = base64.b64encode(groups.astype("<u2").tobytes()).decode("ascii")
    return out


def overhangs(mesh: Mesh) -> dict:
    """Surface orientation screen for a finished (metre-based, Z-up) model.

    This is intentionally independent of a slicer. It cannot decide whether a
    span can be bridged, whether previous layers support it or what to print.
    """
    floor = float(mesh.points[:, 2].min())
    count = 0
    total = suspect = 0.0
    for start in range(0, len(mesh.faces), 65536):
        a, b, c = mesh.points[mesh.faces[start : start + 65536].T].astype(np.float64)
        normal = np.cross(b - a, c - a)
        area2 = np.linalg.norm(normal, axis=1)
        center_z = (a[:, 2] + b[:, 2] + c[:, 2]) / 3
        flagged = (center_z - floor > 0.0002) & (normal[:, 2] < -np.sqrt(0.5) * area2)
        count += int(flagged.sum())
        total += float(area2.sum())
        suspect += float(area2[flagged].sum())
    return {
        "angle_deg": 45,
        "floor_mm": 0.2,
        "triangles": count,
        "area_mm2": round(suspect * 500000, 3),
        "percent": round(100 * suspect / total, 2) if total else 0,
    }
