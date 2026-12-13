"""Build the standalone GPU notebook with python colab/build_3d_notebook.py."""

import ast
import json
import re
from pathlib import Path
from textwrap import dedent

HERE = Path(__file__).resolve().parent
OUTPUT = HERE / "Generate_3D.ipynb"


def cell(key, text, *, code=False):
    data = {
        "cell_type": "code" if code else "markdown",
        "id": key,
        "metadata": {"id": key},
        "source": dedent(text).strip().splitlines(keepends=True),
    }
    if code:
        data.update(execution_count=None, outputs=[])
        data["metadata"]["cellView"] = "form"
    return data


def preprocessing():
    # Use exactly the same normalisation, alpha handling and mask thresholds as Forma.
    src = (HERE.parent / "pipeline/prepare.py").read_text(encoding="utf-8")
    functions = {
        node.name: ast.get_source_segment(src, node)
        for node in ast.parse(src).body
        if isinstance(node, ast.FunctionDef)
    }
    install = (HERE.parent / "scripts/setup.sh").read_text(encoding="utf-8")
    match = re.search(
        r"download models/isnet-general-use\.onnx ([0-9a-f]{64})\s*\\\s*(https://\S+)", install
    )
    if not match:
        raise ValueError("无法从 scripts/setup.sh 读取 IS-Net 的校验和与下载地址。")
    sha256, url = match.groups()
    header = MATTE.replace("ISNET_HASH", repr(sha256)).replace("ISNET_URL", repr(url))
    session = functions["session"].replace(
        "    import onnxruntime", "    ensure_isnet(path)\n    import onnxruntime"
    )
    session = session.replace("请执行 scripts/setup.sh", "请重试第 3 格")
    return "\n\n\n".join([header.strip(), session, functions["save_input"], functions["cutout"]])


INTRO = """
# Forma · 在 Colab 从一张图片生成彩色 3D 网格

按顺序运行下面的 **5 格**。可直接上传自己的图片，也可以先用 Stable Diffusion 生成参考图。
下载结果包后，回到本机工作台整理网格、渲染并导出 Blender 工程和 GLB。

**运行前**　在 [Google Colab](https://colab.research.google.com/) 上传这个笔记本，打开「运行时 → 更改运行时类型」并选择 GPU（例如 T4）。[免费 GPU 配额和设备会变化](https://research.google.com/colaboratory/faq.html#resource-limits)。

**数据与模型**　图片、提示词和配方会进入本次 Colab 运行时。请勿上传私密资料。第 1 格安装 Python 依赖，沿用预装的 PyTorch 和 CUDA。直接上传图片会跳过 SD 模型下载，透明图片还可跳过 [IS-Net 抠图](https://github.com/danielgatis/rembg)。首次重建会下载 [TripoSR](https://huggingface.co/stabilityai/TripoSR) 的代码和权重。无需挂载云盘或开启远程服务。运行时释放后临时文件可能丢失，请及时下载。
"""

MATTE = """
import hashlib
import shutil
import zipfile
from typing import BinaryIO

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

SEGMENTER = SAVE_DIR / "models" / "isnet-general-use.onnx"
TRIPO_ROOT = SAVE_DIR / "models" / "triposr"
prepared = artifacts = None


def ensure_isnet(path):
    import requests

    def verified(file):
        if not file.is_file():
            return False
        with file.open("rb") as weights:
            return hashlib.file_digest(weights, "sha256").hexdigest() == ISNET_HASH

    if verified(path):
        return
    print("首次抠图，正在获取 IS-Net 权重。")
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".part")
    try:
        with requests.get(ISNET_URL, stream=True, timeout=(15, 90)) as response:
            response.raise_for_status()
            with temp.open("wb") as output:
                for block in response.iter_content(1024 * 1024):
                    output.write(block)
        if not verified(temp):
            raise ValueError("IS-Net 文件校验失败。请重试第 3 格，或改用透明图片。")
        temp.replace(path)
    except (requests.RequestException, OSError) as exc:
        raise RuntimeError("无法下载 IS-Net，请重试第 3 格或改用透明图片。") from exc
    finally:
        temp.unlink(missing_ok=True)
"""

