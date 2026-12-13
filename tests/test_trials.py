"""Local estimates and physical measurements must remain distinct and version-bound."""

import io
import json
import os
import subprocess
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest

from pipeline import archives, finish, printing, slicing, trials, workflow
from tests.test_finish import V, glb, params, parent
from tests.test_flow import api

SETTINGS = {"machine": "A1 mini", "material": "Bambu PLA Basic", "support": "tree"}
SAMPLE = {
    **SETTINGS,
    "plate": "纹理 PEI 板",
    "nozzle_mm": 0.4,
    "layer_mm": 0.2,
    "outcome": "finished",
    "measured_mm": [39.85, None, 80.25],
    "note": "首层有轻微外扩",
}


def make_print(tmp_path):
    source = parent(tmp_path, glb())
    job = workflow.Job.refine(
        source.data, params(source.folder / "model.glb", mm=80, package=True), root=tmp_path
    )
    job.perform("inspect")
    (job.folder / "model.glb").write_bytes(glb(V * 0.02))
    report = finish.inspect_result(job.folder, job.data["finish"], job.data["input_report"])
    job.publish_report(report)
    printing.export_print(job.folder, report, lambda *_: None)
    (job.folder / "model.blend").write_bytes(b"project")
    job.persist(
        status="done", stage="blender", files=job.media(), stats={"vertices": 4, "triangles": 4}
    )
    return job


def measure(client, job, revision=0, index=None, **changes):
    return client.post(
        "/api/jobs/" + job.folder.name + "/trials",
        json={"revision": revision, "index": index, "trial": {**SAMPLE, **changes}},
    )


def test_offline_entry_edit_history_and_archive(tmp_path, monkeypatch):
    monkeypatch.setattr(slicing, "presets", dict)
    job = make_print(tmp_path)
    key = job.folder.name
    url = "/api/jobs/" + key
    client = api(tmp_path)
    original = {f.name: f.read_bytes() for f in job.folder.iterdir()}
    assert client.get(url + "/trials").json == {"book": trials.empty(job.data), "profiles": {}}
    assert not (job.folder / trials.NAME).exists()
    assert client.post(url + "/trials", json={}, headers={"X-Studio": ""}).status_code == 403
    assert client.post(url + "/slice", json={}, headers={"X-Studio": ""}).status_code == 403
    assert (
        client.post(url + "/slice", json={"revision": 0, "settings": SETTINGS}).status_code == 400
    )
    assert client.get("/api/jobs/" + job.data["parent"] + "/trials").status_code == 400
    first = measure(client, job)
    assert first.status_code == 200
    entry = first.json["book"]["entries"][0]
    assert entry["kind"] == "actual" and entry["measured_mm"] == SAMPLE["measured_mm"]
    assert entry["updated"] == entry["created"]
    assert measure(client, job).status_code == 409
    changed = measure(client, job, 1, 0, note="  已复测  ").json["book"]
    assert len(changed["entries"]) == 1 and changed["entries"][0]["note"] == "已复测"
    assert changed["entries"][0]["created"] == entry["created"]
    book = measure(client, job, 2, outcome="failed", note="中途脱落", measured_mm=[None] * 3).json[
        "book"
    ]
    assert book["revision"] == 3 and len(book["entries"]) == 2
    assert api(tmp_path).get(url + "/trials").json["book"] == book
    summary = client.get("/api/jobs?scope=history").json["jobs"][0]
    assert summary["trials"] == {"slices": 0, "actual": 2}
    assert "已复测" not in str(summary)
    for f, b in original.items():
        assert (job.folder / f).read_bytes() == b
    assert client.get("/files/" + key + "/" + trials.NAME).status_code == 404
    package = client.get("/files/" + key + "/design.zip")
    assert package.status_code == 200
    with zipfile.ZipFile(io.BytesIO(package.data)) as z:
        assert trials.NAME not in z.namelist()
    archive = tmp_path / "test.forma.zip"
    info = archives.backup(tmp_path, archive, key=key)
    restored = tmp_path / "new"
    assert archives.restore(archive, restored) == info
    assert api(restored).get(url + "/trials").json["book"] == book


