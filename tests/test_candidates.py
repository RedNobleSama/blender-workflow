"""Reference sets, measured progress and reproducible branching without model weights."""

import sys

import pytest

import studio
from pipeline import candidates, colab, progress, worker, workflow
from pipeline.workflow import Job, Options, read_job
from tests.test_flow import api, wait
from tests.test_workflow import sample


def gallery(root, count=3, **kwargs):
    return Job(
        Options(
            mode="image", prompt="a clay fox", candidates=count, seed=2**32 - 1, steps=2, **kwargs
        ),
        root=root,
    )


def picture(path, number):
    # A unique valid image for each index so a silent fallback to #1 is detected.
    from PIL import Image

    with Image.open(sample()) as im:
        im.putpixel((16, 16), (number, 73, 100, 255))
        im.save(path, "PNG")


def simulate(args, stage, log, timeout, update, check):
    assert stage == "generate"
    targets = [args[i + 1] for i, v in enumerate(args) if v in ("--output", "--extra-output")]
    steps = int(args[args.index("--steps") + 1])
    for i, path in enumerate(targets):
        check()
        update(progress.measure(stage, f"FORMA_EVENT sd {i * steps} {steps * len(targets)}"))
        picture(path, i + 1)


@pytest.mark.parametrize(
    "changes",
    [{"candidates": x} for x in (True, False, -1, 0, 5, 2.1, "3", None)]
    + [
        {"seed": True},
        {"seed": 0.5},
        {"steps": 3.5},
        {"mode": "tripo"},
        {"mode": "quick"},
        {"review": True},
    ],
)
def test_invalid_sets_rejected_before_creating_files(tmp_path, changes):
    with pytest.raises(ValueError):
        Job(
            Options(**{"prompt": "fox", "candidates": 2, "mode": "image", **changes}), root=tmp_path
        )
    assert not list(tmp_path.iterdir())


def test_set_uses_one_worker_and_independent_seeds(tmp_path, monkeypatch):
    job = gallery(tmp_path, 4)
    images = job.data["candidates"]
    assert [c["seed"] for c in images] == [4294967295, 0, 1, 2]
    calls, events = [], []

    def observe(args, stage, log, timeout, update, check):
        calls.append(args)

        def event(signal):
            update(signal)
            state = read_job(job.folder)
            events.append((state["files"], state["activity"], state["progress"]["percent"]))

        simulate(args, stage, log, timeout, event, check)

    monkeypatch.setattr(worker, "run", observe)
    done = read_job(job.execute())
    assert len(calls) == 1 and calls[0].count("--extra-output") == 3
    assert done["status"] == "done" and done["progress"]["percent"] == 100
    assert done["stages"] == ["generate"]
    names = ["source.png", "candidate-2.png", "candidate-3.png", "candidate-4.png"]
    assert done["files"] == names
    assert [e[0] for e in events] == [names[:i] for i in range(4)]
    assert all(
        data["total"] == 8 and data["current"] == 2 * i and f"{i + 1}/4" in data["label"]
        for i, (_, data, _) in enumerate(events)
    )
    assert [e[2] for e in events] == [10, 30, 50, 70]
    frozen = {f: f.read_bytes() for f in job.folder.iterdir()}
    # The public index is authoritative. Never trust a filename from a manifest.
    done["candidates"][1]["file"] = "../wrong.png"
    child = Job.resume(done, "cutout", candidate=2, review=True, root=tmp_path)
    assert child.source.read_bytes() == (job.folder / names[1]).read_bytes()
    assert child.source.read_bytes() != job.source.read_bytes()
    review = read_job(child.execute())
    assert review["status"] == "review" and review["choice"] == images[1]
    assert review["reused"] == ["source"] and "candidates" not in review
    model = Job.resume(review, "reconstruct", root=tmp_path)
    assert (
        model.data["choice"] == images[1] and model.source.read_bytes() == child.source.read_bytes()
    )
    assert all(f.read_bytes() == original for f, original in frozen.items())


@pytest.mark.parametrize("case", ["cancel", "error", "broken", "missing", "link"])
def test_partial_local_results_never_publish_incomplete_files(tmp_path, monkeypatch, case):
    job = gallery(tmp_path)
    second = job.folder / "candidate-2.png"

    def abort(*args):
        picture(job.source, 1)
        second.with_suffix(".part").write_bytes(b"incomplete")
        if case == "cancel":
            raise worker.StopRequested
        if case == "error":
            raise RuntimeError("stopped")
        if case == "broken":
            second.write_bytes(b"not a png")
        if case == "link":
            second.symlink_to(job.source)

    monkeypatch.setattr(worker, "run", abort)
    if case == "cancel":
        job.execute()
    else:
        with pytest.raises((RuntimeError, ValueError)):
            job.execute()
    prior = read_job(job.folder)
    assert prior["files"] == ["source.png"]
    assert prior["status"] == ("cancelled" if case == "cancel" else "failed")
    assert prior["progress"]["percent"] < 100
    for index in (None, True, 0, 2, 4, "1", 1.0):
        with pytest.raises(ValueError):
            Job.resume(prior, "cutout", candidate=index, root=tmp_path)
    with pytest.raises(ValueError):
        Job.resume(prior, "reconstruct", candidate=1, root=tmp_path)
    assert list(tmp_path.iterdir()) == [job.folder]
    assert (
        Job.resume(prior, "cutout", candidate=1, root=tmp_path).source.read_bytes()
        == job.source.read_bytes()
    )


