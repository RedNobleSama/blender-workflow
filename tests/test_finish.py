"""Local GLB → selection → Blender → Bambu handoff, with no hardware or network."""

import base64
import json
import os
import re
import struct
import subprocess
import zipfile
from xml.etree import ElementTree

import numpy as np
import pytest

from pipeline import geometry, printing, server, workflow
from pipeline.geometry import Mesh, analyze, read_glb
from pipeline.workflow import Job, Options
from tests.test_flow import api, wait

V = np.array([[0, 0, 0], [2, 0, 0], [0, 3, 0], [0, 0, 4]], dtype="<f4")
F = np.array([[0, 2, 1], [0, 1, 3], [1, 2, 3], [2, 0, 3]], dtype="<i4")


def glb(points=V, faces=F, change=None):
    """Write local, colored, indexed triangles with the GLB Y-up convention."""
    xyz = np.asarray(points, dtype="<f4")[:, [0, 2, 1]].copy()
    xyz[:, 2] *= -1
    arrays = [xyz, np.full_like(xyz, 0.5), np.asarray(faces, dtype="<u2").ravel()]
    binary = b"".join(x.tobytes() for x in arrays)
    views, accessors = [], []
    for i, x in enumerate(arrays):
        views.append(
            {"buffer": 0, "byteOffset": sum(y.nbytes for y in arrays[:i]), "byteLength": x.nbytes}
        )
        accessors.append(
            {
                "bufferView": i,
                "type": "SCALAR" if i == 2 else "VEC3",
                "count": len(x),
                "componentType": 5123 if i == 2 else 5126,
            }
        )
    description = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(binary)}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "COLOR_0": 1}, "indices": 2}]}],
        "bufferViews": views,
        "accessors": accessors,
    }
    if change:
        change(description)
    doc = json.dumps(description).encode()
    doc += b" " * (-len(doc) % 4)
    binary += b"\0" * (-len(binary) % 4)
    return (
        struct.pack("<4sIII4s", b"glTF", 2, len(doc) + len(binary) + 28, len(doc), b"JSON")
        + doc
        + struct.pack("<I4s", len(binary), b"BIN\0")
        + binary
    )


def parent(root, binary=None):
    sample = Job(Options(prompt="fixture"), root=root)
    path = sample.folder / "model.glb"
    path.write_bytes(binary or glb())
    sample.persist(status="done", files=["model.glb"])
    return sample


def params(path, **more):
    return dict({"digest": read_glb(path).digest, "mm": 80, "keep": [0]}, **more)


def test_components_bow_ties_and_winding():
    good = analyze(Mesh(V, F))
    assert good["closed"] and good["parts"][0]["volume"] == pytest.approx(4)
    opened = analyze(Mesh(V, F[:-1]))
    assert not opened["closed"]
    assert opened["boundary_edges"] == opened["non_manifold_edges"] == 3
    inside = analyze(Mesh(V, F[:, ::-1]))
    assert not inside["closed"] and inside["parts"][0]["volume"] < 0
    swapped = F.copy()
    swapped[0] = swapped[0, ::-1]
    assert analyze(Mesh(V, swapped))["inconsistent_edges"] == 3
    degenerate = analyze(Mesh(V, np.vstack((F, [0, 0, 1]))))
    assert degenerate["degenerate_faces"] == 1 and not degenerate["closed"]
    # Two closed solids touching only at one shared index have no bad edges.
    both = np.vstack((F, np.where(F, F + 3, 0)[:, ::-1]))
    bow = analyze(Mesh(np.vstack((V, -V[1:])), both))
    assert bow["non_manifold_edges"] == 0 and bow["split_vertices"] == 1
    assert not bow["closed"]


def test_glb_coordinate_selection_and_frozen_input(tmp_path):
    two = glb(np.vstack((V, V * 0.2 + [0, 0, 6])), np.vstack((F, F + 4)))
    old = parent(tmp_path, two)
    source = old.folder / "model.glb"
    mdl = read_glb(source)
    np.testing.assert_array_equal(mdl.points[:4], V)
    out = analyze(mdl, preview=True)
    assert out["closed"] and out["colors"] and not out["texture"]
    ids = np.frombuffer(base64.b64decode(out["vertex_parts"]), dtype="<u2")
    assert ids.tolist() == [0] * 4 + [1] * 4
    child = Job.refine(old.data, params(source, keep=[1], package=True), root=tmp_path)
    assert child.data["stages"] == ["inspect", "blender", "print"]
    assert child.data["parent"] == old.data["id"]
    assert child.data["files"] == ["original.glb", "recipe.json"]
    source.unlink()
    assert (child.folder / "original.glb").read_bytes() == two
    child.perform("inspect")
    assert child.data["input_report"]["retained"] == 1
    assert child.data["input_report"]["selection_bounds"][0] == [0, 0, 6]


