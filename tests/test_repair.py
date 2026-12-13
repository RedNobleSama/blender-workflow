"""Repairs must be reversible by version and must respect intentional openings."""

import io
import json
import re
import zipfile

import numpy as np
import pytest
from PIL import Image

from pipeline import archives, finish, geometry, mesh_input, repair, workflow
from pipeline.geometry import Mesh, analyze, read_glb
from tests.test_finish import F, V, glb, params, parent
from tests.test_flow import api, wait


def draft(mesh, limit=110, fill=(), keep=None):
    return repair.plan(
        mesh,
        analyze(mesh),
        [0] if keep is None else keep,
        20,
        {"max_mm": limit, "fill": list(fill)},
        preview=True,
    )


def test_plan_does_not_cap_without_explicit_selection():
    original = geometry._parse(glb(V, F[:-1]))
    result, plan = draft(original)
    assert np.array_equal(result.faces, F[:-1])
    assert not plan["changed"] and not plan["after"]["closed"]
    (hole,) = plan["holes"]
    assert hole["span_mm"] == 100 and not hole["reason"] and len(hole["patch"]) == 1
    assert set(hole["rim"]) == {0, 2, 3}
    closed, approved = draft(original, fill=[hole["id"]])
    assert approved["after"]["closed"] and approved["actions"]["added_faces"] == 1
    assert analyze(closed)["parts"][0]["volume"] == pytest.approx(4)
    assert np.array_equal(original.faces, F[:-1])
    assert approved["signature"] != plan["signature"]
    assert approved == draft(original, fill=[hole["id"]])[1]
    assert draft(original, limit=99)[1]["holes"][0]["reason"]
    with pytest.raises(ValueError, match="跨度"):
        draft(original, limit=99, fill=[hole["id"]])
    with pytest.raises(ValueError, match="边界已变化"):
        draft(original, fill=["0" * 16])


def test_exact_weld_remove_and_orient_with_colours():
    vertices = np.vstack((V, V[0]))
    faces = F.copy()
    faces[1] = [4, 3, 1]
    source = geometry._parse(glb(vertices, np.vstack((faces, F[0, ::-1], [4, 4, 1]))))
    fixed, proof = draft(source)
    assert proof["after"]["closed"]
    assert proof["actions"] == {
        "merged_vertices": 1,
        "removed_degenerate": 1,
        "removed_duplicates": 1,
        "reoriented_faces": 1,
        "filled_loops": 0,
        "added_faces": 0,
    }
    assert np.array_equal(fixed.points, V) and len(fixed.colors) == 4
    assert draft(Mesh(V, F[:, ::-1]))[1]["actions"]["reoriented_faces"] == 4
    assert not draft(fixed)[1]["changed"]


def test_seams_and_disjoint_shells_are_not_welded():
    verts = np.vstack((V, V[0]))
    mesh = Mesh(verts, np.array([[0, 2, 1], [4, 1, 3], [1, 2, 3], [2, 0, 3]]))
    for attr, channels in [("colors", 3), ("uv", 2)]:
        a = np.zeros((5, channels))
        a[-1] = 1
        setattr(mesh, attr, a)
        _, actions = repair._clean(mesh, np.zeros(5, dtype=int))
        assert not actions["merged_vertices"]
        setattr(mesh, attr, None)
    mesh = Mesh(np.vstack((V, V)), np.vstack((F, F + 4)))
    _, dual = draft(mesh, keep=[0, 1])
    assert dual["after"]["parts"] == 2 and not dual["changed"]
    part, single = draft(mesh, keep=[1])
    assert single["after"]["parts"] == 1 and len(part.points) == 4


def test_ambiguous_topology_and_missing_volume_are_refused():
    with pytest.raises(ValueError, match="相邻面"):
        draft(Mesh(np.vstack((V, [[1, 1, 0]])), np.vstack((F, [0, 1, 4]))))
    with pytest.raises(ValueError, match="整个部件"):
        draft(Mesh(V[:3], np.array([[0, 0, 2], [1, 1, 2]])))
    with pytest.raises(ValueError, match="外形尺寸"):
        draft(Mesh(np.vstack((V, [[10, 0, 0]])), np.vstack((F, [0, 1, 4]))))
    with pytest.raises(ValueError, match="分叉"):
        repair._rings(np.array([[1, 2], [3, 2]]))
    with pytest.raises(ValueError, match="拆分"):
        draft(Mesh(np.vstack((V, -V[1:])), np.vstack((F, np.where(F, F + 3, 0)))))
    flat = Mesh(V[:3], F[:1])
    assert draft(flat)[1]["holes"][0]["reason"]


