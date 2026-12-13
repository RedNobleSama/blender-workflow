"""Optional, read-only face diagnostics using Blender's triangle BVH."""

import base64
import json
import sys
from pathlib import Path

import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline import finish, geometry


def inspect(path: Path, settings: dict):
    model = geometry.read_glb(path)
    issues = np.zeros(len(model.faces), dtype=bool)
    report = geometry.analyze(model, issues=issues)
    settings = finish.recipe(settings, report)
    ids = geometry.components(model)[model.faces[:, 0]]
    selection = np.flatnonzero(np.isin(ids, settings["keep"]))
    faces = model.faces[selection]
    groups = ids[selection]
    closed = np.array([p["closed"] for p in report["parts"]])[groups]
    chosen = [report["parts"][i] for i in settings["keep"]]
    low = np.min([p["low"] for p in chosen], axis=0)
    high = np.max([p["high"] for p in chosen], axis=0)
    size = (high - low)[list(finish.POSES[settings["pose"]][0])]
    scale = finish.scale_to_mm(size, settings)
    # A rigid rotation changes neither ray length nor triangle intersections.
    xyz = (model.points.astype(float) - (high + low) / 2) * scale
    wall = settings["wall"]
    tree = BVHTree.FromPolygons(xyz.tolist(), faces.tolist(), all_triangles=True)
    flags = issues[selection].astype(np.uint8)
    pairs = 0

    # The BVH returns both orders for a self query. Intended adjacency is not
    # an intersection. It can miss coplanar or shared-index overlaps.
    for i, j in tree.overlap(tree):
        if i < j and not set(faces[i]).intersection(faces[j]):
            flags[i] |= 2
            flags[j] |= 2
            pairs += 1

    # One inward ray per face centre. Use the *first* hit on the same shell
    # with a broadly opposing normal. This is a screen, not a wall guarantee.
    a, b, c = xyz[faces.T]
    normal = np.cross(b - a, c - a)
    normal /= np.maximum(np.linalg.norm(normal, axis=1), 1e-20)[:, None]
    centers = (a + b + c) / 3
    epsilon = min(wall * 0.001, max(size) * scale * 1e-6)
    distances = []
    tested = 0
    for i in np.flatnonzero(closed):
        n = Vector(normal[i])
        start = Vector(centers[i]) - n * epsilon
        _, other, j, depth = tree.ray_cast(start, -n, wall)
        tested += 1
        if (
            j is not None
            and j != i
            and groups[i] == groups[j]
            and n.dot(other) < -0.5
            and depth + epsilon < wall - 1e-6
            and not set(faces[i]).intersection(faces[j])
        ):
            flags[i] |= 4
            distances.append(depth + epsilon)
    packed = np.zeros(len(model.faces), dtype=np.uint8)
    packed[selection] = flags
    return {
        "digest": model.digest,
        "wall_mm": wall,
        "selected": len(faces),
        "topology_faces": int(np.count_nonzero(flags & 1)),
        "intersection_pairs": pairs,
        "intersection_faces": int(np.count_nonzero(flags & 2)),
        "sampled_faces": tested,
        "thin_faces": len(distances),
        "min_sample_mm": round(min(distances), 5) if distances else None,
        "flags": base64.b64encode(packed.tobytes()).decode("ascii"),
    }


def main():
    import resource

    # Cap pathological triangle overlaps in this disposable process. Do not
    # change the service's resource limits, or open any .blend or startup file.
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if Path("/proc/self/statm").is_file():
        import os

        used = int(Path("/proc/self/statm").read_text().split()[0]) * os.sysconf("SC_PAGE_SIZE")
        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        cap = used + 1536 * 1024**2
        if hard != resource.RLIM_INFINITY:
            cap = min(cap, hard)
        if soft != resource.RLIM_INFINITY:
            cap = min(cap, soft)
        resource.setrlimit(resource.RLIMIT_AS, (cap, hard))
    source, config, output = map(Path, sys.argv[sys.argv.index("--") + 1 :])
    result = inspect(source, json.loads(config.read_text()))
    output.write_text(json.dumps(result, allow_nan=False), encoding="utf-8")


if __name__ == "__main__":
    main()