UPLOAD = """
def upload_picture():
    SAVE_DIR.mkdir(parents=True, exist_ok=True)
    target = SAVE_DIR / f"upload-{secrets.token_hex(5)}.png"
    with TemporaryDirectory() as folder:
        original = Path(folder) / "input"
        files.upload_file(str(original))
        save_input(original, target)
    with Image.open(target) as photo:
        display(photo.copy())
    print("已读取图片。请运行第 3 格检查主体。")
    return target


print("已就绪。请在第 2 格上传图片或生成参考图。")
"""

MATTE_INTRO = """
## 检查主体

有透明背景时直接沿用。普通照片由 IS-Net 抠图。主体会居中，四周留白。
若轮廓不完整、背景残留或误选了其他物体，请返回第 2 格换图。建议只保留一个完整的物体，让轮廓与背景形成明显对比。
"""

PREVIEW = """
#@title 3　抠图并检查轮廓
artifacts = prepared = None
if not latest_png or not latest_png.is_file():
    raise RuntimeError("请先运行第 2 格上传或生成一张图片。")
mask_path = SAVE_DIR / f"cutout-{secrets.token_hex(5)}.png"
method = cutout(latest_png, mask_path)
with Image.open(mask_path) as foreground:
    display(foreground.copy())
print("已沿用透明背景。" if method == "alpha" else "已通过 IS-Net 抠图。")
prepared = latest_png, mask_path
"""

MESH_INTRO = """
## 单图重建

先用 **128³** 试稿。想看更多细节时可直接将第 4 格改为 **192³** 后重跑。**96³** 适合快速验证，**256³** 对显存和时间要求更高。
分辨率是三维采样网格的边长。物体背面依靠模型推断，细线、孔洞和强反光表面可能失真。

重建前会释放 SD 占用的显存。再次生图时模型从本次运行时缓存加载。
"""

RUN_MESH = """
def build_mesh(paths, resolution):
    if resolution not in (96, 128, 192, 256):
        raise ValueError("请选择 96、128、192 或 256。")
    release_model()
    source, mask = paths
    folder = SAVE_DIR / f"forma-3d-{resolution}-{secrets.token_hex(4)}"
    folder.mkdir(parents=True)
    for original, name in ((source, "source.png"), (mask, "cutout.png")):
        with Image.open(original) as picture:
            rgba = picture.convert("RGBA")
        # Strip private metadata and keep the original 2048 px reference whenever possible.
        rgba.info.clear()
        rgba.save(folder / name)
        if (folder / name).stat().st_size > (17 if name == "source.png" else 8) * 1024**2:
            rgba.thumbnail((1400, 1400), Image.Resampling.LANCZOS)
            rgba.save(folder / name)
    raw = folder / "raw.ply"
    print("正在准备 TripoSR。只需在首次使用时下载模型。")
    setup(TRIPO_ROOT)
    print(f"正在以 {resolution}³ 重建。")
    with Image.open(mask) as foreground:
        stats = reconstruct(foreground.convert("RGBA"), raw, resolution, root=TRIPO_ROOT, device="cuda")
    if not raw.is_file() or not raw.stat().st_size:
        raise RuntimeError("未得到有效网格，请换图并确认抠图效果。")
    manifest = {"format": "forma-3d-v1", "resolution": resolution}
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    archive = folder.with_suffix(".zip")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        for name in ("raw.ply", "source.png", "cutout.png", "manifest.json"):
            bundle.write(folder / name, arcname=name)
    print(f"已生成 {stats['vertices']:,} 个顶点、{stats['faces']:,} 个三角面。")
    if stats["vertices"] > 600000 or stats["faces"] > 1200000 or archive.stat().st_size > 32 * 1024**2:
        print("本次网格超过工作台的导入限制。建议降低分辨率再重建。")
    print(f"请运行第 5 格下载。结果包保存在 {archive}")
    return {"ZIP": archive, "PLY": raw}


artifacts = None
if prepared is None:
    raise RuntimeError("请先运行第 3 格并检查抠图效果。")
try:
    artifacts = build_mesh(prepared, int(resolution))
except torch.cuda.OutOfMemoryError:
    raise RuntimeError("显存不足。请将分辨率降到 128 或 96 后重试第 4 格。") from None
finally:
    gc.collect()
    torch.cuda.empty_cache()
"""