@pytest.mark.parametrize(
    "data",
    [
        b"",
        glb()[:-1],
        glb(faces=F + 4),
        glb(points=np.full_like(V, np.nan)),
        glb(change=lambda d: d["nodes"][0].update(translation=[1, 2, 3])),
        glb(change=lambda d: d["buffers"][0].update(uri="out.bin")),
        glb(change=lambda d: d.update(images=[{"uri": "file:///example.png"}])),
        glb(change=lambda d: d["accessors"][0].update(count=10**10)),
        glb(change=lambda d: d["accessors"][0].update(byteOffset=-4)),
        glb(change=lambda d: d["bufferViews"][0].update(byteStride=12)),
    ],
    ids=[
        "empty",
        "short",
        "bounds",
        "nan",
        "transformed",
        "uri",
        "image",
        "huge",
        "offset",
        "stride",
    ],
)
def test_invalid_glb(tmp_path, data):
    path = tmp_path / "model.glb"
    path.write_bytes(data)
    with pytest.raises(ValueError):
        read_glb(path)


@pytest.mark.parametrize(
    "changes",
    [
        {"keep": []},
        {"keep": [True]},
        {"keep": [0, 0]},
        {"keep": [1]},
        {"keep": [-1]},
        {"mm": 0},
        {"mm": True},
        {"mm": float("inf")},
        {"mm": float("nan")},
        {"mm": 2001},
        {"axis": "x", "mm": 1500},
        {"axis": "w"},
        {"pose": "unknown"},
        {"ratio": 10},
        {"package": 1},
        {"bed": [256, 256]},
        {"bed": [1, 0, 0]},
        {"bed": ["180", 180, 180]},
        {"digest": "f" * 64},
        {"filename": "../unsafe.stl"},
    ],
)
def test_invalid_settings_do_not_leave_partial_jobs(tmp_path, changes):
    old = parent(tmp_path)
    with pytest.raises(ValueError):
        Job.refine(old.data, params(old.folder / "model.glb", **changes), root=tmp_path)
    assert list(tmp_path.iterdir()) == [old.folder]


def test_open_mesh_requires_model_only(tmp_path):
    old = parent(tmp_path, glb(faces=F[:-1]))
    source = old.folder / "model.glb"
    with pytest.raises(ValueError, match="开放"):
        Job.refine(old.data, params(source, package=True), root=tmp_path)
    child = Job.refine(old.data, params(source, package=False), root=tmp_path)
    assert child.data["stages"] == ["inspect", "blender"]


def test_exports_match_coordinate_by_coordinate(tmp_path):
    path = tmp_path / "model.glb"
    path.write_bytes(glb(V / 50))
    report = analyze(read_glb(path))
    updates = []
    printing.export_print(tmp_path, report, lambda *args: updates.append(args))
    stl = (tmp_path / "model.stl").read_bytes()
    assert struct.unpack_from("<I", stl, 80) == (4,) and len(stl) == 284
    records = np.frombuffer(stl, dtype=printing.STL_RECORD, offset=84)
    np.testing.assert_allclose(records["triangle"], (V * 20)[F], atol=1e-5)
    np.testing.assert_allclose(np.linalg.norm(records["normal"], axis=1), 1)
    with zipfile.ZipFile(tmp_path / "model.3mf") as z:
        assert set(z.namelist()) == {"[Content_Types].xml", "_rels/.rels", "3D/3dmodel.model"}
        root = ElementTree.fromstring(z.read("3D/3dmodel.model"))
        assert root.get("unit") == "millimeter"
        assert root.find(".//{*}item").get("objectid") == root.find(".//{*}object").get("id")
        points = np.array([[float(v.get(k)) for k in "xyz"] for v in root.iterfind(".//{*}vertex")])
        faces = [[int(t.get("v" + k)) for k in "123"] for t in root.iterfind(".//{*}triangle")]
        np.testing.assert_allclose(points[faces], records["triangle"], atol=1e-5)
    assert updates[-1] == ("校验打印文件", 1, 1)
    path.write_bytes(glb(V / 100))
    with pytest.raises(ValueError, match="变化"):
        printing.export_print(tmp_path, report, lambda *a: None)


