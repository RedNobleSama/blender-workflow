"""Self-contained TripoSR inference for Colab and local ComfyUI workers.

Call setup(root) once before reconstruct(). Use the host PyTorch and Transformers,
plus omegaconf, einops, trimesh, scikit-image, imageio, Pillow and numpy.
"""

from __future__ import annotations

import gc
import hashlib
import importlib
import shutil
import sys
import tarfile
import time
import types
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

from PIL import Image

_TSR_COMMIT = "107cefdc244c39106fa830359024f6a2f1c78871"
_TSR_HF = (
    "https://huggingface.co/stabilityai/TripoSR/resolve/5b521936b01fbe1890f6f9baed0254ab6351c04a"
)
_TSR_FILES = {
    "TripoSR.tar.gz": (
        f"https://codeload.github.com/VAST-AI-Research/TripoSR/tar.gz/{_TSR_COMMIT}",
        "bcb414550dcfcb9f5ea6a7b9c12f2bbff889f5b4a564a493178393360d9034ec",
    ),
    "config.yaml": (
        f"{_TSR_HF}/config.yaml",
        "74ca708ce086bf68e97709ea6b3d91f14717921c04691e84043f0eb8fcc68e62",
    ),
    "config.json": (
        (
            "https://huggingface.co/facebook/dino-vitb16/resolve/"
            "f205d5d8e640a89a2b8ef0369670dfc37cc07fc2/config.json"
        ),
        "b87c0270b97db085fd82cf114a761fd0f62ae7914fbd407c752a2260646b689c",
    ),
    "model.ckpt": (
        f"{_TSR_HF}/model.ckpt",
        "429e2c6b22a0923967459de24d67f05962b235f79cde6b032aa7ed2ffcd970ee",
    ),
}


def _tsr_sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(2**20):
            digest.update(block)
    return digest.hexdigest()


def _tsr_fetch(path, url, expected):
    if path.is_file() and _tsr_sha(path) == expected:
        return
    print(f"下载 TripoSR / {path.name}", flush=True)
    for attempt in range(3):
        with NamedTemporaryFile(dir=path.parent, delete=False) as file:
            partial = Path(file.name)
        try:
            with urlopen(url, timeout=90) as response, partial.open("wb") as dest:
                shutil.copyfileobj(response, dest, length=2**20)
            if _tsr_sha(partial) != expected:
                raise ValueError(f"TripoSR 文件校验失败：{path.name}")
            partial.replace(path)
            return
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2**attempt)
        finally:
            partial.unlink(missing_ok=True)


def _tsr_adapt(name, text):
    if name == "tsr/utils.py":
        # Background removal is already performed upstream.
        return text.replace("import rembg\n", "").replace(
            "image = rembg.remove", "import rembg\n        image = rembg.remove"
        )
    if name == "tsr/models/tokenizers/image.py":
        # DINO weights are included in TripoSR. Read the pinned config without network I/O.
        start = text.index("hf_hub_download(")
        end = text.index("\n                )", start) + len("\n                )")
        return (
            text[:start]
            + "self.cfg.pretrained_model_name_or_path, local_files_only=True"
            + text[end:]
        )
    if name == "tsr/models/isosurface.py":
        # March only the scalar field on CPU. skimage follows the grid's XYZ order,
        # so omit torchmcubes' axis swap and send vertices back for color inference.
        text = text.replace("from torchmcubes import", "from skimage.measure import")
        start = text.index("        try:")
        end = text.index("        v_pos = v_pos /", start)
        return (
            text[:start]
            + """        vertices, faces, _, _ = self.mc_func(
            level.detach().float().cpu().numpy(), 0.0,
            gradient_direction="ascent", allow_degenerate=False,
        )
        v_pos = torch.from_numpy(vertices.copy())
        t_pos_idx = torch.from_numpy(faces.copy()).long()
"""
            + text[end:]
        )
    return text


