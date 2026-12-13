"""IPv4 access to Forma must preserve the existing browser and desktop boundaries."""

import re
import sys
from concurrent.futures import Future
from unittest.mock import Mock

import pytest
import waitress

import studio
from pipeline import server, workflow


def test_cli_resolves_host_per_installation(tmp_path, monkeypatch):
    monkeypatch.setattr(workflow, "ROOT", tmp_path)
    monkeypatch.setattr(workflow, "RUNS", tmp_path)
    monkeypatch.delenv("FORMA_HOST", raising=False)
    listen = Mock()
    monkeypatch.setattr(waitress, "serve", listen)

    def start(expected, *args):
        monkeypatch.setattr(sys, "argv", ["studio", *args])
        assert studio.main() == 0
        assert listen.call_args.kwargs["host"] == expected
        return listen.call_args.args[0].test_client()

    client = start("127.0.0.1")
    assert client.get("/", base_url="http://192.0.2.8:8765").status_code == 400
    setting = tmp_path / ".runtime" / "serve-host"
    setting.parent.mkdir()
    setting.write_text("0.0.0.0\n")
    client = start("0.0.0.0")
    assert client.get("/", base_url="http://192.0.2.8:8765").status_code == 200
    other = tmp_path / "other"
    other.mkdir()
    start("0.0.0.0", "serve", "--port", "8766", "--library", str(other))
    assert listen.call_args.kwargs["port"] == 8766
    monkeypatch.setenv("FORMA_HOST", "192.0.2.3")
    client = start("192.0.2.3", "serve")
    assert client.get("/", base_url="http://192.0.2.3:8765").status_code == 200
    assert client.get("/", base_url="http://192.0.2.8:8765").status_code == 400
    start("127.0.0.1", "serve", "--host", "localhost")
    start("0.0.0.0", "serve", "--host", "0.0.0.0")
    assert setting.read_text() == "0.0.0.0\n"


@pytest.mark.parametrize("value", ["", "*", "0.0.0.0:8765", "192.168.0.0/24", "registry.invalid"])
def test_invalid_bind_address_never_starts_a_listener(monkeypatch, value):
    listen = Mock()
    monkeypatch.setattr(waitress, "serve", listen)
    monkeypatch.setattr(sys, "argv", ["studio", "serve", "--host", value])
    with pytest.raises(SystemExit) as err:
        studio.main()
    assert err.value.code == 2
    listen.assert_not_called()


def test_wildcard_allows_ipv4_hosts_but_not_arbitrary_domains(tmp_path, monkeypatch):
    monkeypatch.setattr(server.socket, "gethostname", lambda: "forma-test")
    client = server.create_app(tmp_path, host="0.0.0.0").test_client()
    for host in ("localhost", "127.0.0.1", "forma-test.local", "192.168.42.7", "203.0.113.1"):
        res = client.get("/api/jobs", headers={"Host": host + ":8765"})
        assert res.status_code == 200 and res.json["jobs"] == []
    for host in ("external.invalid", "192.168.42.7.invalid", "999.888.111.1"):
        assert client.get("/", headers={"Host": host}).status_code == 400
        assert client.get("/static/app.js", headers={"Host": host}).status_code == 400


def test_remote_can_submit_and_download_but_not_launch_desktop_apps(tmp_path, monkeypatch):
    pool = Mock()
    pool.submit.return_value = Future()
    monkeypatch.setattr(server, "ThreadPoolExecutor", lambda **kwargs: pool)
    client = server.create_app(tmp_path, host="0.0.0.0").test_client()
    assert "127.0.0.1:8190" in client.get("/").text
    client.environ_base.update(REMOTE_ADDR="198.51.100.7", HTTP_X_FORWARDED_FOR="127.0.0.1")
    base = "http://192.0.2.3:8765"
    home = client.get("/", base_url=base)
    assert "<body data-remote" in home.text and "下载 Blender 工程" in home.text
    assert "127.0.0.1:8190" not in home.text
    assert "Access-Control-Allow-Origin" not in home.headers
    assert home.headers["Cross-Origin-Resource-Policy"] == "same-origin"
    data = {"prompt": "blue vase", "mode": "image"}
    assert client.post("/api/jobs", base_url=base, data=data).status_code == 403
    token = re.search('name="studio-token" content="([^"]+)"', home.text)[1]
    client.environ_base.update(HTTP_X_STUDIO=token)
    response = client.post("/api/jobs", base_url=base, data=data)
    assert response.status_code == 202
    key = response.json["id"]
    assert client.get(f"/api/jobs/{key}", base_url=base).json["status"] == "queued"
    for action in ("open", "open-bambu"):
        res = client.post(f"/api/jobs/{key}/{action}", base_url=base)
        assert res.status_code == 403 and "下载" in res.json["error"]
    assert client.get("/api/colab/notebook?kind=3d", base_url=base).status_code == 200
