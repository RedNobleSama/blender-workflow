"""Recover only the confirmed job, never submit the prompt or upload its input again."""

import io
import json
import os
import ssl
import subprocess
import sys
import threading
import uuid
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.error import URLError

import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo

import studio
from pipeline import archives, colab, recovery
from pipeline.workflow import Job, Options, read_job
from tests.test_flow import api, wait
from tests.test_workflow import sample

URL = "https://original.invalid"
MARKER = str(uuid.uuid4())


def image_fixture(root, monkeypatch, *, count=1, mode="image"):
    """An original submission with a valid id, followed by an interrupted sync."""
    config = SimpleNamespace(OUTPUTS_DIR=root, load_config=Mock(return_value={"colab_url": URL}))
    jobs = Mock()
    monkeypatch.setattr(colab, "_h3", lambda: (config, jobs, None))
    monkeypatch.setattr(colab, "POLL_SECONDS", 0)
    monkeypatch.setattr(colab, "TIMEOUT", 1)
    job = Job(
        Options(prompt="fox", mode=mode, provider="colab", candidates=count, seed=2**32 - 1),
        root=root,
    )

    def submit(data):
        key = f"job-{data['seed']}"
        record = {
            "id": key,
            "request_marker": MARKER,
            "colab_url": URL,
            "status": "done",
            "mode": "image",
            "task": "T2I",
            "seed": data["seed"],
            "engine": data["engine"],
            "local_file": key + ".png",
        }
        meta = PngInfo()
        meta.add_text("workflow", "private")
        Image.new("RGB", (64, 64), (12, 42, 123)).save(root / record["local_file"], pnginfo=meta)
        jobs.refresh_jobs.return_value = jobs.list_jobs.return_value = [record]
        if count == 1 or data["seed"] == 0:
            job.cancel_event.set()
        return record

    jobs.submit_image_job.side_effect = submit
    job.execute()
    assert job.data["status"] == "cancelled"
    return job, jobs, config


@pytest.mark.parametrize("mode,count", [("image", 1), ("tripo", 1), ("image", 4)])
def test_offline_image_is_an_independent_version_without_new_work(
    tmp_path, monkeypatch, mode, count
):
    old, jobs, config = image_fixture(tmp_path, monkeypatch, count=count, mode=mode)
    original = (old.folder / "job.json").read_bytes()
    jobs.refresh_jobs.reset_mock()
    config.load_config.side_effect = AssertionError("offline, no current connection")
    monkeypatch.setattr(Options, "recipe", lambda *_: pytest.fail("must not translate again"))
    child = Job.retrieve(read_job(old.folder), root=tmp_path)
    child.execute()
    result = read_job(child.folder)
    assert result["files"] == ["source.png"]
    assert result["stages"] == ["generate"] and result["status"] == "done"
    assert result["parent"] == old.folder.name
    assert result["sd_prompt"] == old.data["sd_prompt"]
    assert result["options"]["mode"] == "image" and result["options"]["candidates"] == 1
    assert result["h3_job_id"] == old.data["h3_job_id"]
    assert not (child.folder / recovery.RECEIPT).exists()
    assert jobs.submit_image_job.call_count == (2 if count > 1 else 1)
    jobs.refresh_jobs.assert_not_called()
    with Image.open(child.source) as image:
        assert "workflow" not in image.info
    assert (old.folder / "job.json").read_bytes() == original
    if count > 1:
        assert result["options"]["seed"] == 0
        assert result["retrieval"] == {"kind": "image", "index": 2}
        assert result["choice"] == {"index": 2, "seed": 0, "file": "candidate-2.png"}
        assert old.data["files"] == ["source.png"]
        next_step = Job.resume(result, "cutout", root=tmp_path, review=True)
        assert next_step.source.read_bytes() == child.source.read_bytes()
        assert next_step.data["choice"] == result["choice"]


def test_private_receipt_inaccessible_to_web_and_archives(tmp_path, monkeypatch):
    old, _, _ = image_fixture(tmp_path, monkeypatch)
    key = old.folder.name
    path = old.folder / recovery.RECEIPT
    assert path.stat().st_mode & 0o077 == 0
    assert URL not in path.read_text()
    client = api(tmp_path)
    assert client.get(f"/files/{key}/{recovery.RECEIPT}").status_code == 404
    state = client.get(f"/api/jobs/{key}").json
    assert state["can_retrieve"] == {"kind": "image"}
    for route in (
        "/api/jobs",
        "/api/jobs?scope=history",
        f"/api/jobs/{key}",
        f"/files/{key}/job.json",
        f"/files/{key}/run.log",
    ):
        visible = client.get(route).text
        assert (
            MARKER not in visible and URL not in visible and recovery.endpoint(URL) not in visible
        )
    buffer = io.BytesIO()
    archives.write(tmp_path, buffer, key=key)
    with zipfile.ZipFile(buffer) as bundle:
        for name in bundle.namelist():
            assert recovery.RECEIPT not in name
            assert MARKER.encode() not in bundle.read(name)


