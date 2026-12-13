"""Three orthographic silhouettes, checked on CPU before creating a job."""

import base64
import os
import sys
import zipfile
from io import BytesIO

import numpy as np
import pytest
from PIL import Image, PngImagePlugin

import studio
from pipeline import archives, colab, geometry, hull, progress, worker, workflow
from pipeline.workflow import Job, Options, read_job
from tests.test_flow import api, wait
from tests.test_mesh_input import ply


def png(image, **kwargs):
    stream = BytesIO()
    image.save(stream, "PNG", **kwargs)
    stream.seek(0)
    return stream


def images(**changes):
    return {v: png(changes.get(v, hull.example(v))) for v in hull.NAMES}


def form(**changes):
    return {name: (f, name + ".png") for name, f in images(**changes).items()}


def silhouette(mask):
    # As in hull.prepare, the 2-D arrays use positive world axes.
    rgb = Image.new("RGBA", mask.T.shape[::-1], "lightblue")
    rgb.putalpha(Image.fromarray(mask.T[::-1].astype("uint8") * 255))
    margin = Image.new("RGBA", (rgb.width + 10, rgb.height + 12))
    margin.paste(rgb, (3, 4))
    return margin


def diagonal():
    axis = np.arange(96) < 48
    return axis[:, None] == axis[None, :]


@pytest.mark.parametrize(
    "resolution, grid", [(96, [96, 67, 77]), (128, [128, 90, 102]), (192, [192, 134, 154])]
)
def test_three_axes_and_notch(resolution, grid):
    views, report = hull.prepare(images(), resolution)
    assert report == {"grid": grid, "coverage": [1] * 3, "correction": 0}
    for pixels, (a, b) in zip(views, hull.AXES, strict=True):
        assert pixels.shape == (grid[a] + 4, grid[b] + 4, 4)
        assert not np.any(pixels[[0, 1, -2, -1]])
        assert not np.any(pixels[:, [0, 1, -2, -1]])
    front, right, top = [x[2:-2, 2:-2, 3] > 127 for x in views]
    assert front[0, -1] and not front[-1, -1] and front[-1, 0]
    assert right[-1, -1] and not right[0, -1] and right[0, 0]
    assert top[0, -1] and not top[0, 0] and top[-1, 0]
    assert not top[round(grid[0] * 169 / 240), round(grid[1] * 76 / 168)]


def test_unequal_padding_and_pixel_sizes_do_not_change_extents():
    im = hull.example("right")
    doubled = im.resize((im.width * 2, im.height * 2), Image.Resampling.NEAREST)
    offset = Image.new("RGBA", (710, 484))
    offset.paste(doubled, (90, 2))
    _, report = hull.prepare(images(right=offset), 128)
    assert report == hull.prepare(images(), 128)[1]


@pytest.mark.parametrize("view,label", list(zip(hull.NAMES, hull.LABELS, strict=True)))
def test_ratio_error_suggests_correct_turn(view, label):
    broken = images(**{view: hull.example(view).transpose(Image.Transpose.ROTATE_90)})
    with pytest.raises(ValueError, match=f"{label}图旋转 90"):
        hull.prepare(broken, 128)


def test_canvas_overlays_show_only_unsupported_foreground():
    wrong = images(right=hull.example("right").transpose(Image.Transpose.ROTATE_180))
    _, report = hull.prepare(wrong, 128, preview=True)
    assert report["overlays"][:2] == [None, None]
    assert 0.88 < report["coverage"][2] < 0.90
    assert "blocked" not in report
    overlay = Image.open(BytesIO(base64.b64decode(report["overlays"][2])))
    assert overlay.size == hull.example("top").size
    # Rotating the right view puts the floating lip at +Y, shown at the top.
    assert overlay.getpixel((135, 30))[3] > 200
    assert overlay.getpixel((135, 178))[3] == 0
    assert overlay.getpixel((85, 30))[3] == 0
    assert overlay.getpixel((25, 178))[3] == 0
    assert "overlays" not in hull.prepare(wrong, 128)[1]