def test_ear_clipping_and_nested_caps():
    polygon = np.array([[0, 0], [1, 0], [2, 0], [2, 2], [1, 1], [0, 2]], float)
    for points in [polygon, polygon[::-1]]:
        tris = repair._triangulate(points)
        assert len(tris) == 4 and len(set(np.ravel(tris))) == 6
        areas = np.abs(repair._cross(*points[np.array(tris).T]))
        assert min(areas) > 0 and areas.sum() == pytest.approx(6)
    assert not repair._triangulate(np.array([[0, 0], [2, 2], [0, 2], [1, 0]], float))
    xyz = np.array(
        [[0, 0, 0], [5, 0, 0], [5, 5, 0], [0, 5, 0], [1, 1, 0], [2, 1, 0], [2, 2, 0], [1, 2, 0]],
        float,
    )
    loops = [[0, 1, 2, 3], [4, 5, 6, 7]]
    for ring in loops:
        reason, tris = repair._candidate(xyz, ring, 10, loops, set())
        assert not tris and "嵌套" in reason["reason"]
    xyz[3, 2] = 2
    assert "共面" in repair._candidate(xyz, loops[0], 10, loops, set())[0]["reason"]


@pytest.mark.parametrize(
    "bad",
    [
        None,
        False,
        [],
        {"fill": "a"},
        {"fill": ["b" * 16] * 2},
        {"fill": [False]},
        {"fill": ["abc"]},
        {"max_mm": True},
        {"max_mm": float("nan")},
        {"max_mm": 2001},
        {"max_mm": 0},
        {"command": 1},
        {"signature": "x"},
    ],
)
def test_invalid_options(bad):
    with pytest.raises(ValueError):
        repair.options(bad)


def test_indexed_repair_glb_round_trip_and_texture(tmp_path):
    buffer = io.BytesIO()
    Image.new("RGB", (3, 2), "teal").save(buffer, "PNG")
    source = Mesh(
        V,
        F[:, ::-1],
        None,
        np.array([[0, 1], [0.5, 0.75], [1, 0], [0, 0.5]], dtype=np.float32),
        buffer.getvalue(),
    )
    _, proof = draft(source)
    assert proof["after"]["closed"]
    path = tmp_path / "textured.glb"
    digest = repair.write_glb(source, path)
    loaded = read_glb(path)
    assert digest == loaded.digest and loaded.image == buffer.getvalue()
    assert loaded.colors is None and np.array_equal(source.uv, loaded.uv)
    assert np.array_equal(loaded.points, V) and np.array_equal(loaded.faces, source.faces)


def test_api_preview_binding_and_rejections(tmp_path):
    source = parent(tmp_path, glb(V, F[:-1]))
    area = source.folder
    client = api(tmp_path)
    url = "/api/jobs/" + area.name
    original = {p.name: p.read_bytes() for p in area.iterdir()}
    values = params(area / "model.glb", repair={"max_mm": 110})
    response = client.post(url + "/repair", json=values)
    assert response.status_code == 200
    key = response.json["holes"][0]["id"]
    values["repair"]["fill"] = [key]
    preview = client.post(url + "/repair", json=values).json
    assert preview["after"]["closed"]
    assert client.post(url + "/finish", json=values).status_code == 400
    values["repair"]["signature"] = preview["signature"]
    for change in (
        {"mm": 60},
        {"pose": "side"},
        {"axis": "z"},
        {"digest": "1" * 64},
        {"repair": {**values["repair"], "fill": []}},
        {"repair": {**values["repair"], "max_mm": 120}},
    ):
        assert client.post(url + "/finish", json={**values, **change}).status_code == 400
    for bad in (
        [],
        None,
        {},
        dict(values, package=True),
        dict(values, keep=[]),
        dict(values, repair=None),
    ):
        assert client.post(url + "/repair", json=bad).status_code == 400
    base = client.post(url + "/base", json=dict(values, base_mm=1))
    assert base.status_code == 200 and base.json["digest"] == values["digest"]
    assert (
        len(list(tmp_path.iterdir())) == 1
        and {p.name: p.read_bytes() for p in area.iterdir()} == original
    )
    with pytest.raises(ValueError, match="预览"):
        finish.recipe(values, analyze(read_glb(area / "model.glb")))
    job = workflow.Job.refine(source.data, dict(values, package=True), root=tmp_path)
    assert job.data["finish"]["wall"] == 1.0
    assert job.data["stages"] == ["inspect", "repair", "blender", "audit", "print"]
    job.perform("inspect")
    job.perform("repair")
    assert job.data["repair"]["actions"]["filled_loops"] == 1
    job.data["result"] = {"audit": {"intersection_pairs": 1}}
    with pytest.raises(ValueError, match="自交"):
        job.perform("print")
    assert not (job.folder / "model.3mf").exists()


