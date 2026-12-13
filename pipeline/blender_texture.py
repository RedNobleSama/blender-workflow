"""Optional editable base color from the final mesh's linear vertex colors."""

import bpy
import numpy as np
from bpy_extras.mesh_utils import mesh_linked_uv_islands


def unwrap(obj):
    mesh = obj.data
    mesh.uv_layers.new(name="UVMap")
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(
        angle_limit=0.8,
        margin_method="FRACTION",
        island_margin=0.0035,
        area_weight=0.2,
        correct_aspect=False,
        scale_to_bounds=False,
    )
    bpy.ops.object.mode_set(mode="OBJECT")
    islands = mesh_linked_uv_islands(mesh)
    layer = mesh.uv_layers.active.data
    coords = np.empty(len(layer) * 2, dtype=np.float32)
    layer.foreach_get("uv", coords)
    if not islands or len(layer) != 3 * len(mesh.polygons):
        raise ValueError("未能生成三角网格的 UV，请保留顶点色重试。")
    points = coords.reshape(-1, 3, 2)
    # Thin UV islands can be smaller than one texel. Expand their two principal
    # spans before the final pack. The 3D positions and indices stay untouched.
    minimum = 4 / 1024
    expanded = 0
    for island in islands:
        pts = points[island].reshape(-1, 2).astype(np.float64)
        center = pts.mean(axis=0)
        pts -= center
        _, axes = np.linalg.eigh(pts.T @ pts)
        local = pts @ axes
        span = np.ptp(local, axis=0)
        if span.min() < minimum:
            expanded += 1
            enlarged = local * np.maximum(1, minimum / np.maximum(span, 1e-7))
            points[island] = (enlarged @ axes.T + center).reshape(-1, 3, 2)
    layer.foreach_set("uv", coords)
    mesh.update()
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.select_all(action="SELECT")
    bpy.ops.uv.pack_islands(
        rotate=True, margin_method="FRACTION", margin=0.0035, shape_method="AABB"
    )
    bpy.ops.object.mode_set(mode="OBJECT")
    return len(islands), expanded


def bake(obj, folder, size, samples):
    """Bake emission to avoid writing any preview lights or shadows into albedo."""
    print(f"FORMA_EVENT unwrap 1 {samples}", flush=True)
    islands, expanded = unwrap(obj)
    tree = obj.active_material.node_tree
    nodes = tree.nodes
    attr = next(n for n in nodes if n.type == "VERTEX_COLOR")
    output = next(n for n in nodes if n.type == "OUTPUT_MATERIAL")
    shader = nodes.get("Principled BSDF")
    image = bpy.data.images.new("Forma Base Color", width=size, height=size, alpha=False)
    image.colorspace_settings.name = "sRGB"
    tex = nodes.new("ShaderNodeTexImage")
    tex.image = image
    tex.location = (-460, 220)
    tex.extension = "EXTEND"
    tex.label = "Base Color"
    emission = nodes.new("ShaderNodeEmission")
    tree.links.new(attr.outputs["Color"], emission.inputs["Color"])
    tree.links.new(emission.outputs[0], output.inputs["Surface"])
    nodes.active = tex
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 1
    scene.cycles.use_denoising = False
    print(f"FORMA_EVENT bake 2 {samples}", flush=True)
    if "FINISHED" not in bpy.ops.object.bake(
        type="EMIT", margin=size // 256, use_clear=True, margin_type="EXTEND"
    ):
        raise ValueError("基础色烘焙失败，可保留顶点色重试。")
    tree.links.new(shader.outputs[0], output.inputs["Surface"])
    nodes.remove(emission)
    # Leave the original layer and node available for edits and comparison.
    attr.location = (-430, -320)
    attr.label = "Original Vertex Color"
    tree.links.new(tex.outputs["Color"], shader.inputs["Base Color"])
    nodes.active = tex
    print(f"FORMA_EVENT texture 3 {samples}", flush=True)
    image.filepath_raw = str(folder / "basecolor.png")
    image.file_format = "PNG"
    image.save()
    image.pack()
    image.filepath_raw = "//basecolor.png"
    if not image.packed_file:
        raise ValueError("基础色贴图未打包。")
    bpy.ops.export_scene.gltf(
        filepath=str(folder / "textured.glb"),
        export_format="GLB",
        use_selection=True,
        export_animations=False,
        export_vertex_color="NONE",
        export_image_format="AUTO",
    )
    return {"resolution": size, "islands": islands, "expanded": expanded}