@pytest.mark.parametrize(
    "changes",
    [
        {"kind": "slice"},
        {"slice_number": 1},
        {"slice_number": True},
        {"slice_number": 0},
        {"slice_number": 501},
        {"slice_number": "2"},
        {"elapsed_seconds": True},
        {"elapsed_seconds": 1.1},
        {"elapsed_seconds": 0},
        {"elapsed_seconds": 31_536_001},
        {"used_g": 0},
        {"used_g": float("inf")},
        {"used_g": "20"},
        {"used_g": True},
        {"machine": "  "},
        {"layer_mm": True},
        {"layer_mm": float("inf")},
        {"support": "auto"},
        {"material": "A\nB"},
        {"note": "x" * 321},
        {"measured_mm": [0, 1, 1]},
        {"measured_mm": [1, 2]},
        {"measured_mm": [None] * 3},
        {"measured_mm": [1, 2, "3"]},
        {"measured_mm": [1, float("nan"), None]},
        {"nozzle_mm": -1},
        {"outcome": "failed"},
        {"outcome": "failed", "note": "", "measured_mm": [None] * 3},
    ],
)
def test_no_invalid_measurement(tmp_path, changes):
    job = make_print(tmp_path)
    assert measure(api(tmp_path), job, **changes).status_code == 400
    assert not (job.folder / trials.NAME).exists()


def test_partial_usage_and_cost_of_interrupted_print(tmp_path):
    job = make_print(tmp_path)
    client = api(tmp_path)
    no_dims = {"measured_mm": [None] * 3}
    a = measure(client, job, **no_dims, elapsed_seconds=90, used_g=None)
    assert a.status_code == 200
    b = measure(client, job, 1, **no_dims, used_g=12.345, elapsed_seconds=None)
    assert b.status_code == 200
    c = measure(
        client,
        job,
        2,
        **no_dims,
        outcome="failed",
        note="中途停止",
        used_g=3.55,
        elapsed_seconds=351,
    )
    assert c.status_code == 200
    rows = trials.read(job.folder, job.data)["entries"]
    assert [(r["elapsed_seconds"], r["used_g"]) for r in rows] == [
        (90, None),
        (None, 12.345),
        (351, 3.55),
    ]
    assert (
        measure(client, job, 3, **no_dims, outcome="failed", note="", used_g=2).status_code == 400
    )
    assert measure(client, job, 3, slice_number=1).status_code == 400
    assert trials.read(job.folder, job.data)["revision"] == 3


def test_simultaneous_measurements(tmp_path):
    job = make_print(tmp_path)
    client = api(tmp_path)

    def submit(i):
        with client.application.test_client() as c:
            c.environ_base.update(client.environ_base)
            return measure(c, job, note=str(i)).status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sorted(pool.map(submit, range(4))) == [200, 409, 409, 409]
    assert trials.read(job.folder, job.data)["revision"] == 1


@pytest.mark.parametrize(
    "damage", ["truncated", "foreign", "symlink", "too_big", "unknown", "digest"]
)
def test_keep_broken_trial_file_and_original_mesh(tmp_path, damage):
    job = make_print(tmp_path)
    client = api(tmp_path)
    doc = measure(client, job).json["book"]
    path = job.folder / trials.NAME
    if damage == "truncated":
        path.write_bytes(b"{")
    elif damage == "too_big":
        path.write_bytes(b" " * (trials.MAX_SIZE + 1))
    elif damage == "symlink":
        path.unlink()
        path.symlink_to(job.folder / "model.glb")
    else:
        if damage == "foreign":
            doc["job"] = job.data["parent"]
        if damage == "unknown":
            doc["entries"][0]["file"] = "../other"
        if damage == "digest":
            doc["digest"] = "f" * 64
        path.write_text(json.dumps(doc))
    data = path.read_bytes()
    assert client.get("/api/jobs?scope=history").json["jobs"][0]["trials"]["unreadable"]
    assert measure(client, job, 1).status_code == 409
    assert client.get("/api/jobs/" + job.folder.name).status_code == 200
    assert path.read_bytes() == data
    with pytest.raises(ValueError):
        archives.backup(tmp_path, tmp_path / "test.zip")


