"""Flat-base cutting keeps disconnected footprints, openings and metric scale."""

import json

import numpy as np
import pytest

from pipeline import base, finish, geometry, workflow
from pipeline.geometry import Mesh
from tests.test_finish import F, V, glb, params, parent
from tests.test_flow import api


def square_tube():
    """A 4 × 4 × 4 tube with a 2 × 2 axial opening, sharp corners and no seam."""
    vertices = []
    for z in (0, 2, 4):
        for r in (2, 1):
            vertices.extend((x * r, y * r, z) for x, y in [(-1, -1), (1, -1), (1, 1), (-1, 1)])
    faces = []

    def strip(a, b):
        for i in range(4):
            j = (i + 1) % 4
            faces.extend([[a + i, a + j, b + i], [b + i, a + j, b + j]])

    for i in (0, 8):
        strip(i, i + 8)
        strip(i + 12, i + 4)
    strip(4, 0)
    strip(16, 20)
    return np.array(vertices, dtype="f4"), np.array(faces, dtype="i4")


def test_metric_contacts():
    assert base.measure(Mesh(V, F), 20) == {"area_mm2": 1200, "patches": 1, "triangles": 1}
    assert base.measure(Mesh(-V, F[:, ::-1]), 20)["patches"] == 0
    two = Mesh(np.vstack([V, V + [4, 0, 0]]), np.vstack([F, F + 4]))
    assert base.measure(two, 2) == {"area_mm2": 24, "patches": 2, "triangles": 2}
    tube = Mesh(*square_tube())
    assert geometry.analyze(tube)["closed"]
    assert base.measure(tube, 1) == {"area_mm2": 12, "patches": 1, "triangles": 8}


@pytest.mark.parametrize("depth", [0.5, 1, 2, 2.5, 3.75])
def test_hole_at_and_between_original_vertex_planes(depth):
    m = Mesh(*square_tube())
    result, rings, areas = base.section(m, depth, 1)
    assert sorted(areas) == pytest.approx([-4, 16])
    assert len(rings) == 2
    assert all(len(set(r)) == len(r) for r in rings)
    assert result.points[:, 2].min() == depth
    assert np.ptp(result.points[:, 2]) == pytest.approx(4 - depth)
    assert len(set(result.faces.ravel())) == len(result.points)
    assert geometry.analyze(result)["boundary_edges"] == sum(map(len, rings))
    assert base.measure(result, 1)["patches"] == 0


def test_split_attributes_and_single_cap():
    colors = V / 4
    src = Mesh(V, F, colors, colors[:, :2], b"image")
    opened, rings, areas = base.section(src, 1, 1)
    assert len(rings) == 1 and len(rings[0]) == 3
    assert areas == pytest.approx([3 * 0.75**2])
    assert len(opened.points) == 4 and len(opened.faces) == 3
    np.testing.assert_allclose(opened.colors, opened.points / 4)
    np.testing.assert_allclose(opened.uv, opened.points[:, :2] / 4)
    assert opened.image == src.image

    def reordered(points, edges, faces, mode, epsilon):
        assert len(points) == 3 and len(edges) == 3 and not faces
        return (), (), [[0, 1, 2]], [[2], [0], [1]], (), ()

    closed = base.seal(opened, rings, sum(areas), reordered)
    assert geometry.analyze(closed)["closed"]
    assert base.measure(closed, 1)["area_mm2"] == pytest.approx(1.6875)
    np.testing.assert_equal(src.points, V)


def test_cap_rejects_nonbijective_triangulation():
    opened, rings, areas = base.section(Mesh(V, F), 1, 1)
    with pytest.raises(ValueError, match="轮廓"):
        base.seal(opened, rings, sum(areas), lambda *a: ((), (), [], [[0], [1], []], (), ()))


def test_near_vertex_uses_bounded_snap():
    src = Mesh(*square_tube())
    # Slightly below the original ring, a cut would make short, thin triangles.
    op, rings, areas = base.section(src, 1.9996, 1, scale=1)
    assert sorted(areas) == pytest.approx([-4, 16])
    assert len(op.points) == 16 and sum(map(len, rings)) == 8
    op, rings, areas = base.section(src, 1.9996, 1, scale=100)
    assert len(op.points) > 16 and sum(map(len, rings)) == 16
    assert op.points[:, 2].min() == pytest.approx(1.9996)


@pytest.mark.parametrize(
    "value", [True, False, "1", [], {}, 0, -1, 0.009, float("inf"), float("nan"), 80, 200]
)
def test_invalid_trim_rejected_before_queueing(tmp_path, value):
    old = parent(tmp_path)
    cfg = params(old.folder / "model.glb", base_mm=value)
    with pytest.raises(ValueError, match="深度"):
        workflow.Job.refine(old.data, cfg, root=tmp_path)
    assert list(tmp_path.iterdir()) == [old.folder]


