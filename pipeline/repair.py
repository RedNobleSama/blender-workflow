"""Deterministic, selection-local triangle repairs. Preserve all surviving positions.

Only explicit boundary IDs can add faces. Never weld across components, UV seams
or colour discontinuities. Ambiguous topology is for an editor, not remeshing.
"""

from __future__ import annotations

import hashlib
import json
import re
import struct

import numpy as np

from . import geometry
from .geometry import Mesh

MAX_FACES = 350_000
MAX_LOOPS = 128
MAX_SIDES = 192
MAX_EDGES = 4096
FAULTS = (
    "boundary_edges",
    "non_manifold_edges",
    "inconsistent_edges",
    "split_vertices",
    "degenerate_faces",
)


def options(values, *, confirmed=False):
    if type(values) is not dict or set(values) - {"max_mm", "fill", "signature"}:
        raise ValueError("请使用网格修复面板中的选项。")
    limit = values.get("max_mm", 4)
    selected = values.get("fill", [])
    key = values.get("signature")
    if type(limit) not in (float, int) or not 0.01 <= limit <= 2000:
        raise ValueError("补洞跨度上限应在 0.01 到 2000 mm 之间。")
    if (
        type(selected) is not list
        or len(selected) > MAX_LOOPS
        or any(not isinstance(v, str) or not re.fullmatch("[0-9a-f]{16}", v) for v in selected)
        or len(set(selected)) != len(selected)
    ):
        raise ValueError("请重新选择要填补的边界。")
    if (key is not None or confirmed) and (
        not isinstance(key, str) or not re.fullmatch("[0-9a-f]{64}", key)
    ):
        raise ValueError("请先预览网格修复，再生成新版本。")
    return {"max_mm": float(limit), "fill": sorted(selected), **({"signature": key} if key else {})}


def _compact(source, faces):
    ids, local = np.unique(faces.ravel(), return_inverse=True)
    return Mesh(
        source.points[ids],
        local.reshape(-1, 3).astype(np.int32),
        source.colors[ids] if source.colors is not None else None,
        source.uv[ids] if source.uv is not None else None,
        source.image,
    ), ids


def _summary(parts):
    return {
        "parts": len(parts),
        "closed": all(p["closed"] for p in parts),
        "vertices": sum(p["vertices"] for p in parts),
        "triangles": sum(p["triangles"] for p in parts),
        "inward": sum(int(p["volume"] <= 0 and p["boundary_edges"] == 0) for p in parts),
        **{k: sum(p[k] for p in parts) for k in FAULTS},
    }


def _clean(mesh, groups):
    # Include every known attribute to avoid collapsing a genuine material seam.
    fields = [groups[:, None], mesh.points]
    fields.extend(x for x in (mesh.colors, mesh.uv) if x is not None)
    _, first, inverse = np.unique(
        np.column_stack(fields), axis=0, return_index=True, return_inverse=True
    )
    mapping = first[inverse.reshape(-1)]
    faces = mapping[mesh.faces].astype(np.int32)
    a, b, c = mesh.points[faces.T].astype(float)
    keep = np.linalg.norm(np.cross(b - a, c - a), axis=1) > 1e-20
    valid = faces[keep]
    _, first_face = np.unique(np.sort(valid, axis=1), axis=0, return_index=True)
    unique = valid[np.sort(first_face)]
    if len(unique) == 0 or not np.array_equal(np.unique(groups[unique[:, 0]]), np.unique(groups)):
        raise ValueError("清理会移除整个部件，请先明确排除无效部件。")
    if not np.array_equal(np.unique(unique), np.unique(mapping)):
        # A stray vertex in a discarded zero-area face may alter the size basis.
        used = mesh.points[np.unique(unique)]
        if not (
            np.array_equal(used.min(axis=0), mesh.points.min(axis=0))
            and np.array_equal(used.max(axis=0), mesh.points.max(axis=0))
        ):
            raise ValueError("退化面影响外形尺寸，请先在 Blender 复核并处理。")
    return unique, {
        "merged_vertices": len(mesh.points) - len(first),
        "removed_degenerate": int((~keep).sum()),
        "removed_duplicates": len(valid) - len(unique),
    }


