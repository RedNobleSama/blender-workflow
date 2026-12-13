"""Face-level screening. Blender runs in a disposable local child process."""

import base64
import json
import subprocess

import numpy as np
import pytest

from pipeline import audit, finish, geometry, workflow
from tests.test_finish import F, V, glb, params, parent
from tests.test_flow import api, wait

blender = pytest.mark.skipif(not workflow.BLENDER.is_file(), reason="optional Blender runtime")


def slab():
    v = np.array(
        [
            [0, 0, 0],
            [20, 0, 0],
            [20, 10, 0],
            [0, 10, 0],
            [0, 0, 0.5],
            [20, 0, 0.5],
            [20, 10, 0.5],
            [0, 10, 0.5],
        ]
    )
    f = np.array(
        [
            [0, 2, 1],
            [0, 3, 2],
            [4, 5, 6],
            [4, 6, 7],
            [0, 1, 5],
            [0, 5, 4],
            [1, 2, 6],
            [1, 6, 5],
            [2, 3, 7],
            [2, 7, 6],
            [3, 0, 4],
            [3, 4, 7],
        ]
    )
    return glb(v, f)


@pytest.mark.parametrize("wall", [0, True, "1", -1, 0.001, 3000, float("nan"), float("inf"), [1]])
def test_invalid_threshold(tmp_path, wall):
    source = parent(tmp_path).folder / "model.glb"
    with pytest.raises(ValueError, match="阈值"):
        finish.recipe(params(source, wall=wall), geometry.analyze(geometry.read_glb(source)))


def test_problem_face_order():
    faces = np.vstack((F, F[:-1] + 4))
    mesh = geometry.Mesh(np.vstack((V, V + 1)), faces)
    mask = np.zeros(len(faces), bool)
    r = geometry.analyze(mesh, issues=mask)
    assert r["parts"][0]["closed"] and not r["parts"][1]["closed"]
    assert mask.tolist() == [False] * 4 + [True] * 3
    mask = np.zeros(len(F), bool)
    geometry.analyze(geometry.Mesh(V, F[:, ::-1]), issues=mask)
    assert mask.all()


def test_inspector_requires_snapshot_and_token(tmp_path, monkeypatch):
    item = parent(tmp_path)
    key = item.folder.name
    path = item.folder / "model.glb"
    client = api(tmp_path)
    url = f"/api/jobs/{key}/audit"
    p = params(path, wall=1)
    assert client.post(url, json=p, headers={"X-Studio": "wrong"}).status_code == 403
    assert client.post(url, json={}).status_code == 400
    assert client.post(url, json=dict(p, digest="b" * 64)).status_code == 400
    assert client.post(url, json=dict(p, source="file.glb")).status_code == 400

    def interrupted(*args, **kw):
        raise subprocess.TimeoutExpired("Blender", 45)

    monkeypatch.setattr(audit.worker, "run", interrupted)
    with pytest.raises(ValueError, match="超时"):
        audit.check(path, p, path)
    assert len(list(tmp_path.iterdir())) == 1


@blender
def test_local_scale_changes_samples_without_changing_source(tmp_path):
    item = parent(tmp_path, slab())
    path = item.folder / "model.glb"
    before = {x.name: x.read_bytes() for x in item.folder.iterdir()}
    client = api(tmp_path)
    url = f"/api/jobs/{item.folder.name}/audit"
    res = client.post(url, json=params(path, wall=0.8, mm=20))
    assert res.status_code == 200, res.json
    result = res.json
    assert result["sampled_faces"] == 12 and result["thin_faces"] == 4
    assert result["min_sample_mm"] == pytest.approx(0.5, abs=0.0001)
    assert result["intersection_pairs"] == result["topology_faces"] == 0
    assert list(base64.b64decode(result["flags"])) == [4] * 4 + [0] * 8
    larger = client.post(url, json=params(path, wall=0.8, mm=40, pose="side")).json
    assert larger["thin_faces"] == 0 and larger["min_sample_mm"] is None
    assert {x.name: x.read_bytes() for x in item.folder.iterdir()} == before


@blender
def test_intersection_and_exclusion(tmp_path):
    image = glb(np.vstack((V, V + [0.15, 0.25, 0.5])), np.vstack((F, F + 4)))
    path = parent(tmp_path, image).folder / "model.glb"
    both = audit.check(path, params(path, keep=[0, 1], wall=1), workflow.BLENDER)
    assert both["intersection_pairs"] > 0
    flags = base64.b64decode(both["flags"])
    assert len(flags) == 8 and sum(bool(v & 2) for v in flags) == both["intersection_faces"]
    one = audit.check(path, params(path, keep=[1], wall=1), workflow.BLENDER)
    assert one["intersection_pairs"] == 0 and bytes(8) == base64.b64decode(one["flags"])


@blender
def test_open_mesh_shows_topology_and_skips_wall(tmp_path):
    path = parent(tmp_path, glb(faces=F[:-1])).folder / "model.glb"
    details = audit.check(path, params(path, wall=1), workflow.BLENDER)
    assert details["sampled_faces"] == details["thin_faces"] == 0
    assert details["topology_faces"] == 3
    assert base64.b64decode(details["flags"]) == bytes([1, 1, 1])


@blender
def test_final_mesh_is_checked_after_blender(tmp_path):
    item = parent(tmp_path, slab())
    path = item.folder / "model.glb"
    client = api(tmp_path)
    url = f"/api/jobs/{item.folder.name}/finish"
    result = client.post(url, json=params(path, mm=20, wall=0.8, package=True))
    assert result.status_code == 202, result.json
    assert result.json["stages"] == ["inspect", "blender", "audit", "print"]
    key = result.json["id"]
    final = wait(client, key, lambda j: j["status"] not in ("queued", "running"), timeout=120)
    assert final["status"] == "done", final.get("error")
    r = final["result"]
    assert r["audit"]["digest"] == r["digest"] != final["finish"]["digest"]
    assert r["audit"]["thin_faces"] == 4
    assert r["audit"]["selected"] == r["triangles"]
    assert "flags" not in r["audit"]
    assert json.loads((tmp_path / key / "mesh-report.json").read_text())["result"] == r
    assert final["progress"]["completed"] == 4