def fake_install(tmp_path, monkeypatch):
    exe = tmp_path / "AppRun"
    exe.write_bytes(b"")
    monkeypatch.setattr(printing, "studio_path", lambda: exe)
    name = "Bambu Lab A1 mini 0.4 nozzle"
    for kind, title in (
        ("machine", name),
        ("process", "0.20mm Standard @BBL A1M"),
        ("filament", "Bambu PLA Basic @BBL A1M"),
    ):
        p = tmp_path / "resources/profiles/BBL" / kind / (title + ".json")
        p.parent.mkdir(parents=True)
        values = {
            "machine": {"machine_max_speed_x": ["500", "200"]},
            "filament": {
                "filament_density": ["1.26"],
                "filament_diameter": ["1.75"],
                "filament_max_volumetric_speed": ["21"],
            },
            "process": {
                "sparse_infill_density": "15%",
                "inner_wall_speed": ["300"],
                "outer_wall_speed": ["200"],
                "sparse_infill_speed": ["270"],
                "wall_loops": "2",
            },
        }
        (p.parent / "shared.json").write_text(json.dumps({"name": "shared", **values[kind]}))
        (p.parent / "derived.json").write_text(
            json.dumps({"name": "derived", "inherits": "shared"})
        )
        p.write_text(
            json.dumps(
                {
                    "name": title,
                    "inherits": "derived",
                    "type": kind,
                    "from": "system",
                    "instantiation": "true",
                    "nozzle_diameter": ["0.4"],
                    "compatible_printers": [name],
                }
            )
        )


def fake_result(args, *, cwd, env, **kwargs):
    assert kwargs["timeout"] == slicing.TIMEOUT
    assert env["HOME"] == env["TMPDIR"] == str(cwd)
    assert set(env) == {
        "HOME",
        "TMPDIR",
        "XDG_CONFIG_HOME",
        "XDG_CACHE_HOME",
        "XDG_DATA_HOME",
        "LC_ALL",
        "PATH",
    }
    assert args[-1].parent == cwd and args[-1].name == "model.stl"
    process = Path(args[args.index("--load-settings") + 1].split(";")[1])
    assert process.parent == cwd and json.loads(process.read_text())["enable_support"] == "1"
    assert json.loads(process.read_text())["sparse_infill_density"] == "15%"
    assert json.loads(process.read_text())["curr_bed_type"] == "Textured PEI Plate"
    assert "inherits" not in json.loads(process.read_text())
    filament = Path(args[args.index("--load-filaments") + 1])
    assert filament.parent == cwd and json.loads(filament.read_text())["filament_density"] == [
        "1.26"
    ]
    assert args[args.index("--orient") + 1] == "0"
    (cwd / "result.json").write_text(
        json.dumps(
            {
                "sliced_plates": [
                    {
                        "id": 1,
                        "objects": [{"triangle_count": 4, "bbox": {"height": 80.0}}],
                        "warning_message": "private path",
                    }
                ],
                "return_code": 0,
                "layer_height": 0.20000000298,
            }
        )
    )
    (cwd / "plate_1.gcode").write_text(
        "; BambuStudio 02.09.02.65\n; total layer number: 400\n"
        "; total filament length [mm] : 1202.25\n; total filament weight [g] : 3.64\n"
        "; filament_density = 1.26\n; filament_diameter = 1.75\n; filament_max_volumetric_speed = 21\n"
        "; inner_wall_speed = 300\n; outer_wall_speed = 200\n; sparse_infill_speed = 270\n"
        "; sparse_infill_density = 15%\n; wall_loops = 2\n; machine_max_speed_x = 500,200\n"
        "; curr_bed_type = Textured PEI Plate\n"
        "; model printing time: 1h 2m 3s; total estimated time: 1h 3m 5s\n"
        "; layer_height = 0.2\n; nozzle_diameter = 0.4\n; enable_support = 1\n"
        "; support_type = tree(auto)\n; printer_settings_id = Bambu Lab A1 mini 0.4 nozzle\n"
        "; print_settings_id = 0.20mm Standard @BBL A1M\n"
        '; filament_settings_id = "Bambu PLA Basic @BBL A1M"\n; FEATURE: Support interface\n'
        "not metadata or a real command\n"
    )
    return subprocess.CompletedProcess(args, 0)


def test_edited_usage_matches_the_saved_setup_in_this_version(tmp_path, monkeypatch):
    job = make_print(tmp_path)
    fake_install(tmp_path, monkeypatch)
    client = api(tmp_path)
    monkeypatch.setattr(slicing.subprocess, "run", fake_result)
    url = "/api/jobs/" + job.folder.name
    resp = client.post(url + "/slice", json={"revision": 0, "settings": SETTINGS})
    assert resp.status_code == 200
    for field, value in (
        ("machine", "X1"),
        ("material", "other"),
        ("support", "none"),
        ("nozzle_mm", 0.6),
        ("layer_mm", 0.1),
        ("plate", ""),
    ):
        assert measure(client, job, 1, slice_number=1, **{field: value}).status_code == 400
    data = {"slice_number": 1, "used_g": 5.3, "elapsed_seconds": 3700}
    assert measure(client, job, 1, **data).status_code == 200
    res = measure(client, job, 2, 1, **{**data, "used_g": 5.5})
    assert res.status_code == 200
    doc = res.json["book"]
    assert doc["entries"][1]["used_g"] == 5.5 and doc["entries"][1]["slice_number"] == 1
    assert measure(client, job, 3, 1, slice_number=2).status_code == 400
    assert measure(client, job, 3, 1, slice_number=3).status_code == 400
    copied = tmp_path / "test.forma.zip"
    restored = tmp_path / "restored"
    archives.backup(tmp_path, copied, key=job.folder.name)
    archives.restore(copied, restored)
    assert trials.read(restored / job.folder.name, job.data) == doc
    doc["entries"][1]["machine"] = "changed"
    (job.folder / trials.NAME).write_text(json.dumps(doc))
    with pytest.raises(ValueError):
        archives.backup(tmp_path, tmp_path / "broken.forma.zip")