def test_interrupted_package_is_unpublished(tmp_path):
    path = tmp_path / "model.glb"
    path.write_bytes(glb())

    def cancel(phase, *_):
        if "3MF" in phase:
            raise workflow.worker.StopRequested()

    with pytest.raises(workflow.worker.StopRequested):
        printing.export_print(tmp_path, analyze(read_glb(path)), cancel)
    assert list(tmp_path.iterdir()) == [path]


def test_api_token_stale_unpublished_and_symlink(tmp_path):
    old = parent(tmp_path)
    client = api(tmp_path)
    url = "/api/jobs/" + old.folder.name
    path = old.folder / "model.glb"
    data = params(path)
    assert client.get(url + "/inspect").json["digest"] == data["digest"]
    assert client.post(url + "/finish", json=data, headers={"X-Studio": "wrong"}).status_code == 403
    assert client.post(url + "/finish", data={"mm": "80"}).status_code == 400
    assert client.post(url + "/finish", data=b" " * 66000).status_code == 400
    for _ in range(7):
        assert client.post(url + "/finish", json=dict(data, mm=-10)).status_code == 400
    assert client.post(url + "/open-bambu").status_code == 400
    assert list(tmp_path.iterdir()) == [old.folder]
    path.write_bytes(glb(V / 5))
    response = client.post(url + "/finish", json=data)
    assert response.status_code == 400 and "变化" in response.json["error"]
    old.persist(files=[])
    assert client.get(url + "/inspect").status_code == 400
    old.persist(files=["model.glb"], status="running")
    assert client.get(url + "/inspect").status_code == 400
    old.persist(status="done")
    path.rename(tmp_path / "hidden")
    path.symlink_to(tmp_path / "hidden")
    assert client.get(url + "/inspect").status_code == 400
    assert client.post(url + "/finish", json=data).status_code == 400
    assert client.get("/files/" + old.folder.name + "/model.glb").status_code == 404


def test_only_launch_published_package_on_request(tmp_path, monkeypatch):
    old = parent(tmp_path)
    client = api(tmp_path)
    key = old.folder.name
    url = "/api/jobs/" + key + "/open-bambu"
    path = old.folder / "model.3mf"
    path.write_bytes(b"fixture")
    events = []
    monkeypatch.setattr(server.subprocess, "Popen", lambda args, **kw: events.append((args, kw)))
    monkeypatch.setenv("FORMA_BAMBU_STUDIO", "relative")
    assert not client.get("/api/jobs").json["bambu"]
    assert client.post(url).status_code == 400
    old.persist(files=["model.3mf"])
    assert client.post(url).status_code == 409
    exe = tmp_path / "Bambu Studio"
    exe.touch(mode=0o755)
    monkeypatch.setenv("FORMA_BAMBU_STUDIO", str(exe))
    for field in ("DISPLAY", "WAYLAND_DISPLAY"):
        monkeypatch.delenv(field, raising=False)
    assert client.get("/api/jobs").json["bambu"]
    assert client.post(url).status_code == 409 and not events
    monkeypatch.setenv("DISPLAY", ":0")
    assert client.post(url, headers={"X-Studio": "wrong"}).status_code == 403
    assert client.post(url).status_code == 200
    assert len(events) == 1 and events[0][0] == [exe, path.resolve()]
    assert events[0][1]["start_new_session"] is True
    assert not events[0][1].get("shell")
    path.unlink()
    path.symlink_to(exe)
    assert client.post(url).status_code == 400 and len(events) == 1


def test_history_search_can_find_older_parents(tmp_path):
    sample = parent(tmp_path)
    client = api(tmp_path)
    for i in range(62):
        key = f"20991230-192020-{i:06x}"
        folder = tmp_path / key
        folder.mkdir()
        record = {**sample.data, "id": key, "created": i, "parent": sample.folder.name}
        (folder / "job.json").write_text(json.dumps(record))
    assert len(client.get("/api/jobs").json["jobs"]) == 60
    records = client.get("/api/jobs?scope=history").json["jobs"]
    assert len(records) == 63
    assert sample.folder.name in {j["id"] for j in records}


