"""The HTTP importer and CLI should take the same Blender-only route."""

import hashlib
import json
import subprocess
import sys
from concurrent.futures import Future
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock

import pytest

import studio
from colab import build_h3_notebook as h3
from pipeline import colab, server, workflow
from pipeline.mesh_input import import_mesh
from tests.test_mesh_input import bundle, ply, png


@pytest.fixture
def client(tmp_path, monkeypatch):
    # Leave the persisted HTTP job queued, without racing the test process.
    monkeypatch.setattr(server.ThreadPoolExecutor, "submit", lambda *_: Future())
    monkeypatch.setattr(colab, "_h3", lambda: pytest.fail("unexpected H3 access"))
    api = server.create_app(tmp_path).test_client()
    token = api.get("/").text.split('name="studio-token" content="')[1].split('"')[0]
    api.environ_base["HTTP_X_STUDIO"] = token
    return api


@pytest.mark.parametrize("kind", ["ply", "zip"])
def test_http_mesh_import_export(client, tmp_path, kind):
    data = ply(alpha=True)
    stream = BytesIO(data)
    if kind == "zip":
        stream = bundle(
            {
                "raw.ply": data,
                "source.png": png(),
                "cutout.png": png(),
                "manifest.json": json.dumps({"format": "forma-3d-v1", "resolution": 192}),
            }
        )
        stream.seek(0)
    response = client.post("/api/jobs", data={"mesh": (stream, "model." + kind)})
    assert response.status_code == 202, response.text
    job = response.json
    assert job["stages"] == ["blender"] and job["options"]["mode"] == "mesh"
    assert job["options"]["resolution"] == (192 if kind == "zip" else None)
    base = "/files/" + job["id"] + "/"
    assert client.get(base + "raw.ply").data == data
    archive = client.get(base + "forma-3d.zip")
    if kind == "zip":
        assert "cutout.png" in job["files"] and "source.png" in job["files"]
        assert archive.status_code == 200
        assert import_mesh(BytesIO(archive.data), tmp_path / "check") == job["mesh"]
    else:
        assert job["files"] == ["raw.ply"]
        assert archive.status_code == 404


@pytest.mark.parametrize(
    "incompatible",
    [
        {"parent": "ignored"},
        {"provider": "colab"},
        {"prompt": "fox"},
        {"mode": "tripo"},
        {"reconstruction": "colab"},
        {"image": True},
    ],
)
def test_mesh_conflicts(client, tmp_path, incompatible):
    data = {"mesh": (BytesIO(ply()), "asset.ply"), **incompatible}
    if data.get("image"):
        data["image"] = (BytesIO(png()), "source.png")
    assert client.post("/api/jobs", data=data).status_code == 400
    assert not list(tmp_path.iterdir())


def test_require_mesh(client, tmp_path):
    for data in (
        {"mode": "mesh"},
        {"mode": "mesh", "image": (BytesIO(png()), "source.png")},
        {"mesh": (BytesIO(b"invalid"), "asset.zip")},
    ):
        assert client.post("/api/jobs", data=data).status_code == 400
    assert not list(tmp_path.iterdir())


def test_cli_mesh_only_runs_blender(tmp_path, monkeypatch):
    source = tmp_path / "test.ply"
    source.write_bytes(ply())
    monkeypatch.setattr(workflow, "RUNS", tmp_path)
    monkeypatch.setattr(sys, "argv", ["studio", "run", "--mesh", str(source)])
    calls = []

    def blender(self, args):
        calls.append(args)
        for name in ("model.blend", "model.glb", "preview.png", "stats.json"):
            (self.folder / name).write_text("{}")

    monkeypatch.setattr(workflow.Job, "run_command", blender)
    assert studio.main() == 0
    (args,) = calls
    assert args[0] == workflow.BLENDER and args[args.index("--input") + 1].name == "raw.ply"
    assert source.read_bytes() == ply()


@pytest.mark.parametrize("mode", ["quick", "image"])
def test_only_tripo_can_use_remote_reconstruction(mode):
    with pytest.raises(ValueError, match="TripoSR"):
        workflow.Options(prompt="box", mode=mode, reconstruction="colab").validate(False)


def test_check_before_sd_submission(tmp_path, monkeypatch):
    monkeypatch.setattr(colab, "target", lambda: "private")
    check = Mock(side_effect=colab.ColabError("未发现节点"))
    generate = Mock()
    monkeypatch.setattr(colab, "require_tripo", check)
    monkeypatch.setattr(colab, "generate", generate)
    job = workflow.Job(
        workflow.Options(prompt="vase", provider="colab", reconstruction="colab"), root=tmp_path
    )
    with pytest.raises(colab.ColabError):
        job.execute()
    generate.assert_not_called()
    assert workflow.read_job(job.folder)["status"] == "failed"


def test_h3_notebook(client, tmp_path, monkeypatch):
    assert client.get("/api/colab/notebook?kind=other").status_code == 404
    assert (
        client.get("/api/colab/notebook?kind=3d").data
        == (h3.HERE / "Generate_3D.ipynb").read_bytes()
    )
    data = json.loads(client.get("/api/colab/notebook?kind=h3").data)
    template = h3.H3 / "colab/H3_Colab_Worker.ipynb"
    if template.exists() and hashlib.sha256(template.read_bytes()).hexdigest() == h3.PIN:
        assert h3.build() == data
    cells = data["cells"]
    for cell in cells[1:]:
        assert cell["outputs"] == [] and cell["execution_count"] is None
        compile("".join(cell["source"]), "h3", "exec")
    assert "INSTALL_H3 = False" in "".join(cells[2]["source"])
    assert "ENABLE_TOKEN = True\n" in "".join(cells[4]["source"])
    runner = Mock()
    monkeypatch.setattr(subprocess, "run", runner)
    setup = "".join(cells[3]["source"])
    assert h3.install_cell() == setup
    exec(setup, {"_H3_COMFY": tmp_path, "_H3_PYTHON": sys.executable})  # noqa: S102
    node = Path(tmp_path) / "custom_nodes/forma_triposr"
    assert runner.call_count == 2
    assert (node / "__init__.py").read_bytes() == (h3.HERE / "forma_node.py").read_bytes()
    assert (node / "forma_3d.py").read_bytes() == (h3.HERE / "forma_3d.py").read_bytes()
