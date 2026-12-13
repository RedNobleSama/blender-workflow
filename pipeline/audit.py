"""Bounded Blender geometry checks, with no writes to the source task."""

from __future__ import annotations

import base64
import json
import subprocess
import tempfile
from pathlib import Path

from . import finish, geometry, worker


def check(source, values, executable, *, check_cancel=lambda: None, update=lambda event: None):
    if type(values) is not dict or values.get("wall") is None:
        raise ValueError("请指定薄处筛查阈值。")
    if not executable.is_file():
        raise ValueError("精细检查需要本机 Blender。")
    report = geometry.analyze(geometry.read_glb(source))
    settings = finish.recipe(values, report)
    with tempfile.TemporaryDirectory(prefix="forma-inspect-") as temp:
        folder = Path(temp)
        recipe = folder / "settings.json"
        report_path = folder / "report.json"
        recipe.write_text(json.dumps(settings, allow_nan=False), encoding="utf-8")
        try:
            worker.run(
                [
                    executable,
                    "-b",
                    "-t",
                    "2",
                    "--factory-startup",
                    "--disable-autoexec",
                    "--python-exit-code",
                    "1",
                    "-P",
                    "pipeline/blender_audit.py",
                    "--",
                    source,
                    recipe,
                    report_path,
                ],
                "inspect",
                folder / "inspect.log",
                45,
                update,
                check_cancel,
            )
            if report_path.stat().st_size > 2 * 1024**2:
                raise ValueError("诊断结果超出读取范围。")
            result = json.loads(report_path.read_bytes())
            valid = (
                result["digest"] == settings["digest"]
                and len(base64.b64decode(result["flags"], validate=True)) == report["triangles"]
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError("检查超时，请先尝试减面或减少选中的部件。") from exc
        except (RuntimeError, ValueError, OSError, KeyError, TypeError) as exc:
            raise ValueError(
                "无法完成精细检查，请检查 Blender 和原模型，或减少选中的部件。"
            ) from exc
        if not valid:
            raise ValueError("原模型已变化，请刷新部件列表。")
        return result
