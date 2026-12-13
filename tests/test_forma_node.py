"""ComfyUI V1 node contract without a running GPU server."""

import hashlib
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

from colab import forma_3d, forma_node

NAME = "forma-" + "07bc" * 8 + ".png"
MESH = NAME.removesuffix(".png") + ".ply"


@pytest.fixture
def node(tmp_path, monkeypatch):
    root, dest = tmp_path / "input", tmp_path / "output"
    root.mkdir()
    dest.mkdir()
    paths = SimpleNamespace(get_input_directory=lambda: root, get_output_directory=lambda: dest)
    mm = Mock()
    monkeypatch.setitem(sys.modules, "folder_paths", paths)
    monkeypatch.setitem(sys.modules, "comfy", SimpleNamespace(model_management=mm))
    monkeypatch.setitem(sys.modules, "comfy.model_management", mm)
    infer = Mock()
    monkeypatch.setattr(forma_3d, "reconstruct", infer)
    image = Image.new("RGBA", (64, 64))
    image.paste("orange", (16, 16, 48, 48))
    image.save(root / NAME)
    return SimpleNamespace(
        source=root / NAME,
        output=dest / MESH,
        mm=mm,
        infer=infer,
        instance=forma_node.NODE_CLASS_MAPPINGS["FormaTripoSR"](),
    )


def test_output_node(node):
    assert node.instance.OUTPUT_NODE and node.instance.RETURN_TYPES == ()
    required = node.instance.INPUT_TYPES()["required"]
    assert required["filename"][0] == "STRING" and required["resolution"][0] == "INT"
    for resolution in (96, 128, 192, 256):
        assert node.instance.VALIDATE_INPUTS(NAME, resolution) is True

    def run(image, path, resolution, *, root, device):
        node.mm.unload_all_models.assert_called_once()
        node.mm.soft_empty_cache.assert_called_once()
        assert image.mode == "RGBA" and image.size == (64, 64)
        assert resolution == 192 and device == "cuda" and root == Path("/content/forma-triposr")
        assert path.name == MESH
        path.write_bytes(b"ply fixture")

    node.infer.side_effect = run
    result = getattr(node.instance, node.instance.FUNCTION)(filename=NAME, resolution=192)
    assert node.output.read_bytes() == b"ply fixture"
    assert not node.source.with_suffix(".ply").exists()
    info = {
        "filename": MESH,
        "type": "output",
        "subfolder": "",
        "sha256": hashlib.sha256(b"ply fixture").hexdigest(),
    }
    assert result == {"ui": {"forma_mesh": [info]}, "result": ()}


@pytest.mark.parametrize(
    "name,res",
    [
        ("../" + NAME, 128),
        ("other.png", 128),
        (NAME.upper(), 128),
        (NAME, 160),
        (NAME, 128.0),
        (NAME, "128"),
    ],
)
def test_reject_invalid_arguments(node, name, res):
    assert node.instance.VALIDATE_INPUTS(name, res) is not True
    with pytest.raises(ValueError):
        node.instance.generate(name, res)
    node.infer.assert_not_called()


@pytest.mark.parametrize("kind", ["symlink", "opaque-rgb", "wide", "large", "empty", "off-centre"])
def test_reject_invalid_source_before_releasing_models(node, kind):
    if kind == "symlink":
        real = node.source.rename(node.source.with_name("original.png"))
        node.source.symlink_to(real)
    else:
        size = {"wide": (64, 32), "large": (1025, 1025)}.get(kind, (64, 64))
        image = Image.new("RGB" if kind == "opaque-rgb" else "RGBA", size)
        if kind == "off-centre":
            image.paste("red", (1, 4, 21, 24))
        image.save(node.source)
    with pytest.raises(ValueError):
        node.instance.generate(NAME, 128)
    node.mm.unload_all_models.assert_not_called()
    node.infer.assert_not_called()


def test_cancelled_inference_never_publishes_partial_results(node):
    node.output.write_bytes(b"previous")
    node.infer.side_effect = lambda image, path, *a, **kw: path.write_bytes(b"partial")
    node.mm.throw_exception_if_processing_interrupted.side_effect = [None, InterruptedError]
    with pytest.raises(InterruptedError):
        node.instance.generate(NAME, 256)
    assert node.output.read_bytes() == b"previous"
    assert list(node.output.parent.iterdir()) == [node.output]
