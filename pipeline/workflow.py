"""Persist each attempt separately and isolate SD, TripoSR and Blender dependencies."""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from contextlib import nullcontext
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from . import (
    audit,
    candidates,
    canvas,
    colab,
    finish,
    hull,
    printing,
    progress,
    recovery,
    texture,
    worker,
)
from .checkpoints import restore
from .mesh_input import import_mesh
from .prepare import EXCLUDE, ROOT, SEGMENTER, STYLE, TRANSLATOR, cutout, english, save_input

ID_RE = re.compile(r"[0-9]{8}-[0-9]{6}-[a-f0-9]{6}")
RUNS = ROOT / "runs"
SD = ROOT / ".runtime/venv-sd/bin/python"
TRIPO = ROOT / ".runtime/venv-3d/bin/python"
BLENDER = ROOT / ".runtime/blender/blender"
THREADS = str(min(8, os.cpu_count() or 1))
STAGES = {
    "views": "三视图输入",
    "hull": "三视图轮廓重建",
    "repair": "修复网格",
    "inspect": "网格体检",
    "audit": "复核成品网格",
    "print": "生成打印文件",
    "source": "准备参考图",
    "generate": "Stable Diffusion 生图",
    "cutout": "提取主体",
    "reconstruct": "TripoSR 三维重建",
    "blender": "Blender 建模与渲染",
}
FINISH_MEDIA = (
    "original.glb",
    "recipe.json",
    "repaired.glb",
    "repair-report.json",
    "mesh-report.json",
    "model.3mf",
    "model.stl",
    "textured.glb",
    "basecolor.png",
)
MEDIA = ("source.png", "cutout.png", "raw.ply", "model.blend", "model.glb", "preview.png")


def installed():
    packages = TRIPO.parents[1] / "lib/python3.12/site-packages"
    groups = {
        "Blender": [BLENDER],
        "三视图": [
            TRIPO,
            *(
                packages / p / "__init__.py"
                for p in ("skimage", "scipy", "trimesh", "numpy", "PIL")
            ),
        ],
        "IS-Net": [SEGMENTER],
        "TripoSR": [
            TRIPO,
            ROOT / ".runtime/TripoSR/tsr/system.py",
            *(ROOT / "models/triposr" / f for f in ("model.ckpt", "config.json", "config.yaml")),
        ],
        "中译英": [
            TRANSLATOR / f
            for f in (
                "source.spm",
                "target.spm",
                "vocab.json",
                "encoder_model_quantized.onnx",
                "decoder_model_quantized.onnx",
            )
        ],
        "Stable Diffusion": [
            SD,
            ROOT / "models/sd/lcm/pytorch_lora_weights.safetensors",
            *(
                ROOT / "models/sd/dreamshaper-8" / f
                for f in (
                    "model_index.json",
                    "unet/diffusion_pytorch_model.fp16.safetensors",
                    "unet/config.json",
                    "scheduler/scheduler_config.json",
                    "text_encoder/model.fp16.safetensors",
                    "text_encoder/config.json",
                    "vae/diffusion_pytorch_model.fp16.safetensors",
                    "vae/config.json",
                    "feature_extractor/preprocessor_config.json",
                    "safety_checker/config.json",
                    "safety_checker/model.fp16.safetensors",
                    "tokenizer/merges.txt",
                    "tokenizer/special_tokens_map.json",
                    "tokenizer/tokenizer_config.json",
                    "tokenizer/vocab.json",
                )
            ),
        ],
    }
    return {k: all(p.is_file() and p.stat().st_size for p in paths) for k, paths in groups.items()}


