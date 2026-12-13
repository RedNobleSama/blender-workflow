"""Blender-side mesh editing. Rebuild only the indexed triangles we inspected."""

from __future__ import annotations

import json

import bpy
import numpy as np
from mathutils.geometry import delaunay_2d_cdt

from . import base
from .finish import POSES, scale_to_mm
from .geometry import Mesh, components, read_glb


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


def _read_decimated(obj, source):
    """Read the actual result before cutting so decimation cannot bend the new cap."""
    geom = obj.data
    points = np.empty((len(geom.vertices), 3), dtype=np.float32)
    geom.vertices.foreach_get("co", points.ravel())
    faces = np.empty((len(geom.loop_triangles), 3), dtype=np.int32)
    geom.loop_triangles.foreach_get("vertices", faces.ravel())
    model = Mesh(points, faces, image=source.image)
    if source.colors is not None:
        rgba = np.empty((len(points), 4), dtype=np.float32)
        geom.color_attributes["Color"].data.foreach_get("color", rgba.ravel())
        model.colors = rgba[:, :3]
    if source.uv is not None:
        uv = np.empty((len(geom.loops), 2), dtype=np.float32)
        geom.uv_layers["UVMap"].data.foreach_get("uv", uv.ravel())
        idx = np.empty(len(geom.loops), dtype=np.int32)
        geom.loops.foreach_get("vertex_index", idx)
        model.uv = np.empty((len(points), 2), dtype=np.float32)
        model.uv[idx] = uv
        if not np.allclose(model.uv[idx], uv, rtol=0, atol=1e-6):
            raise ValueError("减面产生了新的 UV 接缝，请保留原面数切平。")
    return model


def _flatten(model, settings):
    scale = scale_to_mm(np.ptp(model.points, axis=0), settings)
    opened, rings, areas = base.section(
        model, settings["base_mm"] / scale, len(settings["keep"]), scale=scale
    )
    result = base.seal(opened, rings, sum(areas), delaunay_2d_cdt)
    return _object(result, result.faces, "upright")


def build(path, folder, surface, set_color):
    model = read_glb(path)
    settings = json.loads((folder / "recipe.json").read_text())
    if model.digest != settings["digest"]:
        raise ValueError("原模型已更改，请重新检查。")
    if "repair" in settings:
        proof = json.loads((folder / "repair-report.json").read_bytes())
        model = read_glb(folder / "repaired.glb")
        if (
            proof["digest"] != settings["digest"]
            or proof["signature"] != settings["repair"]["signature"]
            or proof["repaired_digest"] != model.digest
        ):
            raise ValueError("修复中间文件已变化，请重新预览。")
        settings = {**settings, "keep": list(range(len(settings["keep"])))}
    group = components(model)[model.faces[:, 0]]
    keep = settings["keep"]
    main = min(keep)
    ratio = settings["ratio"]
    chosen = np.isin(group, keep)
    reduce = ratio < 100 and np.count_nonzero(group == main) >= 100
    if not reduce and settings.get("base_mm"):
        posed = base.select(model, model.faces[chosen], POSES[settings["pose"]])
        obj = _flatten(posed, settings)
    else:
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
        if settings.get("base_mm"):
            simplified = _read_decimated(obj, model)
            old_mesh = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.meshes.remove(old_mesh)
            obj = _flatten(simplified, settings)
            bpy.context.view_layer.objects.active = obj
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
