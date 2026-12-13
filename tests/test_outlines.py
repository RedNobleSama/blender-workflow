"""Temporary photo cutouts never enter the queue, library, or cloud."""

from io import BytesIO

import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from pipeline import colab, prepare
from pipeline.workflow import Job
from tests.test_flow import api
from tests.test_workflow import sample

ROUTE = "/api/reference/cutout"


@pytest.fixture
def client(tmp_path, monkeypatch):
    def blocked(*args, **kwargs):
        pytest.fail("A temporary reference must not submit a job or contact H3")

    monkeypatch.setattr(colab, "_h3", blocked)
    monkeypatch.setattr(Job, "__init__", blocked)
    return api(tmp_path)


def test_photo_projection_is_private_and_has_no_history(client, tmp_path):
    privacy = PngInfo()
    privacy.add_text("prompt", "private")
    with Image.open(sample()) as image:
        source = BytesIO()
        image.save(source, format="PNG", pnginfo=privacy)
    source.seek(0)
    response = client.post(ROUTE, data={"image": (source, "private.png")})
    assert response.status_code == 200
    assert response.mimetype == "image/png" and response.headers["X-Forma-Mask"] == "alpha"
    assert response.headers["Cache-Control"] == "no-store"
    with Image.open(BytesIO(response.data)) as cut:
        assert cut.mode == "RGBA" and cut.width == cut.height and cut.width <= 1024
        assert cut.getchannel("A").getextrema() == (0, 255)
        assert not cut.info
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "case", ["forged", "metadata", "missing", "duplicate", "empty", "bad", "cloud"]
)
def test_only_one_local_photo_allowed(client, tmp_path, case):
    data = {"image": (sample(), "fox.png")}
    url = ROUTE
    if case == "metadata":
        data["filename"] = "custom"
    elif case == "missing":
        data.clear()
    elif case == "duplicate":
        data["image"] = [(sample(), "a"), (sample(), "b")]
    elif case == "empty":
        empty = BytesIO()
        Image.new("RGBA", (64, 64)).save(empty, "PNG")
        empty.seek(0)
        data["image"] = (empty, "x.png")
    elif case == "bad":
        data["image"] = (BytesIO(b"<svg/>"), "x.png")
    elif case == "cloud":
        url += "?provider=colab"
    response = client.post(url, data=data, headers={"X-Studio": "bad"} if case == "forged" else {})
    assert response.status_code == (403 if case == "forged" else 400)
    assert not list(tmp_path.iterdir())


def test_no_model_uses_transparent_fallback(client, monkeypatch, tmp_path):
    def offline(*args):
        raise RuntimeError("private error")

    monkeypatch.setattr(prepare, "session", offline)
    jpeg = BytesIO()
    Image.new("RGB", (102, 70), (210, 120, 10)).save(jpeg, "JPEG")
    jpeg.seek(0)
    response = client.post(ROUTE, data={"image": (jpeg, "example.jpg")})
    assert response.status_code == 400
    assert "透明" in response.json["error"] and "private" not in response.text
    assert client.post(ROUTE, data={"image": (sample(), "local.png")}).status_code == 200
    assert not list(tmp_path.iterdir())
