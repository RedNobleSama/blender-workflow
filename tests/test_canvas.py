"""A workflow canvas describes positions and defaults, never programs or filenames."""

import io
import json
import shutil
import subprocess

import pytest
from werkzeug.datastructures import MultiDict

from pipeline import archives, canvas, workflow
from tests.test_finish import parent
from tests.test_flow import api, wait
from tests.test_mesh_input import ply, png
from tests.test_workflow import sample

HANDOFF = {"mm": 70.5, "axis": "max", "pose": "side", "wall": 0.8, "package": True}


def layout(*stages, **overrides):
    return json.dumps(
        {
            "version": 1,
            "name": " 测试分支 ",
            "positions": {s: [i * 230, -10] for i, s in enumerate(stages)},
            "handoff": HANDOFF,
            **overrides,
        },
        ensure_ascii=False,
    )


@pytest.mark.parametrize(
    "change",
    [
        {"version": True},
        {"version": 2},
        {"name": "\n"},
        {"name": "x" * 49},
        {"script": "other"},
        {"stages": ["print"]},
        {"positions": {"fake": [0, 0]}},
        {"positions": {"source": [4, True]}},
        {"positions": {"source": [10000, 0]}},
        {"positions": {"source": [1]}},
        {"positions": None},
        {"handoff": {}},
        {"handoff": {**HANDOFF, "mm": float("nan")}},
        {"handoff": {**HANDOFF, "pose": []}},
        {"handoff": {**HANDOFF, "axis": "height"}},
        {"handoff": {**HANDOFF, "package": "1"}},
        {"handoff": {**HANDOFF, "wall": 0}},
        {"handoff": {**HANDOFF, "repair": {"fill": []}}},
    ],
)
def test_only_known_positions_and_deferred_defaults(change):
    with pytest.raises(ValueError):
        canvas.parse(layout("source", **change), ["source"], handoff=True)


def test_disallow_oversize_duplicates_unknown_stages_and_implicit_print():
    for value in (
        None,
        "[]",
        "null",
        "{" * 1001,
        " " * 5000,
        '{"key":1,"key":2}',
        layout("generate"),
        layout("refine", handoff=None),
    ):
        with pytest.raises(ValueError):
            canvas.parse(value, ["generate"], handoff=False)
    valid = canvas.parse(layout("generate", handoff=None), ["generate"], handoff=False)
    assert valid["name"] == "测试分支"


def test_layout_saved_but_no_automatic_review_or_printing(tmp_path):
    client = api(tmp_path)
    data = {
        "mode": "quick",
        "image": (sample(), "sample.png"),
        "fill": "71",
        "review": "1",
        "canvas": layout("source", "cutout", "blender", "refine"),
    }
    r = client.post("/api/jobs", data=data)
    assert r.status_code == 202, r.json
    job = wait(client, r.json["id"], lambda j: j["status"] not in ("queued", "running"))
    assert job["status"] == "review"
    assert job["stages"] == ["source", "cutout", "blender"] and job["fill"] == 71
    assert job["canvas"]["handoff"] == HANDOFF and job["canvas"]["name"] == "测试分支"
    assert job["files"] == ["source.png", "cutout.png"]
    assert "finish" not in job
    base = "/api/jobs/" + job["id"] + "/continue"
    follow = client.post(
        base,
        data={
            "start": "cutout",
            "mode": "tripo",
            "fill": "60",
            "review": "1",
            "resolution": 96,
            "canvas": layout("source", "cutout", "reconstruct", "blender", "refine"),
        },
    )
    assert follow.status_code == 202
    version = wait(client, follow.json["id"], lambda j: j["status"] not in ("queued", "running"))
    assert version["status"] == "review" and version["fill"] == 60
    assert version["reused"] == ["source"] and version["parent"] == job["id"]
    assert version["options"]["resolution"] == 96
    assert version["canvas"]["positions"]["refine"] == [920, -10]
    assert workflow.read_job(tmp_path / job["id"])["fill"] == 71


def test_invalid_http_layout_cleans_up_unpublished_folder(tmp_path):
    client = api(tmp_path)
    for override in [
        {"canvas": layout("print")},
        {"canvas": "{}"},
        {"fill": "20"},
        {"fill": "96"},
        {"fill": "x"},
    ]:
        response = client.post(
            "/api/jobs",
            data={"mode": "quick", "image": (io.BytesIO(png()), "sample.png"), **override},
        )
        assert response.status_code == 400
    assert (
        client.post(
            "/api/jobs", data=MultiDict([("prompt", "test"), ("canvas", "{}"), ("canvas", "{}")])
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/jobs", data={"mode": "image", "prompt": "test", "canvas": layout("generate")}
        ).status_code
        == 400
    )
    assert not list(tmp_path.iterdir())


def test_reexport_uses_local_geometry_without_changing_predecessor(tmp_path):
    old = parent(tmp_path)
    (old.folder / "raw.ply").write_bytes(ply())
    old.persist(files=["model.glb", "raw.ply"])
    job = workflow.Job.resume(
        old.data, "blender", root=tmp_path, layout=layout("reconstruct", "blender")
    )
    assert job.data["canvas"]["positions"]["reconstruct"] == [0, -10]
    assert job.data["stages"] == ["blender"]
    assert (job.folder / "raw.ply").read_bytes() == ply()
    assert not (job.folder / "model.glb").exists()
    assert "canvas" not in workflow.read_job(old.folder)


@pytest.mark.skipif(not shutil.which("node"), reason="Optional JavaScript runtime")
def test_canvas_editing_and_template_rules():
    subprocess.run(
        ["node", workflow.ROOT / "frontend/graph-check.mjs"],
        check=True,
        timeout=20,
    )


def test_round_trip_validates_saved_layout(tmp_path):
    runs = tmp_path / "jobs"
    runs.mkdir()
    client = api(runs)
    r = client.post(
        "/api/jobs",
        data={
            "image": (sample(), "sample.png"),
            "canvas": layout("source", "cutout", "blender", "refine"),
            "mode": "quick",
            "review": "1",
        },
    )
    assert r.status_code == 202
    key = r.json["id"]
    original = wait(client, key, lambda j: j["status"] not in ("queued", "running"))
    target = tmp_path / "history.zip"
    archives.backup(runs, target)
    archives.restore(target, tmp_path / "restored")
    assert workflow.read_job(tmp_path / "restored" / key)["canvas"] == original["canvas"]
    manifest = runs / key / "job.json"
    bad = json.loads(manifest.read_text())
    bad["canvas"]["positions"]["audit"] = [0, 0]
    manifest.write_text(json.dumps(bad))
    with pytest.raises(ValueError, match="节点位置"):
        archives.backup(runs, tmp_path / "invalid.zip")
    assert not (tmp_path / "invalid.zip").exists()
