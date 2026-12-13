"""Immutable finishing recipes. Loaded by the local server and Blender."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np

from . import base, repair
from .geometry import analyze, components, overhangs, read_glb

MAX_AUDIT_FACES = 350_000
AXES = {"x": 0, "y": 1, "z": 2}
# Stored mesh axes are Blender X, Y, Z. All transforms are proper rotations.
POSES = {
    "upright": ((0, 1, 2), (1, 1, 1)),
    "back": ((0, 2, 1), (1, 1, -1)),
    "side": ((2, 1, 0), (1, 1, -1)),
    "invert": ((0, 1, 2), (1, -1, -1)),
}


def _positive(v, max_value=2000):
    return type(v) in (float, int) and 1 <= v <= max_value and math.isfinite(v)


def recipe(values: dict, report: dict, *, proof=None) -> dict:
    allowed = {
        "digest",
        "keep",
        "pose",
        "axis",
        "mm",
        "ratio",
        "package",
        "bed",
        "wall",
        "texture",
        "base_mm",
        "repair",
    }
    if type(values) is not dict or set(values) - allowed:
        raise ValueError("只接受修整面板中的参数。")
    if (
        not isinstance(values.get("digest"), str)
        or not re.fullmatch("[0-9a-f]{64}", values["digest"])
        or values["digest"] != report["digest"]
    ):
        raise ValueError("模型已变化，请刷新部件列表。")
    keep = values.get("keep")
    if (
        not isinstance(keep, list)
        or not keep
        or len(keep) > len(report["parts"])
        or any(type(i) is not int or i < 0 or i >= len(report["parts"]) for i in keep)
        or len(set(keep)) != len(keep)
    ):
        raise ValueError("至少保留一个有效部件，不能重复选择。")
    pose = values.get("pose", "upright")
    axis = values.get("axis", "max")
    mm = values.get("mm")
    ratio = values.get("ratio", 100)
    package = values.get("package", False)
    bed = values.get("bed")
    if (
        not isinstance(pose, str)
        or pose not in POSES
        or not isinstance(axis, str)
        or axis not in ("max", *AXES)
    ):
        raise ValueError("请检查摆放方向和尺寸基准。")
    if not _positive(mm):
        raise ValueError("目标尺寸应在 1 到 2000 毫米之间。")
    if type(ratio) is not int or ratio not in (100, 50, 25) or type(package) is not bool:
        raise ValueError("请检查保留面数和打印选项。")
    if bed is not None and (
        not isinstance(bed, list) or len(bed) != 3 or not all(_positive(k, 5000) for k in bed)
    ):
        raise ValueError("请提供完整的 X、Y、Z 可用空间（毫米）。")
    selected = [report["parts"][k] for k in sorted(keep)]
    closed = all(p["closed"] for p in selected)
    if "repair" in values:
        spec = repair.options(values["repair"], confirmed=True)
        if (
            not proof
            or proof["signature"] != spec["signature"]
            or report["digest"] != proof["digest"]
        ):
            raise ValueError("请重新预览修复方案。")
        if not proof["changed"]:
            raise ValueError("当前方案没有修改网格，请选择边界或关闭修复。")
        closed = proof["after"]["closed"]
    texture = values.get("texture", 0)
    if type(texture) is not int or texture not in (0, 1024, 2048):
        raise ValueError("贴图分辨率仅支持关闭、1K 或 2K。")
    if texture and (not report["colors"] or report["texture"]):
        raise ValueError("基础色烘焙仅用于带顶点色的模型，已有贴图会保留原图。")
    wall = values.get("wall")
    if wall is None and package and "repair" in values:
        wall = 1.0
    if wall is not None:
        if type(wall) not in (float, int) or not 0.01 <= wall <= 2000:
            raise ValueError("薄处筛查阈值应在 0.01 到 2000 毫米之间。")
        if sum(p["triangles"] for p in selected) > MAX_AUDIT_FACES:
            raise ValueError("精细检查支持最多 35 万个选中三角面。可先另存减面版本，再检查。")
    if package and not closed:
        raise ValueError(
            "选中部件含开放边界、异常拓扑或体积方向问题。请修复后再导出打印文件，或仅生成 Blender 版本。"
        )
    lo = np.min([p["low"] for p in selected], axis=0)
    hi = np.max([p["high"] for p in selected], axis=0)
    result = {
        "digest": values["digest"],
        "keep": sorted(keep),
        "pose": pose,
        "axis": axis,
        "mm": float(mm),
        "ratio": ratio,
        "package": package,
        "bed": bed,
    }
    if "repair" in values:
        result["repair"] = spec
    if texture:
        result["texture"] = texture
    if wall is not None:
        result["wall"] = float(wall)
    span = (hi - lo)[list(POSES[pose][0])]
    scale = scale_to_mm(span, result)
    depth = values.get("base_mm")
    if depth is not None:
        if type(depth) not in (float, int) or not 0.01 <= depth < span[2] * scale:
            raise ValueError("切平深度需至少 0.01 mm 且小于裁前高度。")
        if not closed:
            raise ValueError("切平底面需要所选部件全部闭合，请先修复网格。")
        if sum(p["triangles"] for p in selected) > base.MAX_FACES:
            raise ValueError("底面修整支持最多 35 万个选中三角面，请先另存减面版本。")
        vertical, sign = POSES[pose][0][2], POSES[pose][1][2]
        floor = lo[vertical] if sign > 0 else -hi[vertical]
        if any(
            ((p["high"][vertical] if sign > 0 else -p["low"][vertical]) - floor) * scale <= depth
            for p in selected
        ):
            raise ValueError("切平会完全移除某个部件，请减小深度或先排除该部件。")
        result["base_mm"] = float(depth)
    return result


def scale_to_mm(span, settings):
    axis = settings["axis"]
    ref = float(max(span) if axis == "max" else span[AXES[axis]])
    if not math.isfinite(ref) or ref <= 1e-9:
        raise ValueError("该方向没有可用厚度，请改用其他尺寸基准。")
    scale = settings["mm"] / ref
    if max(span) * scale > 2000.0001:
        raise ValueError("等比缩放后最长边超过 2000 毫米，请调小目标尺寸。")
    return scale


def validate_source(previous: dict, folder: Path):
    if previous["status"] in ("queued", "running") or "model.glb" not in previous["files"]:
        raise ValueError("请先完成模型导出。")
    if folder.is_symlink() or previous["id"] != folder.name:
        raise ValueError("任务记录无效。")
    return folder / "model.glb"


def preview_base(model, settings, *, outline=True):
    groups = components(model)[model.faces[:, 0]]
    chosen = model.faces[np.isin(groups, settings["keep"])]
    source = base.select(model, chosen, POSES[settings["pose"]])
    before = np.ptp(source.points, axis=0)
    scale = scale_to_mm(before, settings)
    depth = settings["base_mm"]
    opened, rings, areas = base.section(source, depth / scale, len(settings["keep"]), scale=scale)
    span = np.ptp(opened.points, axis=0)
    final = scale_to_mm(span, settings)
    result = {
        "digest": model.digest,
        "base_mm": depth,
        "original_mm2": base.measure(source, scale)["area_mm2"],
        "area_mm2": round(float(sum(areas) * final**2), 5),
        "patches": sum(a > 0 for a in areas),
        "holes": sum(a < 0 for a in areas),
        "dimensions_mm": (span * final).round(5).tolist(),
    }
    if outline:
        if result["holes"] == 0:
            result["patch_areas"] = sorted(
                [round(float(a * final**2), 4) for a in areas], reverse=True
            )[:8]
        # Normalised XY relative to *uncut* bounds, not a separate fit for
        # each patch. Browser and 3D projection use the same frame.
        start = source.points[:, :2].min(axis=0)
        result["rings"] = [
            ((opened.points[ring, :2] - start) / before[:2]).round(7).tolist() for ring in rings
        ]
    return result


def check_repair(model, report, values, *, preview=False, tick=lambda *_: None):
    if type(values) is not dict or "repair" not in values:
        raise ValueError("请指定网格修复参数。")
    ordinary = {k: v for k, v in values.items() if k not in ("repair", "package", "base_mm")}
    settings = recipe(ordinary, report)
    spec = repair.options(values["repair"], confirmed=not preview)
    parts = [report["parts"][i] for i in settings["keep"]]
    span = np.max([p["high"] for p in parts], axis=0) - np.min([p["low"] for p in parts], axis=0)
    scale = scale_to_mm(span[list(POSES[settings["pose"]][0])], settings)
    frame = [settings[k] for k in ("pose", "axis", "mm")]
    return repair.plan(
        model, report, settings["keep"], scale, spec, frame=frame, preview=preview, tick=tick
    )


def approve(model, report, values):
    proof = None
    if type(values) is dict and "repair" in values:
        model, proof = check_repair(model, report, values)
    return recipe(values, report, proof=proof), model, proof


def checked_base(model, settings, *, outline=True):
    if "repair" in settings:
        settings = {**settings, "keep": list(range(len(settings["keep"])))}
    return {**preview_base(model, settings, outline=outline), "digest": settings["digest"]}


def execute_repair(folder, settings, tick):
    model = read_glb(folder / "original.glb")
    source = analyze(model)
    repaired, proof = check_repair(model, source, settings, tick=tick)
    recipe(settings, source, proof=proof)
    tick(6, "核对顶点、颜色与贴图")
    temp = folder / ".repair.glb"
    report = folder / ".repair.tmp"
    try:
        proof["repaired_digest"] = repair.write_glb(repaired, temp)
        report.write_text(json.dumps(proof, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(folder / "repaired.glb")
        report.replace(folder / "repair-report.json")
    finally:
        temp.unlink(missing_ok=True)
        report.unlink(missing_ok=True)
    return {k: v for k, v in proof.items() if k != "holes"}


def preflight(folder, settings):
    model = read_glb(folder / "original.glb")
    check = analyze(model)
    settings, model, proof = approve(model, check, settings)
    parts = [check["parts"][i] for i in settings["keep"]]
    metrics = checked_base(model, settings, outline=False) if "base_mm" in settings else None
    return {
        **({"repair": {k: v for k, v in proof.items() if k != "holes"}} if proof else {}),
        **({"base": metrics} if metrics else {}),
        "vertices": check["vertices"],
        "triangles": check["triangles"],
        "parts": len(check["parts"]),
        "retained": len(parts),
        "selected_triangles": sum(p["triangles"] for p in parts),
        "selection_bounds": [
            np.min([p["low"] for p in parts], axis=0).tolist(),
            np.max([p["high"] for p in parts], axis=0).tolist(),
        ],
        "closed": proof["after"]["closed"] if proof else all(p["closed"] for p in parts),
        "colors": check["colors"],
        "texture": check["texture"],
    }


def inspect_result(folder, settings, before):
    mesh = read_glb(folder / "model.glb")
    report = analyze(mesh)
    actual = report["dimensions"]
    axis = settings["axis"]
    extent = 1000 * (max(actual) if axis == "max" else actual[AXES[axis]])
    if abs(extent - settings["mm"]) > 0.002 or abs(mesh.points[:, 2].min()) > 0.000002:
        raise ValueError("导出尺寸或底面偏移超出容差，已停止发布本次输出。")
    if any(before[k] and not report[k] for k in ("texture", "colors")):
        raise ValueError("导出时丢失颜色或贴图，已停止发布本次输出。")
    if len(report["parts"]) != before["retained"] or (before["closed"] and not report["closed"]):
        raise ValueError("修整后部件数量或拓扑发生异常，请回到原版本并提高保留比例。")
    if before.get("repair") and settings["ratio"] == 100 and "base_mm" not in settings:
        expected = before["repair"]["after"]
        if any(
            expected[k] != report[k] for k in ("vertices", "triangles", "closed", *repair.FAULTS)
        ):
            raise ValueError("导出结果与修复预览不符，已停止发布。")
    dims = [round(v * 1000, 4) for v in actual]
    parts = report["parts"]
    bed = settings["bed"]
    contact = base.measure(mesh) if report["closed"] else None
    if "base_mm" in settings:
        projected = before["base"]
        if not contact or not contact["triangles"] or not contact["area_mm2"]:
            raise ValueError("导出底面未形成有效平面，请尝试其他切平深度。")
        if settings["ratio"] == 100 and (
            contact["patches"] != projected["patches"]
            or not math.isclose(
                contact["area_mm2"], projected["area_mm2"], rel_tol=0.0001, abs_tol=0.001
            )
            or not np.allclose(dims, projected["dimensions_mm"], atol=0.002, rtol=0)
        ):
            raise ValueError("封底结果与裁切预览不符，已停止发布。请微调深度。")
    return {
        "base": contact,
        "digest": report["digest"],
        "dimensions_mm": dims,
        "parts": len(parts),
        "triangles": report["triangles"],
        "vertices": report["vertices"],
        "ratio": round(100 * report["triangles"] / before["selected_triangles"], 2),
        "volume_cm3": round(sum(p["volume"] for p in parts) * 1e6, 5) if report["closed"] else None,
        "closed": report["closed"],
        "floating": sum(p["low"][2] > 0.00001 for p in parts),
        "overhang": overhangs(mesh) if report["closed"] else None,
        "fits": None if not bed else all(a <= b + 0.001 for a, b in zip(dims, bed)),
        "quality": {
            k: report[k]
            for k in (
                "boundary_edges",
                "non_manifold_edges",
                "inconsistent_edges",
                "split_vertices",
                "degenerate_faces",
            )
        },
    }


def prepare_version(previous, folder, values):
    import shutil

    from .geometry import MAX_GLB

    origin = validate_source(previous, folder.parent / previous["id"])
    if origin.is_symlink() or not origin.is_file() or origin.stat().st_size > MAX_GLB:
        raise ValueError("没有可复用的本地 GLB。")
    # Freeze the actual mesh before queueing. Re-run the checks on the new copy.
    original = folder / "original.glb"
    shutil.copyfile(origin, original)
    mesh = read_glb(original)
    settings, _, _ = approve(mesh, analyze(mesh), values)
    (folder / "recipe.json").write_text(
        json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return {
        "stages": ["inspect"]
        + (["repair"] if "repair" in settings else [])
        + ["blender"]
        + (["audit"] if settings.get("wall") else [])
        + (["print"] if settings["package"] else []),
        "resume_from": "finish",
        "finish": settings,
    }


def print_review(settings, result):
    """Keep measured checks separate from machine, slicer and material decisions."""
    audit = result.get("audit")
    blockers = []
    warnings = []
    pending = []
    if not result["closed"]:
        blockers.append("网格未闭合或有拓扑异常")
    if audit is None:
        pending.append("自交与薄处未筛查")
    else:
        if audit["intersection_pairs"]:
            (blockers if settings.get("repair") else warnings).append(
                f"疑似自交 {audit['intersection_pairs']} 对"
            )
        if audit["thin_faces"]:
            warnings.append(f"{audit['thin_faces']} 个面命中 {audit['wall_mm']:g} mm 薄处筛查")
        if audit["sampled_faces"] < result["triangles"]:
            pending.append("部分三角面未测薄处")
    if result["fits"] is False:
        warnings.append("尺寸超出填写的可用空间")
    elif result["fits"] is None:
        pending.append("未填写可用空间")
    if result["floating"]:
        warnings.append(f"{result['floating']} 个部件悬空")
    if result.get("base") and not result["base"]["patches"]:
        warnings.append("未测得平面底部")
    if (result.get("overhang") or {}).get("triangles"):
        warnings.append("存在悬垂面，请核对支撑与桥接")
    return {
        "state": "blocked" if blockers else "review" if warnings or pending else "screened",
        "blockers": blockers,
        "warnings": warnings,
        "unchecked": pending,
        "next": "在 Bambu Studio 中选定实际机型、喷嘴与耗材，复核首层、支撑及逐层切片。",
    }
