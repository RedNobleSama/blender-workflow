"""Check that an editable color atlas never replaces the print geometry."""

import hashlib
import io
import itertools
import json
import shutil
import subprocess
import sys

import numpy as np
import pytest
from PIL import Image

import studio
from pipeline import finish, geometry, progress, texture, workflow
from pipeline.workflow import Job
from tests.test_finish import F, V, glb, params, parent


@pytest.mark.parametrize("size", [True, -1, 1, 512, 1024.0, "1024", 4096, None, [1024]])
def test_reject_unsupported_sizes(tmp_path, size):
    old = parent(tmp_path)
    values = params(old.folder / "model.glb", texture=size)
    with pytest.raises(ValueError, match="分辨率"):
        Job.refine(old.data, values, root=tmp_path)
    assert list(tmp_path.iterdir()) == [old.folder]


def test_bake_requires_colors_and_respects_existing_textures(tmp_path):
    old = parent(tmp_path)
    path = old.folder / "model.glb"
    settings = params(path, texture=2048)
    report = geometry.analyze(geometry.read_glb(path))
    assert finish.recipe(settings, report)["texture"] == 2048
    assert "texture" not in finish.recipe(params(path, texture=0), report)
    for field in [{"texture": True}, {"colors": False}]:
        with pytest.raises(ValueError, match="顶点色"):
            finish.recipe(settings, {**report, **field})


def test_texture_cli(tmp_path, monkeypatch):
    old = parent(tmp_path)
    monkeypatch.setattr(workflow, "RUNS", tmp_path)
    calls = []

    def fake_run(job):
        calls.append(job.data["finish"])
        job.data["result"] = {}

    monkeypatch.setattr(Job, "execute", fake_run)
    argv = ["studio", "finish", old.folder.name, "--mm", "90", "--texture", "2048"]
    monkeypatch.setattr(sys, "argv", argv)
    assert studio.main() == 0
    assert calls == [
        dict(
            finish.recipe(
                params(old.folder / "model.glb", mm=90),
                geometry.analyze(geometry.read_glb(old.folder / "model.glb")),
            ),
            texture=2048,
        )
    ]
    monkeypatch.setattr(sys, "argv", ["studio", "inspect", old.folder.name, "--texture", "2048"])
    with pytest.raises(SystemExit) as exc:
        studio.main()
    assert exc.value.code == 2


def test_measured_bake_progress():
    events = ["mesh 1", "unwrap 1", "bake 2", "texture 3", "export 2", "render 3"]
    entries = [progress.measure("blender", f"FORMA_EVENT {phase} 12") for phase in events]
    entries.append(progress.measure("blender", "| Sample 1/12"))
    assert len({event["label"] for event in entries}) == len(entries)
    fractions = [event["portion"] for event in entries]
    assert all(a < b for a, b in itertools.pairwise(fractions))
    assert progress.measure("reconstruct", "FORMA_EVENT bake 2 12") is None


def test_detect_geometry_or_appearance_change_without_blender(tmp_path, monkeypatch):
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), (255, 0, 0)).save(buffer, "PNG")
    png = buffer.getvalue()
    (tmp_path / "basecolor.png").write_bytes(png)
    source = geometry.Mesh(V, F, colors=np.tile([1.0, 0, 0], (4, 1)))
    # UV seams may use a different number of indices for exactly the same triangles.
    baked = geometry.Mesh(
        V[F].reshape(-1, 3), np.arange(12).reshape(-1, 3), uv=np.full((12, 2), 0.5), image=png
    )
    monkeypatch.setattr(texture, "read_glb", lambda f: source if f.name == "model.glb" else baked)
    report = texture.verify(tmp_path, 8)
    assert report["vertices"] == 12 and report["mean_color_error"] == 0
    source.colors[:] = 0
    assert texture.verify(tmp_path, 8)["large_color_errors"] == 4
    with pytest.raises(ValueError, match="尺寸"):
        texture.verify(tmp_path, 16)
    baked.points[0, 0] = 0.001
    with pytest.raises(ValueError, match="网格位置"):
        texture.verify(tmp_path, 8)
    baked.uv[0, 1] = -1
    with pytest.raises(ValueError, match="UV"):
        texture.verify(tmp_path, 8)
    (tmp_path / "basecolor.png").write_bytes(b"different")
    with pytest.raises(ValueError, match="PNG"):
        texture.verify(tmp_path, 8)


@pytest.mark.skipif(not workflow.BLENDER.is_file(), reason="optional Blender runtime")
def test_packed_bake_reopens_without_assets_and_preserves_faces(tmp_path):
    old = parent(tmp_path)
    source = old.folder / "model.glb"
    job = Job.refine(old.data, params(source, texture=1024, package=True), root=tmp_path)
    job.execute()
    assert job.data["status"] == "done"
    folder = job.folder
    assert {"textured.glb", "basecolor.png", "model.3mf", "model.stl"} <= set(job.data["files"])
    assert source.read_bytes() == glb()
    ref, atlas = [geometry.read_glb(folder / f) for f in ("model.glb", "textured.glb")]
    assert ref.uv is None and ref.colors is not None and geometry.analyze(ref)["closed"]
    np.testing.assert_array_equal(ref.points[ref.faces], atlas.points[atlas.faces])
    png = (folder / "basecolor.png").read_bytes()
    assert atlas.uv is not None and atlas.colors is None and atlas.image == png
    stats = json.loads((folder / "mesh-report.json").read_text())["result"]["bake"]
    assert stats["resolution"] == 1024 and stats["digest"] == atlas.digest
    assert stats["large_color_errors"] == 0 and stats["mean_color_error"] < 0.01
    # Reopen a single file outside the job directory. The packed image should
    # match the standalone PNG byte for byte, with the original layer intact.
    relocated = tmp_path / "portable.blend"
    shutil.copyfile(folder / "model.blend", relocated)
    (folder / "basecolor.png").unlink()
    check = f"""
import bpy, hashlib
o = bpy.context.active_object
assert o.data.uv_layers.active and o.data.color_attributes.get("Color")
tree = o.active_material.node_tree
tex = tree.nodes.active
assert tex.type == "TEX_IMAGE" and tex.image.packed_file
assert tex.image.filepath_raw == "//basecolor.png"
assert hashlib.sha256(tex.image.packed_file.data).hexdigest() == "{hashlib.sha256(png).hexdigest()}"
assert tuple(tex.image.size) == (1024, 1024)
assert tree.nodes["Principled BSDF"].inputs["Base Color"].links[0].from_node == tex
assert any(node.type == "VERTEX_COLOR" for node in tree.nodes)
"""
    proc = subprocess.run(
        [
            workflow.BLENDER,
            "-b",
            "-t",
            "4",
            "--factory-startup",
            "--disable-autoexec",
            "--python-exit-code",
            "1",
            relocated,
            "--python-expr",
            check,
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=90,
        cwd=tmp_path,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
