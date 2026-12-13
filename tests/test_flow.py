"""Observable stage events, independent review versions and queue control."""

import json
import re
import subprocess
import sys
import time
from concurrent.futures import Future
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

import studio
from pipeline import colab, progress, server, worker, workflow
from pipeline.workflow import Job, Options, read_job
from tests.test_mesh_input import ply
from tests.test_workflow import sample


def api(root):
    app = server.create_app(root)
    app.testing = True
    client = app.test_client()
    token = re.search('name="studio-token" content="([^"]+)"', client.get("/").text)[1]
    client.environ_base["HTTP_X_STUDIO"] = token
    return client


def wait(client, key, until, timeout=6):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        j = client.get("/api/jobs/" + key).json
        if until(j):
            return j
        time.sleep(0.03)
    pytest.fail(f"job still {j}")


def mask(size=(160, 80), value=255):
    out = BytesIO()
    image = Image.new("L", size, value)
    if size[0] > 30 and size[1] > 30:
        image.putpixel((30, 30), 0)
    image.save(out, "PNG")
    out.seek(0)
    return out


def test_progress_is_measured_per_executed_stage_only():
    j = {
        "stages": ["generate", "cutout", "reconstruct", "blender"],
        "status": "queued",
        "stage": "",
        "seconds": {},
    }
    assert progress.summarize(j)["percent"] == 0
    j.update(status="running")
    values = []
    for s, lines in [
        ("generate", ["FORMA_EVENT sd 0 4", "FORMA_EVENT sd 1 4", "FORMA_EVENT sd 4 4"]),
        ("cutout", []),
        (
            "reconstruct",
            [
                "FORMA_EVENT encode 0 16",
                "FORMA_EVENT encode 6 16",
                "FORMA_EVENT encode 16 16",
                "FORMA_EVENT density 0 27",
                "FORMA_EVENT density 2 27",
                "FORMA_EVENT density 27 27",
            ],
        ),
        (
            "blender",
            [
                "FORMA_EVENT mesh 1 12",
                "FORMA_EVENT export 2 12",
                "FORMA_EVENT render 3 12",
                "frame | Sample 1/12",
                "frame | Sample 12/12",
            ],
        ),
    ]:
        j.update(stage=s, activity=None)
        start = progress.summarize(j)
        assert start["indeterminate"] and start["percent"] == len(j["seconds"]) * 25
        values.append(start["percent"])
        for line in lines:
            j.update(activity=progress.measure(s, line))
            p = progress.summarize(j)
            assert not p["indeterminate"]
            assert 0 < p["stage_percent"] < 100
            values.append(p["percent"])
        j["seconds"][s] = 0
    assert values == sorted(values)
    assert progress.summarize(j)["percent"] == 99
    j.update(status="done")
    assert progress.summarize(j)["percent"] == 100
    assert progress.measure("reconstruct", "FORMA_EVENT density 2 27")["current"] == 2


@pytest.mark.parametrize(
    "text",
    [
        "FORMA_EVENT sd 2 1",
        "FORMAs sd 1 6",
        "x FORMA_EVENT sd 2 3",
        "FORMA_EVENT sd 1 0",
        "FORMA_EVENT mesh 2 3",
        "foo | Sample 1/5",
    ],
)
def test_ignore_unrelated_log_output(text):
    assert progress.measure("generate", text) is None