def test_disallow_lost_part_and_open_mesh(tmp_path):
    old = parent(tmp_path, glb(np.vstack((V, V * 0.1 + [5, 0, 0])), np.vstack((F, F + 4))))
    cfg = params(old.folder / "model.glb", base_mm=10, keep=[0, 1])
    with pytest.raises(ValueError, match="完全移除"):
        workflow.Job.refine(old.data, cfg, root=tmp_path)
    old = parent(tmp_path, glb(V, F[1:]))
    cfg = params(old.folder / "model.glb", base_mm=2)
    with pytest.raises(ValueError, match="闭合"):
        workflow.Job.refine(old.data, cfg, root=tmp_path)
    with pytest.raises(ValueError, match="切断"):
        base.section(Mesh(V, F), 0.5, 2)


@pytest.mark.parametrize("pose", ["upright", "invert", "side", "back"])
def test_preview_auth_does_not_change_inputs(tmp_path, pose):
    doc = glb(*square_tube())
    old = parent(tmp_path, doc)
    client = api(tmp_path)
    url = f"/api/jobs/{old.folder.name}/base"
    cfg = params(old.folder / "model.glb", base_mm=10, axis="z", pose=pose)
    assert client.post(url, json=cfg, headers={"X-Studio": "wrong"}).status_code == 403
    assert client.get(url).status_code == 405
    assert client.post(url, json={**cfg, "digest": "3" * 64}).status_code == 400
    assert client.post(url, json={**cfg, "base_mm": None}).status_code == 400
    assert client.post(url, json={**cfg, "base_mm": 99}).status_code == 400
    res = client.post(url, json=cfg)
    assert res.status_code == 200, res.text
    j = res.json
    assert j["dimensions_mm"] == pytest.approx([4 * 80 / 3.5, 4 * 80 / 3.5, 80])
    if pose in ("upright", "invert"):
        assert (j["patches"], j["holes"]) == (1, 1)
        assert j["area_mm2"] == pytest.approx(12 * (80 / 3.5) ** 2)
        assert j["original_mm2"] == pytest.approx(4800)
    else:
        assert (j["patches"], j["holes"]) == (1, 0)
    for ring in j["rings"]:
        assert np.all((np.array(ring) >= 0) & (np.array(ring) <= 1))
    assert list(tmp_path.iterdir()) == [old.folder]
    assert (old.folder / "model.glb").read_bytes() == doc


def test_result_is_verified_against_trim_preview(tmp_path):
    original = parent(tmp_path)
    cfg = params(original.folder / "model.glb", base_mm=1, pose="invert", package=True)
    version = workflow.Job.refine(original.data, cfg, root=tmp_path)
    version.perform("inspect")
    preview = version.data["input_report"]["base"]
    assert preview["original_mm2"] == 0
    assert "rings" not in preview
    (version.folder / "model.glb").write_bytes(glb(V * 0.02, F))
    with pytest.raises(ValueError, match="预览不符"):
        finish.inspect_result(version.folder, version.data["finish"], version.data["input_report"])


@pytest.mark.skipif(not workflow.BLENDER.is_file(), reason="optional Blender runtime")
def test_real_blender_preserves_through_hole(tmp_path):
    old = parent(tmp_path, glb(*square_tube()))
    cfg = params(old.folder / "model.glb", base_mm=10, axis="z", package=True)
    job = workflow.Job.refine(old.data, cfg, root=tmp_path)
    job.execute()
    assert job.data["status"] == "done"
    r = job.data["result"]
    assert r["closed"] and r["parts"] == 1
    assert r["dimensions_mm"] == pytest.approx([4 * 80 / 3.5, 4 * 80 / 3.5, 80], abs=0.001)
    assert r["base"]["patches"] == 1
    assert r["base"]["area_mm2"] == pytest.approx(12 * (80 / 3.5) ** 2, rel=1e-5)
    assert r["volume_cm3"] == pytest.approx(12 * (80 / 3.5) ** 2 * 80 / 1000, rel=1e-5)
    assert r["quality"]["degenerate_faces"] == 0
    mesh = geometry.read_glb(job.folder / "model.glb")
    # No bottom face may occupy the centre of the original opening.
    bottom = mesh.faces[(mesh.points[:, 2] == 0)[mesh.faces].all(axis=1)]
    assert len(bottom) == r["base"]["triangles"]
    assert (np.abs(mesh.points[bottom].mean(axis=1)[:, :2]).max(axis=1) > 0.0228).all()
    for f in ["model.stl", "model.3mf", "model.blend", "model.glb"]:
        assert f in job.data["files"]
    report = json.loads((job.folder / "mesh-report.json").read_text())
    assert report["input"]["base"]["holes"] == 1
    assert report["settings"]["base_mm"] == 10
    assert report["result"]["base"] == r["base"]


def test_restore_collinear_runs_and_keep_every_original_id():
    corners, runs = base._straight_runs(
        Mesh(
            np.array([[0, 0, 0], [1, 0, 0], [2, 0, 0], [1, 1, 0], [0, 2, 0], [0, 1, 0]], float), F
        ),
        [[0, 1, 2, 3, 4, 5]],
    )
    assert corners == [[0, 2, 4]]
    faces = base._restore_runs(corners, runs)
    assert len(faces) == 4 and set(np.ravel(faces)) == set(range(6))
    with pytest.raises(base.RimError):
        base._restore_runs([[1, 2, 3]], {(5, 6): [4]})