def _orient(faces, groups):
    # Two states per face. Adjacent triangles must traverse a shared edge
    # in opposite directions. A conflict joins a face to its own inverse.
    edges = np.stack((faces, faces[:, [1, 2, 0]]), axis=2).reshape(-1, 2)
    keys = (edges.min(axis=1).astype(np.int64) << 32) | edges.max(axis=1)
    order = np.argsort(keys, kind="stable")
    starts = np.flatnonzero(np.r_[True, np.diff(keys[order]) != 0])
    sizes = np.diff(np.r_[starts, len(order)])
    if sizes.max() > 2:
        raise ValueError(
            "同一条边有三个或更多相邻面，无法判断要保留哪一面。请先在 Blender 处理或排除该部件。"
        )
    p = starts[sizes == 2]
    i, j = order[p], order[p + 1]
    lhs = 2 * (i // 3)
    rhs = 2 * (j // 3) + (edges[i, 0] == edges[j, 0])
    roots = geometry.labels(len(faces) * 2, np.r_[lhs, lhs + 1], np.r_[rhs, rhs ^ 1]).reshape(-1, 2)
    if (roots[:, 0] == roots[:, 1]).any():
        raise ValueError("相邻三角面的方向互相冲突，无法统一法线。")
    island = np.minimum(roots[:, 0], roots[:, 1])
    if len(np.unique(island)) != len(np.unique(groups)):
        raise ValueError("存在仅靠顶点相连或断裂的面组，请先在 Blender 中拆分或焊接。")
    flip = roots[:, 0] > roots[:, 1]
    # Prefer the smallest local change for shells with open boundaries.
    flip ^= (np.bincount(island, weights=flip) * 2 > np.bincount(island))[island]
    out = faces.copy()
    out[flip] = out[flip, ::-1]
    rim = order[starts[sizes == 1]]
    directed = edges[rim].copy()
    change = flip[rim // 3]
    directed[change] = directed[change, ::-1]
    return out, flip, directed


def _rings(edges):
    if len(edges) > MAX_EDGES:
        raise ValueError("开放边界超过 4096 条，请先减少部件或手工修整。")
    # Reverse the boundary to orient each cap against the adjacent faces.
    links = {j: i for i, j in edges.tolist()}
    if len(links) != len(edges) or set(links) != set(links.values()):
        raise ValueError("开放边界分叉或相切，请先修复异常顶点。")
    loops = []
    while links:
        v = next(iter(links))
        loop = [v]
        while (v := links.pop(v)) != loop[0]:
            loop.append(v)
        loops.append(loop)
        if len(loops) > MAX_LOOPS:
            raise ValueError("开放轮廓超过 128 个，请先按部件拆分。")
    return loops


def _cross(a, b, c):
    return (b[..., 0] - a[..., 0]) * (c[..., 1] - a[..., 1]) - (b[..., 1] - a[..., 1]) * (
        c[..., 0] - a[..., 0]
    )


def _triangulate(p):
    """Ear clipping including collinear rim vertices. Input is scaled to unit span."""
    n = len(p)
    tol = 1e-10
    nextp = np.roll(p, -1, axis=0)
    area = float(np.sum(p[:, 0] * nextp[:, 1] - p[:, 1] * nextp[:, 0]))
    if abs(area) < tol:
        return []
    sign = 1 if area > 0 else -1
    # Reject any crossing or contact of non-neighbouring edges.
    i, j = np.triu_indices(n, 2)
    valid = (i > 0) | (j != n - 1)
    i, j = i[valid], j[valid]
    a, b, c, d = p[i], nextp[i], p[j], nextp[j]
    overlap = np.all(
        np.maximum(np.minimum(a, b), np.minimum(c, d))
        <= np.minimum(np.maximum(a, b), np.maximum(c, d)) + tol,
        axis=1,
    )
    if (
        overlap
        & (_cross(a, b, c) * _cross(a, b, d) <= tol**2)
        & (_cross(c, d, a) * _cross(c, d, b) <= tol**2)
    ).any():
        return []
    ids = list(range(n))
    triangles = []
    while len(ids) > 3:
        found = False
        # Prefer wide ears. Never skip an existing point on a diagonal.
        q = p[ids]
        score = _cross(np.roll(q, 1, axis=0), q, np.roll(q, -1, axis=0)) * sign
        for k in np.argsort(-score, kind="stable"):
            if score[k] <= tol:
                break
            corners = [(k - 1) % len(ids), k, (k + 1) % len(ids)]
            a, b, c = q[corners]
            inside = (
                (_cross(a, b, q) * sign >= -tol)
                & (_cross(b, c, q) * sign >= -tol)
                & (_cross(c, a, q) * sign >= -tol)
            )
            inside[corners] = False
            if inside.any():
                continue
            triangles.append([ids[t] for t in corners])
            ids.pop(k)
            found = True
            break
        if not found:
            return []
    if sign * _cross(*p[ids]) <= tol:
        return []
    triangles.append(ids)
    return triangles


def _inside(polygon, points):
    x, y = points.T
    inside = np.zeros(len(x), dtype=bool)
    a = polygon[-1]
    for b in polygon:
        if a[1] != b[1]:
            inside ^= ((a[1] > y) != (b[1] > y)) & (
                x < a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
            )
        a = b
    return inside


def _candidate(xyz, loop, limit, others, edges):
    ring = xyz[loop]
    span = float(np.linalg.norm(np.ptp(ring, axis=0)))
    detail = {"span_mm": round(span, 5), "area_mm2": None, "reason": ""}

    def reject(reason):
        detail["reason"] = reason
        return detail, []

    if not 3 <= len(loop) <= MAX_SIDES or span < 1e-7:
        return reject("边界过长或过小，需手动处理")
    q = (ring - ring[0]) / span
    normal = np.cross(q, np.roll(q, -1, axis=0)).sum(axis=0)
    length = float(np.linalg.norm(normal))
    if length < 1e-9:
        return reject("边界面积过小或自交")
    normal /= length
    detail["area_mm2"] = round(length * span**2 / 2, 6)
    if np.abs(q @ normal).max() > 0.002:
        return reject("轮廓不共面")
    if span > limit + 1e-8:
        return reject("超过跨度上限")
    drop = int(np.argmax(np.abs(normal)))
    plane = np.delete(q, drop, axis=1)
    triangles = _triangulate(plane)
    if not triangles:
        return reject("边界相交或退化")
    # Never close an opening around a nested coplanar loop (e.g. a pipe).
    for other in others:
        if other is loop or len(other) < 3:
            continue
        rel = (xyz[other] - ring[0]) / span
        if np.abs(rel @ normal).max() > 0.002:
            continue
        outline = np.delete(rel, drop, axis=1)
        if _inside(plane, outline).any() or _inside(outline, plane).any():
            return reject("同平面有嵌套边界，保留孔道")
    # A cap must not cover an existing vertex or reuse a saturated diagonal.
    low, high = ring.min(axis=0) - span * 0.002, ring.max(axis=0) + span * 0.002
    local = ((xyz >= low) & (xyz <= high)).all(axis=1)
    local[loop] = False
    near = (xyz[local] - ring[0]) / span
    near = near[np.abs(near @ normal) <= 0.002]
    if len(near) > 10000 or _inside(plane, np.delete(near, drop, axis=1)).any():
        return reject("补片可能覆盖其他表面")
    indexes = np.asarray(loop)[triangles]
    rim = {tuple(sorted((a, b))) for a, b in zip(loop, loop[1:] + loop[:1], strict=True)}
    for a, b, c in indexes.tolist():
        for i, j in ((a, b), (b, c), (c, a)):
            edge = (min(i, j), max(i, j))
            if edge not in rim and edge in edges:
                return reject("补片与现有边重合")
    if len(loop) == 3 and tuple(sorted(loop)) in edges:
        return reject("平面没有实体厚度")
    return detail, indexes.tolist()


def _orient_closed(mesh, flips, count):
    report = geometry.analyze(mesh)
    groups = geometry.components(mesh)[mesh.faces[:, 0]]
    reverse = np.array([p["boundary_edges"] == 0 and p["volume"] < 0 for p in report["parts"]])
    if reverse.any():
        mask = reverse[groups]
        mesh.faces[mask] = mesh.faces[mask, ::-1]
        flips ^= mask[:count]
        report = geometry.analyze(mesh)
    return report


def plan(model, report, keep, scale, spec, *, preview=False, frame=None, tick=lambda *_: None):
    """Return the compact repaired mesh and a preview bound to the input and choice."""
    spec = options(spec)
    parts = [report["parts"][k] for k in keep]
    before = _summary(parts)
    if before["triangles"] > MAX_FACES:
        raise ValueError("修复支持最多 35 万个选中三角面，请先选择单个部件或另存减面版本。")
    original = geometry.components(model)
    mesh, src = _compact(model, model.faces[np.isin(original[model.faces[:, 0]], keep)])
    groups = original[src]
    tick(1, "清理重合顶点与重复面")
    faces, actions = _clean(mesh, groups)
    tick(2, "统一面朝向")
    faces, flips, border = _orient(faces, groups)
    loops = _rings(border)
    tick(3, "检查开放轮廓")
    # Build only the edge subset touching a potential cap.
    edges = set()
    if loops:
        on = np.zeros(len(mesh.points), dtype=bool)
        on[border.ravel()] = True
        near = faces[on[faces].sum(axis=1) >= 2]
        for a, b, c in near.tolist():
            edges.update([(min(i, j), max(i, j)) for i, j in ((a, b), (b, c), (c, a))])
            edges.add(tuple(sorted((a, b, c))))
    xyz = mesh.points.astype(float) * scale
    holes = []
    selected = set(spec["fill"])
    patches = []
    for loop in loops:
        vertices = src[loop].tolist()
        key = hashlib.sha256(np.array(sorted(vertices), dtype="<i4").tobytes()).hexdigest()[:16]
        detail, triangles = _candidate(xyz, loop, spec["max_mm"], loops, edges)
        enabled = key in selected
        hole = {
            "id": key,
            "part": int(groups[loop[0]]),
            "sides": len(loop),
            **detail,
            "selected": enabled,
        }
        if enabled and not triangles:
            raise ValueError(f"所选边界不可填补，{detail['reason']}。请重新预览。")
        if enabled:
            patches.extend(triangles)
            selected.remove(key)
        if preview:
            hole.update(rim=vertices, patch=src[triangles].tolist() if triangles else [])
        holes.append(hole)
    if selected:
        raise ValueError("所选边界已变化，请重新预览。")
    if len(patches) + len(faces) > MAX_FACES:
        raise ValueError("补面后超过 35 万面，请先减少选中部件。")
    tick(4, "填补选中的开放边界")
    all_faces = np.vstack((faces, np.asarray(patches, dtype=np.int32).reshape(-1, 3)))
    out, indices = _compact(mesh, all_faces)
    tick(5, "复核修复后的拓扑")
    final = _orient_closed(out, flips, len(faces))
    after = _summary(final["parts"])
    if (
        after["parts"] != before["parts"]
        or after["split_vertices"]
        or after["non_manifold_edges"] != after["boundary_edges"]
        or after["degenerate_faces"]
        or after["inconsistent_edges"]
    ):
        raise ValueError("清理后仍有多面共边、分裂顶点或部件变化，请先在 Blender 中修复。")
    if spec["fill"] and after["inward"]:
        raise ValueError("补面后未形成有效体积，请检查平面或重复表面。")
    actions.update(
        reoriented_faces=int(flips.sum()), filled_loops=len(spec["fill"]), added_faces=len(patches)
    )
    signature = hashlib.sha256()
    signature.update(
        json.dumps(
            [model.digest, keep, frame, float(scale), spec["max_mm"], spec["fill"]],
            separators=(",", ":"),
        ).encode()
    )
    signature.update(np.asarray(src[indices][out.faces], dtype="<i4").tobytes())
    key = signature.hexdigest()
    if spec.get("signature", key) != key:
        raise ValueError("修复预览已变化，请重新核对边界。")
    return out, {
        "digest": model.digest,
        "signature": key,
        "before": before,
        "after": after,
        "actions": actions,
        "holes": holes,
        "changed": any(actions.values()),
        "max_mm": spec["max_mm"],
    }


def write_glb(model, path):
    """Write a portable single primitive, in source units, without external URIs."""
    binary = bytearray()
    views, accessors = [], []

    def block(data):
        binary.extend(b"\0" * (-len(binary) % 4))
        views.append({"buffer": 0, "byteOffset": len(binary), "byteLength": len(data)})
        binary.extend(data)
        return len(views) - 1

    def attribute(array, kind, **extra):
        indices = kind == "SCALAR"
        data = np.asarray(array, dtype="<u4" if indices else "<f4")
        accessors.append(
            {
                "bufferView": block(data.tobytes()),
                "count": len(data),
                "type": kind,
                "componentType": 5125 if indices else 5126,
                **extra,
            }
        )
        return len(accessors) - 1

    xyz = model.points[:, [0, 2, 1]].copy()
    xyz[:, 2] *= -1
    attributes = {
        "POSITION": attribute(
            xyz, "VEC3", min=xyz.min(axis=0).tolist(), max=xyz.max(axis=0).tolist()
        )
    }
    primitive = {
        "attributes": attributes,
        "indices": attribute(model.faces.ravel(), "SCALAR"),
        "material": 0,
    }
    pbr = {"metallicFactor": 0.0, "roughnessFactor": 0.68}
    doc = {
        "asset": {"version": "2.0", "generator": "Forma"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [primitive]}],
        "accessors": accessors,
        "bufferViews": views,
        "materials": [{"doubleSided": True, "pbrMetallicRoughness": pbr}],
    }
    if model.colors is not None:
        attributes["COLOR_0"] = attribute(model.colors, "VEC3")
    if model.uv is not None:
        uv = model.uv.copy()
        uv[:, 1] = 1 - uv[:, 1]
        attributes["TEXCOORD_0"] = attribute(uv, "VEC2")
        doc["images"] = [{"bufferView": block(model.image), "mimeType": "image/png"}]
        doc["textures"] = [{"source": 0}]
        pbr["baseColorTexture"] = {"index": 0}
    doc["buffers"] = [{"byteLength": len(binary)}]
    binary.extend(b"\0" * (-len(binary) % 4))
    desc = json.dumps(doc, allow_nan=False, separators=(",", ":")).encode()
    desc += b" " * (-len(desc) % 4)
    with path.open("wb") as output:
        output.write(
            struct.pack("<4sIII4s", b"glTF", 2, len(desc) + len(binary) + 28, len(desc), b"JSON")
        )
        output.write(desc)
        output.write(struct.pack("<I4s", len(binary), b"BIN\0"))
        output.write(binary)
    actual = geometry.read_glb(path)
    if (
        not np.array_equal(actual.points, model.points)
        or not np.array_equal(actual.faces, model.faces)
        or not np.array_equal(actual.colors, model.colors)
        or actual.image != model.image
        or (model.uv is not None and not np.allclose(actual.uv, model.uv, atol=1e-6, rtol=1e-7))
    ):
        raise ValueError("修复中间文件与预览不符，已停止导出。")
    return actual.digest


def example():
    """A bevelled ring with two missing surface patches and one real through bore."""
    # Keep the demo below the smoothing threshold for dense reconstructions.
    bands = [
        (14, 0, (20, 74, 82)),
        (38, 0, (23, 107, 115)),
        (40, 2, (45, 162, 154)),
        (40, 6, (35, 126, 136)),
        (38, 8, (93, 222, 199)),
        (36, 8, (57, 163, 163)),
        (34, 8, (48, 136, 144)),
        (16, 8, (87, 190, 176)),
        (14, 6, (243, 175, 75)),
        (14, 2, (183, 93, 27)),
    ]
    n = 96
    vertices, faces = bytearray(), bytearray()
    for band, (radius, z, color) in enumerate(bands):
        for i in range(n):
            angle = i * 2 * np.pi / n
            vertices.extend(
                struct.pack("<3f3B", radius * np.cos(angle), radius * np.sin(angle), z, *color)
            )
            if band == 5 and i in (0, 72):
                continue
            j = (i + 1) % n
            lower = band * n
            upper = ((band + 1) % len(bands)) * n
            for tri in ((lower + i, lower + j, upper + j), (lower + i, upper + j, upper + i)):
                faces.extend(struct.pack("<B3i", 3, *tri))
    header = (
        "ply\nformat binary_little_endian 1.0\n"
        f"element vertex {n * len(bands)}\nproperty float x\nproperty float y\nproperty float z\n"
        "property uchar red\nproperty uchar green\nproperty uchar blue\n"
        f"element face {len(faces) // 13}\nproperty list uchar int vertex_indices\nend_header\n"
    )
    return header.encode() + vertices + faces