def test_review_is_terminal_until_user_creates_new_version(tmp_path, monkeypatch):
    monkeypatch.setattr(colab, "target", lambda: pytest.fail("review must not send images"))
    monkeypatch.setattr(Job, "run_command", lambda *_: pytest.fail("unexpected worker"))
    web = api(tmp_path)
    result = web.post(
        "/api/jobs",
        data={
            "image": (sample(), "vase.png"),
            "review": "1",
            "reconstruction": "colab",
            "resolution": "192",
        },
    )
    assert result.status_code == 202
    key = result.json["id"]
    j = wait(web, key, lambda x: x["status"] == "review")
    assert j["progress"]["percent"] == 50 and j["mask_ready"]
    assert j["files"] == ["source.png", "cutout.png"] and not j.get("can_cancel")
    assert web.post(f"/api/jobs/{key}/cancel").status_code == 409
    assert web.get(f"/files/{key}/mask.png").data.startswith(b"\x89PNG")
    old = tmp_path / key
    saved = {f.name: f.read_bytes() for f in old.iterdir()}
    with Image.open(old / "mask.png") as matte:
        assert matte.size == (160, 80) and matte.getpixel((30, 30)) == 255
    with Image.open(old / "cutout.png") as cut:
        assert cut.size != (160, 80)
    result = web.post(
        f"/api/jobs/{key}/continue",
        data={"start": "cutout", "mask": (mask(), "alpha.png"), "review": "1", "fill": "65"},
    )
    assert result.status_code == 202
    edited = wait(web, result.json["id"], lambda x: x["status"] == "review")
    assert edited["parent"] == key and edited["mask"] == "manual"
    assert edited["fill"] == 65 and edited["reused"] == ["source"]
    assert edited["options"]["reconstruction"] == "local" and edited["options"]["resolution"] == 192
    assert edited["progress"]["completed"] == 1 and edited["progress"]["total"] == 3
    with Image.open(tmp_path / edited["id"] / "mask.png") as matte:
        assert matte.getpixel((30, 30)) == 0
        assert matte.getpixel((5, 6)) == 0
        assert matte.getpixel((6, 13)) == 64
    assert not (tmp_path / edited["id"] / ".edit.png").exists()
    assert web.get(f"/files/{edited['id']}/.edit.png").status_code == 404
    assert saved == {f.name: f.read_bytes() for f in old.iterdir()}


@pytest.mark.parametrize(
    "mask_input", [lambda: BytesIO(b"invalid"), lambda: mask((10, 10)), lambda: mask(value=0)]
)
def test_invalid_mask_does_not_publish_a_new_job(tmp_path, mask_input):
    prev = read_job(Job(Options(review=True), sample(), root=tmp_path).execute())
    web = api(tmp_path)
    url = f"/api/jobs/{prev['id']}/continue"
    resp = web.post(url, data={"start": "cutout", "mask": (mask_input(), "mask.png")})
    assert resp.status_code == 400
    assert len(list(tmp_path.iterdir())) == 1


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"start": "generate"},
        {"start": "../blender"},
        {"start": "cutout", "fill": "8"},
        {"start": "cutout", "mode": "image"},
        {"start": "cutout", "fill": "not-a-number"},
        {"start": "reconstruct", "mode": "quick"},
        {"start": "reconstruct", "review": "1"},
        {"start": "blender", "mode": "tripo"},
        {"start": "blender", "reconstruction": "colab"},
        {"start": "blender", "mode": "mesh"},
        {"start": "reconstruct", "input": "../not-allowed"},
        {"start": "reconstruct", "resolution": "4096"},
        {"start": "reconstruct", "fill": "70"},
    ],
)
def test_invalid_resume_options(tmp_path, data, monkeypatch):
    monkeypatch.setattr(colab, "target", lambda: pytest.fail("remote preflight"))
    j = read_job(Job(Options(review=True), sample(), root=tmp_path).execute())
    web = api(tmp_path)
    url = f"/api/jobs/{j['id']}/continue"
    assert web.post(url, data=data).status_code == 400
    assert len(list(tmp_path.iterdir())) == 1


