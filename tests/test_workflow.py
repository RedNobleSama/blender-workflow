"""Exercise the real preprocessing, job store and HTTP routes without loading weights."""

import re
import subprocess
from concurrent.futures import Future
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from PIL import Image

from pipeline import prepare, server, workflow
from pipeline.workflow import Job, Options, read_job


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(workflow, "RUNS", tmp_path)
    monkeypatch.setattr(prepare, "TRANSLATOR", tmp_path / "absent")
    monkeypatch.setattr(prepare, "session", lambda _: pytest.fail("unexpected ONNX session"))
    monkeypatch.setattr(Job, "run_command", lambda *_: pytest.fail("unexpected subprocess"))


def sample():
    """An off-centre subject with a soft edge on a transparent background."""
    image = Image.new("RGBA", (160, 80))
    image.paste((10, 70, 110, 255), (7, 13, 71, 53))
    image.putpixel((6, 13), (10, 70, 110, 64))
    stream = BytesIO()
    image.save(stream, "PNG")
    stream.seek(0)
    return stream


def test_english_passthrough():
    assert prepare.english("  matte blue vase, 3D  ") == "matte blue vase, 3D"


def test_alpha_cutout_preserves_shape_and_centres(tmp_path):
    source, cut = tmp_path / "input.png", tmp_path / "cut.png"
    prepare.save_input(sample(), source)
    assert prepare.cutout(source, cut) == "alpha"
    with Image.open(cut) as image:
        assert image.mode == "RGBA" and image.width == image.height
        alpha = image.getchannel("A")
        left, top, right, bottom = alpha.point(lambda v: 255 if v > 100 else 0).getbbox()
        assert (right - left, bottom - top) == (64, 40)
        assert abs(left + right - image.width) <= 1 and left > 0
        assert abs(top + bottom - image.height) <= 1 and top > 0
        assert image.getpixel((left - 1, top)) == (10, 70, 110, 64)


@pytest.mark.parametrize("size", [0, 5])
def test_cutout_rejects_empty_or_tiny_subject(tmp_path, size):
    img = Image.new("RGBA", (64, 64))
    if size:
        img.paste("red", (0, 0, size, size))
    img.save(tmp_path / "input.png")
    with pytest.raises(ValueError):
        prepare.cutout(tmp_path / "input.png", tmp_path / "cut.png")
    assert not (tmp_path / "cut.png").exists()


def test_invalid_upload_leaves_no_job(tmp_path):
    small = BytesIO()
    Image.new("RGB", (31, 32)).save(small, "PNG")
    for source in [small, BytesIO(b"not an image")]:
        with pytest.raises(ValueError):
            Job(Options(), source)
    assert not list(tmp_path.iterdir())


def test_opaque_input_accepts_only_a_distinct_mask(tmp_path, monkeypatch):
    source, cut = tmp_path / "input.png", tmp_path / "cut.png"
    Image.open(sample()).convert("RGB").save(source)
    net = Mock()
    net.get_inputs.return_value = [SimpleNamespace(name="rgb")]
    net.get_outputs.return_value = [SimpleNamespace(name="mask")]
    monkeypatch.setattr(prepare, "session", lambda _: net)
    mask = np.zeros((1, 1, 80, 160), dtype=np.float32)
    net.run.return_value = [mask]
    with pytest.raises(ValueError):
        prepare.cutout(source, cut)
    mask[0, 0, 13:53, 7:71] = 1
    assert prepare.cutout(source, cut) == "IS-Net"
    assert net.run.call_args.args[1]["rgb"].shape == (1, 3, 1024, 1024)
    with Image.open(cut) as image:
        assert image.getchannel("A").getextrema() == (0, 255)


@pytest.mark.parametrize(
    "params,upload",
    [
        ({"prompt": "  "}, False),
        ({"prompt": "vase"}, True),
        ({"mode": "image"}, True),
        ({"mode": "unknown"}, True),
        ({"prompt": "a" * 401}, False),
        ({"negative": "a" * 401}, True),
        ({"seed": -1}, True),
        ({"seed": 2**32}, True),
        ({"steps": 0}, True),
        ({"steps": 21}, True),
        ({"resolution": 999}, True),
    ],
)
def test_bad_options_rejected_before_creating_folder(tmp_path, params, upload):
    with pytest.raises(ValueError):
        Job(Options(**params), sample() if upload else None)
    assert not list(tmp_path.iterdir())


def test_prompt_to_blender_persists_all_stages(monkeypatch):
    job = Job(Options(prompt="  vase  ", seed=0, steps=1, resolution=192))
    assert read_job(job.folder)["status"] == "queued"
    commands = []

    def simulate(args):
        state = read_job(job.folder)
        assert state["status"] == "running"
        commands.append(args[0])
        if state["stage"] == "generate":
            assert args[args.index("--seed") + 1] == "0"
            prepare.save_input(sample(), job.source)
        elif state["stage"] == "reconstruct":
            assert args[args.index("--input") + 1] == job.folder / "cutout.png"
            assert args[args.index("--resolution") + 1] == "192"
            (job.folder / "raw.ply").write_bytes(b"ply")
        else:
            assert args[args.index("--input") + 1] == job.folder / "raw.ply"
            for name in ("model.blend", "model.glb", "preview.png"):
                (job.folder / name).write_bytes(b"export")
            (job.folder / "stats.json").write_text('{"faces": 42}')

    monkeypatch.setattr(job, "run_command", simulate)
    final = read_job(job.execute())
    assert commands == [workflow.SD, workflow.TRIPO, workflow.BLENDER]
    assert final["status"] == "done" and final["elapsed"] >= 0
    assert (
        final["stages"]
        == list(final["seconds"])
        == ["generate", "cutout", "reconstruct", "blender"]
    )
    assert final["sd_prompt"] == f"vase, {prepare.STYLE}"
    assert final["mask"] == "alpha" and final["stats"]["faces"] == 42
    assert set(final["files"]) == set(workflow.MEDIA)
    assert not (job.folder / ".job.tmp").exists()