@dataclass
class Options:
    prompt: str = ""
    mode: str = "tripo"
    seed: int | None = None
    steps: int | None = None
    resolution: int = 128
    negative: str = ""
    style: bool = True
    provider: str = "local"
    engine: str | None = None
    cfg: float | None = None
    reconstruction: str = "local"
    review: bool = False
    candidates: int = 1

    def recipe(self) -> dict:
        prompt = english(self.prompt)
        if self.style:
            prompt = f"{prompt}, {STYLE}"
        return {
            "prompt": prompt,
            "negative_prompt": english(self.negative) if self.negative else EXCLUDE,
            "engine": self.engine,
            "steps": self.steps,
            "seed": self.seed,
            "cfg": self.cfg,
        }

    def validate(self, has_input: bool):
        if type(self.candidates) is not int or not 1 <= self.candidates <= 4:
            raise ValueError("候选数量应为 1 至 4 张。")
        if self.candidates > 1 and (self.mode != "image" or has_input):
            raise ValueError("请先使用文字生成多张参考图，选好一张后再建模。")
        self.prompt = self.prompt.strip()
        self.negative = self.negative.strip()
        if self.review and self.mode not in {"quick", "tripo"}:
            raise ValueError("只有需要抠图的模型任务支持暂停检查。")
        if self.reconstruction not in {"local", "colab"}:
            raise ValueError("请选择本地或 Colab 重建。")
        if self.mode != "tripo" and self.reconstruction != "local":
            raise ValueError("只有 TripoSR 模式支持 Colab 重建。")
        if self.mode == "hull":
            if (
                not has_input
                or self != Options(mode="hull", resolution=self.resolution)
                or type(self.resolution) is not int
                or self.resolution not in hull.RESOLUTIONS
            ):
                raise ValueError("三视图仅支持本地建模，请提供三张已抠图的参考图和有效分辨率。")
            return
        if self.mode == "mesh":
            if not has_input or self.prompt or self.negative:
                raise ValueError("请单独上传带顶点色的 PLY 或 Forma ZIP。")
            if self.provider != "local" or self.engine is not None or self.cfg is not None:
                raise ValueError("导入网格由本机 Blender 处理，无需生图。")
            return
        if self.mode not in {"tripo", "quick", "image"}:
            raise ValueError("未知的建模方式。")
        if bool(self.prompt) == has_input:
            raise ValueError("请填写提示词，或提供一张参考图。")
        if has_input and self.mode == "image":
            raise ValueError("仅生成参考图时需要文字描述。")
        if max(len(self.prompt), len(self.negative)) > 400:
            raise ValueError("提示词请控制在 400 字以内。")
        if self.provider not in {"colab", "local"}:
            raise ValueError("请选择本地或 Colab 生图。")
        cloud = self.provider == "colab"
        if cloud:
            if has_input:
                raise ValueError("上传图片或复用参考图时无需选择生图引擎。")
            if self.engine is None:
                self.engine = "sdxl"
            if self.engine not in colab.MODELS:
                raise ValueError("Colab 生图仅支持 SDXL 和 SD 1.5。")
            if self.cfg is None:
                self.cfg = 7.0
            if not 1 <= self.cfg <= 20:
                raise ValueError("Colab 提示词引导强度必须在 1 到 20 之间。")
        elif self.engine is not None or self.cfg is not None:
            raise ValueError("指定远程模型或 CFG 时请选择 Colab 生图。")
        if self.steps is None:
            self.steps = 25 if cloud else 6
        if self.seed is None:
            self.seed = secrets.randbelow(2**32)
        if type(self.seed) is not int or not 0 <= self.seed < 2**32:
            raise ValueError("种子范围为 0 到 4294967295。")
        limit = 100 if cloud else 20
        if type(self.steps) is not int or not 1 <= self.steps <= limit:
            raise ValueError(f"采样步数应为 1 到 {limit}。")
        if self.resolution not in {96, 128, 192, 256}:
            raise ValueError("重建分辨率应为 96、128、192 或 256。")


def read_job(folder: Path) -> dict:
    state = json.loads((folder / "job.json").read_text(encoding="utf-8"))
    # An interrupted job cannot resume after its CLI or web process exits.
    if (
        state["status"] in {"queued", "running"}
        and "owner_pid" in state
        and not Path(f"/proc/{state['owner_pid']}").exists()
    ):
        state.update(status="failed", error="上次任务已中断，可以从已完成的步骤继续。")
    state["progress"] = progress.summarize(state)
    return state


