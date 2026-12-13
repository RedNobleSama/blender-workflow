"""Horizontal section of a closed, Z-up mesh. Shared by preview and Blender.

Keep the upper half. A vertex interpolated on an edge is shared by every
incident triangle, including the future cap. No welding or voxel resampling.
"""

from __future__ import annotations

from collections import defaultdict, deque

import numpy as np

from .geometry import Mesh, components, labels

MAX_FACES = 350_000
MAX_RIM = 16_384
INVALID_RIM = "切面轮廓相交、相切或退化，请微调切平深度或先修复网格。"


class RimError(ValueError):
    """A horizontal cut did not yield simple closed boundary loops."""


def select(model, faces, pose):
    """Compact the retained triangles, preserving vertex colours and UVs."""
    ids, local = np.unique(faces.ravel(), return_inverse=True)
    order, sign = pose
    points = model.points[ids][:, order].astype(np.float64) * sign
    return Mesh(
        points,
        local.reshape(-1, 3).astype(np.int32),
        model.colors[ids] if model.colors is not None else None,
        model.uv[ids] if model.uv is not None else None,
        model.image,
    )


def measure(model, scale=1000):
    """Area and connected patches of faces on the lowest plane only.

    Intentionally excludes merely nearby sloping faces. A point contact has
    zero geometric area. This is not the area extruded on the first layer.
    """
    points = model.points
    floor = points[:, 2].min()
    flat = model.faces[(points[:, 2] == floor)[model.faces].all(axis=1)]
    if not len(flat):
        return {"area_mm2": 0.0, "patches": 0, "triangles": 0}
    a, b, c = points[flat.T, :2].astype(float)
    u, v = b - a, c - a
    area = np.abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]).sum() / 2
    roots = labels(len(points), flat[:, :2].ravel(), flat[:, 1:].ravel())
    return {
        "area_mm2": round(float(area * scale**2), 5),
        "patches": len(np.unique(roots[flat[:, 0]])),
        "triangles": len(flat),
    }


def _boundary(points, faces, z):
    # Side edges around the opening run CCW on the outside, CW around holes.
    plane = points[:, 2] == z
    edge_faces = faces[plane[faces].sum(axis=1) >= 2]
    edges = np.stack((edge_faces, edge_faces[:, [1, 2, 0]]), axis=2).reshape(-1, 2)
    edges = edges[plane[edges].all(axis=1)]
    if not len(edges):
        raise ValueError("该高度没有可封闭的切面，请调整深度。")
    # Coplanar triangles were removed. An original edge lying exactly in
    # the plane can still have two retained neighbours. It is not a rim.
    _, first, counts = np.unique(
        np.sort(edges, axis=1), axis=0, return_index=True, return_counts=True
    )
    edges = edges[first[counts == 1]]
    if len(edges) > MAX_RIM:
        raise ValueError("切面过于复杂，请先另存减面版本。")
    if not len(edges) or np.any(counts > 2):
        raise RimError(INVALID_RIM)
    links = {i: j for i, j in edges.tolist()}
    if len(links) != len(edges) or set(links) != set(links.values()):
        raise RimError(INVALID_RIM)
    rings = []
    while links:
        start = i = next(iter(links))
        ring = []
        while i in links:
            ring.append(i)
            i = links.pop(i)
        if i != start or len(ring) < 3:
            raise RimError(INVALID_RIM)
        rings.append(ring)
    return rings


def _area(xy):
    u = xy - xy[0]
    return float(u[:-1, 0] @ u[1:, 1] - u[:-1, 1] @ u[1:, 0]) * 0.5


