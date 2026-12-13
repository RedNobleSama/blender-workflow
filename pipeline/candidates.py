"""Small reference sets. Publish only complete, decodable images."""

from .checkpoints import _picture
from .progress import activity


def plan(seed, count):
    if type(count) is not int or not 2 <= count <= 4:
        raise ValueError("一组候选图支持 2 至 4 张。")
    if type(seed) is not int or not 0 <= seed < 2**32:
        raise ValueError("候选图种子超出范围。")
    return [
        {
            "index": i,
            "seed": (seed + i - 1) % 2**32,
            "file": "source.png" if i == 1 else f"candidate-{i}.png",
        }
        for i in range(1, count + 1)
    ]


def selected(previous, start, index):
    options = previous["options"]
    count = options.get("candidates", 1)
    if type(count) is not int or not 1 <= count <= 4:
        raise ValueError("原任务的候选图数量无效。")
    if count == 1 and index is None:
        return None
    if (
        start != "cutout"
        or options["mode"] != "image"
        or count == 1
        or type(index) is not int
        or not 1 <= index <= count
    ):
        raise ValueError("请选择一张已生成的候选图，再从抠图开始。")
    # Never use a path supplied by the browser or a mutable file in a gallery manifest.
    choice = plan(options["seed"], count)[index - 1]
    if choice["file"] not in previous["files"]:
        raise ValueError("该候选图尚未完成。")
    return choice


def publish(job):
    ready = list(job.data["files"])
    for item in job.data["candidates"]:
        name = item["file"]
        if name in ready:
            continue
        path = job.folder / name
        if path.is_symlink() or not path.is_file():
            break
        _picture(path)
        ready.append(name)
        job.persist(files=list(ready))
    return len(ready)


def local_event(job, event):
    count = len(job.data["candidates"])
    ready = publish(job)
    number = min(ready + 1, count)
    current = event.get("current", 0)
    unit = job.opts.steps
    phase = "解码并检查图像" if current == number * unit else "生成图像"
    if ready == count:
        phase = "核对候选图"
    return {**event, "label": f"第 {number}/{count} 张 · {phase}"}


def remote(job, recipe, generate):
    items = job.data["candidates"]
    total = len(items)
    for i, item in enumerate(items):
        job.check()

        def update(data=item, number=i, **kwargs):
            if kwargs:
                event = kwargs.pop("activity", {})
                data.update(kwargs)
                phase = data.get("colab_phase", "正在提交到 H3")
                job.persist(
                    **kwargs,
                    activity=activity(
                        f"第 {number + 1}/{total} 张 · {phase}",
                        (number + (event.get("portion") or 0)) / total,
                        current=event.get("current", number),
                        total=event.get("total", total),
                        unit=event.get("unit", "张"),
                    ),
                )
            job.check()

        generate({**recipe, "seed": item["seed"]}, job.folder / item["file"], job.target, update)
        if publish(job) != i + 1:
            raise RuntimeError("没有收到完整候选图，已停止后续提交。")
        job.persist(
            activity=activity(
                "候选图已回传", (i + 1) / total, current=i + 1, total=total, unit="张"
            )
        )
