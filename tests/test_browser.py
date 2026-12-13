"""Opt-in, offline Chromium regression. A scratch server never reads the user's jobs."""

import os
import shutil
import subprocess
from threading import Thread

import pytest
from werkzeug.serving import make_server

from pipeline import candidates, finish, library, server, workflow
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
            sample.data, params(sample.folder / "model.glb", mm=size), root=tmp_path
        )
        job.perform("inspect")
        # Use a real binary GLB in metres. The two tetrahedra differ only in scale.
        (job.folder / "model.glb").write_bytes(tetrahedron(V * (size / 4000)))
        report = finish.inspect_result(job.folder, job.data["finish"], job.data["input_report"])
        job.publish_report(report)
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
