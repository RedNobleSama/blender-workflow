"""Private, portable local libraries. No external programs or network access."""

import hashlib
import io
import json
import stat
import sys
import zipfile
from pathlib import Path

import pytest

import studio
from pipeline import archives, candidates, library, workflow
from pipeline.workflow import Job, read_job
from tests.test_candidates import gallery, picture
from tests.test_finish import parent
from tests.test_flow import api
from tests.test_library import metadata


def history(root):
    batch = gallery(root, 3)
    for i, item in enumerate(batch.data["candidates"]):
        picture(batch.folder / item["file"], i + 1)
    candidates.publish(batch)
    batch.persist(status="done", stage="generate", seconds={"generate": 2})
    a = Job.resume(batch.data, "cutout", candidate=2, review=True, root=root)
    a.execute()
    library.update(a.folder, metadata(name="青色小猫", note="保存的版本备注", favorite=True))
    b = Job.resume(batch.data, "cutout", candidate=3, review=True, root=root)
    b.mark_cancelled()
    c = Job.resume(a.data, "reconstruct", root=root)
    c.persist(status="failed", error="fixture")
    return batch, a, b, c


def all_bytes(root):
    return {p.relative_to(root): p.read_bytes() for p in root.glob("*/*") if p.is_file()}


def test_private_family_download_can_be_verified_and_restored(tmp_path):
    root = tmp_path / "runs"
    jobs = history(root)
    unrelated = parent(root)
    unrelated.persist(status="queued")
    sample = jobs[1]
    sample.log.write_text("private path")
    (sample.folder / "scratch.txt").write_bytes(b"ignored")
    (sample.folder / "raw.ply").write_bytes(b"unpublished")
    (sample.folder / "extra").symlink_to(sample.log)
    original = all_bytes(root)
    client = api(root)
    url = "/api/jobs/" + sample.folder.name + "/backup"
    assert client.post(url, headers={"X-Studio": ""}).status_code == 403
    assert client.post(url, data={"parent": "other"}).status_code == 400
    reply = client.post(url)
    assert reply.status_code == 200 and reply.content_type == "application/zip"
    assert reply.headers["Content-Disposition"].endswith(".forma.zip")
    assert reply.headers["X-Forma-Records"] == "4"
    assert reply.content_length == len(reply.data)
    assert "no-store" in reply.headers["Cache-Control"]
    stream = io.BytesIO(reply.data)
    with zipfile.ZipFile(stream) as archive:
        assert archive.testzip() is None
        saved = set(archive.namelist())
        assert not any(
            Path(name).name in {"scratch.txt", "extra", "raw.ply", "run.log"} for name in saved
        )
        assert not any(name.startswith(unrelated.folder.name) for name in saved)
        assert sample.folder.name + "/.version.json" in saved
        assert sample.folder.name + "/mask.png" in saved
        assert "owner_pid" not in json.loads(archive.read(sample.folder.name + "/job.json"))
    info = archives.verify(stream)
    assert info["jobs"] == 4 and info["files"] == len(saved) - 1
    dest = tmp_path / "restored"
    assert archives.restore(stream, dest) == info
    assert (dest / ".gitignore").read_text() == "*\n"
    assert {d.name for d in dest.iterdir() if d.is_dir()} == {j.folder.name for j in jobs}
    for item in saved - {archives.MANIFEST}:
        if not item.endswith("/job.json"):
            assert (root / item).read_bytes() == (dest / item).read_bytes()
    restored = dest / sample.folder.name
    assert "private path" not in (restored / "run.log").read_text()
    assert library.annotation(restored) == library.annotation(sample.folder)
    assert read_job(restored)["choice"]["index"] == 2
    assert read_job(dest / jobs[-1].folder.name)["status"] == "failed"
    # The new library can branch without touching the original or re-generating the prompt.
    next_job = Job.resume(read_job(restored), "reconstruct", resolution=96, root=dest)
    assert next_job.folder.parent == dest
    assert next_job.data["choice"] == sample.data["choice"]
    assert next_job.source.read_bytes() == sample.source.read_bytes()
    assert all_bytes(root) == original


def test_cli_roundtrip_and_no_overwrite(tmp_path, monkeypatch, capsys):
    root = tmp_path / "runs"
    root.mkdir()
    first, second = parent(root), parent(root)
    target = tmp_path / "copy.forma.zip"
    dest = tmp_path / "copy"

    def call(*args):
        monkeypatch.setattr(sys, "argv", ["studio", *map(str, args)])
        return studio.main()

    monkeypatch.setattr(workflow, "RUNS", tmp_path / "unrelated")
    assert call("backup", target, "--library", root) == 0
    data = target.read_bytes()
    assert call("backup", target, "--library", root) == 1 and target.read_bytes() == data
    assert call("verify-backup", target) == 0
    assert call("restore", target, "--to", dest) == 0
    frozen = all_bytes(dest)
    assert call("restore", target, "--to", dest) == 1 and frozen == all_bytes(dest)
    assert "2 条记录" in capsys.readouterr().out
    assert call("inspect", first.folder.name, "--library", dest) == 0
    assert not workflow.RUNS.exists()
    isolated = tmp_path / "single.forma.zip"
    assert call("backup", isolated, "--from-job", second.folder.name, "--library", dest) == 0
    assert archives.verify(isolated)["jobs"] == 1
    assert all_bytes(dest) == frozen