def test_queued_cancel_immediately_releases_one_slot(tmp_path, monkeypatch):
    monkeypatch.setattr(server.ThreadPoolExecutor, "submit", lambda *_: Future())
    web = api(tmp_path)

    def submit():
        return web.post("/api/jobs", data={"prompt": "vase"})

    jobs = [submit().json for _ in range(5)]
    assert [j["ahead"] for j in jobs] == list(range(5))
    assert submit().status_code == 429
    key = jobs[2]["id"]
    url = f"/api/jobs/{key}"
    assert web.post(url + "/cancel", headers={"X-Studio": "bad"}).status_code == 403
    assert web.post(url + "/continue", data={"start": "cutout"}).status_code == 429
    response = web.post(url + "/cancel")
    assert response.status_code == 202 and response.json["status"] == "cancelled"
    assert web.post(url + "/cancel").status_code == 409
    assert web.get("/api/jobs/" + jobs[3]["id"]).json["ahead"] == 2
    assert submit().status_code == 202
    assert submit().status_code == 429


def test_running_cancel_reaps_subprocess_then_advances_queue(tmp_path, monkeypatch):
    def slow(self, stage):
        if stage == "generate":
            self.run_command(
                [
                    sys.executable,
                    "-u",
                    "-c",
                    (
                        "import os,time,pathlib,sys;pathlib.Path(sys.argv[1]).write_text(str(os.getpid()));"
                        "print('FORMA_EVENT sd 2 6');time.sleep(10)"
                    ),
                    str(self.folder / "child.pid"),
                ]
            )
        else:
            original(self, stage)

    original = Job.perform
    monkeypatch.setattr(Job, "perform", slow)
    web = api(tmp_path)
    key = web.post("/api/jobs", data={"prompt": "vase"}).json["id"]
    url = f"/api/jobs/{key}"
    try:
        running = wait(web, key, lambda j: j.get("activity") and j["activity"].get("current") == 2)
        assert running["can_cancel"] and 0 < running["progress"]["percent"] < 25
        child = int((tmp_path / key / "child.pid").read_text())
        assert Path(f"/proc/{child}").is_dir()
        assert web.post(url + "/continue", data={"start": "cutout"}).status_code == 400
        second = web.post("/api/jobs", data={"image": (sample(), "vase.png"), "review": "1"}).json
        assert second["status"] == "queued" and second["ahead"] == 1
        assert web.post(url + "/cancel").status_code == 202
        ended = wait(web, key, lambda j: j["status"] == "cancelled")
        assert not ended.get("can_cancel")
        assert not Path(f"/proc/{child}").exists()
        assert ended["files"] == []
        assert wait(web, second["id"], lambda j: j["status"] == "review")["mask_ready"]
    finally:
        web.post(url + "/cancel")


def test_lost_worker_only_resumes_published_steps(tmp_path):
    prev = Job(Options(review=True), sample(), root=tmp_path)
    prev.execute()
    (prev.folder / "raw.ply").write_bytes(ply())
    prev.persist(owner_pid=9999999999, status="running", stage="blender")
    j = read_job(prev.folder)
    assert j["status"] == "failed"
    with pytest.raises(ValueError, match="raw.ply"):
        Job.resume(j, "blender", root=tmp_path)
    prev.persist(status="failed", files=prev.media())
    (prev.folder / "raw.ply").write_bytes(b"ply\npartial")
    with pytest.raises(ValueError, match="PLY"):
        Job.resume(read_job(prev.folder), "blender", root=tmp_path)
    assert len(list(tmp_path.iterdir())) == 1
    restarted = Job.resume(j, "reconstruct", root=tmp_path, resolution=96)
    assert restarted.data["stages"] == ["reconstruct", "blender"]
    assert restarted.data["options"]["resolution"] == 96
    assert restarted.data["files"] == ["source.png", "cutout.png"]
    assert not (restarted.folder / "raw.ply").exists()