DOWNLOAD = """
#@title 5　下载结果 · 默认选择可导入工作台的 ZIP
download_format = "ZIP" #@param ["ZIP", "PLY"]
if not artifacts or not artifacts[download_format].is_file():
    raise RuntimeError("请先运行第 4 格，成功重建后再下载。")
files.download(str(artifacts[download_format]))
"""

FINISH = """
## 回到造物工坊

1. 运行项目的 `./studio` 并打开 [Forma · 造物工坊](http://127.0.0.1:8765/)。
2. 选择「导入网格」，直接放入 **ZIP** 文件。无需解压，里面有带顶点色的 `raw.ply`、参考图 `source.png`、抠图 `cutout.png` 和参数 `manifest.json`。
3. 由本机 Blender 整理网格并导出模型。需要单独的网格时，可在第 5 格切换到 **PLY** 后再次下载。

浏览器没有开始下载时，可在 Colab 左侧「文件」中打开 `/content/forma/`，手动下载刚才的 ZIP。若安装依赖后提示重启，请按提示重启会话，再从第 1 格开始。
"""


def build():
    ref = json.loads((HERE / "Generate_Reference.ipynb").read_text(encoding="utf-8"))
    base = {c["id"]: "".join(c["source"]) for c in ref["cells"]}
    start = base["setup"].rsplit("\nprint(", 1)[0]
    start = start.replace(
        '"safetensors==0.8.0",',
        '"safetensors==0.8.0",\n'
        '    "omegaconf==2.3.0", "einops==0.8.1", "trimesh==4.7.4", "scikit-image==0.25.2",\n'
        '    "imageio==2.37.0", "onnxruntime>=1.21,<2",',
    ).replace("运行第 3 格可下载", "请运行第 3 格检查主体")
    start = f"{start.strip()}\n\n\n{preprocessing()}\n\n\n{UPLOAD.strip()}"
    settings = base["settings"].replace(
        "## 选择提示词来源",
        "## 上传图片或生成参考图\n\n"
        "- **上传图片**　默认选项。选择 PNG、JPG 或 WebP，短边至少 32 像素，总像素不超过 2400 万。"
        "其余参数仅用于生图。",
    )
    params, run = base["generate"].split("latest_png = None\n", 1)
    params = params.replace("填写参数并生成一张参考图", "上传图片或生成一张参考图")
    params = params.replace(
        'source = "手填参数" #@param [', 'source = "上传图片" #@param ["上传图片", '
    )
    step2 = (
        params + "latest_png = prepared = artifacts = None\n"
        'if source == "上传图片":\n    latest_png = upload_picture()\nelse:\n'
        + "\n".join(f"    {line}" if line else "" for line in run.splitlines())
    )
    core = (HERE / "forma_3d.py").read_text(encoding="utf-8")
    # Imports already provided by the first cell need not be repeated in the kernel.
    shared = {
        "import gc",
        "import hashlib",
        "import shutil",
        "import sys",
        "from pathlib import Path",
        "from PIL import Image",
        "from __future__ import annotations",
    }
    core = "\n".join(line for line in core.splitlines() if line not in shared)
    core = core.replace(
        "from urllib.request import urlopen\n\n\n", "from urllib.request import urlopen\n\n"
    )
    mesh = (
        "#@title 4　TripoSR 重建彩色网格 · 可更改分辨率后重跑\n"
        'resolution = "128" #@param ["96", "128", "192", "256"]\n'
        + core.strip()
        + "\n\n"
        + RUN_MESH
    )
    ref["metadata"]["colab"]["name"] = OUTPUT.name
    ref["cells"] = [
        cell("intro", INTRO),
        cell("setup", start, code=True),
        cell("settings", settings),
        cell("picture", step2, code=True),
        cell("preparation", MATTE_INTRO),
        cell("preview", PREVIEW, code=True),
        cell("reconstruction", MESH_INTRO),
        cell("mesh", mesh, code=True),
        cell("download", DOWNLOAD, code=True),
        cell("finish", FINISH),
    ]
    return json.dumps(ref, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


if __name__ == "__main__":
    OUTPUT.write_text(build(), encoding="utf-8")