def test_estimate_is_private_and_provenance_is_checked(tmp_path, monkeypatch):
    job = make_print(tmp_path)
    fake_install(tmp_path, monkeypatch)
    client = api(tmp_path)
    key = job.folder.name
    url = "/api/jobs/" + key
    profiles = client.get(url + "/trials").json["profiles"]
    assert profiles == {"A1 mini": ["Bambu PLA Basic"]}
    calls = []

    def run(args, **kwargs):
        calls.append(kwargs["cwd"])
        return fake_result(args, **kwargs)

    monkeypatch.setattr(slicing.subprocess, "run", run)

    def submit(rev=0, **settings):
        return client.post(
            url + "/slice", json={"settings": {**SETTINGS, **settings}, "revision": rev}
        )

    for changes in (
        {"material": "../tmp/profile"},
        {"machine": ["A1"]},
        {"support": "custom"},
        {"process": "file"},
    ):
        assert submit(**changes).status_code == 400
    assert not calls
    res = submit()
    assert res.status_code == 200, res.json
    book = res.json["book"]
    row = book["entries"][0]
    assert row["layers"] == 400 and row["seconds"] == 3785
    assert row["machine"] == "A1 mini" and row["filament_mm"] == 1202.25 and row["used_support"]
    assert row["engine"] == "Bambu Studio 2.9.2.65"
    assert row["warning"] and "private path" not in res.text and "command" not in res.text
    assert submit().status_code == 409
    assert measure(client, job, 1, 0).status_code == 400
    assert len(calls) == 1 and not calls[0].exists()
    assert not list(tmp_path.rglob("*.gcode"))
    assert client.get("/api/jobs?scope=history").json["jobs"][0]["trials"] == {
        "slices": 1,
        "actual": 0,
    }
    bundle = tmp_path / "estimate.forma.zip"
    archives.backup(tmp_path, bundle)
    to = tmp_path / "restored"
    archives.restore(bundle, to)
    assert trials.read(to / key, job.data) == book
    assert b"command" not in (to / key / trials.NAME).read_bytes()


@pytest.mark.parametrize(
    "defect",
    [
        "different_stl",
        "different_glb",
        "missing_stl",
        "linked_stl",
        "printer",
        "material",
        "height",
        "triangles",
        "zero_layers",
        "missing_plate",
        "nonzero",
        "timeout",
        "wrong_support",
        "no_time",
        "weight",
        "bed",
        "infill",
        "speed",
        "pose",
        "density",
    ],
)
def test_slice_failure_leaves_nothing_and_releases_slot(tmp_path, monkeypatch, defect):
    fake_install(tmp_path, monkeypatch)
    job = make_print(tmp_path)
    client = api(tmp_path)
    file = job.folder / ("model.glb" if defect == "different_glb" else "model.stl")
    before = file.read_bytes()
    if defect.startswith("different"):
        file.write_bytes(before[:-1] + bytes([before[-1] ^ 1]))
    if defect == "missing_stl":
        file.unlink()
    if defect == "linked_stl":
        file.rename(tmp_path / "real.stl")
        file.symlink_to(tmp_path / "real.stl")
    dirs = []

    def fail(args, **kwargs):
        cwd = kwargs["cwd"]
        dirs.append(cwd)
        result = fake_result(args, **kwargs)
        if defect == "nonzero":
            return subprocess.CompletedProcess(args, 12)
        if defect == "timeout":
            raise subprocess.TimeoutExpired(args, 1)
        if defect == "missing_plate":
            (cwd / "result.json").write_text("{}")
        if defect == "pose":
            path = cwd / "result.json"
            path.write_text(path.read_text().replace('"height": 80.0', '"height": 40.0'))
        if defect == "triangles":
            path = cwd / "result.json"
            path.write_text(path.read_text().replace('"triangle_count": 4', '"triangle_count": 44'))
        path = cwd / "plate_1.gcode"
        bad = {
            "printer": ("A1 mini", "P1S"),
            "material": ("Basic", "other"),
            "height": ("0.2\n", "0.16\n"),
            "wrong_support": ("tree(auto)", "normal(auto)"),
            "zero_layers": ("number: 400", "number: 0"),
            "no_time": ("total estimated time", "unknown"),
            "weight": ("weight [g] : 3.64", "weight [g] : 0.00"),
            "density": ("density = 1.26", "density = 0"),
            "infill": ("15%", "20%"),
            "speed": ("inner_wall_speed = 300", "inner_wall_speed = 60"),
            "bed": ("Textured PEI Plate", "Cool Plate"),
        }
        if defect in bad:
            path.write_text(path.read_text().replace(*bad[defect]))
        return result

    monkeypatch.setattr(slicing.subprocess, "run", fail)
    url = "/api/jobs/" + job.folder.name + "/slice"
    req = {"settings": SETTINGS, "revision": 0}
    assert client.post(url, json=req).status_code == 400
    assert not (job.folder / trials.NAME).exists()
    assert all(not d.exists() for d in dirs)
    if defect.endswith(("stl", "glb")):
        assert not dirs
        file.unlink(missing_ok=True)
        file.write_bytes(before)
    monkeypatch.setattr(slicing.subprocess, "run", fake_result)
    assert client.post(url, json=req).status_code == 200