def test_incompatible_views_are_inspectable_but_never_saved(tmp_path):
    diag = diagonal()
    trio = {
        "front": silhouette(np.ones_like(diag)),
        "right": silhouette(diag),
        "top": silhouette(diag),
    }
    client = api(tmp_path)
    check = client.post("/api/views/check", data=form(**trio))
    assert check.status_code == 200
    assert check.json["coverage"] == [0.5, 1, 1]
    assert "正面" in check.json["blocked"]
    assert check.json["overlays"][0]
    failed = client.post("/api/views", data=form(**trio))
    assert failed.status_code == 400 and "50.0%" in failed.json["error"]
    assert not list(tmp_path.iterdir())


def test_incompatible_empty_and_complex():
    diag = diagonal()
    with pytest.raises(ValueError, match="没有共同体积"):
        hull.prepare(
            images(front=silhouette(diag), right=silhouette(diag), top=silhouette(~diag)), 96
        )
    stripe = np.arange(192) % 2 == 0
    stripe[-1] = True
    dots = silhouette(stripe[:, None] & stripe[None, :])
    with pytest.raises(ValueError, match="复杂"):
        hull.prepare(images(front=dots, right=dots, top=dots), 192)
    pole = silhouette(np.ones((8, 192), bool))
    square = silhouette(np.ones((8, 8), bool))
    with pytest.raises(ValueError, match="过薄"):
        hull.prepare(images(front=pole, right=pole, top=square), 96)


@pytest.mark.parametrize(
    "option",
    [
        {"provider": "colab"},
        {"reconstruction": "colab"},
        {"resolution": 256},
        {"resolution": True},
        {"seed": 33},
        {"prompt": "example"},
        {"candidates": 2},
        {"review": True},
        {"steps": 10},
    ],
)
def test_no_implicit_remote_or_generation(tmp_path, option):
    with pytest.raises(ValueError):
        Job(Options(mode="hull", **option), images(), root=tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "invalid",
    [
        "damaged",
        "animated",
        "opaque",
        "empty",
        "huge",
        "small",
        "oversize",
        "missing",
        "extra",
        "stream",
    ],
)
def test_bad_images_are_rejected_before_enqueue(invalid, tmp_path):
    data = images()
    if invalid == "damaged":
        data["front"] = BytesIO(b"not a PNG")
    if invalid == "animated":
        data["front"] = png(
            hull.example("front"), save_all=True, append_images=[hull.example("top")]
        )
    if invalid == "opaque":
        data["front"] = png(hull.example("front").convert("RGB"))
    if invalid == "empty":
        data["front"] = png(Image.new("RGBA", (98, 34)))
    if invalid == "huge":
        data["front"] = png(Image.new("RGBA", (1025, 10)))
    if invalid == "small":
        data["front"] = png(silhouette(np.ones((90, 7), bool)))
    if invalid == "oversize":
        data["front"] = BytesIO(bytes(6 * 1024**2 + 1))
    if invalid == "missing":
        data.pop("right")
    if invalid == "extra":
        data["left"] = data["right"]
    if invalid == "stream":
        data["front"] = "path"
    with pytest.raises(ValueError):
        Job(Options(mode="hull"), data, root=tmp_path)
    assert not list(tmp_path.iterdir())


def test_only_clean_masks_are_archived(tmp_path):
    root = tmp_path / "runs"
    data = images()
    im = hull.example("top")
    im.putpixel((0, 0), (1, 2, 3, 0))
    private = PngImagePlugin.PngInfo()
    private.add_text("hidden", "private")
    data["top"] = png(im, pnginfo=private)
    job = Job(Options(mode="hull"), data, root=root)
    assert job.data["files"] == list(hull.FILES)
    top = Image.open(job.folder / "top.png")
    assert top.getpixel((0, 0)) == (0, 0, 0, 0) and not top.info
    job.mark_cancelled()
    assert job.data["stages"] == ["hull", "blender"]
    assert job.data["reused"] == ["views"]
    buf = BytesIO()
    archives.write(root, buf)
    dest = tmp_path / "copy"
    assert archives.restore(buf, dest)["jobs"] == 1
    replay = dest / job.folder.name
    for file in hull.FILES:
        assert (replay / file).read_bytes() == (job.folder / file).read_bytes()
    assert read_job(replay)["hull"] == job.data["hull"]
    job.persist(files=["source.png", "top.png"])
    with pytest.raises(ValueError, match="三视图"):
        archives.write(root, BytesIO())