@pytest.mark.parametrize(
    "error", [RuntimeError("bad mesh"), subprocess.TimeoutExpired("blender", 1800)]
)
def test_failure_preserves_prior_outputs(monkeypatch, error):
    job = Job(Options(mode="quick"), sample())
    monkeypatch.setattr(job, "run_command", Mock(side_effect=error))
    with pytest.raises(type(error)):
        job.execute()
    state = read_job(job.folder)
    assert state["status"] == "failed" and state["stage"] == "blender"
    assert state["stages"] == ["source", "cutout", "blender"]
    assert state["files"] == ["source.png", "cutout.png"]
    assert state["error"] and state["error"] in job.log.read_text()
    assert state["elapsed"] >= 0


@pytest.fixture
def api(tmp_path, monkeypatch):
    # Leave submitted jobs queued so tests control completion and never start a CPU worker.
    pool = Mock()
    pool.submit.side_effect = lambda task: Future()
    monkeypatch.setattr(server, "ThreadPoolExecutor", lambda **kwargs: pool)
    monkeypatch.setattr(server, "installed", lambda: {"Blender": False})
    app = server.create_app(runs=tmp_path)
    app.testing = True
    client = app.test_client()
    home = client.get("/")
    assert home.status_code == 200
    token = re.search(r'name="studio-token"\s+content="([^"]+)"', home.text).group(1)
    return client, {"X-Studio": token}


def test_create_and_reuse_reference_without_overwriting(api, tmp_path):
    client, headers = api
    data = {"image": (sample(), "../vase.png"), "mode": "quick"}
    posted = client.post("/api/jobs", headers=headers, data=data)
    assert posted.status_code == 202 and posted.json["title"] == "vase.png"
    key = posted.json["id"]
    reused = client.post("/api/jobs", headers=headers, data={"parent": key, "mode": "tripo"})
    assert reused.status_code == 202 and reused.json["parent"] == key
    assert reused.json["stages"] == ["source", "cutout", "reconstruct", "blender"]
    copy = reused.json["id"]
    assert copy != key
    assert (tmp_path / copy / "source.png").read_bytes() == (
        tmp_path / key / "source.png"
    ).read_bytes()
    assert client.get(f"/api/jobs/{key}").json == posted.json
    assert {job["id"] for job in client.get("/api/jobs").json["jobs"]} == {key, copy}
    response = client.get(f"/files/{key}/source.png?save=1")
    assert response.data.startswith(b"\x89PNG")
    assert response.headers["Content-Disposition"].startswith("attachment")


def test_reject_unauthorized_or_unpublished_content(api, tmp_path):
    client, headers = api
    assert client.post("/api/jobs", data={"prompt": "lamp"}).status_code == 403
    assert client.get("/api/jobs", headers={"Host": "external.invalid"}).status_code == 400
    assert client.get("/api/jobs/invalid").status_code == 404
    assert not list(tmp_path.iterdir())
    response = client.post("/api/jobs", headers=headers, data={"prompt": "lamp", "mode": "image"})
    assert response.status_code == 202 and response.json["stages"] == ["generate"]
    key = response.json["id"]
    (tmp_path / key / "private.txt").write_text("internal")
    assert client.get(f"/files/{key}/private.txt").status_code == 404
    assert client.post("/api/jobs", headers=headers, data={"parent": key}).status_code == 400
    assert client.post(f"/api/jobs/{key}/open", headers=headers).status_code == 400


def test_bad_requests_do_not_consume_queue_slots(api):
    client, headers = api
    for _ in range(6):
        invalid = client.post("/api/jobs", headers=headers, data={"steps": "bad"})
        assert invalid.status_code == 400 and invalid.json["error"]
    for _ in range(5):
        assert client.post("/api/jobs", headers=headers, data={"prompt": "lamp"}).status_code == 202
    assert client.post("/api/jobs", headers=headers, data={"prompt": "lamp"}).status_code == 429


def test_open_requires_desktop_and_uses_generated_blend(api, monkeypatch):
    client, headers = api
    job = Job(Options(), sample())
    blend = job.folder / "model.blend"
    blend.write_bytes(b"export")
    job.persist(status="done", files=[blend.name])
    url = f"/api/jobs/{job.folder.name}/open"
    launch = Mock()
    monkeypatch.setattr(server.subprocess, "Popen", launch)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("DISPLAY", raising=False)
    assert client.post(url, headers=headers).status_code == 409
    launch.assert_not_called()
    monkeypatch.setenv("DISPLAY", ":0")
    assert client.post(url, headers=headers).json == {"ok": True}
    launch.assert_called_once()
    assert launch.call_args.args[0] == [workflow.BLENDER, "--disable-autoexec", blend]
