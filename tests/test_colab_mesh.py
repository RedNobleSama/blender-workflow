"""Exercise Forma's mesh client against H3's real HTTP transport, entirely on loopback."""

import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from tests.fake_colab import fake_colab
from tests.test_mesh_input import ply

ROOT = Path(__file__).resolve().parents[1]
H3_ROOT = Path(os.getenv("H3_STUDIO_ROOT") or ROOT.parent / "h3-colab-studio").resolve()
pytestmark = pytest.mark.skipif(
    not (H3_ROOT / "h3_studio/cli.py").is_file(), reason="H3 Colab Studio is not installed"
)


def roundtrip(worker, cutout, output):
    # Each Python process binds H3's storage paths at first import.
    result = subprocess.run(
        [sys.executable, "-B", "-m", "tests.test_colab_mesh", str(cutout), str(output)],
        cwd=ROOT,
        env={**os.environ, **worker.env, "H3_STUDIO_ROOT": str(H3_ROOT)},
        capture_output=True,
        timeout=20,
        text=True,
        check=False,
    )
    visible = result.stdout + result.stderr
    assert worker.url.removeprefix("http://") not in visible
    if worker.token:
        assert worker.token not in visible
        assert all(record["authenticated"] for record in worker.requests)
    assert result.returncode == 0, visible
    return json.loads(result.stdout)


@pytest.fixture
def paths(tmp_path):
    cutout = tmp_path / "private-name.png"
    image = Image.new("RGBA", (64, 64), (55, 140, 240, 110))
    image.putpixel((1, 1), (22, 17, 20, 0))
    metadata = PngInfo()
    metadata.add_text("workflow", "private prompt")
    image.save(cutout, pnginfo=metadata)
    mesh = tmp_path / "fixture.ply"
    mesh.write_bytes(ply(alpha=True))
    folder = tmp_path / "job"
    folder.mkdir()
    return cutout, mesh, folder / "raw.ply"


def test_h3_tripo_mesh_roundtrip(paths):
    cutout, mesh, output = paths
    with fake_colab(cutout, mesh_path=mesh) as worker:
        state = roundtrip(worker, cutout, output)
        assert not state["preflight_error"] and not state["error"]
        assert output.read_bytes() == mesh.read_bytes()
        assert state["result"]["vertices"] == 3
        assert state["result"]["faces"] == 1
        assert state["result"]["resolution"] == 192
        (upload,) = worker.uploads
        (prompt,) = worker.mesh_prompts
        name = upload["filename"]
        assert re.fullmatch(r"forma-[0-9a-f]{32}\.png", name)
        assert name == prompt["filename"] and prompt["resolution"] == 192
        assert not worker.prompts
        with Image.open(io.BytesIO(upload["data"])) as image:
            assert image.mode == "RGBA"
            assert image.getpixel((0, 0)) == (55, 140, 240, 110)
            assert image.getpixel((1, 1)) == (0, 0, 0, 0)
            assert "workflow" not in image.info
        assert any(event.get("mesh_job_id") == prompt["id"] for event in state["events"])
        assert any(event.get("mesh_phase") for event in state["events"])
        routes = [record["path"] for record in worker.requests]
        assert routes[:2] == ["/object_info/FormaTripoSR"] * 2
        assert routes.count("/prompt") == 1 and routes.count("/view") == 1
        assert f"/history/{prompt['id']}" in routes


@pytest.mark.parametrize("case", ["missing-node", "missing-token"])
def test_h3_mesh_preflight_fails_before_upload(paths, case):
    cutout, mesh, output = paths
    with fake_colab(
        cutout,
        mesh_path=None if case == "missing-node" else mesh,
        require_auth=case != "missing-token",
    ) as worker:
        state = roundtrip(worker, cutout, output)
        assert state["preflight_error"] and state["error"]
        assert not output.exists()
        assert not worker.uploads and not worker.mesh_prompts
        assert all(request["method"] == "GET" for request in worker.requests)
        if case == "missing-node":
            assert [request["path"] for request in worker.requests] == [
                "/object_info/FormaTripoSR"
            ] * 2


@pytest.mark.parametrize(
    "case", ["remote-error", "wrong-sha", "invalid-ply", "wrong-marker", "wrong-filename"]
)
def test_h3_mesh_rejects_failed_or_invalid_output(paths, case):
    cutout, mesh, output = paths
    if case == "invalid-ply":
        mesh.write_bytes(b"ply\nmissing elements")
    with fake_colab(cutout, mesh_path=mesh) as worker:

        def edit(entry):
            if case == "remote-error":
                # Service diagnostics may contain private fields. Never show them to the user.
                message = f"private diagnostic: {worker.url} {worker.token}"
                entry["status"] = {
                    "completed": False,
                    "status_str": "error",
                    "messages": [["execution_error", {"exception_message": message}]],
                }
                entry["outputs"] = {}
            if case == "wrong-marker":
                entry["prompt"][3]["h3_request_id"] = "different-request"
            if case == "wrong-filename":
                entry["outputs"]["forma"]["forma_mesh"][0]["filename"] = "other-result.ply"
            if case == "wrong-sha":
                entry["outputs"]["forma"]["forma_mesh"][0]["sha256"] = "0" * 64

        worker.edit_mesh_history = edit
        state = roundtrip(worker, cutout, output)
        assert not state["preflight_error"] and state["error"]
        assert not list(output.parent.iterdir())
        assert len(worker.mesh_prompts) == len(worker.uploads) == 1
        assert sum(r["path"] == "/view" for r in worker.requests) == int(
            case in {"wrong-sha", "invalid-ply"}
        )


if __name__ == "__main__":
    from pipeline import colab

    colab.POLL_SECONDS = 0.01
    colab.TIMEOUT = 3
    url = colab.target()
    report = {"preflight_error": "", "error": "", "events": []}

    def progress(**event):
        report["events"].append(event)

    try:
        colab.require_tripo(url)
    except colab.ColabError as exc:
        report["preflight_error"] = str(exc)
    try:
        report["result"] = colab.reconstruct(
            Path(sys.argv[1]), Path(sys.argv[2]), 192, url, progress
        )
    except colab.ColabError as exc:
        report["error"] = str(exc)
    print(json.dumps(report))
