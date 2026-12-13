"""Build a standalone Blender scene and export the selected asset as binary glTF.

Run inside Blender 4.5 with --python-exit-code 1 -P ... -- --input ... --output-dir ...
Input is a vertex-colored PLY, a transparent PNG, or a validated Forma GLB.
"""

import argparse
import json
import sys
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector


def inflate(mask):
    """Solve the Poisson equation with zero depth at the silhouette.

    The square root turns the parabolic solution on a disk into a hemisphere.
    Missing neighbors represent an edge halfway between two grid points.
    """

    def neighbors(a):
        return a[:-2, 1:-1] + a[2:, 1:-1] + a[1:-1, :-2] + a[1:-1, 2:]

    u = np.zeros(mask.shape, dtype=np.float32)
    weight = mask[1:-1, 1:-1] / (8 - neighbors(mask.astype(np.float32)))
    # Accelerated Jacobi iterations on a small, fixed-size grid.
    old = u.copy()
    for _ in range(3 * max(mask.shape)):
        v = u[1:-1, 1:-1]
        old[1:-1, 1:-1] = 0.5 * (4 + neighbors(u)) * weight + 1.45 * v - 0.95 * old[1:-1, 1:-1]
        u, old = old, u
    return np.sqrt(np.maximum(u, 0)) * 0.68


def shell(alpha):
    """March each cell counterclockwise, sharing the rim between both sides."""
    h, w = alpha.shape
    a = np.pad(alpha, 1)
    inside = a >= 0.55
    if not inside.any() or inside[1:-1, 1:-1].all():
        raise ValueError("快速建模需要有主体、背景透明的 PNG 图片。")

    y, x = np.nonzero(inside)
    n = len(x)
    front = np.full(a.shape, -1, dtype=np.int32)
    front[y, x] = np.arange(n)
    depth = inflate(inside)[y, x]
    # X right, Z up. Front and back use the same projected UV coordinates.
    points = [np.column_stack((x, -depth, y)), np.column_stack((x, depth, y))]
    start = 2 * n
    edges = []
    for axis in (1, 0):
        ey, ex = np.nonzero(np.diff(inside, axis=axis))
        idx = np.full(a.shape, -1, dtype=np.int32)
        idx[ey, ex] = np.arange(start, start + len(ex))
        start += len(ex)
        edges.append(idx)
        low, high = a[ey, ex], a[ey + (1 - axis), ex + axis]
        t = np.clip((0.55 - low) / (high - low), 0.05, 0.95)
        points.append(np.column_stack((ex + t * axis, np.zeros_like(ex), ey + t * (1 - axis))))
    horiz, vert = edges
    cells = np.stack(
        [
            front[:-1, :-1],
            horiz[:-1, :-1],
            front[:-1, 1:],
            vert[:-1, 1:],
            front[1:, 1:],
            horiz[1:, :-1],
            front[1:, :-1],
            vert[:-1, :-1],
        ],
        axis=-1,
    )
    faces = []
    for ring in cells[(cells >= 0).any(axis=-1)].tolist():
        face = [i for i in ring if i >= 0]
        if len(face) == 6:  # Diagonally touching pixels form two separate patches.
            faces.extend(
                [ring[i - 1], ring[i], ring[i + 1]] for i in range(0, 8, 2) if ring[i] >= 0
            )
        else:
            faces.append(face)
    backs = [[i + n if i < n else i for i in reversed(f)] for f in faces]
    xyz = np.concatenate(points)
    uv = (xyz[:, [0, 2]] - 0.5) / [w, h]
    return xyz, faces + backs, uv


def from_png(path):
    image = bpy.data.images.load(str(path))
    image.pack()
    sample = image.copy()
    scale = 192 / max(image.size)
    w, h = (max(2, round(size * scale)) for size in image.size)
    sample.scale(w, h)
    pixels = np.empty(w * h * 4, dtype=np.float32)
    sample.pixels.foreach_get(pixels)
    bpy.data.images.remove(sample)
    xyz, faces, uv = shell(pixels.reshape(h, w, 4)[:, :, 3])
    mesh = bpy.data.meshes.new("Inflated silhouette")
    mesh.from_pydata(xyz.tolist(), [], faces)
    mesh.update()
    indices = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", indices)
    layer = mesh.uv_layers.new(name="UVMap")
    layer.data.foreach_set("uv", uv[indices].astype(np.float32).ravel())
    obj = bpy.data.objects.new("Silhouette", mesh)
    bpy.context.collection.objects.link(obj)
    nodes = surface(obj)
    tex = nodes.new("ShaderNodeTexImage")
    tex.image = image
    tex.extension = "EXTEND"
    nodes.active = tex
    set_color(obj, tex)
    return obj