def test_reexport_is_local_even_when_parent_was_remote(tmp_path, monkeypatch):
    prev = Job(Options(review=True), sample(), root=tmp_path)
    prev.execute()
    (prev.folder / "raw.ply").write_bytes(ply())
    prev.data["options"].update(provider="colab", reconstruction="colab", review=False)
    prev.persist(files=prev.media(), status="failed", stage="blender")
    parent = read_job(prev.folder)
    monkeypatch.setattr(colab, "target", lambda: pytest.fail("unrequested remote job"))
    new = Job.resume(parent, "blender", root=tmp_path)
    assert new.data["stages"] == ["blender"] and new.data["reused"] == [
        "source",
        "cutout",
        "reconstruct",
    ]
    assert new.data["options"]["provider"] == new.data["options"]["reconstruction"] == "local"
    assert new.data["mask_ready"] and new.data["progress"]["total"] == 1
    for name in ("mask.png", *parent["files"]):
        original = prev.folder / name
        copy = new.folder / name
        assert original.read_bytes() == copy.read_bytes() and not copy.samefile(original)
    assert new.data["mesh"]["vertices"] == 3


def test_cloud_cancel_stops_polling_without_an_interrupt(tmp_path, monkeypatch):
    monkeypatch.setattr(colab, "target", lambda: "isolated")
    job = Job(Options(prompt="vase", mode="image", provider="colab"), root=tmp_path)

    def generate(recipe, output, target, report):
        report(colab_phase="Colab 正在生图", h3_job_id="already-submitted")
        job.cancel_event.set()
        report()
        pytest.fail("worker ignored cancellation")

    monkeypatch.setattr(colab, "generate", generate)
    final = read_job(job.execute())
    assert final["status"] == "cancelled" and final["h3_job_id"] == "already-submitted"
    assert "云端" in final["notice"] and final["files"] == []


def test_worker_timeout_reaps_child_and_logs_errors(tmp_path):
    log = tmp_path / "run.log"
    with pytest.raises(subprocess.TimeoutExpired):
        worker.run(
            [sys.executable, "-c", "import time; time.sleep(5)"],
            "generate",
            log,
            0.08,
            lambda _: None,
            lambda: None,
        )
    with pytest.raises(RuntimeError, match="bad mesh"):
        worker.run(
            [sys.executable, "-c", "raise ValueError('bad mesh')"],
            "blender",
            log,
            5,
            lambda _: None,
            lambda: None,
        )


def test_cli_review_and_new_version(tmp_path, monkeypatch):
    monkeypatch.setattr(workflow, "RUNS", tmp_path / "runs")
    path = tmp_path / "input.png"
    path.write_bytes(sample().getvalue())
    monkeypatch.setattr(
        sys, "argv", ["studio", "run", "--image", str(path), "--review", "--resolution", "192"]
    )
    assert studio.main() == 0
    (original,) = workflow.RUNS.iterdir()
    prior = json.loads((original / "job.json").read_text())
    assert prior["status"] == "review"
    monkeypatch.setattr(
        sys, "argv", ["studio", "run", "--from-job", original.name, "--start", "cutout", "--review"]
    )
    assert studio.main() == 0
    (new,) = [p for p in workflow.RUNS.iterdir() if p != original]
    assert (
        read_job(new)["parent"] == original.name and read_job(new)["options"]["resolution"] == 192
    )
    assert read_job(original) == prior


def test_reexport_does_not_need_optional_images(tmp_path):
    old = Job(Options(review=True), sample(), root=tmp_path)
    old.execute()
    (old.folder / "raw.ply").write_bytes(ply(alpha=True))
    old.persist(status="done", files=old.media())
    for name in ("source.png", "cutout.png", "mask.png"):
        (old.folder / name).write_bytes(b"damaged")
    prev = read_job(old.folder)
    new = Job.resume(prev, "blender", root=tmp_path)
    assert new.data["files"] == ["raw.ply"]
    assert not new.data["mask_ready"]
    with pytest.raises(ValueError, match="图片不完整"):
        Job.resume(prev, "cutout", root=tmp_path)
    with pytest.raises(ValueError, match="图片不完整"):
        Job.resume(prev, "reconstruct", root=tmp_path)
