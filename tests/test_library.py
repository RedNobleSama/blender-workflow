"""The version library must not rewrite job inputs or leak working files."""

import io
import json
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from pipeline import library
from tests.test_finish import parent
from tests.test_flow import api


def metadata(**changes):
    return {**library.DEFAULTS, **changes}


def test_edit_during_worker_updates_and_restart(tmp_path):
    job = parent(tmp_path)
    job.persist(status="running")
    original = (job.folder / "job.json").read_bytes()
    client = api(tmp_path)
    url = "/api/jobs/" + job.folder.name
    assert client.get(url).json["annotation"] == metadata()
    assert not (job.folder / library.ANNOTATION).exists()
    values = metadata(name="  摆件 01  ", note="试印\r\n80 mm ", favorite=True)
    assert (
        client.post(url + "/annotation", json=values, headers={"X-Studio": ""}).status_code == 403
    )
    result = client.post(url + "/annotation", json=values)
    expected = metadata(name="摆件 01", note="试印\n80 mm", favorite=True, revision=1)
    assert result.json["annotation"] == expected
    assert (job.folder / "job.json").read_bytes() == original
    job.persist(status="done", stats={"triangles": 4})
    again = api(tmp_path)
    assert again.get(url).json["annotation"] == expected
    assert again.get("/api/jobs").json["jobs"][0]["annotation"] == expected
    history = again.get("/api/jobs?scope=history").json["jobs"][0]
    assert history["annotation"] == expected and history["title"] == "fixture"
    assert history["triangles"] == 4
    assert history["size_bytes"] == sum(f.stat().st_size for f in job.folder.iterdir())
    assert again.get("/files/" + job.folder.name + "/" + library.ANNOTATION).status_code == 404
    assert again.post(url + "/annotation", json=expected).json["annotation"] == expected
    assert again.post(url + "/annotation", json=values).status_code == 409
    assert again.post(url + "/annotation", json=metadata(revision=1)).json[
        "annotation"
    ] == metadata(revision=2)
    assert "annotation" not in json.loads((job.folder / "job.json").read_text())


@pytest.mark.parametrize(
    "values",
    [
        {},
        [],
        metadata(name="a" * 61),
        metadata(name=1),
        metadata(note="🦊" * 501),
        metadata(note={}),
        metadata(name="name\npath"),
        metadata(note="\0"),
        metadata(name="\ud800"),
        metadata(favorite=1),
        metadata(revision=False),
        metadata(revision=-1),
        metadata(filename="../other"),
        metadata(note="z" * 10000),
    ],
)
def test_invalid_metadata_creates_nothing(tmp_path, values):
    job = parent(tmp_path)
    url = "/api/jobs/" + job.folder.name + "/annotation"
    assert api(tmp_path).post(url, json=values).status_code == 400
    assert not (job.folder / library.ANNOTATION).exists()


def test_concurrent_tabs_reject_stale_annotation(tmp_path):
    job = parent(tmp_path)
    client = api(tmp_path)
    url = "/api/jobs/" + job.folder.name + "/annotation"

    def save(i):
        with client.application.test_client() as tab:
            return tab.post(
                url,
                json=metadata(name=f"v{i}"),
                headers={"X-Studio": client.environ_base["HTTP_X_STUDIO"]},
            ).status_code

    with ThreadPoolExecutor(4) as pool:
        codes = list(pool.map(save, range(4)))
    assert sorted(codes) == [200, 409, 409, 409]
    assert library.annotation(job.folder) == metadata(name=f"v{codes.index(200)}", revision=1)


def test_unreadable_note_preserves_model_and_ignores_symlinks(tmp_path):
    job = parent(tmp_path)
    client = api(tmp_path)
    url = "/api/jobs/" + job.folder.name
    path = job.folder / library.ANNOTATION
    size = library.size_bytes(job.folder)
    private = tmp_path / "private"
    private.write_text(json.dumps(metadata(note="private")))
    path.symlink_to(private)
    (job.folder / "nested").mkdir()
    assert library.size_bytes(job.folder) == size
    assert client.get(url).json["annotation"] == metadata(unreadable=True)
    assert client.post(url + "/annotation", json=metadata(name="no")).status_code == 409
    assert path.is_symlink()
    path.unlink()
    path.write_bytes(b"not valid json")
    assert client.get(url).json["annotation"].get("unreadable")
    assert client.post(url + "/annotation", json=metadata(name="no")).status_code == 409
    assert path.read_bytes() == b"not valid json"


def test_atomic_failure_does_not_overwrite_previous_notes(tmp_path, monkeypatch):
    job = parent(tmp_path)
    first = library.update(job.folder, metadata(name="first"))
    before = set(job.folder.iterdir())

    def fail(*_):
        raise OSError("filesystem full")

    monkeypatch.setattr(Path, "replace", fail)
    response = api(tmp_path).post(
        "/api/jobs/" + job.folder.name + "/annotation", json=dict(first, name="next")
    )
    assert response.status_code == 500
    assert library.annotation(job.folder) == first
    assert set(job.folder.iterdir()) == before


def test_only_published_assets_go_into_downloadable_design(tmp_path):
    job = parent(tmp_path)
    client = api(tmp_path)
    url = "/files/" + job.folder.name + "/design.zip"
    assert client.get(url).status_code == 400
    published = [
        "model.glb",
        "model.blend",
        "model.3mf",
        "model.stl",
        "preview.png",
        "source.png",
        "basecolor.png",
        "textured.glb",
        "recipe.json",
        "mesh-report.json",
    ]
    for f in [*published[1:], "raw.ply", "scratch.txt"]:
        (job.folder / f).write_text(f)
    library.update(job.folder, metadata(note="private"))
    job.persist(status="running", files=published)
    assert client.get(url).status_code == 400
    job.persist(status="done")
    response = client.get(url)
    assert response.status_code == 200
    assert (
        "attachment" in response.headers["Content-Disposition"]
        and "design.zip" in response.headers["Content-Disposition"]
    )
    with zipfile.ZipFile(io.BytesIO(response.data)) as archive:
        assert set(archive.namelist()) == set(published) - {"source.png"}
        for name in archive.namelist():
            assert archive.read(name) == (job.folder / name).read_bytes()
    response.close()
    target = job.folder / "model.stl"
    target.unlink()
    assert client.get(url).status_code == 400
    target.symlink_to(job.folder / "scratch.txt")
    assert client.get(url).status_code == 400
    assert client.get("/files/20991231-123456-123456/design.zip").status_code == 404
