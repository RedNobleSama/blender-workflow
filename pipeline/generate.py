"""Generate up to four 512×512 Blender references using local SD 1.5 weights."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

MODEL_DIR = Path(__file__).resolve().parents[1] / "models" / "sd"
DEFAULT_NEGATIVE = (
    "cropped, cut off, out of frame, multiple objects, duplicates, scenery, "
    "busy background, pedestal, cast shadow, text, logo, watermark, blur"
)


def generate(
    prompt: str, negative_prompt: str, seed: int, steps: int, output: Path, extra_output=()
) -> None:
    # Refuse network fallbacks while running, including during adapter loading.
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    import torch
    from diffusers import LCMScheduler, StableDiffusionPipeline
    from transformers import CLIPImageProcessor

    torch.set_num_threads(min(8, torch.get_num_threads()))
    base = MODEL_DIR / "dreamshaper-8"
    pipe = StableDiffusionPipeline.from_pretrained(
        base,
        variant="fp16",
        torch_dtype=torch.float32,
        feature_extractor=CLIPImageProcessor.from_pretrained(base / "feature_extractor"),
        local_files_only=True,
        use_safetensors=True,
    )
    scheduler_config = dict(pipe.scheduler.config)
    scheduler_config.pop("skip_prk_steps", None)  # Only applies to the original sampler.
    pipe.scheduler = LCMScheduler.from_config(scheduler_config)
    pipe.load_lora_weights(
        str(MODEL_DIR / "lcm"),
        local_files_only=True,
        weight_name="pytorch_lora_weights.safetensors",
        use_safetensors=True,
    )
    pipe.fuse_lora()
    pipe.unload_lora_weights()
    pipe.unet.to(memory_format=torch.channels_last)
    pipe.vae.to(memory_format=torch.channels_last)

    # Retain one model in memory. Independent generators make a chosen seed
    # reproducible with a single-image run, without increasing the batch size.
    outputs = [output, *extra_output]
    total = len(outputs) * steps
    pipe.set_progress_bar_config(disable=True)
    for i, target in enumerate(outputs):
        offset = i * steps

        def step_end(_pipe, index, _timestep, args, first=offset):
            print(f"FORMA_EVENT sd {first + index + 1} {total}", flush=True)
            return args

        print(f"FORMA_EVENT sd {offset} {total}", flush=True)
        value = seed if i == 0 else (seed + i) % (2**32)
        with torch.inference_mode():
            result = pipe(
                prompt=prompt,
                negative_prompt=negative_prompt,
                guidance_scale=1.5,
                num_inference_steps=steps,
                callback_on_step_end=step_end,
                width=512,
                height=512,
                generator=torch.Generator(device="cpu").manual_seed(value),
            )
        if result.nsfw_content_detected and result.nsfw_content_detected[0]:
            raise SystemExit("参考图未通过模型内容检查，请更换提示词或随机种子。")
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(".part")
        try:
            result.images[0].save(temporary, format="PNG")
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="本地 Stable Diffusion 文生图（DreamShaper 8 + LCM）"
    )
    parser.add_argument("--prompt", required=True, help="英文提示词")
    parser.add_argument("--negative-prompt", default=DEFAULT_NEGATIVE)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--steps", type=int, default=6, help="LCM 推荐 2 到 8 步")
    parser.add_argument("--output", type=Path, required=True, help="PNG 保存路径")
    parser.add_argument(
        "--extra-output", type=Path, action="append", default=[], help="其他候选图，最多三张"
    )
    args = parser.parse_args()
    targets = [args.output, *args.extra_output]
    if len(targets) > 4 or len(set(targets)) != len(targets):
        parser.error("一次最多保存四张图，请为每张图指定不同的路径。")
    if not args.prompt.strip():
        parser.error("提示词不能为空。")
    if not 1 <= args.steps <= 50:
        parser.error("步数应在 1 到 50 之间。")
    if not 0 <= args.seed < 2**64:
        parser.error("随机种子须为非负的 64 位整数。")
    if (
        not (MODEL_DIR / "dreamshaper-8" / "model_index.json").is_file()
        or not (MODEL_DIR / "lcm" / "pytorch_lora_weights.safetensors").is_file()
    ):
        parser.error("文生图模型未安装完整，请先运行 bash scripts/setup_sd.sh。")
    generate(**vars(args))


if __name__ == "__main__":
    main()
