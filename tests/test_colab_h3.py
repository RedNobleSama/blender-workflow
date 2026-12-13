"""Exercise the actual H3 client against a loopback-only ComfyUI fixture."""

import os
import re
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import Mock

import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo

ROOT = Path(__file__).resolve().parents[1]
H3_ROOT = Path(os.getenv("H3_STUDIO_ROOT") or ROOT.parent / "h3-colab-studio").resolve()
pytestmark = pytest.mark.skipif(
    not (H3_ROOT / "h3_studio/cli.py").is_file(), reason="H3 Colab Studio is not installed"
)


@pytest.mark.parametrize("case", ["sdxl", "sd15", "sd15-set", "missing-sdxl"])
def test_colab_roundtrip(tmp_path, case):
    # H3 binds global storage paths on first import. Each case needs a fresh interpreter.
    result = subprocess.run(
        [sys.executable, "-B", "-m", "tests.test_colab_h3", str(tmp_path), case],
        cwd=ROOT,
        env={**os.environ, "H3_STUDIO_ROOT": str(H3_ROOT)},
        timeout=30,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _exercise(worker, runs, case):
    from pipeline import server, workflow

    app = server.create_app(runs=runs)
    app.testing = True
    client = app.test_client()
    home = client.get("/")
    token = re.search(r'name="studio-token"\s+content="([^"]+)"', home.text).group(1)
    headers = {"X-Studio": token}
    assert client.post("/api/colab/check").status_code == 403
    assert not worker.requests
    check = client.post("/api/colab/check", headers=headers)
    assert check.status_code == 200 and check.json["ok"]
    missing = case == "missing-sdxl"
    assert check.json["engines"]["sdxl"] is (not missing)
    assert check.json["engines"]["sd15"] is True

    # Catch attempted local fallback even if the subprocess itself would have failed.
    workflow.Job.run_command = Mock(side_effect=AssertionError("Unexpected local generation"))
    form = {
        "mode": "image",
        "provider": "colab",
        "engine": "sdxl" if missing else case,
        "prompt": "blue teapot",
        "negative": "text, watermark",
        "style": "0",
        "seed": "42",
    }
    if case == "sd15-set":
        form.update(engine="sd15", candidates="3")
    if case == "sd15":
        form.update(steps="18", cfg="6.5")
    posted = client.post("/api/jobs", headers=headers, data=form)
    assert posted.status_code == 202
    key = posted.json["id"]
    responses = [home, check, posted]
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        status = client.get(f"/api/jobs/{key}")
        responses.append(status)
        state = status.json
        if state["status"] in ("done", "failed"):
            break
        time.sleep(0.1)
    else:
        raise AssertionError("Timed out waiting for the loopback image job")

    folder = runs / key
    responses.append(client.get("/api/jobs"))
    visible = b"".join(r.data for r in responses)
    for name in ("job.json", "run.log"):
        visible += (folder / name).read_bytes()
    assert worker.token.encode() not in visible
    assert worker.url.removeprefix("http://").encode() not in visible
    workflow.Job.run_command.assert_not_called()
    assert worker.requests and all(r["authenticated"] for r in worker.requests)
    paths = [r["path"] for r in worker.requests]
    if missing:
        assert state["status"] == "failed" and "SDXL" in state["error"]
        assert "/prompt" not in paths and "/view" not in paths
        assert not (folder / "source.png").exists()
        return

    assert state["status"] == "done", state.get("error")
    assert "source.png" in state["files"]
    count = int(form.get("candidates", "1"))
    assert paths.count("/prompt") == count and "/view" in paths
    if count > 1:
        assert state["files"] == ["source.png", "candidate-2.png", "candidate-3.png"]
        assert [entry["h3_job_id"] for entry in state["candidates"]] == [
            r["id"] for r in worker.prompts
        ]
        assert [r["seed"] for r in worker.prompts] == [42, 43, 44]
        for name in state["files"]:
            with Image.open(folder / name) as image:
                assert "workflow" not in image.info
    record = worker.prompts[-1]
    assert state["h3_job_id"] == record["id"]
    assert record["prompt"] == form["prompt"] and record["negative_prompt"] == form["negative"]
    assert record["seed"] == 42 + count - 1
    assert record["steps"] == int(form.get("steps", 25))
    assert record["cfg"] == float(form.get("cfg", 7))
    index = 0 if case == "sdxl" else 1
    assert record["checkpoint"] == worker.checkpoints[index]
    assert record["width"] == record["height"] == (1024, 512)[index]
    with Image.open(folder / "source.png") as image:
        assert image.size == (64, 64)
        assert image.convert("RGB").getpixel((0, 0)) == (20, 130, 240)
        assert "workflow" not in image.info


if __name__ == "__main__":
    from tests.fake_colab import CHECKPOINTS, fake_colab

    base = Path(sys.argv[1])
    case = sys.argv[2]
    png = base / "fixture.png"
    metadata = PngInfo()
    metadata.add_text("workflow", "private fixture metadata")
    Image.new("RGB", (64, 64), (20, 130, 240)).save(png, pnginfo=metadata)
    available = CHECKPOINTS[1:] if case == "missing-sdxl" else CHECKPOINTS
    with fake_colab(png, checkpoints=available) as worker:
        os.environ.update(worker.env)
        _exercise(worker, base / "runs", case)
