"""Validate both standalone Colab inputs and the real local mesh importer offline."""

import json
import struct
import subprocess
import sys
import zipfile
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from PIL import Image

from colab.build_3d_notebook import OUTPUT, build
from pipeline.mesh_input import import_mesh
from pipeline.workflow import Options


def test_notebook_reproducible():
    assert OUTPUT.read_text(encoding="utf-8") == build()
    data = json.loads(build())
    assert data["metadata"]["accelerator"] == "GPU"
    for cell in data["cells"]:
        if cell["cell_type"] == "code":
            assert not cell["outputs"]
            compile("".join(cell["source"]), cell["id"], "exec")


def triangle(image, output, resolution, *, root, device):
    assert device == "cuda" and resolution in (96, 128, 192, 256)
    assert image.mode == "RGBA" and image.width == image.height
    assert image.getchannel("A").getextrema() == (0, 255)
    header = (
        b"ply\nformat binary_little_endian 1.0\nelement vertex 3\n"
        b"property float x\nproperty float y\nproperty float z\n"
        b"property uchar red\nproperty uchar green\nproperty uchar blue\n"
        b"element face 1\nproperty list uchar int vertex_indices\nend_header\n"
    )
    vertices = b"".join(
        struct.pack("<fffBBB", x, y, 0, 255, 120, 0) for x, y in ((0, 0), (1, 0), (0, 1))
    )
    output.write_bytes(header + vertices + struct.pack("<Biii", 3, 0, 1, 2))
    return {"vertices": 3, "faces": 1}


@pytest.mark.parametrize("use_json", [False, True])
def test_notebook_to_desktop(monkeypatch, tmp_path, use_json):
    cells = {
        c["id"]: "".join(c["source"])
        for c in json.loads(build())["cells"]
        if c["cell_type"] == "code"
    }
    files, sd, xl = Mock(), Mock(), Mock()
    cuda = SimpleNamespace(
        is_available=lambda: True,
        get_device_name=lambda _: "test GPU",
        empty_cache=Mock(),
        OutOfMemoryError=MemoryError,
    )
    torch = SimpleNamespace(
        cuda=cuda,
        float16="fp16",
        inference_mode=nullcontext,
        Generator=lambda _: SimpleNamespace(manual_seed=lambda seed: seed),
    )
    monkeypatch.setattr(subprocess, "check_call", Mock())
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "google.colab", SimpleNamespace(files=files))
    monkeypatch.setitem(sys.modules, "IPython.display", SimpleNamespace(display=Mock()))
    monkeypatch.setitem(
        sys.modules,
        "diffusers",
        SimpleNamespace(StableDiffusionPipeline=sd, StableDiffusionXLPipeline=xl),
    )
    ns = {"mock_setup": Mock(), "mock_reconstruct": Mock(side_effect=triangle)}

    def run(key):
        # Run only our shipped cells. Substitute the expensive inference stage.
        code = cells[key].replace(
            "def build_mesh(", "setup, reconstruct = mock_setup, mock_reconstruct\ndef build_mesh("
        )
        exec(code, ns)  # noqa: S102

    run("setup")
    ns["SAVE_DIR"] = tmp_path
    fixture = Image.new("RGBA", (100, 140))
    fixture.paste((255, 100, 5, 255), (10, 25, 90, 115))
    if use_json:
        options = Options(provider="colab", engine="sdxl", prompt="an orange toy")
        options.validate(has_input=False)
        files.upload_file.side_effect = lambda path: Path(path).write_text(
            json.dumps(options.recipe())
        )
        cells["picture"] = cells["picture"].replace('source = "上传图片"', 'source = "上传 JSON"')
        xl.from_pretrained.return_value.return_value = SimpleNamespace(
            images=[fixture.convert("RGB")]
        )
        # Exercise the actual IS-Net preprocessing with a deterministic predicted mask.
        net = Mock()
        net.get_inputs.return_value = net.get_outputs.return_value = [SimpleNamespace(name="input")]
        prediction = np.zeros((1, 1, 1024, 1024), dtype=np.float32)
        prediction[:, :, 200:824, 90:934] = 1
        net.run.return_value = [prediction]
        ns["session"] = Mock(return_value=net)
        cells["mesh"] = cells["mesh"].replace('resolution = "128"', 'resolution = "192"')
    else:
        files.upload_file.side_effect = lambda path: fixture.save(path, format="PNG")
        ns["session"] = Mock(side_effect=AssertionError("Transparent upload must skip IS-Net"))

    for stage in ("picture", "preview", "mesh", "download"):
        run(stage)
    sd.from_pretrained.assert_not_called()
    assert xl.from_pretrained.call_count == ns["session"].call_count == int(use_json)
    assert ns["_pipe"] is None and ns["_loaded"] is None
    ns["mock_reconstruct"].assert_called_once()
    bundle = ns["artifacts"]["ZIP"]
    files.download.assert_called_once_with(str(bundle))
    resolution = 192 if use_json else 128
    with zipfile.ZipFile(bundle) as zipped:
        assert sorted(zipped.namelist()) == ["cutout.png", "manifest.json", "raw.ply", "source.png"]
        assert json.loads(zipped.read("manifest.json")) == {
            "format": "forma-3d-v1",
            "resolution": resolution,
        }
    with bundle.open("rb") as stream:
        imported = import_mesh(stream, tmp_path / "local")
    assert imported["resolution"] == resolution and imported["vertices"] == 3
    cells["download"] = cells["download"].replace(
        'download_format = "ZIP"', 'download_format = "PLY"'
    )
    run("download")
    files.download.assert_called_with(str(ns["artifacts"]["PLY"]))
    ns["mock_reconstruct"].side_effect = MemoryError
    with pytest.raises(RuntimeError, match="显存不足"):
        run("mesh")
    with pytest.raises(RuntimeError, match="第 4 格"):
        run("download")