def sample(client):
    data = client.get("/api/repair/example").data
    n, m = mesh_input._validate_ply(data)
    offset = data.index(b"end_header\n") + len("end_header\n")
    points = np.ndarray((n, 3), dtype="<f4", buffer=data, offset=offset, strides=(15, 4))
    faces = np.frombuffer(data, dtype=mesh_input.FACE, count=m, offset=offset + n * 15)["indices"]
    return glb(points, faces)


def test_ring_two_holes_and_persistent_centre_bore(tmp_path):
    mesh = geometry._parse(sample(api(tmp_path)))
    report = analyze(mesh)
    settings = {"digest": mesh.digest, "keep": [0], "mm": 80, "repair": {}}
    _, proof = finish.check_repair(mesh, report, settings, preview=True)
    assert len(proof["holes"]) == 2 and proof["before"]["boundary_edges"] == 8
    ids = [h["id"] for h in proof["holes"]]
    for count in (1, 2):
        settings["repair"] = {"fill": ids[:count]}
        out, partial = finish.check_repair(mesh, report, settings, preview=True)
        assert partial["after"]["boundary_edges"] == 8 - count * 4
        settings["repair"]["signature"] = partial["signature"]
        if count == 1:
            with pytest.raises(ValueError, match="开放"):
                finish.approve(mesh, report, dict(settings, package=True))
    assert partial["after"]["closed"] and len(out.faces) == 1920
    assert (
        finish.preview_base(out, {**settings, "base_mm": 4, "pose": "upright", "axis": "max"})[
            "holes"
        ]
        == 1
    )
    assert np.linalg.norm(out.points[out.faces].mean(axis=1)[:, :2], axis=1).min() > 13.9


@pytest.mark.skipif(not workflow.BLENDER.is_file(), reason="optional Blender runtime")
def test_print_gate_and_real_blender_closed_ring(tmp_path):
    client = api(tmp_path)
    blob = sample(client)
    original = parent(tmp_path, blob)
    url = "/api/jobs/" + original.folder.name
    values = params(original.folder / "model.glb", repair={})
    proof = client.post(url + "/repair", json=values).json
    values["repair"]["fill"] = [h["id"] for h in proof["holes"]]
    check = client.post(url + "/repair", json=values).json
    values["repair"]["signature"] = check["signature"]
    child = client.post(url + "/finish", json=dict(values, package=True, base_mm=0.5))
    assert child.status_code == 202, child.json
    job = wait(
        client, child.json["id"], lambda j: j["status"] not in ("queued", "running"), timeout=150
    )
    assert job["status"] == "done", job.get("error")
    assert job["progress"]["percent"] == 100 and not job["result"]["audit"]["intersection_pairs"]
    assert job["input_report"]["base"]["holes"] == 1
    folder = tmp_path / job["id"]
    assert {"repaired.glb", "repair-report.json", "model.3mf", "model.stl"} <= set(job["files"])
    assert (
        (original.folder / "model.glb").read_bytes()
        == blob
        == (folder / "original.glb").read_bytes()
    )
    report = json.loads((folder / "repair-report.json").read_text())
    assert report["repaired_digest"] == read_glb(folder / "repaired.glb").digest
    assert re.fullmatch("[a-f0-9]{64}", report["signature"])
    assert report["actions"]["filled_loops"] == 2 and report["actions"]["added_faces"] == 4
    assert job["result"]["dimensions_mm"] == pytest.approx([80, 80, 7.5])

    assert job["result"]["print_review"]["unchecked"] == ["未填写可用空间"]
    selected = client.get("/files/" + job["id"] + "/design.zip")
    with zipfile.ZipFile(io.BytesIO(selected.data)) as bundle:
        assert "repair-report.json" in bundle.namelist() and "repaired.glb" not in bundle.namelist()
    selected.close()
    archive = tmp_path / "snapshot.zip"
    archives.backup(tmp_path, archive, key=job["id"])
    restored = tmp_path / "restored"
    archives.restore(archive, restored)
    for name in ("repair-report.json", "original.glb", "repaired.glb", "model.glb", "model.3mf"):
        assert (restored / job["id"] / name).read_bytes() == (folder / name).read_bytes()


def test_print_review_distinguishes_gates_and_missing_information():
    result = {
        "closed": True,
        "floating": 0,
        "fits": True,
        "triangles": 4,
        "audit": {"intersection_pairs": 0, "thin_faces": 0, "sampled_faces": 4, "wall_mm": 1},
    }
    settings = {"repair": {"fill": []}}
    assert finish.print_review(settings, result)["state"] == "screened"
    result["audit"]["thin_faces"] = 2
    assert finish.print_review(settings, result)["state"] == "review"
    result["audit"]["intersection_pairs"] = 1
    assert finish.print_review(settings, result)["state"] == "blocked"
    del result["audit"]
    assert finish.print_review(settings, result)["state"] == "review"