def setup(root: Path) -> None:
    """Verify pinned resources and prepare a private source tree. Never install packages."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    for name, (url, sha) in _TSR_FILES.items():
        _tsr_fetch(root / name, url, sha)
    prefix = f"TripoSR-{_TSR_COMMIT}/"
    with tarfile.open(root / "TripoSR.tar.gz", "r:gz") as archive:
        for entry in archive:
            name = entry.name.removeprefix(prefix)
            if not entry.isfile() or ".." in Path(name).parts:
                continue
            if name != "LICENSE" and not (name.startswith("tsr/") and name.endswith(".py")):
                continue
            text = _tsr_adapt(name, archive.extractfile(entry).read().decode())
            dest = root / ("TripoSR.LICENSE" if name == "LICENSE" else name)
            dest.parent.mkdir(parents=True, exist_ok=True)
            if not dest.exists() or dest.read_text(encoding="utf-8") != text:
                dest.write_text(text, encoding="utf-8")


def _tsr_vit_key(key):
    """Transformers 5 renamed the original DINO ViT submodules. No tensor changes."""
    if key.startswith("image_tokenizer.model.encoder.layer."):
        for old, new in (
            ("encoder.layer.", "layers."),
            ("attention.attention.query.", "attention.q_proj."),
            ("attention.attention.key.", "attention.k_proj."),
            ("attention.attention.value.", "attention.v_proj."),
            ("attention.output.dense.", "attention.o_proj."),
            ("intermediate.dense.", "mlp.fc1."),
            ("output.dense.", "mlp.fc2."),
        ):
            key = key.replace(old, new)
    return key


def _tsr_load(root):
    import torch
    from omegaconf import OmegaConf

    # Keep ComfyUI's own tsr imports and sys.path untouched.
    package = "_forma_tsr_" + hashlib.sha256(str(root).encode()).hexdigest()[:16]
    if package not in sys.modules:
        module = types.ModuleType(package)
        module.__path__ = [str(root / "tsr")]
        sys.modules[package] = module
    tsr = importlib.import_module(f"{package}.system")
    cfg = OmegaConf.load(root / "config.yaml")
    OmegaConf.resolve(cfg)
    for key in cfg:
        if key.endswith("_cls"):
            cfg[key] = cfg[key].replace("tsr.", f"{package}.", 1)
    cfg.image_tokenizer.pretrained_model_name_or_path = str(root)
    model = tsr.TSR(cfg)
    weights = torch.load(root / "model.ckpt", map_location="cpu", weights_only=True, mmap=True)
    if hasattr(model.image_tokenizer.model, "layers"):
        weights = {_tsr_vit_key(name): tensor for name, tensor in weights.items()}
    model.load_state_dict(weights, strict=True, assign=True)
    model.renderer.set_chunk_size(32768)
    return model.eval()


def reconstruct(
    image: Image.Image, output: Path, resolution: int = 128, *, root: Path, device: str = "cuda"
) -> dict:
    """Convert a centered RGBA subject to a Blender-ready, Z-up, sRGB vertex-color PLY."""
    import numpy as np

    root, output = Path(root).resolve(), Path(output)
    if type(resolution) is not int or not 32 <= resolution <= 384:
        raise ValueError("TripoSR 分辨率必须是 32 到 384 之间的整数。")
    if output.suffix.lower() != ".ply":
        raise ValueError("请指定 .ply 输出文件。")
    rgba = image.convert("RGBA")
    if not rgba.getchannel("A").getbbox():
        raise ValueError("输入图片全透明，请检查抠图结果。")
    if not (root / "tsr/system.py").is_file() or not (root / "model.ckpt").is_file():
        raise RuntimeError("请先调用 setup(root) 准备 TripoSR。")

    import torch

    target = torch.device(device)
    if target.type not in ("cuda", "cpu"):
        raise ValueError("TripoSR 仅支持 CPU 和 CUDA。")
    if target.type == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("未检测到可用的 CUDA GPU，请切换到 GPU 运行时。")

    pixels = np.asarray(rgba, dtype=np.float32) / 255
    alpha = pixels[:, :, 3:]
    rgb = pixels[:, :, :3] * alpha + 0.5 * (1 - alpha)
    model = codes = None
    try:
        model = _tsr_load(root).to(target)
        with torch.inference_mode():
            codes = model([rgb], device=target)
            (mesh,) = model.extract_mesh(codes, has_vertex_color=True, resolution=resolution)
    finally:
        del codes, model
        gc.collect()
        if target.type == "cuda":
            torch.cuda.empty_cache()

    if mesh.is_empty or not np.isfinite(mesh.vertices).all() or mesh.visual.kind != "vertex":
        raise ValueError("未生成有效的彩色网格，请更换参考图。")
    # Match the desktop pipeline's +X to -Y rotation and keep the original winding.
    mesh.vertices = mesh.vertices[:, [1, 0, 2]] * [1, -1, 1]
    output.parent.mkdir(parents=True, exist_ok=True)
    mesh.export(output, file_type="ply", encoding="binary_little_endian", vertex_normal=False)
    return {"vertices": len(mesh.vertices), "faces": len(mesh.faces)}
