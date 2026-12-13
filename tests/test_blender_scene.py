"""Small local smoke tests. No model weights or network needed."""

import json
import struct
import subprocess
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
BLENDER = ROOT / ".runtime/blender/blender"
pytestmark = pytest.mark.skipif(not BLENDER.is_file(), reason="Blender is not installed")


@pytest.mark.parametrize("kind", ["png", "ply"])
def test_export_reopens_with_color(tmp_path, kind):
    source = tmp_path / f"asset.{kind}"
    if kind == "png":
        # A hole in the silhouette must survive in a closed, two-sided mesh.
        im = Image.new("RGBA", (80, 80))
        draw = ImageDraw.Draw(im)
        draw.ellipse((8, 8, 72, 72), fill="orange")
        draw.ellipse((26, 26, 54, 54), fill=(0, 0, 0, 0))
        im.save(source)
    else:
        source.write_text(
            """ply
format ascii 1.0
element vertex 4
property float x
property float y
property float z
property uchar red
property uchar green
property uchar blue
element face 4
property list uchar int vertex_indices
end_header
0 0 0 255 0 0
1 0 0 0 255 0
0 1 0 0 0 255
0 0 1 255 255 255
3 0 2 1
3 0 1 3
3 1 2 3
3 2 0 3
"""
        )
    base = [
        BLENDER,
        "-b",
        "-t",
        "8",
        "--factory-startup",
        "--disable-autoexec",
        "--python-exit-code",
        "1",
    ]
    subprocess.run(
        [
            *base,
            "-P",
            ROOT / "pipeline/blender_scene.py",
            "--",
            "--input",
            source,
            "--output-dir",
            tmp_path,
        ],
        check=True,
        timeout=120,
    )
    source.unlink()
    stats = json.loads((tmp_path / "stats.json").read_text())
    assert stats["mode"] == kind
    quality = stats["quality"]
    assert quality["components"] == 1
    assert quality["largest_components"] == [stats["vertices"]]
    assert quality["boundary_edges"] == quality["non_manifold_edges"] == 0
    assert quality["inconsistent_edges"] == quality["degenerate_faces"] == 0
    assert quality["uv"] == (kind == "png")
    assert quality["vertex_colors"] == (kind == "ply")
    assert min(stats["dimensions"]) > 0
    assert max(stats["dimensions"]) == pytest.approx(2)
    with Image.open(tmp_path / "preview.png") as preview:
        assert preview.width == preview.height
        assert preview.convert("L").getextrema()[0] < 180

    binary = (tmp_path / "model.glb").read_bytes()
    magic, version, total, length, chunk = struct.unpack_from("<4sIII4s", binary)
    assert (magic, version, total, chunk) == (b"glTF", 2, len(binary), b"JSON")
    doc = json.loads(binary[20 : 20 + length])
    assert len(doc["nodes"]) == len(doc["meshes"]) == 1
    attributes = doc["meshes"][0]["primitives"][0]["attributes"]
    if kind == "png":
        assert "TEXCOORD_0" in attributes and "bufferView" in doc["images"][0]
    else:
        assert "COLOR_0" in attributes

    check = """
import bpy, bmesh
obj = bpy.context.active_object
bm = bmesh.new()
bm.from_mesh(obj.data)
assert all(e.is_manifold for e in bm.edges)
assert bm.calc_volume(signed=True) > 0
if obj.data.uv_layers:
    assert len(bm.verts) - len(bm.edges) + len(bm.faces) == 0
    assert any(i.packed_file for i in bpy.data.images)
else:
    assert obj.data.color_attributes
"""
    subprocess.run(
        [*base, tmp_path / "model.blend", "--python-expr", check],
        check=True,
        timeout=60,
    )