@pytest.mark.parametrize(
    "bad",
    [
        {"id": "different"},
        {"request_marker": "other"},
        {"mode": "video"},
        {"task": "I2I"},
        {"engine": "sd15"},
        {"seed": 10},
        {"segmented": True},
        {"submission_id": "unsafe"},
        {"colab_url": "https://other.invalid"},
        {"local_file": "../job-4294967295.png"},
        {"local_file": "different.png"},
        {"status": "error"},
    ],
)
def test_refuse_other_jobs_and_do_not_resubmit(tmp_path, monkeypatch, bad):
    old, jobs, _ = image_fixture(tmp_path, monkeypatch)
    jobs.list_jobs.return_value[0].update(bad)
    child = Job.retrieve(old.data, root=tmp_path)
    with pytest.raises(colab.ColabError):
        child.execute()
    assert not child.source.exists()
    jobs.refresh_jobs.assert_not_called()
    jobs.submit_image_job.assert_called_once()


@pytest.mark.parametrize(
    "case",
    [
        "wrong-owner",
        "bad-id",
        "bad-marker",
        "bad-file",
        "invalid",
        "link",
        "missing",
        "done",
        "published",
        "running",
    ],
)
def test_no_action_for_missing_or_invalid_receipts(tmp_path, monkeypatch, case):
    job, jobs, _ = image_fixture(tmp_path, monkeypatch)
    path = job.folder / recovery.RECEIPT
    data = json.loads(path.read_text())
    if case == "link":
        target = path.rename(tmp_path / "foreign")
        path.symlink_to(target)
    elif case == "missing":
        path.unlink()
    elif case in {"done", "running"}:
        job.persist(status=case)
    elif case == "published":
        job.persist(files=["source.png"])
    elif case == "invalid":
        path.write_text("[")
    else:
        data.update(
            {
                "bad-id": {"key": "a/b"},
                "wrong-owner": {"owner": "other"},
                "bad-marker": {"marker": "?"},
                "bad-file": {"file": "other.png"},
            }[case]
        )
        path.write_text(json.dumps(data))
    client = api(tmp_path)
    route = "/api/jobs/" + job.folder.name
    assert "can_retrieve" not in client.get(route).json
    assert client.post(route + "/retrieve", json={}).status_code == 400
    jobs.list_jobs.assert_not_called()


def test_queued_image_requires_same_target_even_after_restart(tmp_path, monkeypatch):
    job, jobs, config = image_fixture(tmp_path, monkeypatch)
    job.persist(status="running", owner_pid=2**32)
    previous = read_job(job.folder)
    assert previous["status"] == "failed"
    jobs.list_jobs.return_value[0].update(status="queued")
    config.load_config.return_value = {"colab_url": "https://different.invalid"}
    child = Job.retrieve(previous, root=tmp_path)
    with pytest.raises(colab.ColabError, match="地址已变化"):
        child.execute()
    jobs.refresh_jobs.assert_not_called()
    config.load_config.return_value = {"colab_url": URL}
    jobs.refresh_jobs.return_value = [dict(jobs.list_jobs.return_value[0], status="done")]
    retry = Job.retrieve(read_job(child.folder), root=tmp_path)
    retry.execute()
    assert retry.source.exists()
    jobs.refresh_jobs.assert_called_once_with(job_id=job.data["h3_job_id"])
    jobs.submit_image_job.assert_called_once()


def test_api_has_no_remote_arguments_and_coalesces_active_clicks(tmp_path, monkeypatch):
    job, jobs, _ = image_fixture(tmp_path, monkeypatch)
    client = api(tmp_path)
    route = "/api/jobs/" + job.folder.name + "/retrieve"
    assert client.post(route, headers={"X-Studio": "bad"}, json={}).status_code == 403
    for fields in [{"url": "ignored"}, {"key": "ignored"}, {"candidate": 3}, []]:
        assert client.post(route, json=fields).status_code == 400
    assert client.post(route, data={"name": "x"}).status_code == 400
    assert client.post(route + "?key=invalid", json={}).status_code == 400
    transfer = threading.Event()
    jobs.list_jobs.side_effect = lambda: transfer.wait(5) and jobs.list_jobs.return_value
    try:
        result = client.post(route, json={})
        assert result.status_code == 202
        assert client.post(route, json={}).status_code == 409
    finally:
        transfer.set()
    finished = wait(client, result.json["id"], lambda j: j["status"] == "done")
    assert finished["parent"] == job.folder.name
    assert "can_retrieve" not in finished
    jobs.submit_image_job.assert_called_once()


def test_cli_uses_explicit_library(tmp_path, monkeypatch):
    old, jobs, _ = image_fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(
        sys, "argv", ["studio", "retrieve", old.folder.name, "--library", str(tmp_path)]
    )
    assert studio.main() == 0
    assert len(list(tmp_path.glob("*/source.png"))) == 1
    jobs.submit_image_job.assert_called_once()


