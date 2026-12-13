"""Offline TripoSR checks. Set FORMA_TEST_TRIPOSR=1 to run local CPU inference too."""

import hashlib
import io
import os
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from PIL import Image

from colab import forma_3d

ROOT = Path(__file__).resolve().parents[1]


def test_verified_download_is_cached_and_never_replaced_by_corrupt_data(tmp_path, monkeypatch):
    file = tmp_path / "model.ckpt"
    data = b"verified model"
    sha = hashlib.sha256(data).hexdigest()
    request = Mock(side_effect=[io.BytesIO(data), io.BytesIO(b"wrong model")])
    monkeypatch.setattr(forma_3d, "urlopen", request)
    forma_3d._tsr_fetch(file, "unused", sha)
    forma_3d._tsr_fetch(file, "unused", sha)
    assert request.call_count == 1
    with pytest.raises(ValueError, match="校验失败"):
        forma_3d._tsr_fetch(file, "unused", "0" * 64)
    assert file.read_bytes() == data and list(tmp_path.iterdir()) == [file]


def test_transformers_5_key_mapping_is_limited_to_vit():
    prefix = "image_tokenizer.model."
    convert = forma_3d._tsr_vit_key
    assert convert(prefix + "encoder.layer.1.attention.attention.query.weight") == (
        prefix + "layers.1.attention.q_proj.weight"
    )
    assert convert(prefix + "encoder.layer.1.output.dense.bias") == prefix + "layers.1.mlp.fc2.bias"
    assert convert("backbone.output.dense.bias") == "backbone.output.dense.bias"


def test_reject_bad_input_before_loading_weights(tmp_path):
    image = Image.new("RGBA", (64, 64))
    path = tmp_path / "out.ply"
    with pytest.raises(ValueError, match="透明"):
        forma_3d.reconstruct(image, path, root=tmp_path)
    with pytest.raises(ValueError, match="分辨率"):
        forma_3d.reconstruct(image, path, 4096, root=tmp_path)
    image.putalpha(255)
    with pytest.raises(RuntimeError, match="setup"):
        forma_3d.reconstruct(image, path, root=tmp_path)
    assert not path.exists()


def test_device_cleanup_and_blender_orientation(tmp_path, monkeypatch):
    (tmp_path / "tsr").mkdir()
    (tmp_path / "tsr/system.py").touch()
    (tmp_path / "model.ckpt").touch()
    cuda = SimpleNamespace(is_available=lambda: True, empty_cache=Mock())
    target = SimpleNamespace(type="cuda")
    torch = SimpleNamespace(device=lambda _: target, cuda=cuda, inference_mode=nullcontext)
    monkeypatch.setitem(sys.modules, "torch", torch)
    model = Mock()
    model.to.return_value = model
    monkeypatch.setattr(forma_3d, "_tsr_load", lambda _: model)
    image = Image.new("RGBA", (32, 32))
    image.putpixel((16, 16), (255, 0, 0, 255))
    output = tmp_path / "out.ply"

    model.extract_mesh.side_effect = RuntimeError("out of memory")
    with pytest.raises(RuntimeError, match="out of memory"):
        forma_3d.reconstruct(image, output, root=tmp_path)
    cuda.empty_cache.assert_called_once()
    assert not output.exists()

    mesh = Mock(is_empty=False, vertices=np.eye(3), faces=[[0, 1, 2]])
    mesh.visual.kind = "vertex"
    model.extract_mesh.side_effect = None
    model.extract_mesh.return_value = [mesh]
    stats = forma_3d.reconstruct(image, output, root=tmp_path)
    assert stats == {"vertices": 3, "faces": 1} and cuda.empty_cache.call_count == 2
    model.to.assert_called_with(target)
    pixels = model.call_args.args[0][0]
    np.testing.assert_allclose(pixels[0, 0], 0.5)
    np.testing.assert_allclose(pixels[16, 16], [1, 0, 0])
    np.testing.assert_array_equal(mesh.vertices, [[0, -1, 0], [1, 0, 0], [0, 0, 1]])
    mesh.export.assert_called_once_with(
        output, file_type="ply", encoding="binary_little_endian", vertex_normal=False
    )


@pytest.mark.skipif(os.getenv("FORMA_TEST_TRIPOSR") != "1", reason="opt-in CPU model test")
def test_real_cpu_mesh_offline(tmp_path):
    python = ROOT / ".runtime/venv-3d/bin/python"
    example = ROOT / ".runtime/TripoSR/examples/horse.png"
    if not python.exists() or not example.exists():
        pytest.skip("Run scripts/setup_3d.sh to install TripoSR")
    for name in forma_3d._TSR_FILES:
        folder = ".runtime" if name.endswith(".gz") else "models/triposr"
        (tmp_path / name).symlink_to(ROOT / folder / name)

    # The model runs in its own environment. Reuse cached weights, never download in tests.
    script = """
import sys
from pathlib import Path
import torch
import trimesh
from PIL import Image
from colab import forma_3d

def offline(*args, **kwargs):
    raise AssertionError("unexpected network request")

forma_3d.urlopen = offline
torch.set_num_threads(8)
root = Path(sys.argv[1])
out = root / "result.ply"
forma_3d.setup(root)
with Image.open(sys.argv[2]) as image:
    stats = forma_3d.reconstruct(image, out, root=root, device="cpu")
mesh = trimesh.load(out)
assert stats == {"vertices": len(mesh.vertices), "faces": len(mesh.faces)}
assert mesh.is_watertight and mesh.volume > 0 and len(mesh.faces) > 10_000
assert mesh.visual.kind == "vertex" and mesh.visual.vertex_colors[:, 0].max() > 100
"""
    subprocess.run(
        [python, "-B", "-c", script, tmp_path, example],
        cwd=ROOT,
        env={**os.environ, "HF_HUB_OFFLINE": "1"},
        timeout=180,
        check=True,
    )
    header = (tmp_path / "result.ply").read_bytes().split(b"end_header")[0]
    assert b"format binary_little_endian 1.0" in header
    assert all(b"property uchar " + name in header for name in (b"red", b"green", b"blue"))
