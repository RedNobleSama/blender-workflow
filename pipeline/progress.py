"""Measured work units. Percentages are never extrapolated from time."""

from __future__ import annotations

import re

SIGNAL = re.compile(r"^FORMA_EVENT ([a-z_]+) (\d{1,10}) (\d{1,10})$")
RENDER = re.compile(r"\| Sample (\d+)/(\d+)\s*$")
LABELS = {
    "hull": "载入三视图抠图",
    "repair": "读取修复方案",
    "inspect": "核对模型和部件选择",
    "audit": "检查自交与局部薄处",
    "print": "检查打印几何",
    "source": "读取参考图",
    "generate": "准备提示词与生图模型",
    "cutout": "提取主体与透明蒙版",
    "reconstruct": "加载 TripoSR",
    "blender": "启动 Blender",
}


def activity(label, portion=None, *, current=None, total=None, unit=None):
    data = {"label": label, "portion": portion}
    if total:
        data.update(current=current, total=total, unit=unit)
    return data


def measure(stage, line):
    """Resolve only our explicit subprocess events and Blender's sample counter."""
    if stage == "blender" and (frame := RENDER.search(line)):
        current, total = map(int, frame.groups())
        if 0 <= current <= total and total:
            return activity(
                "Cycles 渲染",
                (3 + current) / (total + 4),
                current=current,
                total=total,
                unit="采样",
            )
    signal = SIGNAL.fullmatch(line)
    if not signal:
        return None
    phase, current, total = signal[1], int(signal[2]), int(signal[3])
    if not (0 <= current <= total and total):
        return None
    if stage == "hull" and phase == "hull" and total == 8:
        labels = (
            "准备三视图",
            "计算正面轮廓",
            "计算右侧轮廓",
            "计算俯视轮廓",
            "求三个方向的共同体积",
            "提取立体表面",
            "投影顶点色",
            "写入网格",
            "检查网格",
        )
        return activity(labels[current], current / 9, current=current, total=8, unit="步")
    if stage == "generate" and phase == "sd":
        # Load the pipeline, run N denoising steps, decode and validate the PNG.
        return activity(
            "生成图像" if current < total else "解码并检查图像",
            (current + 1) / (total + 2),
            current=current,
            total=total,
            unit="步",
        )
    if stage == "reconstruct":
        # Load, infer the shape, sample density, then extract and colour the mesh.
        if phase == "encode":
            return activity(
                "推断三维形状", (1 + current / total) / 4, current=current, total=total, unit="层"
            )
        if phase == "density":
            return activity(
                "采样三维网格" if current < total else "提取网格和顶点色",
                (2 + current / total) / 4,
                current=current,
                total=total,
                unit="批",
            )
    if stage == "blender" and phase in ("unwrap", "bake", "texture"):
        label = {"unwrap": "展开 UV", "bake": "烘焙顶点色", "texture": "打包基础色贴图"}[phase]
        return activity(label, (1 + current / 4) / (total + 4))
    if stage == "blender" and phase in ("mesh", "export", "render"):
        label = {"mesh": "导出 GLB", "export": "布置场景并保存工程", "render": "准备 Cycles 渲染"}[
            phase
        ]
        return activity(label, current / (total + 4))
    return None


def summarize(job):
    """Use the same progress model for persisted jobs, CLI and the web UI."""
    stages = job.get("stages", [])
    completed = job.get("seconds", {})
    step = job.get("stage")
    count = sum(key in completed for key in stages)
    total = len(stages)
    event = job.get("activity") or {}
    fraction = event.get("portion") if step and step not in completed else None
    fraction = max(0, min(fraction or 0, 1))
    status = job["status"]
    percent = min(99, int(100 * (count + fraction) / max(1, total)))
    if status == "done":
        count, percent = total, 100
    return {
        "completed": count,
        "total": total,
        "percent": percent,
        "stage_percent": 100 if step in completed else int(100 * fraction),
        "indeterminate": status in {"queued", "running"} and event.get("portion") is None,
    }
