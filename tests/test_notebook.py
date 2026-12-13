"""Offline checks for the uploaded Colab notebook. No Colab, GPU or model downloads."""

import json
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

from pipeline.workflow import Options

NOTEBOOK = Path(__file__).parents[1] / "colab" / "Generate_Reference.ipynb"


@pytest.fixture()
def cells():
    data = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    assert data["nbformat"] == 4 and data["metadata"]["accelerator"] == "GPU"
    code = {}
    for cell in data["cells"]:
        if cell["cell_type"] == "code":
            assert not cell["outputs"]
            code[cell["id"]] = "".join(cell["source"])
            compile(code[cell["id"]], cell["id"], "exec")
    return code


def test_colab_flow(cells, monkeypatch, tmp_path):
    def render(**kw):
        size = (kw["width"], kw["height"])
        return SimpleNamespace(images=[Image.new("RGB", size)], nsfw_content_detected=[False])

    files, sd, xl = Mock(), Mock(), Mock()
    for cls in (sd, xl):
        cls.from_pretrained.return_value.side_effect = render
    cuda = SimpleNamespace(
        is_available=lambda: True,
        get_device_name=lambda _: "Mock GPU",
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
        SimpleNamespace(
            StableDiffusionPipeline=sd,
            StableDiffusionXLPipeline=xl,
        ),
    )

    ns = {}

    def run_cell(code):
        # Execute only our bundled notebook, with imports replaced by local test doubles.
        exec(code, ns)  # noqa: S102

    run_cell(cells["setup"])
    ns["SAVE_DIR"] = tmp_path
    run_cell(cells["generate"])
    xl.from_pretrained.return_value.enable_model_cpu_offload.assert_called_once()
    xl.from_pretrained.return_value.vae.enable_tiling.assert_called_once()
    first = ns["latest_png"]
    with Image.open(first) as img:
        assert img.size == (1024, 1024)
    assert 0 <= ns["_previous"]["seed"] < 2**32

    opts = Options(
        provider="colab",
        engine="sd15",
        prompt="a vase",
        negative="text",
        style=False,
        cfg=7,
        steps=25,
        seed=0,
    )
    opts.validate(has_input=False)
    recipe = {**opts.recipe(), "extra_key": "ignored"}
    files.upload_file.side_effect = lambda path: Path(path).write_text(json.dumps(recipe))
    upload = cells["generate"].replace('source = "手填参数"', 'source = "上传 JSON"')
    run_cell(upload)
    model = sd.from_pretrained.return_value
    model.to.assert_called_once_with("cuda")
    assert "safety_checker" not in sd.from_pretrained.call_args.kwargs
    assert model.call_args.kwargs == {
        "prompt": "a vase",
        "negative_prompt": "text",
        "generator": 0,
        "width": 512,
        "height": 512,
        "num_inference_steps": 25,
        "guidance_scale": 7,
    }
    with Image.open(ns["latest_png"]) as img:
        assert img.size == (512, 512) and img.format == "PNG"
    run_cell(cells["download"])
    files.download.assert_called_once_with(str(ns["latest_png"]))

    repeat = upload.replace('source = "上传 JSON"', 'source = "上次配方换种子"')
    run_cell(repeat.replace("seed = -1", "seed = 123"))
    assert model.call_args.kwargs["generator"] == 123
    sd.from_pretrained.assert_called_once()
    files.upload_file.assert_called_once()
    assert first.is_file() and len(list(tmp_path.glob("*.png"))) == 3

    for field, bad in (
        ("seed", -2),
        ("steps", True),
        ("cfg", float("nan")),
        ("engine", "unknown"),
        ("prompt", " "),
    ):
        with pytest.raises(ValueError):
            ns["validate"]({**recipe, field: bad})
    model.side_effect = lambda **kw: SimpleNamespace(nsfw_content_detected=[True])
    with pytest.raises(ValueError, match="内容检查"):
        run_cell(repeat)
    with pytest.raises(RuntimeError, match="先运行第 2 格"):
        run_cell(cells["download"])
    model.side_effect = MemoryError()
    with pytest.raises(RuntimeError, match="显存不足"):
        run_cell(repeat)
    assert ns["_pipe"] is None
