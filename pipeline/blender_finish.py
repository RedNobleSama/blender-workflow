"""Blender-side mesh editing. Rebuild only the indexed triangles we inspected."""

from __future__ import annotations

import json

import bpy
import numpy as np

from .finish import POSES, scale_to_mm
from .geometry import components, read_glb


def _object(model, faces, pose):
    ids, local = np.unique(faces.ravel(), return_inverse=True)
    order, sign = POSES[pose]
    coords = model.points[ids][:, order] * np.asarray(sign, dtype=np.float32)
    geom = bpy.data.meshes.new("Forma")
    geom.from_pydata(coords.tolist(), [], local.reshape(-1, 3).tolist())
    geom.update()
    if model.colors is not None:
        rgba = np.ones((len(ids), 4), dtype=np.float32)
        rgba[:, :3] = model.colors[ids]
        attr = geom.color_attributes.new(name="Color", type="FLOAT_COLOR", domain="POINT")
        attr.data.foreach_set("color", rgba.ravel())
    if model.uv is not None:
        idx = np.empty(len(geom.loops), dtype=np.int32)
        geom.loops.foreach_get("vertex_index", idx)
        layer = geom.uv_layers.new(name="UVMap")
        layer.data.foreach_set("uv", model.uv[ids[idx]].ravel())
    obj = bpy.data.objects.new("Forma", geom)
    bpy.context.collection.objects.link(obj)
    obj.select_set(True)
    return obj


def _material(obj, model, folder, surface, set_color):
    nodes = surface(obj)
    if model.image:
        tex = nodes.new("ShaderNodeTexImage")
        temp = folder / ".albedo.png"
        temp.write_bytes(model.image)
        try:
            tex.image = bpy.data.images.load(str(temp))
            tex.image.pack()
            tex.extension = "EXTEND"
        finally:
            temp.unlink(missing_ok=True)
        nodes.active = tex
        set_color(obj, tex)
    elif model.colors is not None:
        attr = nodes.new("ShaderNodeVertexColor")
        attr.layer_name = "Color"
        set_color(obj, attr)


def build(path, folder, surface, set_color):
    model = read_glb(path)
    settings = json.loads((folder / "recipe.json").read_text())
    if model.digest != settings["digest"]:
        raise ValueError("原模型已更改，请重新检查。")
    group = components(model)[model.faces[:, 0]]
    keep = settings["keep"]
    main = min(keep)
    ratio = settings["ratio"]
    chosen = np.isin(group, keep)
    reduce = ratio < 100 and np.count_nonzero(group == main) >= 100
    obj = _object(model, model.faces[group == main if reduce else chosen], settings["pose"])
    bpy.context.view_layer.objects.active = obj
    if reduce:
        # Only the largest retained component is simplified. Separate accessories
        # cannot be lost in, or absorbed by, the decimation pass.
        modifier = obj.modifiers.new(name="Simplify", type="DECIMATE")
        modifier.decimate_type = "COLLAPSE"
        modifier.ratio = ratio / 100
        modifier.use_collapse_triangulate = True
        bpy.ops.object.modifier_apply(modifier=modifier.name)
        if len(keep) > 1:
            _object(model, model.faces[chosen & (group != main)], settings["pose"])
            bpy.ops.object.join()
    _material(obj, model, folder, surface, set_color)
    return obj, settings, model.image is not None


def real_scale(obj, xyz, settings, scene):
    # GLB uses metres. Store real positions, not merely a changed unit label.
    factor = scale_to_mm(np.ptp(xyz, axis=0), settings) / 1000
    actual = (xyz * factor).astype(np.float32)
    obj.data.vertices.foreach_set("co", actual.ravel())
    obj.data.update()
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.length_unit = "MILLIMETERS"
    scene.unit_settings.scale_length = 1
    return actual, factor