def test_api_private_preview_and_revalidation(tmp_path, monkeypatch):
    monkeypatch.setattr(colab, "target", lambda: pytest.fail("local only"))
    client = api(tmp_path)
    for view in hull.NAMES:
        resp = client.get("/api/views/example/" + view)
        assert resp.status_code == 200 and resp.mimetype == "image/png"
        assert Image.open(BytesIO(resp.data)).mode == "RGBA"
    assert client.get("/api/views/example/back").status_code == 404
    assert client.post("/api/views/check", data=form(), headers={"X-Studio": ""}).status_code == 403
    assert client.post("/api/views", data=form(), headers={"X-Studio": ""}).status_code == 403
    assert client.post("/api/jobs", data={"mode": "hull"}).status_code == 400
    report = client.post("/api/views/check", data=form())
    assert report.status_code == 200 and report.json["coverage"] == [1, 1, 1]
    assert report.json["overlays"] == [None, None, None]
    for mode in ("check", "submit"):
        path = "/api/views" + ("/check" if mode == "check" else "")
        for extra in (
            {"resolution": "256"},
            {"resolution": "not a number"},
            {"resolution": ["128", "96"]},
            {"provider": "colab"},
            {"name": ["a", "b"]},
            {"top": [form()["top"], form()["top"]]},
        ):
            assert client.post(path, data={**form(), **extra}).status_code == 400
        assert client.post(path + "?engine=sd", data=form()).status_code == 400
        assert (
            client.post(
                path, data=form(top=hull.example("top").rotate(90, expand=True))
            ).status_code
            == 400
        )
    assert client.post("/api/views", data={**form(), "name": "A\nB"}).status_code == 400
    assert client.post("/api/views", data={**form(), "name": "n" * 81}).status_code == 400
    assert client.post("/api/views", data={**form(), "parent": "bad"}).status_code == 404
    assert not list(tmp_path.iterdir())


def test_queue_and_reuse_checked_ply(tmp_path, monkeypatch):
    def fake(self, args, timeout=1800):
        assert self.data["stage"] == "hull"
        assert args[1] == "pipeline/carve.py"
        (self.folder / ".hull.ply").write_bytes(ply())

    monkeypatch.setattr(workflow, "TRIPO", workflow.ROOT / "studio.py")
    monkeypatch.setattr(Job, "run_command", fake)
    monkeypatch.setattr(colab, "target", lambda: pytest.fail("local only"))
    original = Job.perform

    def perform(self, stage):
        if stage == "blender":
            (self.folder / "model.blend").write_bytes(b"test")
            (self.folder / "model.glb").write_bytes(b"test")
            return
        return original(self, stage)

    monkeypatch.setattr(Job, "perform", perform)
    client = api(tmp_path)
    parent = ""
    for size in (128, 96):
        r = client.post(
            "/api/views",
            data={**form(), "name": "  三视图  ", "resolution": str(size), "parent": parent},
        )
        assert r.status_code == 202, r.json
        j = wait(client, r.json["id"], lambda state: state["status"] == "done")
        assert j["title"] == "三视图" and j["parent"] == parent and max(j["hull"]["grid"]) == size
        assert "overlays" not in j["hull"]
        assert j["progress"]["percent"] == 100
        assert j["mesh"]["resolution"] == size
        parent = j["id"]
        file_url = "/files/" + parent + "/"
        assert client.get(file_url + ".hull.ply").status_code == 404
        assert client.get(file_url + "raw.ply").data == ply()
        assert client.get(file_url + "right.png").status_code == 200
        with zipfile.ZipFile(BytesIO(client.get(file_url + "design.zip").data)) as pkg:
            assert not set(hull.FILES).intersection(pkg.namelist())
        assert not (tmp_path / parent / ".hull.ply").exists()
    redo = Job.resume(j, "blender", root=tmp_path)
    assert redo.data["options"]["mode"] == "hull" and redo.data["stages"] == ["blender"]
    assert redo.data["reused"] == ["views", "hull"]
    for name in (*hull.FILES, "raw.ply"):
        assert (redo.folder / name).read_bytes() == (tmp_path / parent / name).read_bytes()
    assert client.post("/api/views", data={**form(), "parent": redo.data["id"]}).status_code == 400
    (tmp_path / parent / "right.png").unlink()
    (tmp_path / parent / "right.png").symlink_to(tmp_path / parent / "source.png")
    partial = Job.resume(j, "blender", root=tmp_path)
    assert partial.data["options"]["mode"] == "mesh" and "hull" not in partial.data
    assert (partial.folder / "raw.ply").read_bytes() == ply()
    assert not (partial.folder / "right.png").exists()