@pytest.mark.skipif(not workflow.BLENDER.is_file(), reason="optional Blender runtime")
def test_real_blender_and_optional_bambu_info(tmp_path):
    original = glb(np.vstack((V, V + [10, 10, 10])), np.vstack((F, F + 4)))
    old = parent(tmp_path, original)
    client = api(tmp_path)
    url = "/api/jobs/" + old.folder.name
    values = params(
        old.folder / "model.glb", pose="side", axis="z", mm=42.5, package=True, bed=[50] * 3
    )
    response = client.post(url + "/finish", json=values)
    assert response.status_code == 202
    key = response.json["id"]
    job = wait(client, key, lambda j: j["status"] not in ("queued", "running"), timeout=150)
    assert job["status"] == "done", job.get("error")
    assert job["progress"]["percent"] == 100
    assert job["parent"] == old.folder.name
    assert (old.folder / "model.glb").read_bytes() == original
    report = job["result"]
    assert report["dimensions_mm"] == pytest.approx([85, 63.75, 42.5])
    assert report["parts"] == 1 and report["triangles"] == 4
    assert report["closed"] and not report["floating"] and report["fits"] is False
    folder = tmp_path / key
    assert json.loads((folder / "mesh-report.json").read_text())["result"] == report
    assert read_glb(folder / "model.glb").colors is not None
    # Open a relocated copy. No external sources, absolute texture paths or GUI needed.
    relocated = tmp_path / "relocated.blend"
    (folder / "model.blend").replace(relocated)
    check = """
import bpy
u=bpy.context.scene.unit_settings
assert u.system=='METRIC' and u.length_unit=='MILLIMETERS' and u.scale_length==1
o=bpy.context.active_object
assert o.data.color_attributes and len(o.data.vertices)==4
assert abs(o.dimensions.z-0.0425)<1e-6
assert abs(min(v.co.z for v in o.data.vertices))<1e-6
"""
    subprocess.run(
        [
            workflow.BLENDER,
            "-b",
            "--factory-startup",
            "--disable-autoexec",
            "--python-exit-code",
            "1",
            relocated,
            "--python-expr",
            check,
        ],
        timeout=120,
        check=True,
    )
    slicer = printing.studio_path() if os.environ.get("FORMA_TEST_BAMBU") == "1" else None
    for filename in ("model.3mf", "model.stl"):
        download = client.get(f"/files/{key}/{filename}")
        assert download.status_code == 200
        assert "attachment" in download.headers["Content-Disposition"]
        assert download.data == (folder / filename).read_bytes()
        if not slicer:
            continue
        home = tmp_path / "home"
        home.mkdir(exist_ok=True)
        env = {
            **os.environ,
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(home),
            "XDG_CACHE_HOME": str(home),
            "XDG_DATA_HOME": str(home),
            "DISPLAY": "",
            "WAYLAND_DISPLAY": "",
        }
        output = subprocess.run(
            [slicer, "--info", folder / filename],
            check=True,
            timeout=60,
            env=env,
            cwd=home,
            text=True,
            capture_output=True,
        ).stdout
        for axis, value in zip("xyz", report["dimensions_mm"]):
            got = re.search(rf"size_{axis}\s*=\s*([\d.]+)", output)
            assert got and float(got[1]) == pytest.approx(value, abs=0.001)
        assert re.search(r"manifold\s*=\s*yes", output)
        assert re.search(r"number_of_facets\s*=\s*4\b", output)


def test_overhang_direction_and_build_plate_exclusion():
    # Horizontal lower faces on the bed are excluded. An identical one above it is flagged.
    v = V * 0.001
    face = F[:1]
    assert geometry.overhangs(Mesh(v, face))["triangles"] == 0
    floating = np.vstack((v + [0, 0, 0.001], [0, 0, 0]))
    risk = geometry.overhangs(Mesh(floating, face))
    assert risk["percent"] == 100 and risk["area_mm2"] == 3
    assert geometry.overhangs(Mesh(floating, face[:, ::-1]))["triangles"] == 0
    assert geometry.overhangs(Mesh(floating, F[1:2]))["triangles"] == 0
    assert geometry.overhangs(Mesh(floating, F))["triangles"] == 1
