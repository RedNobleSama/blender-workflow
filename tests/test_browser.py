"""Opt-in, offline Chromium regression. A scratch server never reads the user's jobs."""

import os
import shutil
import subprocess
from threading import Thread

import pytest
from werkzeug.serving import make_server

from pipeline import candidates, finish, library, printing, server, slicing, trials, workflow
from tests.test_candidates import gallery, picture
from tests.test_finish import F, V, glb, params, parent
from tests.test_hull import images
from tests.test_recovery import image_fixture


@pytest.mark.skipif(os.getenv("FORMA_TEST_UI") != "1", reason="optional Chrome and playwright-core")
def test_version_workflow(tmp_path, monkeypatch):
    browser = os.getenv("FORMA_CHROME") or next(
        (
            path
            for name in ("google-chrome-stable", "google-chrome", "chromium", "chromium-browser")
            if (path := shutil.which(name))
        ),
        None,
    )
    assert browser, "Set FORMA_CHROME to a local Chrome/Chromium executable."
    root = workflow.ROOT
    assert (root / "frontend/node_modules/playwright-core").is_dir(), (
        "Run npm ci in frontend/ first."
    )

    def tetrahedron(points, faces=F):
        # The geometry reader needs only a single mesh. An actual viewer also
        # needs a scene and POSITION bounds in glTF's Y-up coordinate system.
        def scene(doc):
            doc.update(scenes=[{"nodes": [0]}], scene=0)
            p = points[:, [0, 2, 1]].copy()
            p[:, 2] *= -1
            doc["accessors"][0].update(min=p.min(axis=0).tolist(), max=p.max(axis=0).tolist())

        return glb(points, faces, change=scene)

    sample = parent(tmp_path, tetrahedron(V))
    picture(sample.folder / "preview.png", 5)
    sample.persist(files=sample.media())
    choices = []
    for size in (40, 80):
        job = workflow.Job.refine(
            sample.data,
            params(sample.folder / "model.glb", mm=size, package=size == 80),
            root=tmp_path,
        )
        job.perform("inspect")
        # Use a real binary GLB in metres. The two tetrahedra differ only in scale.
        (job.folder / "model.glb").write_bytes(tetrahedron(V * (size / 4000)))
        report = finish.inspect_result(job.folder, job.data["finish"], job.data["input_report"])
        job.publish_report(report)
        if size == 80:
            printing.export_print(job.folder, report, lambda *_: None)
        job.persist(
            status="done", stage="blender", files=job.media(), stats={"vertices": 4, "triangles": 4}
        )
        choices.append(job)
    batch = gallery(tmp_path, 4)
    for item in batch.data["candidates"]:
        picture(batch.folder / item["file"], item["index"])
    candidates.publish(batch)
    batch.persist(status="done", stage="generate", seconds={"generate": 1})
    interrupted, jobs, _ = image_fixture(tmp_path, monkeypatch)
    views = workflow.Job(workflow.Options(mode="hull"), images(), root=tmp_path)
    # A lightweight viewer fixture exercises three-view history and controls.
    # The native mesh and its topology have their own opt-in reconstruction test.
    (views.folder / "model.glb").write_bytes(tetrahedron(V))
    views.persist(
        status="done", stage="blender", seconds={"hull": 1, "blender": 1}, files=views.media()
    )
    damaged = parent(tmp_path, tetrahedron(V, F[:-1]))

    # Browser flow is independent of the optional local slicer. The CLI has its
    # own integration fixture in test_trials.
    def simulate_slice(folder, report, settings):
        assert folder == choices[-1].folder
        assert settings["machine"] == "A1 mini" and settings["material"] == "Bambu PLA Basic"
        tree = settings["support"] == "tree"
        return {
            **settings,
            "kind": "slice",
            "layer_mm": 0.2,
            "nozzle_mm": 0.4,
            "engine": "Bambu Studio 2.9.2.65",
            "layers": 400,
            "seconds": 3600 + int(tree) * 180,
            "filament_mm": 3000 + int(tree) * 280,
            "filament_g": 9.09 + int(tree) * 0.85,
            "profile_sha256": "b" * 64,
            "plate": "Textured PEI Plate",
            "infill_percent": 15,
            "used_support": tree,
            "warning": "" if tree else "局部悬空",
            "stl_sha256": "f" * 64,
        }

    monkeypatch.setattr(slicing, "choices", lambda: {"A1 mini": ["Bambu PLA Basic"]})
    monkeypatch.setattr(slicing, "run", simulate_slice)
    app = server.create_app(tmp_path)
    with make_server("127.0.0.1", 0, app, threaded=True) as local:
        thread = Thread(target=local.serve_forever, daemon=True)
        thread.start()
        try:
            run = subprocess.run(
                [
                    "node",
                    root / "frontend/check.mjs",
                    browser,
                    f"http://127.0.0.1:{local.server_port}",
                    sample.folder.name,
                    *(job.folder.name for job in choices),
                    batch.folder.name,
                    interrupted.folder.name,
                    views.folder.name,
                    damaged.folder.name,
                ],
                cwd=root,
                check=False,
                capture_output=True,
                text=True,
                timeout=200,
            )
            assert run.returncode == 0, run.stdout + run.stderr
        finally:
            local.shutdown()
            thread.join(timeout=5)
    folders = [p for p in tmp_path.iterdir() if p.is_dir()]
    assert len(folders) == 10
    from_canvas = [job for folder in folders if (job := workflow.read_job(folder)).get("canvas")]
    assert len(from_canvas) == 1
    saved = from_canvas[0]
    assert saved["status"] == "review" and saved["fill"] == 84
    assert saved["files"] == ["source.png", "cutout.png"]
    assert saved["canvas"]["handoff"]["mm"] == 76.5
    jobs.submit_image_job.assert_called_once()
    recovered = next(
        folder
        for folder in folders
        if workflow.read_job(folder)["parent"] == interrupted.folder.name
    )
    assert workflow.read_job(recovered)["files"] == ["source.png"]
    selected = next(
        folder for folder in folders if workflow.read_job(folder)["parent"] == batch.folder.name
    )
    assert workflow.read_job(selected)["status"] == "review"
    assert (selected / "source.png").read_bytes() == (batch.folder / "candidate-3.png").read_bytes()
    assert library.annotation(choices[-1].folder)["favorite"] is True
    assert library.annotation(choices[-1].folder)["tags"] == ["试印", "PLA Basic"]
    assert library.annotation(sample.folder)["revision"] == 0
    entries = trials.read(choices[-1].folder, choices[-1].data)["entries"]
    assert [r["kind"] for r in entries] == ["slice", "slice", "actual"]
    assert entries[-1]["measured_mm"] == [39.9, None, 80.2]