@pytest.mark.parametrize("reason", ["invalid", "cancel", "missing"])
def test_cancel_or_failure_cannot_publish_bad_ply(tmp_path, monkeypatch, reason):
    job = Job(Options(mode="hull"), images(), root=tmp_path)
    monkeypatch.setattr(
        workflow,
        "TRIPO",
        workflow.ROOT / "studio.py" if reason != "missing" else tmp_path / "missing",
    )

    def simulate(*args):
        (job.folder / ".hull.ply").write_bytes(b"bad")
        if reason == "cancel":
            raise worker.StopRequested

    monkeypatch.setattr(job, "run_command", simulate)
    if reason == "cancel":
        job.execute()
        assert job.data["status"] == "cancelled"
    else:
        with pytest.raises((ValueError, RuntimeError)):
            job.execute()
        assert job.data["status"] == "failed"
    assert job.data["files"] == list(hull.FILES)
    assert not (job.folder / "raw.ply").exists()
    assert not (job.folder / ".hull.ply").exists()


def test_hull_progress_is_observed_not_timed():
    events = [progress.measure("hull", f"FORMA_EVENT hull {n} 8") for n in range(1, 9)]
    assert [e["current"] for e in events] == list(range(1, 9))
    assert events[0]["label"] == "计算正面轮廓" and events[-1]["label"] == "检查网格"
    fractions = [e["portion"] for e in events]
    assert fractions == sorted(set(fractions)) and 0 < fractions[-1] < 1
    assert not progress.measure("hull", "FORMA_EVENT hull 9 8")
    assert not progress.measure("hull", "FORMA_EVENT hull 1 4")
    assert not progress.measure("generate", "FORMA_EVENT hull 1 8")


def test_cli_check_uses_three_masks_without_job(tmp_path, monkeypatch, capsys):
    root = tmp_path / "jobs"
    root.mkdir()
    files = []
    for name in hull.NAMES:
        path = tmp_path / (name + ".png")
        hull.example(name).save(path)
        files.append(str(path))
    monkeypatch.setattr(sys, "argv", ["studio", "views", *files, "--check", "--library", str(root)])
    assert studio.main() == 0
    assert "128 × 90 × 102" in capsys.readouterr().out
    assert not list(root.iterdir())
    (tmp_path / "top.png").write_bytes(b"bad image")
    assert studio.main() == 1
    assert "三视图处理失败" in capsys.readouterr().err
    assert not list(root.iterdir())


def test_doctor_views_subset(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["studio", "doctor", "--views"])
    status = {"Blender": True, "IS-Net": True, "三视图": True, "TripoSR": False}
    monkeypatch.setattr(studio, "installed", lambda: status)
    assert studio.main() == 0
    report = capsys.readouterr().out
    assert "三视图" in report and "TripoSR" not in report
    status["三视图"] = False
    assert studio.main() == 1


@pytest.mark.skipif(
    os.getenv("FORMA_TEST_TRIPOSR") != "1" and os.getenv("FORMA_TEST_VIEWS") != "1",
    reason="optional local 3D and Blender runtimes",
)
def test_real_three_view_reconstruction_and_blender(tmp_path):
    job = Job(Options(mode="hull", resolution=96), images(), root=tmp_path)
    job.execute()
    assert job.data["status"] == "done"
    assert set(job.data["seconds"]) == {"hull", "blender"}
    mesh = geometry.read_glb(job.folder / "model.glb")
    report = geometry.analyze(mesh)
    assert report["closed"] and len(report["parts"]) == 1 and report["colors"]
    # One closed orientable surface with one through-hole (Euler characteristic 0).
    assert 2 * report["vertices"] - report["triangles"] == 0
    assert report["dimensions"] == pytest.approx([2.0, 1.4, 1.6], abs=0.03)
    assert (job.folder / "model.blend").stat().st_size > 1024
    assert Image.open(job.folder / "preview.png").size[0] >= 512
    assert "FORMA_EVENT hull 8 8" in job.log.read_text()
    assert not (job.folder / ".hull.ply").exists()
