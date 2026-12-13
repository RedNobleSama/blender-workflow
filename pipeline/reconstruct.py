"""Generate a colored, Z-up PLY mesh from a centered RGBA object on CPU."""

import argparse
import os
import sys
from contextlib import ExitStack
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / ".runtime/TripoSR"
MODEL = ROOT / "models/triposr"


def reconstruct(source: Path, output: Path, resolution: int, threads: int) -> None:
    os.environ["HF_HUB_OFFLINE"] = "1"
    sys.path.insert(0, str(SOURCE))
    import numpy as np
    import torch
    from omegaconf import OmegaConf
    from PIL import Image
    from tsr.system import TSR

    torch.set_num_threads(threads)
    with Image.open(source) as img:
        rgba = img.convert("RGBA")
    if rgba.getbbox() is None:
        raise ValueError("输入图片全透明，请检查抠图结果。")
    # TripoSR expects the subject on a neutral, half-grey background.
    pixels = np.asarray(rgba, dtype=np.float32) / 255
    alpha = pixels[:, :, 3:]
    rgb = pixels[:, :, :3] * alpha + 0.5 * (1 - alpha)

    print(f"正在加载 TripoSR（CPU，{threads} 线程）…", flush=True)
    config = OmegaConf.load(MODEL / "config.yaml")
    OmegaConf.resolve(config)
    config.image_tokenizer.pretrained_model_name_or_path = str(MODEL)
    model = TSR(config)
    weights = torch.load(MODEL / "model.ckpt", map_location="cpu", weights_only=True, mmap=True)
    model.load_state_dict(weights, assign=True)
    model.eval()
    chunk_size = 32768
    model.renderer.set_chunk_size(chunk_size)
    total = resolution**3
    points = 0

    def sampled(_module, inputs, _output):
        nonlocal points
        # The second decoder pass samples vertex colours after marching cubes.
        if points < total:
            points = min(total, points + inputs[0].shape[0])
            processed = (points + chunk_size - 1) // chunk_size
            print(f"FORMA_EVENT density {processed} {batches}", flush=True)

    batches = (total + chunk_size - 1) // chunk_size
    layers = model.backbone.transformer_blocks
    completed = 0

    def counted(_module, _inputs, _output):
        nonlocal completed
        completed += 1
        print(f"FORMA_EVENT encode {completed} {len(layers)}", flush=True)

    print(f"FORMA_EVENT encode 0 {len(layers)}", flush=True)
    with torch.inference_mode():
        print("正在从单图推断三维形状…", flush=True)
        with ExitStack() as hooks:
            for layer in layers:
                hooks.enter_context(layer.register_forward_hook(counted))
            codes = model([rgb], device="cpu")
        print(f"正在提取等值面及顶点色（{resolution}³）…", flush=True)
        print(f"FORMA_EVENT density 0 {batches}", flush=True)
        with model.decoder.register_forward_hook(sampled):
            (mesh,) = model.extract_mesh(codes, has_vertex_color=True, resolution=resolution)
    if mesh.is_empty or not np.isfinite(mesh.vertices).all():
        raise ValueError("未生成有效网格，请改用轮廓清晰的单物体图片。")

    # Rotate the camera-facing +X normal to Blender's -Y front, preserving +Z.
    mesh.vertices = mesh.vertices[:, [1, 0, 2]] * [1, -1, 1]
    output.parent.mkdir(parents=True, exist_ok=True)
    mesh.export(output, file_type="ply")
    print(f"已生成 {len(mesh.vertices):,} 个顶点，{len(mesh.faces):,} 个三角面。", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--resolution", type=int, default=128)
    parser.add_argument("--threads", type=int, default=min(8, os.cpu_count() or 1))
    args = parser.parse_args()
    if not 32 <= args.resolution <= 384:
        parser.error("--resolution 必须在 32 到 384 之间。")
    if not 1 <= args.threads <= 256:
        parser.error("--threads 必须在 1 到 256 之间。")
    if args.input.resolve() == args.output.resolve() or args.output.suffix.lower() != ".ply":
        parser.error("请为输出指定单独的 .ply 文件。")
    if not args.input.is_file():
        parser.error(f"找不到输入图片 {args.input}")
    if not all(
        p.is_file()
        for p in (
            SOURCE / "tsr/system.py",
            MODEL / "config.yaml",
            MODEL / "config.json",
            MODEL / "model.ckpt",
        )
    ):
        parser.error("本地 TripoSR 文件不完整，请运行 scripts/setup_3d.sh。")
    reconstruct(args.input, args.output, args.resolution, args.threads)


if __name__ == "__main__":
    main()