def test_published_file_is_checked_again_before_branching(tmp_path):
    job = gallery(tmp_path, 2)
    picture(job.source, 1)
    path = job.folder / "candidate-2.png"
    picture(path, 2)
    candidates.publish(job)
    with pytest.raises(ValueError, match="运行"):
        Job.resume(job.data, "cutout", candidate=1, root=tmp_path)
    job.persist(status="done")
    path.write_bytes(b"invalid")
    with pytest.raises(ValueError, match="不完整"):
        Job.resume(job.data, "cutout", candidate=2, root=tmp_path)
    path.unlink()
    path.symlink_to(job.source)
    with pytest.raises(ValueError, match="缺少"):
        Job.resume(job.data, "cutout", candidate=2, root=tmp_path)
    assert list(tmp_path.iterdir()) == [job.folder]


@pytest.mark.parametrize("outcome", ["failure", "cancel", "after_download"])
def test_cloud_does_not_retry_or_send_later_candidates(tmp_path, monkeypatch, outcome):
    monkeypatch.setattr(colab, "target", lambda: "fixture")
    job = gallery(tmp_path, 4, provider="colab")
    delivered = []

    def generate(recipe, output, target, report):
        assert target == "fixture"
        index = len(delivered) + 1
        delivered.append(recipe["seed"])
        report(colab_phase="running", h3_job_id="remote-" + str(index))
        state = read_job(job.folder)
        assert state["activity"]["current"] == index - 1 and state["activity"]["total"] == 4
        assert state["progress"]["percent"] == 25 * (index - 1)
        if index == 2:
            if outcome == "failure":
                raise colab.ColabError("disconnected")
            if outcome == "after_download":
                picture(output, index)
            job.cancel_event.set()
            report()
            pytest.fail("the callback should have stopped the job")
        picture(output, index)

    monkeypatch.setattr(colab, "generate", generate)
    if outcome == "failure":
        with pytest.raises(colab.ColabError):
            job.execute()
    else:
        job.execute()
    j = read_job(job.folder)
    assert delivered == [4294967295, 0]
    assert [c.get("h3_job_id") for c in j["candidates"]] == ["remote-1", "remote-2", None, None]
    assert j["status"] == ("failed" if outcome == "failure" else "cancelled")
    assert j["files"] == (
        ["source.png", "candidate-2.png"] if outcome == "after_download" else ["source.png"]
    )
    assert j["progress"]["percent"] < 100


def test_gallery_api_requires_an_explicit_index(tmp_path, monkeypatch):
    client = api(tmp_path)
    monkeypatch.setattr(worker, "run", simulate)
    data = {"prompt": "blue owl", "mode": "image", "seed": "17", "candidates": "3", "steps": "2"}

    def post(fields):
        return client.post("/api/jobs", data=fields)

    for invalid in ["bad", "0", "1.25", "5", ["2", "4"]]:
        assert post({**data, "candidates": invalid}).status_code == 400
    assert post({**data, "mode": "tripo"}).status_code == 400
    assert post({**data, "candidate": "2"}).status_code == 400
    assert client.post("/api/colab/recipe", data={**data, "provider": "colab"}).status_code == 400
    assert not list(tmp_path.iterdir())
    created = post(data)
    assert created.status_code == 202
    key = created.json["id"]
    prior = wait(client, key, lambda j: j["status"] == "done")
    assert prior["files"] == ["source.png", "candidate-2.png", "candidate-3.png"]
    assert post({"parent": key}).status_code == 400
    folder = tmp_path / key
    third = (folder / "candidate-3.png").read_bytes()
    assert client.get(f"/files/{key}/candidate-3.png?save=1").data == third
    (folder / "candidate-4.png").write_bytes(third)
    assert client.get(f"/files/{key}/candidate-4.png").status_code == 404
    url = f"/api/jobs/{key}/continue"
    for fields in [
        {},
        {"candidate": ["1", "3"]},
        {"candidate": "../source.png"},
        {"candidate": "4"},
        {"candidate": "2", "start": "blender"},
    ]:
        assert client.post(url, data={"start": "cutout", **fields}).status_code == 400
    response = client.post(url, data={"start": "cutout", "candidate": 3, "review": 1})
    assert response.status_code == 202
    child = wait(client, response.json["id"], lambda j: j["status"] == "review")
    assert child["choice"] == prior["candidates"][2] and child["parent"] == key
    assert (tmp_path / child["id"] / "source.png").read_bytes() == third
    history = {j["id"]: j for j in client.get("/api/jobs?scope=history").json["jobs"]}
    assert history[child["id"]]["choice"]["seed"] == 19
    assert history[key]["options"]["candidates"] == 3 and len(history) == 2


def test_command_line_set_then_review(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(workflow, "RUNS", tmp_path)
    monkeypatch.setattr(worker, "run", simulate)

    def run(*fields):
        monkeypatch.setattr(sys, "argv", ["studio", "run", *fields])
        return studio.main()

    assert run("--mode", "image", "--prompt", "toy", "--seed", "10", "--candidates", "2") == 0
    folder = next(tmp_path.iterdir())
    assert "种子 11" in capsys.readouterr().out
    assert run("--from-job", folder.name, "--start", "cutout", "--candidate", "2", "--review") == 0
    child = next(f for f in tmp_path.iterdir() if f != folder)
    assert read_job(child)["status"] == "review"
    assert (child / "source.png").read_bytes() == (folder / "candidate-2.png").read_bytes()
    with pytest.raises(SystemExit):
        run("--prompt", "toy", "--candidate", "1")