def clip(model, depth, snap=0.0):
    """Return an open mesh and its oriented rings. Depth in model units."""
    points = model.points.astype(np.float64, copy=True)
    faces = model.faces
    z = float(points[:, 2].min() + depth)
    epsilon = float(np.ptp(points, axis=0).max()) * 2e-7
    if not np.isfinite(depth) or depth <= epsilon or z >= points[:, 2].max() - epsilon:
        raise ValueError("切平深度必须小于当前高度，并留出有效厚度。")
    d = points[:, 2] - z
    if snap > epsilon:
        # A cut grazing an existing vertex can produce nearly zero-area slivers.
        # Only reuse vertices within the 3D tolerance of an actual crossing.
        # A nearly parallel but separate surface must not be pulled down.
        w = d[faces]
        crossing = faces[(w.min(axis=1) < 0) & (w.max(axis=1) > 0)]
        i = crossing.ravel()
        j = crossing[:, [1, 2, 0]].ravel()
        hits = (d[i] * d[j] < 0) & (np.minimum(np.abs(d[i]), np.abs(d[j])) < snap)
        i, j = i[hits], j[hits]
        edge = np.linalg.norm(points[i] - points[j], axis=1)
        tolerance = snap * np.abs(d[j] - d[i])
        near = np.r_[i[np.abs(d[i]) * edge <= tolerance], j[np.abs(d[j]) * edge <= tolerance]]
        d[near] = 0
    d[np.abs(d) <= epsilon] = 0
    points[d == 0, 2] = z
    dist = d[faces]
    above = dist.max(axis=1) > 0
    below = dist.min(axis=1) < 0
    crossed = faces[above & below]
    if len(crossed) > MAX_RIM:
        raise ValueError("切面过于复杂，请先另存减面版本。")
    # Clip crossing triangles without duplicating vertices on the plane.
    cuts = {}
    extra = []
    for triangle in crossed.tolist():
        poly = []
        for i, j in zip(triangle, triangle[1:] + triangle[:1], strict=True):
            if d[i] >= 0:
                poly.append(i)
            if d[i] * d[j] < 0:
                key = (i, j) if i < j else (j, i)
                poly.append(cuts.setdefault(key, len(points) + len(cuts)))
        extra.append(poly[:3])
        if len(poly) == 4:
            extra.append([poly[0], poly[2], poly[3]])
    kept = faces[above & ~below]
    if extra:
        kept = np.vstack((kept, np.array(extra, dtype=np.int32)))
    used, local = np.unique(kept.ravel(), return_inverse=True)
    if not len(used):
        raise ValueError("切平会移除全部网格，请调整深度。")
    if cuts:
        i, j = np.array(list(cuts)).T
        t = (d[i] / (d[i] - d[j]))[:, None]

    def extend(data):
        if data is None:
            return None
        if cuts:
            values = (1 - t) * data[i] + t * data[j]
            if data is points:
                values[:, 2] = z
            data = np.vstack((data, values.astype(data.dtype)))
        return data[used]

    opened = Mesh(
        extend(points),
        local.reshape(-1, 3).astype(np.int32),
        extend(model.colors),
        extend(model.uv),
        model.image,
    )
    return opened, _boundary(opened.points, opened.faces, z)


def section(model, depth, count, *, scale=1.0):
    # Limit alignment to 12 micrometres at the input scale, 0.015% of
    # the model span and 5% of the cut, whichever is smallest.
    tolerance = min(
        0.012 / scale, depth * 0.05, float(np.ptp(model.points, axis=0).max()) * 0.00015
    )
    try:
        opened, rings = clip(model, depth, snap=tolerance)
    except RimError:
        opened, rings = clip(model, depth)
    if int(components(opened).max()) + 1 != count:
        raise ValueError("切平会切断或移除所选部件，请减小深度或调整方向。")
    areas = [_area(opened.points[ring, :2]) for ring in rings]
    if any(a == 0 for a in areas) or sum(areas) <= 0:
        raise RimError(INVALID_RIM)
    return opened, rings, areas


def _inside(triangles, edges):
    """Flood label a triangulation with its oriented constrained edges.

    The triangle on the left of each rim edge is solid. Flooding only through
    unconstrained edges leaves holes and the gap between two feet empty.
    """
    owners = defaultdict(list)
    marked = {}
    queue = deque()

    def assign(i, value):
        if i in marked:
            if marked[i] != value:
                raise RimError(INVALID_RIM)
            return
        marked[i] = value
        queue.append(i)

    for i, tri in enumerate(triangles):
        for a, b in zip(tri, tri[1:] + tri[:1], strict=True):
            if (a, b) in edges:
                assign(i, True)
            elif (b, a) in edges:
                assign(i, False)
            else:
                owners[min(a, b), max(a, b)].append(i)
    adjacent = defaultdict(list)
    for values in owners.values():
        if len(values) == 2:
            i, j = values
            adjacent[i].append(j)
            adjacent[j].append(i)
        elif len(values) == 1:
            assign(values[0], False)
        else:
            raise RimError(INVALID_RIM)
    while queue:
        i = queue.popleft()
        for j in adjacent[i]:
            assign(j, marked[i])
    if len(marked) != len(triangles):
        raise RimError(INVALID_RIM)
    return [tri for i, tri in enumerate(triangles) if marked[i]]