def test_progress_uses_observed_steps_and_bytes_only(tmp_path, monkeypatch):
    old, jobs, _ = image_fixture(tmp_path, monkeypatch)
    record = jobs.list_jobs.return_value[0]
    jobs.list_jobs.return_value = [dict(record, status="queued")]
    detail = {"live": True, "step": 6, "max": 25, "stage": "draw", "label": "secret", "percent": 81}
    step = dict(record, status="running", progress=detail)
    download = dict(
        record,
        status="downloading",
        progress={"live": True, "download": {"received": 8, "total": 10}},
    )
    jobs.refresh_jobs.side_effect = [[step], [download], [record]]
    events = []
    receipt = recovery.load(old.folder, old.data)
    colab._wait(jobs, record["id"], lambda **kw: events.append(kw), receipt)
    draw, saving = [e["activity"] for e in events if "activity" in e]
    assert draw["portion"] == saving["portion"] == 6 / 26
    assert draw["unit"] == "步" and draw["current"] == 6
    assert saving["unit"] == "字节" and saving["current"] == 8
    assert "secret" not in str(events)
    detail.update(live=False)
    assert colab._image_activity(step, "采样")["portion"] is None


def test_tls_failure_is_actionable_and_sanitized():
    inner = ssl.SSLEOFError("secret")
    outer = RuntimeError("body containing " + URL)
    outer.__cause__ = URLError(inner)
    result = str(colab._explain(outer))
    assert "加密连接" in result and "secret" not in result and URL not in result


@pytest.mark.skipif(
    not (colab.H3_ROOT / "h3_studio/cli.py").is_file(), reason="H3 Colab Studio is not installed"
)
@pytest.mark.parametrize("case", ["image", "mesh"])
def test_real_h3_client_after_timeout(tmp_path, case):
    result = subprocess.run(
        [sys.executable, "-B", "-m", "tests.test_recovery", str(tmp_path), case],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "H3_STUDIO_ROOT": str(colab.H3_ROOT)},
        timeout=30,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _exercise(worker, base, case):
    colab.POLL_SECONDS = 0.02
    colab.TIMEOUT = 0
    if case == "image":
        old = Job(
            Options(prompt="blue fox", mode="tripo", provider="colab", engine="sd15", seed=42),
            root=base,
        )
    else:
        old = Job(Options(reconstruction="colab", resolution=192), sample(), root=base)
    with pytest.raises(colab.ColabError, match="20 分钟"):
        old.execute()
    assert old.data["status"] == "failed"
    first = len(worker.requests)
    assert len(worker.prompts) + len(worker.mesh_prompts) == 1
    assert len(worker.uploads) == int(case == "mesh")
    original = (old.folder / "job.json").read_bytes()
    colab.TIMEOUT = 5
    child = Job.retrieve(read_job(old.folder), root=base)
    real_perform = child.perform

    def without_blender(stage):
        if stage != "blender":
            real_perform(stage)

    # This loopback case uses a three-vertex test triangle and needs no Blender install.
    child.perform = without_blender
    child.execute()
    assert child.data["status"] == "done"
    assert child.data["parent"] == old.folder.name
    assert (old.folder / "job.json").read_bytes() == original
    after = worker.requests[first:]
    assert after and all(r["method"] == "GET" and r["authenticated"] for r in after)
    assert len(worker.prompts) + len(worker.mesh_prompts) == 1
    assert len(worker.uploads) == int(case == "mesh")
    assert any(r["path"] == "/view" for r in after)
    if case == "mesh":
        assert child.data["stages"] == ["reconstruct", "blender"]
        assert child.data["reused"] == ["source", "cutout"]
        assert (child.folder / "raw.ply").read_bytes() == worker.mesh
        assert child.data["mesh"]["resolution"] == 192
        assert [r["path"] for r in after] == [f"/history/{old.data['mesh_job_id']}", "/view"]
        (old.folder / "cutout.png").write_bytes(sample().getvalue())
        with pytest.raises(ValueError, match="不完整|不符"):
            Job.retrieve(read_job(old.folder), root=base)
        assert len(worker.requests) == first + len(after)
    else:
        assert child.data["stages"] == ["generate"]
        assert child.data["files"] == ["source.png"]
        before = len(worker.requests)
        second = Job.retrieve(read_job(old.folder), root=base)
        second.execute()
        assert second.source.read_bytes() == child.source.read_bytes()
        assert len(worker.requests) == before
    for folder in (old.folder, child.folder):
        for path in ("run.log", "job.json", recovery.RECEIPT):
            if (folder / path).exists():
                visible = (folder / path).read_text()
                assert worker.url not in visible and worker.token not in visible


if __name__ == "__main__":
    from tests.fake_colab import fake_colab
    from tests.test_mesh_input import ply

    tmp = Path(sys.argv[1])
    png = tmp / "fixture.png"
    png.write_bytes(sample().getvalue())
    mesh = tmp / "triangle.ply"
    mesh.write_bytes(ply(alpha=True))
    with fake_colab(png, mesh_path=mesh) as worker:
        os.environ.update(worker.env)
        _exercise(worker, tmp / "runs", sys.argv[2])