def clean_reconstruction(bm):
    """Remove tiny disconnected flecks and soften marching-cube stair steps."""
    limit = min(64, len(bm.verts) // 2000)
    dust = []
    for first in bm.verts:
        if first.tag:
            continue
        component = [first]
        first.tag = True
        for vert in component:
            for edge in vert.link_edges:
                other = edge.other_vert(vert)
                if not other.tag:
                    other.tag = True
                    component.append(other)
        if len(component) <= limit:
            dust.extend(component)
    if dust and len(dust) < len(bm.verts):
        bmesh.ops.delete(bm, geom=dust, context="VERTS")
    # Alternate smoothing and expansion to limit volume loss.
    verts = list(bm.verts)
    for factor in (0.62, -0.4) * 3:
        bmesh.ops.smooth_vert(
            bm, verts=verts, factor=factor, use_axis_x=True, use_axis_y=True, use_axis_z=True
        )


def from_ply(path):
    bpy.ops.wm.ply_import(filepath=str(path), forward_axis="Y", up_axis="Z", import_colors="SRGB")
    obj = bpy.context.object
    if not obj or obj.type != "MESH" or not obj.data.polygons:
        raise ValueError("PLY 文件中没有可用的三角网格。")
    obj.name = "Reconstruction"
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    if len(bm.verts) > 1000:
        clean_reconstruction(bm)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bm.to_mesh(obj.data)
    bm.free()
    colors = obj.data.color_attributes
    if not colors:
        raise ValueError("PLY 文件缺少顶点颜色。")
    attr = surface(obj).new("ShaderNodeVertexColor")
    attr.layer_name = colors[0].name
    set_color(obj, attr)
    return obj


def surface(obj):
    mat = bpy.data.materials.new("Satin")
    mat.use_nodes = True
    obj.data.materials.append(mat)
    nodes = mat.node_tree.nodes
    shader = nodes.get("Principled BSDF")
    shader.inputs["Roughness"].default_value = 0.56
    shader.inputs["Specular IOR Level"].default_value = 0.23
    return nodes


def set_color(obj, node):
    tree = obj.active_material.node_tree
    shader = tree.nodes.get("Principled BSDF")
    node.location = (-480, 260)
    tree.links.new(node.outputs["Color"], shader.inputs["Base Color"])


def normalize(obj):
    """Center the base at the origin, with a two-unit longest dimension."""
    mesh = obj.data
    xyz = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", xyz)
    xyz = xyz.reshape(-1, 3)
    low, high = xyz.min(axis=0), xyz.max(axis=0)
    span = (high - low).max()
    if not np.isfinite(span) or span <= 0:
        raise ValueError("网格坐标无效。")
    pivot = (high + low) / 2
    pivot[2] = low[2]
    xyz = (xyz - pivot) * (2 / span)
    mesh.vertices.foreach_set("co", xyz.ravel())
    mesh.polygons.foreach_set("use_smooth", np.ones(len(mesh.polygons), dtype=np.bool_))
    mesh.update()
    return xyz


def studio(scene, xyz, textured, scale=1.0):
    """Frame the actual projected silhouette and use a soft three-light setup."""
    studio_collection = bpy.data.collections.new("Studio")
    scene.collection.children.link(studio_collection)

    def place(data, pos, target):
        item = bpy.data.objects.new(data.name, data)
        studio_collection.objects.link(item)
        item.location = pos
        item.rotation_euler = (target - item.location).to_track_quat("-Z", "Y").to_euler()
        return item

    center = Vector((0, 0, float(xyz[:, 2].max() / 2)))
    camera = place(bpy.data.cameras.new("Preview"), center + Vector((2.0, -6.5, 1.45)), center)
    scene.camera = camera
    camera.data.type = "ORTHO"
    rotation = camera.rotation_euler.to_matrix()
    projected = xyz @ np.asarray(rotation)
    offset = Vector((projected.max(axis=0) + projected.min(axis=0)) / 2)
    camera.location = rotation @ offset + rotation @ Vector((0, 0, 7))
    camera.data.ortho_scale = float(np.ptp(projected[:, :2], axis=0).max() * 1.28)

    for name, pos, power, size, tint in [
        ("Key", (-3, -4, 5), 480, 4.0, (1, 0.95, 0.9)),
        ("Fill", (4, -2, 3), 240, 3.5, (0.82, 0.92, 1)),
        ("Rim", (1, 3, 4), 420, 3.0, (1, 0.97, 0.9)),
    ]:
        light = bpy.data.lights.new(name, "AREA")
        light.energy, light.size, light.color = power, size, tint
        light.shape = "DISK"
        place(light, pos, center)

    floor = bpy.data.meshes.new("Floor")
    floor.from_pydata([(-80, -80, 0), (80, -80, 0), (80, 80, 0), (-80, 80, 0)], [], [(0, 1, 2, 3)])
    ground = bpy.data.objects.new("Floor", floor)
    studio_collection.objects.link(ground)
    mat = bpy.data.materials.new("Backdrop")
    mat.diffuse_color = (0.68, 0.73, 0.80, 1)
    floor.materials.append(mat)
    scene.world = bpy.data.worlds.new("Ambient")
    scene.world.color = (0.42, 0.45, 0.52)
    bpy.context.view_layer.update()
    for item in studio_collection.objects:
        if scale != 1:
            item.location *= scale
            if item.type == "CAMERA":
                item.data.ortho_scale *= scale
                item.data.clip_start = max(0.000001, scale * 0.01)
            elif item.type == "LIGHT":
                item.data.energy *= scale**2
                item.data.size *= scale
            elif item.type == "MESH":
                item.scale *= scale
        item.hide_set(True)
    for area in bpy.context.screen.areas:
        if area.type == "VIEW_3D":
            space = area.spaces.active
            space.shading.color_type = "TEXTURE" if textured else "VERTEX"
            view = space.region_3d
            view.view_rotation = camera.rotation_euler.to_quaternion()
            view.view_location, view.view_distance = center * scale, 3.6 * scale
            if scale != 1:
                space.clip_start = max(0.000001, scale * 0.01)
            view.view_perspective = "ORTHO"


def mesh_report(mesh):
    """Inspect the mesh delivered to the artist without modifying it."""
    bm = bmesh.new()
    bm.from_mesh(mesh)
    try:
        sizes = []
        for start in bm.verts:
            if start.tag:
                continue
            start.tag = True
            part = [start]
            for vertex in part:
                for edge in vertex.link_edges:
                    other = edge.other_vert(vertex)
                    if not other.tag:
                        other.tag = True
                        part.append(other)
            sizes.append(len(part))
        return {
            "components": len(sizes),
            "largest_components": sorted(sizes, reverse=True)[:8],
            "boundary_edges": sum(e.is_boundary for e in bm.edges),
            "non_manifold_edges": sum(not e.is_manifold for e in bm.edges),
            "inconsistent_edges": sum(e.is_manifold and not e.is_contiguous for e in bm.edges),
            "degenerate_faces": sum(f.calc_area() <= 1e-12 for f in bm.faces),
            "uv": bool(len(mesh.uv_layers)),
            "vertex_colors": bool(len(mesh.color_attributes)),
        }
    finally:
        bm.free()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    path, out = args.input.resolve(), args.output_dir.resolve()
    out.mkdir(parents=True, exist_ok=True)
    mode = path.suffix.lower().lstrip(".")
    if mode not in ("png", "ply", "glb"):
        parser.error("输入应为 PNG、PLY 或 Forma GLB 文件。")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.filepaths.save_version = 0
    scene = bpy.context.scene
    scale = 1.0
    textured = mode == "png"
    if mode == "glb":
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from pipeline import blender_finish

        obj, settings, textured = blender_finish.build(path, out, surface, set_color)
    else:
        obj = from_png(path) if mode == "png" else from_ply(path)
    xyz = normalize(obj)
    studio_xyz = xyz
    if mode == "glb":
        xyz, scale = blender_finish.real_scale(obj, xyz, settings, scene)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    mesh = obj.data
    stats = {
        "mode": mode,
        "vertices": len(mesh.vertices),
        "faces": len(mesh.polygons),
        "triangles": len(mesh.loop_triangles),
        "dimensions": np.ptp(xyz, axis=0).tolist(),
        "quality": mesh_report(mesh),
    }
    if mode == "glb":
        stats["dimensions_mm"] = (np.ptp(xyz, axis=0) * 1000).astype(float).round(4).tolist()
    samples = 12
    print(f"FORMA_EVENT mesh 1 {samples}", flush=True)
    bpy.ops.export_scene.gltf(
        filepath=str(out / "model.glb"),
        export_format="GLB",
        use_selection=True,
        export_animations=False,
        export_vertex_color="MATERIAL",
    )
    if mode == "glb" and settings.get("texture"):
        from pipeline import blender_texture

        stats["bake"] = blender_texture.bake(obj, out, settings["texture"], samples)
        stats["quality"]["uv"] = True
        textured = True
    print(f"FORMA_EVENT export 2 {samples}", flush=True)
    studio(scene, studio_xyz, textured, scale)
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = True
    scene.cycles.max_bounces = 3
    scene.render.resolution_x = scene.render.resolution_y = 768
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.view_settings.look = "AgX - Medium High Contrast"
    scene.render.filepath = "//preview.png"
    bpy.ops.wm.save_as_mainfile(filepath=str(out / "model.blend"), compress=True)
    print(f"FORMA_EVENT render 3 {samples}", flush=True)
    bpy.ops.render.render(write_still=True)
    (out / "stats.json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
