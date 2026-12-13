"""The version library must not rewrite job inputs or leak working files."""

import io
import json
import shutil
import subprocess
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from pipeline import library
from tests.test_finish import parent
from tests.test_flow import api


@pytest.mark.skipif(not shutil.which("node"), reason="Optional JavaScript runtime")
def test_asset_library_grouping():
    subprocess.run(
        ["node", Path(__file__).resolve().parents[1] / "frontend" / "assets-check.mjs"],
        check=True,
        timeout=20,
    )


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


def test_tags_are_optional_and_survive_old_clients_and_backups(tmp_path):
    from pipeline import archives

    root = tmp_path / "records"
    root.mkdir()
    job = parent(root)
    path = job.folder / library.ANNOTATION
    old = metadata(name="早期版本")
    old.pop("tags")
    path.write_text(json.dumps(old))
    assert library.annotation(job.folder) == metadata(name="早期版本")
    client = api(root)
    url = "/api/jobs/" + job.folder.name + "/annotation"
    tags = [" 测试 ", "PLA Basic", "测试", "ｐｌａ basic", "0.4 mm", "🐧"]
    response = client.post(url, json={**old, "tags": tags})
    assert response.status_code == 200
    saved = response.json["annotation"]
    assert saved == metadata(
        name="早期版本", revision=1, tags=["测试", "PLA Basic", "0.4 mm", "🐧"]
    )
    assert client.post(url, json={**old, "revision": 1, "favorite": True}).json["annotation"] == {
        **saved,
        "favorite": True,
        "revision": 2,
    }
    assert client.post(url, json=saved).status_code == 409
    archive = tmp_path / "tagged.zip"
    archives.backup(root, archive)
    restored = tmp_path / "restored"
    archives.restore(archive, restored)
    assert library.annotation(restored / job.folder.name) == library.annotation(job.folder)
    assert client.post(url, json=metadata(revision=2)).json["annotation"]["tags"] == []


@pytest.mark.parametrize(
    "tags",
    [
        None,
        False,
        {},
        "tag",
        [""],
        [" "],
        [0],
        [["nested"]],
        ["a" * 25],
        ["a,b"],
        ["a，b"],
        ["x、y"],
        ["ab\ncd"],
        ["\0"],
        ["\ud800"],
        ["x"] * 11,
    ],
)
def test_invalid_tags_do_not_change_old_metadata(tmp_path, tags):
    job = parent(tmp_path)
    library.update(job.folder, metadata(tags=["已有标签"]))
    path = job.folder / library.ANNOTATION
    prior = path.read_bytes()
    response = api(tmp_path).post(
        "/api/jobs/" + job.folder.name + "/annotation", json=metadata(revision=1, tags=tags)
    )
    assert response.status_code == 400
    assert path.read_bytes() == prior


def test_inventory_discloses_only_usable_published_files(tmp_path):
    job = parent(tmp_path)
    folder = job.folder
    (folder / "private.tmp").write_bytes(b"notes")
    (folder / "model.stl").symlink_to("private.tmp")
    (folder / "model.3mf").touch()
    (folder / "basecolor.png").mkdir()
    job.persist(
        files=["model.glb", "model.stl", "model.blend", "model.3mf", "basecolor.png"],
        result={"dimensions_mm": [72, 22.4, 81], "closed": True, "sensitive": "test"},
        canvas={"name": "挂件"},
    )
    client = api(tmp_path)
    record = client.get("/api/jobs?scope=history").json["jobs"][0]
    assert record["file_sizes"] == {"model.glb": (folder / "model.glb").stat().st_size}
    assert record["size_bytes"] == sum(
        f.stat().st_size for f in folder.iterdir() if f.is_file() and not f.is_symlink()
    )
    assert record["dimensions_mm"] == [72, 22.4, 81] and record["closed"]
    assert record["canvas_name"] == "挂件" and "result" not in record
    assert "private.tmp" not in str(record)
    assert "file_sizes" not in client.get("/api/jobs").json["jobs"][0]


@pytest.mark.parametrize(
    "damage",
    [
        b'{"id":',
        b"null",
        b"{}",
        {"created": "yesterday"},
        {"files": [None]},
        {"canvas": "bad"},
        {"options": None},
        {"stages": [42]},
        {"result": {"width": float("inf")}},
        {"stats": {"triangles": float("nan")}},
    ],
)
def test_history_isolates_unreadable_record_without_rewriting(tmp_path, damage):
    healthy = parent(tmp_path)
    broken = parent(tmp_path)
    path = broken.folder / "job.json"
    original = path.read_bytes()
    content = (
        damage if isinstance(damage, bytes) else json.dumps({**broken.data, **damage}).encode()
    )
    path.write_bytes(content)
    client = api(tmp_path)
    for url in ["/api/jobs", "/api/jobs?scope=history"]:
        result = client.get(url)
        assert result.status_code == 200
        assert result.json["skipped"] == [broken.folder.name]
        assert [job["id"] for job in result.json["jobs"]] == [healthy.folder.name]
    assert client.get("/api/jobs/" + broken.folder.name).status_code == 422
    assert path.read_bytes() == content
    path.write_bytes(original)
    restored = client.get("/api/jobs?scope=history").json
    assert restored["skipped"] == []
    assert len(restored["jobs"]) == 2
