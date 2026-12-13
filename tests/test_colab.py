"""No model loading, no network access and no user H3 data in these checks."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pipeline import colab
from pipeline.server import create_app
from pipeline.workflow import Job, Options, read_job


def test_notebook_only_needs_local_prompt(tmp_path, monkeypatch):
    monkeypatch.setattr(colab, "_h3", lambda: pytest.fail("must not contact H3"))
    client = create_app(runs=tmp_path).test_client()
    token = client.get("/").text.split('name="studio-token" content="')[1].split('"')[0]
    params = {
        "provider": "colab",
        "prompt": "ceramic vase",
        "style": "0",
        "seed": "0",
        "negative": "text",
        "colab_url": "ignored",
        "colab_token": "ignored",
    }
    url = "/api/colab/recipe"
    assert client.post(url, data=params).status_code == 403
    headers = {"X-Studio": token}
    out = client.post(url, data=params, headers=headers)
    assert out.json == {
        "prompt": "ceramic vase",
        "negative_prompt": "text",
        "steps": 25,
        "cfg": 7.0,
        "seed": 0,
        "engine": "sdxl",
    }
    assert "attachment" in out.headers["Content-Disposition"]
    assert client.get("/api/colab/notebook").status_code == 200
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "invalid",
    [
        {"provider": "unlisted"},
        {"engine": "h3"},
        {"cfg": float("nan")},
        {"cfg": 0},
        {"cfg": 21},
        {"steps": 101},
        {"steps": 0},
        {"provider": "local", "cfg": 7.0},
    ],
)
def test_invalid_remote_options(invalid):
    with pytest.raises(ValueError):
        Options(**{"prompt": "vase", "provider": "colab", **invalid}).validate(False)


def test_uploaded_image_cannot_be_sent_to_colab():
    with pytest.raises(ValueError):
        Options(provider="colab").validate(True)


def test_queue_does_not_follow_changed_target(monkeypatch, tmp_path):
    cfg = Mock()
    cfg.load_config.side_effect = [{"colab_url": "first"}, {"colab_url": "second"}]
    jobs = Mock()
    monkeypatch.setattr(colab, "_h3", lambda: (cfg, jobs, None))
    job = Job(Options(prompt="vase", provider="colab"), root=tmp_path)
    with pytest.raises(colab.ColabError, match="地址已变化"):
        job.execute()
    jobs.submit_image_job.assert_not_called()
    assert read_job(job.folder)["status"] == "failed"
    assert "first" not in (job.folder / "job.json").read_text()


def test_remote_sync_timeout_never_resubmits(tmp_path, monkeypatch):
    config = SimpleNamespace(load_config=lambda: {"colab_url": "private"})
    jobs = Mock()
    jobs.submit_image_job.return_value = {"id": "unique"}
    monkeypatch.setattr(colab, "_h3", lambda: (config, jobs, None))
    monkeypatch.setattr(colab, "TIMEOUT", 0)
    job = Job(Options(prompt="vase", provider="colab"), root=tmp_path)
    with pytest.raises(colab.ColabError, match="避免重复"):
        job.execute()
    jobs.submit_image_job.assert_called_once()
    assert read_job(job.folder)["h3_job_id"] == "unique"
    assert not job.source.exists()


def test_error_is_sanitized(monkeypatch):
    config = SimpleNamespace(load_config=lambda: {"colab_url": "private"})
    client = Mock()
    error = RuntimeError("raw body with secret")
    error.status = 401
    client.check_connection.side_effect = error
    monkeypatch.setattr(colab, "_h3", lambda: (config, None, client))
    with pytest.raises(colab.ColabError, match="鉴权") as info:
        colab.check()
    assert "secret" not in str(info.value)
    assert "private" not in str(info.value)