@pytest.mark.parametrize(
    "problem",
    [
        "queued",
        "running",
        "symlink",
        "missing",
        "unreadable",
        "cycle",
        "lost",
        "broken",
        "invalid_id",
    ],
)
def test_refuse_unstable_sources_without_new_files(tmp_path, problem):
    root = tmp_path / "runs"
    record = parent(root)
    folder = record.folder
    asset = folder / "model.glb"
    if problem in ("queued", "running"):
        record.persist(status=problem)
    elif problem == "symlink":
        asset.unlink()
        asset.symlink_to(record.log)
    elif problem == "missing":
        asset.unlink()
    elif problem == "unreadable":
        (folder / library.ANNOTATION).write_text("corrupt")
    elif problem == "cycle":
        record.persist(parent=folder.name)
    elif problem == "lost":
        record.persist(parent="20000101-120000-abcdef")
    elif problem == "broken":
        (folder / "job.json").write_text("{")
    else:
        record.persist(id="bad")
    expected = all_bytes(root)
    with pytest.raises(ValueError):
        archives.backup(root, tmp_path / "failed.forma.zip")
    assert all_bytes(root) == expected
    assert list(tmp_path.iterdir()) == [root]


def test_disk_limits_and_error_responses_release_the_backup_slot(tmp_path, monkeypatch):
    record = parent(tmp_path)
    client = api(tmp_path)
    url = "/api/jobs/" + record.folder.name + "/backup"
    with monkeypatch.context() as patch:
        patch.setattr(archives, "BROWSER_LIMIT", 10)
        for _ in range(3):
            response = client.post(url)
            assert response.status_code == 400 and "命令行" in response.json["error"]
    assert client.post(url).status_code == 200
    with pytest.raises(ValueError):
        archives.write(tmp_path, io.BytesIO(), limit=1)
    with pytest.raises(ValueError):
        archives.write(tmp_path, io.BytesIO(), key="20000101-120000-abcdef")


@pytest.mark.parametrize(
    "defect",
    [
        "corruption",
        "hidden",
        "traversal",
        "duplicate",
        "symlink",
        "missing",
        "metadata",
        "manifest",
        "new_format",
        "unexpected",
        "active",
        "non_json",
        "truncated",
        "resource",
    ],
)
def test_invalid_backups_leave_no_library(tmp_path, defect, monkeypatch):
    root = tmp_path / "runs"
    job = parent(root)
    good = io.BytesIO()
    archives.write(root, good)
    with zipfile.ZipFile(good) as source:
        content = {k: source.read(k) for k in source.namelist()}
    doc = json.loads(content.pop(archives.MANIFEST))
    name = job.folder.name + "/model.glb"
    state = job.folder.name + "/job.json"

    def change(key, data):
        content[key] = data
        doc["files"][key] = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}

    if defect == "corruption":
        content[name] = b"!" + content[name][1:]
    elif defect == "hidden":
        content["hidden"] = b"not listed"
    elif defect == "traversal":
        change(job.folder.name + "/../../wrong", b"out")
    elif defect == "missing":
        del content[name]
        del doc["files"][name]
    elif defect == "metadata":
        change(state, json.dumps({**json.loads(content[state]), "id": "wrong"}).encode())
    elif defect == "manifest":
        doc["files"][name]["size"] += 1
    elif defect == "new_format":
        doc["format"] = "unknown"
    elif defect == "unexpected":
        change(job.folder.name + "/secret.txt", b"unrelated")
    elif defect == "active":
        change(state, json.dumps({**json.loads(content[state]), "status": "running"}).encode())
    elif defect == "non_json":
        change(state, b"not a job")
    elif defect == "resource":
        monkeypatch.setattr(archives, "MAX_UNPACKED", 1)
    broken = io.BytesIO()
    with zipfile.ZipFile(broken, "w") as out:
        for key, data in content.items():
            entry = zipfile.ZipInfo(key)
            if key == name and defect == "symlink":
                entry.external_attr = (stat.S_IFLNK | 0o777) << 16
            out.writestr(entry, data)
        if defect == "duplicate":
            with pytest.warns(UserWarning, match="Duplicate"):
                out.writestr(name, b"another one")
        out.writestr(archives.MANIFEST, json.dumps(doc))
    if defect == "truncated":
        broken.truncate(20)
    with pytest.raises(ValueError):
        archives.verify(broken)
    with pytest.raises(ValueError):
        archives.restore(broken, tmp_path / "new")
    assert list(tmp_path.iterdir()) == [root]
    assert not (root / "wrong").exists()


@pytest.mark.parametrize("change", ["stage", "candidates", "files", "workflow"])
def test_backup_rejects_inconsistent_history_manifests(tmp_path, change):
    job = gallery(tmp_path, 2)
    job.mark_cancelled()
    if change == "stage":
        job.persist(stages=["unknown"])
    elif change == "candidates":
        job.data["candidates"][0]["file"] = "../other"
        job.persist()
    elif change == "files":
        picture(job.folder / "candidate-2.png", 2)
        job.persist(files=["candidate-2.png"])
    elif change == "workflow":
        job.persist(seconds=[])
    with pytest.raises(ValueError):
        archives.write(tmp_path, io.BytesIO())