class Job:
    def __init__(
        self,
        opts: Options,
        source=None,
        name: str = "",
        parent: str = "",
        root=None,
        *,
        previous=None,
        resume_from="",
        mask=None,
        fill=85,
        finish_opts=None,
        candidate=None,
        receipt=None,
        layout=None,
    ):
        if previous is not None:
            if (
                source is not None
                or previous["id"] != parent
                or not parent
                or not ID_RE.fullmatch(parent)
            ):
                raise ValueError("请选择一条有效的原任务。")
            if opts.review and resume_from != "cutout":
                raise ValueError("只支持在抠图后暂停。")
            if resume_from == "blender" and opts.reconstruction != "local":
                raise ValueError("重新导出由本地 Blender 完成。")
        elif resume_from or mask is not None or candidate is not None:
            raise ValueError("请指定原任务。")
        if receipt is not None and (previous is None or resume_from != "retrieve"):
            raise ValueError("只能从已有任务取回结果。")
        if type(fill) is not int or not 55 <= fill <= 95:
            raise ValueError("主体占比应在 55% 到 95% 之间。")
        if finish_opts is not None:
            if previous is None or resume_from != "finish" or opts != Options(mode="finish"):
                raise ValueError("模型修整仅支持已有的本地模型。")
        else:
            has_input = source is not None or previous is not None
            opts.validate(has_input and not (receipt and receipt["kind"] == "image"))
        self.opts = opts
        self.receipt = receipt
        self.cancel_event = threading.Event()
        self.target = (
            colab.target()
            if not receipt
            and (opts.provider == "colab" or (opts.reconstruction == "colab" and not opts.review))
            else None
        )
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)
        self.folder = (root or RUNS) / stamp
        self.folder.mkdir(parents=True)
        self.source = self.folder / "source.png"
        self.log = self.folder / "run.log"
        stages = ["source" if source is not None else "generate"]
        if opts.mode != "image":
            stages.append("cutout")
            if opts.mode == "tripo":
                stages.append("reconstruct")
            stages.append("blender")
        info = {"stages": stages, "reused": [], "fill": fill, "mask_ready": False}
        if opts.candidates > 1:
            info["candidates"] = candidates.plan(opts.seed, opts.candidates)
        try:
            if finish_opts is not None:
                info.update(finish.prepare_version(previous, self.folder, finish_opts))
            elif receipt is not None:
                origin = recovery.public(receipt, previous)
                if receipt["kind"] == "mesh":
                    info.update(restore(previous, self.folder, "reconstruct", "tripo"))
                    if recovery.digest(self.folder / "cutout.png") != receipt["cutout"]:
                        raise ValueError("原抠图与重建回执不符，已停止取回。")
                    info["mesh_job_id"] = receipt["key"]
                else:
                    info["h3_job_id"] = receipt["key"]
                    for field in ("sd_prompt", "sd_negative"):
                        if field in previous:
                            info[field] = previous[field]
                    if "index" in origin:
                        info["choice"] = {
                            "index": origin["index"],
                            "seed": opts.seed,
                            "file": receipt["file"],
                        }
                    # The recovered version contains exactly one image, including
                    # when the original output was candidate 2, 3 or 4.
                    self.receipt = {**receipt, "file": "source.png"}
                info.update(retrieval=origin, resume_from="retrieve")
                recovery.save(self.folder, self.receipt)
            elif opts.mode == "hull":
                if previous is not None:
                    raise ValueError("三视图需要重新核对三个方向的输入。")
                _, report = hull.prepare(source, opts.resolution, folder=self.folder)
                info.update(hull=report, stages=["hull", "blender"], reused=["views"])
            elif previous is not None:
                choice = candidates.selected(previous, resume_from, candidate)
                info.update(restore(previous, self.folder, resume_from, opts.mode, mask, choice))
                if opts.mode == "mesh" and previous["options"]["mode"] == "hull":
                    self.restore_views(previous, info)
            elif opts.mode == "mesh":
                with source.open("rb") if isinstance(source, Path) else nullcontext(source) as file:
                    mesh = import_mesh(file, self.folder)
                opts.resolution = mesh["resolution"]
                info.update(mesh=mesh, stages=["blender"], reused=["mesh"])
            elif source is not None:
                save_input(source, self.source)
            # Carry the selected seed through mask edits, reconstruction and printing.
            # Only the original selection is allowed to choose an input filename.
            if previous and previous.get("choice") and "choice" not in info:
                info["choice"] = previous["choice"].copy()
            if layout is not None:
                info["canvas"] = canvas.parse(
                    layout, [*info["reused"], *info["stages"]], handoff="blender" in info["stages"]
                )
            self.log.touch()
            self.data = {
                "id": stamp,
                "owner_pid": os.getpid(),
                "title": opts.prompt or name or "图片建模",
                "parent": parent,
                "created": time.time(),
                "options": asdict(opts),
                "seconds": {},
                "stage": "",
                "stage_started": None,
                "activity": None,
                "status": "queued",
                "files": self.media(),
                **info,
            }
            self.persist()
        except Exception:
            # Only the new, unpublished folder belongs to this attempt.
            shutil.rmtree(self.folder)
            raise

    @classmethod
    def refine(cls, previous, values, *, root=None):
        if type(values) is not dict:
            raise ValueError("请提供模型修整参数。")
        return cls(
            Options(mode="finish"),
            name=previous["title"],
            parent=previous["id"],
            root=root,
            previous=previous,
            resume_from="finish",
            finish_opts=values,
        )

    @classmethod
    def retrieve(cls, previous, *, root=None):
        key = previous["id"]
        if not ID_RE.fullmatch(key):
            raise ValueError("请选择一条有效的原任务。")
        receipt = recovery.load((root or RUNS) / key, previous)
        if not receipt:
            raise ValueError(recovery.UNAVAILABLE)
        original = previous["options"]
        if receipt["kind"] == "image":
            options = Options(
                mode="image",
                provider="colab",
                prompt=original["prompt"],
                negative=original["negative"],
                style=original["style"],
                engine=receipt["engine"],
                seed=receipt["seed"],
                steps=original["steps"],
                cfg=original["cfg"],
            )
        else:
            options = Options(
                mode="tripo", reconstruction="colab", resolution=receipt["resolution"]
            )
        return cls(
            options,
            name=previous["title"],
            parent=key,
            previous=previous,
            root=root,
            resume_from="retrieve",
            receipt=receipt,
        )

    @classmethod
    def resume(
        cls,
        previous,
        start,
        *,
        root=None,
        mode=None,
        resolution=None,
        reconstruction="local",
        review=False,
        mask=None,
        fill=None,
        candidate=None,
        layout=None,
    ):
        original = previous["options"]
        if start == "blender" and mode != "quick":
            if (
                mode
                and mode != original["mode"]
                or resolution is not None
                and resolution != original.get("resolution")
            ):
                raise ValueError("重新导出不改变原有建模方式或分辨率。")
            mode = "mesh" if original["mode"] == "hull" else original["mode"]
        if mode == "quick" and start == "blender" and resolution is not None:
            raise ValueError("快速轮廓不需要重建分辨率。")
        if not mode:
            mode = "quick" if start == "cutout" and original["mode"] == "quick" else "tripo"
        options = Options(
            mode=mode,
            resolution=resolution if resolution is not None else original.get("resolution") or 128,
            reconstruction=reconstruction,
            review=review,
        )
        if mode == "mesh":
            options.resolution = original.get("resolution")
        if fill is not None and start != "cutout":
            raise ValueError("只有抠图步骤可以调整主体占比。")
        return cls(
            options,
            name=previous["title"],
            parent=previous["id"],
            root=root,
            previous=previous,
            resume_from=start,
            mask=mask,
            candidate=candidate,
            fill=previous.get("fill", 85) if fill is None else fill,
            layout=layout,
        )

    def restore_views(self, previous, info):
        # A Blender-only replay can still use its published PLY if the optional
        # reference images were deleted or damaged after the original export.
        source = self.folder.parent / previous["id"]
        images = {}
        for name, filename in zip(hull.NAMES, hull.FILES, strict=True):
            path = source / filename
            if filename not in previous["files"] or path.is_symlink() or not path.is_file():
                return
            images[name] = path
        try:
            _, report = hull.prepare(images, self.opts.resolution)
        except (OSError, ValueError):
            return
        if report != previous.get("hull"):
            return
        for filename in hull.FILES[1:]:
            shutil.copyfile(source / filename, self.folder / filename)
        self.opts.mode = "hull"
        info.update(hull=report, reused=["views", "hull"])

    def media(self):
        if self.opts.candidates > 1:
            return list(self.data["files"]) if hasattr(self, "data") else []
        media = MEDIA + FINISH_MEDIA if self.opts.mode == "finish" else MEDIA
        if self.opts.mode == "hull":
            media = media + hull.FILES[1:]
        return [f for f in media if (self.folder / f).is_file()]

    def persist(self, **kwargs):
        self.data.update(kwargs)
        self.data["progress"] = progress.summarize(self.data)
        tmp = self.folder / ".job.tmp"
        tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(self.folder / "job.json")

    def check(self):
        if self.cancel_event.is_set():
            raise worker.StopRequested

    def remote_event(self, **kwargs):
        if kwargs:
            phase = kwargs.get("colab_phase") or kwargs.get("mesh_phase")
            if phase and "activity" not in kwargs:
                kwargs["activity"] = progress.activity(phase)
            self.persist(**kwargs)
        self.check()

    def run_command(self, args, timeout=1800):
        def update(event):
            if self.opts.candidates > 1:
                event = candidates.local_event(self, event)
            self.persist(activity=event)

        worker.run(
            args,
            self.data["stage"],
            self.log,
            timeout,
            update,
            self.check,
        )

    def mark_cancelled(self, elapsed=0):
        message = "任务已取消，已完成的文件仍可使用。"
        if (
            self.data.get("h3_job_id")
            or self.data.get("mesh_job_id")
            or (
                self.data["status"] == "running"
                and (self.data.get("colab_phase") or self.data.get("mesh_phase"))
            )
        ):
            message = "已停止本地任务。已提交的 Colab 任务可能仍会在云端继续。"
        self.persist(status="cancelled", elapsed=elapsed, notice=message)
        with self.log.open("a", encoding="utf-8") as file:
            print(message, file=file)

    def execute(self):
        start = time.monotonic()
        try:
            self.check()
            self.persist(status="running", started=time.time())
            if (
                self.receipt is None
                and self.opts.reconstruction == "colab"
                and not self.opts.review
            ):
                self.remote_event(mesh_phase="正在检查 Colab 重建节点")
                colab.require_tripo(self.target)
            for stage in self.data["stages"]:
                self.check()
                tick = time.monotonic()
                label = progress.LABELS[stage]
                if self.receipt and stage in ("generate", "reconstruct"):
                    label = "核对 Colab 原任务"
                if stage == "cutout" and (self.folder / ".edit.png").is_file():
                    label = "应用手绘蒙版"
                self.persist(
                    stage=stage, stage_started=time.time(), activity=progress.activity(label)
                )
                print(f"[{self.folder.name}] {STAGES[stage]}", flush=True)
                with self.log.open("a", encoding="utf-8") as file:
                    print(f"\n=== {STAGES[stage]} ===", file=file)
                self.perform(stage)
                self.data["seconds"][stage] = round(time.monotonic() - tick, 2)
                self.persist(
                    files=self.media(),
                    activity=None,
                    mask_ready=(self.folder / "mask.png").is_file(),
                )
                if stage in ("generate", "reconstruct"):
                    (self.folder / recovery.RECEIPT).unlink(missing_ok=True)
                self.check()
                if self.opts.review and stage == "cutout":
                    self.persist(status="review", elapsed=round(time.monotonic() - start, 2))
                    return self.folder
            self.persist(status="done", elapsed=round(time.monotonic() - start, 2))
        except worker.StopRequested:
            self.mark_cancelled(round(time.monotonic() - start, 2))
        except (Exception, KeyboardInterrupt) as exc:
            message = "用户中止任务。" if isinstance(exc, KeyboardInterrupt) else str(exc)
            if isinstance(exc, subprocess.TimeoutExpired):
                message = "本阶段运行超过 30 分钟，请降低分辨率后重试。"
            self.persist(status="failed", error=message, elapsed=round(time.monotonic() - start, 2))
            with self.log.open("a", encoding="utf-8") as file:
                print(message, file=file)
            raise
        return self.folder

    def print_event(self, label, current, total):
        self.check()
        phases = {"写入 STL": 0, "写入 3MF 顶点": 1, "写入 3MF 三角面": 2, "校验打印文件": 3}
        self.persist(
            activity=progress.activity(
                label,
                (phases[label] + current / total) / 4,
                current=current,
                total=total,
                unit="项",
            )
        )

    def publish_report(self, report):
        if "repair" in self.data["finish"]:
            report = {**report, "print_review": finish.print_review(self.data["finish"], report)}
        summary = {
            "input": self.data["input_report"],
            "settings": self.data["finish"],
            "result": report,
            "note": (
                "自交和沿法线的薄处检查均为几何筛查，不能保证没有碰撞或满足目标壁厚。"
                if "audit" in report
                else "几何和尺寸检查未包含自交与薄处筛查。"
            )
            + "未验证实际支撑、材料、设备或打印效果。",
        }
        path = self.folder / ".report.tmp"
        path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        path.replace(self.folder / "mesh-report.json")
        self.persist(result=report)

    def perform(self, stage: str):
        o = self.opts
        cut = self.folder / "cutout.png"
        raw = self.folder / "raw.ply"
        if self.receipt is not None and stage != "blender":
            if stage == "generate" and self.receipt["kind"] == "image":
                colab.retrieve_image(self.receipt, self.source, self.remote_event)
            elif stage == "reconstruct" and self.receipt["kind"] == "mesh":
                self.persist(mesh=colab.retrieve_mesh(self.receipt, raw, self.remote_event))
            else:
                raise ValueError("原回执与当前步骤不一致，已停止取回。")
            return
        if stage == "hull":
            temp = self.folder / ".hull.ply"
            if not TRIPO.is_file():
                raise RuntimeError("缺少本机三维运行环境，请运行 bash scripts/setup.sh --views。")
            try:
                self.run_command(
                    [TRIPO, "pipeline/carve.py", self.folder.resolve(), str(o.resolution)]
                )
                self.check()
                with temp.open("rb") as f:
                    mesh = import_mesh(f, self.folder)
                self.persist(mesh={**mesh, "resolution": o.resolution})
            finally:
                temp.unlink(missing_ok=True)
            return
        if stage == "inspect":
            self.persist(input_report=finish.preflight(self.folder, self.data["finish"]))
            return
        if stage == "repair":

            def tick(step, label):
                self.check()
                self.persist(
                    activity=progress.activity(
                        label, (step - 1) / 6, current=step, total=6, unit="步"
                    )
                )

            self.persist(repair=finish.execute_repair(self.folder, self.data["finish"], tick))
            return
        if stage == "audit":
            # Re-evaluate the actual exported geometry, including decimation.
            result = self.data["result"]
            checks = audit.check(
                self.folder / "model.glb",
                {
                    "digest": result["digest"],
                    "keep": list(range(result["parts"])),
                    "mm": max(result["dimensions_mm"]),
                    "wall": self.data["finish"]["wall"],
                },
                BLENDER,
                check_cancel=self.check,
            )
            checks.pop("flags")
            self.publish_report({**result, "audit": checks})
            return
        if stage == "print":
            if self.data["finish"].get("repair"):
                checks = self.data["result"].get("audit")
                if not checks or checks["intersection_pairs"]:
                    raise ValueError(
                        "修复成品仍有疑似自交或未完成复核。已保留模型和报告，请在 Blender 检查后再生成打印文件。"
                    )
            printing.export_print(self.folder, self.data["result"], self.print_event)
            return
        if stage == "source":
            return
        if stage == "generate":
            recipe = o.recipe()
            prompt, negative = recipe["prompt"], recipe["negative_prompt"]
            self.persist(sd_prompt=prompt, sd_negative=negative)
            extra = []
            if o.candidates > 1:
                for item in self.data["candidates"][1:]:
                    extra.extend(["--extra-output", self.folder / item["file"]])
            try:
                if o.provider == "colab":
                    if o.candidates > 1:
                        candidates.remote(self, recipe, colab.generate)
                    else:
                        colab.generate(recipe, self.source, self.target, self.remote_event)
                else:
                    self.run_command(
                        [
                            SD,
                            "pipeline/generate.py",
                            f"--prompt={prompt}",
                            f"--negative-prompt={negative}",
                            "--seed",
                            str(o.seed),
                            "--steps",
                            str(o.steps),
                            "--output",
                            self.source,
                            *extra,
                        ]
                    )
            finally:
                if o.candidates > 1:
                    candidates.publish(self)
            if o.candidates > 1 and len(self.data["files"]) != o.candidates:
                raise RuntimeError("未生成全部候选图，已保留完整结果。")
        elif stage == "cutout":
            edit = self.folder / ".edit.png"
            method = cutout(
                self.source,
                cut,
                mask_path=self.folder / "mask.png",
                custom_mask=edit if edit.is_file() else None,
                fill=self.data["fill"],
            )
            edit.unlink(missing_ok=True)
            self.persist(mask=method)
        elif stage == "reconstruct" and o.reconstruction == "colab":
            info = colab.reconstruct(cut, raw, o.resolution, self.target, self.remote_event)
            self.persist(mesh=info)
        elif stage == "reconstruct":
            self.run_command(
                [
                    TRIPO,
                    "pipeline/reconstruct.py",
                    "--input",
                    cut,
                    "--output",
                    raw,
                    "--resolution",
                    str(o.resolution),
                ]
            )
        elif stage == "blender":
            source = raw if o.mode in ("tripo", "mesh", "hull") else cut
            if o.mode == "finish":
                source = self.folder / "original.glb"
            self.run_command(
                [
                    BLENDER,
                    "-b",
                    "-t",
                    THREADS,
                    "--factory-startup",
                    "--disable-autoexec",
                    "--python-exit-code",
                    "1",
                    "-P",
                    "pipeline/blender_scene.py",
                    "--",
                    "--input",
                    source,
                    "--output-dir",
                    self.folder,
                ]
            )
            for name in ("model.blend", "model.glb", "preview.png"):
                if not (self.folder / name).stat().st_size:
                    raise RuntimeError(f"Blender 未能正确导出 {name}。")
            stats = json.loads((self.folder / "stats.json").read_text())
            if o.mode == "finish":
                report = finish.inspect_result(
                    self.folder, self.data["finish"], self.data["input_report"]
                )
                if self.data["finish"].get("texture"):
                    report["bake"] = {
                        **stats["bake"],
                        **texture.verify(self.folder, self.data["finish"]["texture"]),
                    }
                elif self.data["input_report"]["texture"]:
                    # A silhouette already has UVs and an embedded PNG. Keep it verbatim.
                    from .geometry import read_glb

                    (self.folder / "basecolor.png").write_bytes(
                        read_glb(self.folder / "model.glb").image
                    )
                self.publish_report(report)
            self.persist(stats=stats)
