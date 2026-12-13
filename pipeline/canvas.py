"""Versioned visual layout and optional hand-off defaults. No executable graph input."""

from __future__ import annotations

import json
from math import isfinite

from . import finish

MAX_COORD = 6000


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("节点配置包含重复字段。")
    return result


def _range(value, low, high):
    return type(value) in (int, float) and low <= value <= high and isfinite(value)


def parse(value, stages, *, handoff):
    """Only the server decides the actual sequence, published inputs and file paths."""
    if not isinstance(value, str) or len(value.encode("utf-8")) > 4096:
        raise ValueError("画布配置过大。")
    try:
        data = json.loads(value, object_pairs_hook=_unique)
    except (ValueError, RecursionError) as exc:
        raise ValueError("无法读取工作流布局。") from exc
    if (
        type(data) is not dict
        or set(data) != {"version", "name", "positions", "handoff"}
        or type(data["version"]) is not int
        or data["version"] != 1
    ):
        raise ValueError("请使用本版工作流编辑器创建布局。")
    name = data["name"]
    if not isinstance(name, str) or not name.isprintable() or len(name) > 48:
        raise ValueError("工作流名称请控制在 48 字以内。")
    result = data["handoff"]
    allowed = set(stages)
    if result is not None:
        if (
            not handoff
            or type(result) is not dict
            or set(result) != {"pose", "axis", "mm", "wall", "package"}
            or not isinstance(result["pose"], str)
            or result["pose"] not in finish.POSES
            or result["axis"] not in ("max", *finish.AXES)
            or not _range(result["mm"], 1, 2000)
            or (result["wall"] is not None and not _range(result["wall"], 0.01, 2000))
            or type(result["package"]) is not bool
        ):
            raise ValueError("请检查手动修整节点的尺寸、方向和薄处阈值。")
        allowed.add("refine")
    positions = data["positions"]
    if (
        type(positions) is not dict
        or set(positions) - allowed
        or any(
            type(pair) is not list
            or len(pair) != 2
            or any(type(c) is not int or abs(c) > MAX_COORD for c in pair)
            for pair in positions.values()
        )
    ):
        raise ValueError("节点位置不符合当前工作流。")
    return {**data, "name": name.strip()}