def test_same_version_change_during_slicing(tmp_path, monkeypatch):
    fake_install(tmp_path, monkeypatch)
    job = make_print(tmp_path)
    client = api(tmp_path)
    started, done = Event(), Event()

    def blocking(*args, **kwargs):
        started.set()
        assert done.wait(timeout=5)
        return fake_result(*args, **kwargs)

    monkeypatch.setattr(slicing.subprocess, "run", blocking)

    def submit():
        with client.application.test_client() as c:
            c.environ_base.update(client.environ_base)
            return c.post(
                "/api/jobs/" + job.folder.name + "/slice",
                json={"settings": SETTINGS, "revision": 0},
            )

    with ThreadPoolExecutor() as pool:
        req = pool.submit(submit)
        try:
            assert started.wait(timeout=5)
            assert submit().status_code == 429
            assert measure(client, job).status_code == 200
        finally:
            done.set()
        assert req.result(timeout=5).status_code == 409
    book = trials.read(job.folder, job.data)
    assert book["revision"] == 1 and book["entries"][0]["kind"] == "actual"


@pytest.mark.skipif(os.getenv("FORMA_TEST_BAMBU") != "1", reason="Optional local Bambu Studio CLI")
def test_offline_bambu_estimate(tmp_path):
    job = make_print(tmp_path)
    client = api(tmp_path)
    for i, mode in enumerate(("none", "tree")):
        response = client.post(
            "/api/jobs/" + job.folder.name + "/slice",
            json={"settings": {**SETTINGS, "support": mode}, "revision": i},
        )
        assert response.status_code == 200, response.json
        row = response.json["book"]["entries"][-1]
        assert row["layers"] > 0 and row["filament_mm"] > 0 and row["seconds"] > 0
        assert row["machine"] == SETTINGS["machine"] and row["support"] == mode
    assert not list(tmp_path.rglob("*.gcode"))


@pytest.mark.parametrize(
    "parent_name", ["derived", "undefined", "../parent", "/absolute", "sub/config"]
)
def test_reject_profile_cycles_or_missing_local_parents(tmp_path, parent_name):
    profile = tmp_path / "derived.json"
    profile.write_text(json.dumps({"name": "derived", "inherits": parent_name}))
    with pytest.raises(ValueError, match="继承"):
        slicing._expand(profile)


@pytest.mark.parametrize("file", ["model.glb", "model.stl"])
def test_archive_checks_trial_against_its_actual_files(tmp_path, monkeypatch, file):
    job = make_print(tmp_path)
    fake_install(tmp_path, monkeypatch)
    monkeypatch.setattr(slicing.subprocess, "run", fake_result)
    record = slicing.run(job.folder, job.data["result"], SETTINGS)
    trials.save(job.folder, job.data, record, revision=0)
    (job.folder / file).write_bytes(b"later replacement")
    with pytest.raises(ValueError, match="不匹配"):
        archives.backup(tmp_path, tmp_path / "test.zip")