def _triangulate_rims(model, rings, triangulate):
    ids = [i for ring in rings for i in ring]
    mapping = {key: i for i, key in enumerate(ids)}
    edges = {
        (mapping[a], mapping[b])
        for ring in rings
        for a, b in zip(ring, ring[1:] + ring[:1], strict=True)
    }
    xy = model.points[ids, :2]
    centered = (xy - xy.mean(axis=0)) / np.ptp(xy, axis=0).max()
    _, _, faces, sources, _, _ = triangulate(centered.tolist(), sorted(edges), [], 0, 1e-10)
    if (
        len(sources) != len(ids)
        or any(len(s) != 1 for s in sources)
        or sorted(s[0] for s in sources) != list(range(len(ids)))
    ):
        raise RimError(INVALID_RIM)
    triangles = []
    for f in faces:
        if len(f) != 3:
            raise RimError(INVALID_RIM)
        tri = [sources[k][0] for k in f]
        area = _area(xy[tri])
        if area == 0:
            raise RimError(INVALID_RIM)
        triangles.append(tri if area > 0 else tri[::-1])
    inside = _inside(triangles, edges)
    return np.asarray(ids, dtype=np.int32)[inside].tolist()


def _straight_runs(model, rings):
    """Temporarily skip sub-float-precision bends, without moving 3D vertices."""
    xy = model.points[:, :2]
    eps = np.ptp(xy, axis=0).max() * 3e-8
    shortened, omitted = [], {}
    for ring in rings:
        points = xy[ring]
        u = points - np.roll(points, 1, axis=0)
        v = np.roll(points, -1, axis=0) - points
        deviation = np.abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0])
        straight = (deviation <= eps * np.linalg.norm(u + v, axis=1)) & ((u * v).sum(axis=1) > 0)
        corners = np.flatnonzero(~straight).tolist()
        if len(corners) < 3:
            raise RimError(INVALID_RIM)
        shortened.append([ring[i] for i in corners])
        for start, stop in zip(corners, corners[1:] + [corners[0] + len(ring)], strict=True):
            if stop == start + 1:
                continue
            a, b = ring[start], ring[stop % len(ring)]
            skipped = [ring[i % len(ring)] for i in range(start + 1, stop)]
            line = xy[b] - xy[a]
            delta = xy[skipped] - xy[a]
            projection = delta @ line
            if np.any(
                np.abs(delta[:, 0] * line[1] - delta[:, 1] * line[0]) > eps * np.linalg.norm(line)
            ) or np.any(np.diff(np.r_[0, projection, line @ line]) <= 0):
                raise RimError(INVALID_RIM)
            omitted[a, b] = skipped
    return shortened, omitted


def _restore_runs(triangles, omitted):
    """Split cap faces at every original rim ID so no T-junctions remain."""
    pending = list(triangles)
    result = []
    while pending:
        tri = pending.pop()
        for k in range(3):
            a, b, c = tri[k:] + tri[:k]
            skipped = omitted.pop((a, b), None)
            if skipped:
                pending.extend(
                    [[i, j, c] for i, j in zip([a] + skipped, skipped + [b], strict=True)]
                )
                break
        else:
            result.append(tri)
    if omitted:
        raise RimError(INVALID_RIM)
    return result


def seal(model, rings, expected, triangulate):
    """Use Blender's constrained Delaunay on the rim, retaining original IDs."""
    try:
        inside = _triangulate_rims(model, rings, triangulate)
    except RimError:
        # Float conversion in Blender can reverse nearly collinear slivers on
        # a circular bevel. Retry on corners and split those edges back exactly.
        corners, runs = _straight_runs(model, rings)
        if not runs:
            raise
        inside = _restore_runs(_triangulate_rims(model, corners, triangulate), runs)
    areas = [_area(model.points[t, :2]) for t in inside]
    if any(a <= 0 for a in areas):
        raise RimError(INVALID_RIM)
    total = sum(areas)
    if not inside or not np.isclose(total, expected, rtol=1e-7, atol=0):
        raise RimError(INVALID_RIM)
    cap = np.asarray(inside, dtype=np.int32)[:, ::-1]
    model.faces = np.vstack((model.faces, cap))
    return model
