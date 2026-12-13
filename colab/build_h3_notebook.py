"""Generate the optional H3 worker from a reviewed, unexecuted local notebook."""

import hashlib
import json
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
H3 = Path(os.getenv("H3_STUDIO_ROOT") or HERE.parents[1] / "h3-colab-studio")
PIN = "cfbde30167d819730fd394f28b8c22afb499106b56cc7ff08128e49af504fd1d"

INTRO = """# Forma × H3 · SDXL 生图与 TripoSR 重建

只在允许使用外部控制台的运行时使用。请先阅读 [Colab 使用限制](https://research.google.com/colaboratory/faq.html#disallowed-activities)。免费托管运行时请改用交互版 `Generate_3D.ipynb`，在笔记本里操作并下载 ZIP。

1. 在空闲 GPU 运行时依次运行 **① → ② → ②b → ③**。沿用 H3 环境检查与 ComfyUI 安装，建议 L4。默认下载 SDXL 和 TripoSR，关闭视频模型、Drive 挂载及环境持久化。需要 SD 1.5 时在 ② 勾选 `INSTALL_SD15`。
2. ③ 使用 Cloudflare 公网隧道。将地址与随机令牌保存到本机 H3 工作台，妥善保管令牌，不要分享带输出的笔记本。④ 仅用于诊断。
3. 在 Forma 选择 **Colab GPU → 检测连接**。选择「重建位置 → Colab GPU」时，本机将处理后的抠图上传到这里，网格回传后由本机 Blender 导出。
4. 图片与网格会保存在该运行时的 ComfyUI 输入和输出目录。确认已下载成品后，请断开并删除运行时。

本文件由本机 H3_Colab_Worker 派生。使用 [SDXL](https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0) 和 [TripoSR](https://huggingface.co/stabilityai/TripoSR) 前，请阅读各自的模型说明和许可。"""


def install_cell():
    module = (HERE / "forma_3d.py").read_text()
    node = (HERE / "forma_node.py").read_text()
    return f"""#@title ②b 安装 Forma 三维重建节点并校验权重
import subprocess
from pathlib import Path

if not globals().get("_H3_COMFY") or not globals().get("_H3_PYTHON"):
    raise RuntimeError("请先运行环境检查和模型下载。")
forma_dir = Path(_H3_COMFY) / "custom_nodes" / "forma_triposr"
forma_dir.mkdir(parents=True, exist_ok=True)
forma_python = str(_H3_PYTHON)
subprocess.run([forma_python, "-m", "pip", "install", "-q", "--no-cache-dir",
                "omegaconf==2.3.0", "trimesh==4.7.4",
                "scikit-image==0.25.2", "imageio==2.37.0"], check=True)
(forma_dir / "forma_3d.py").write_text({module!r}, encoding="utf-8")
subprocess.run([forma_python, "-c",
                "from pathlib import Path; from forma_3d import setup; setup(Path('/content/forma-triposr'))"],
               cwd=forma_dir, check=True)
(forma_dir / "__init__.py").write_text({node!r}, encoding="utf-8")
print("FormaTripoSR 已安装，请继续运行 ③。")
"""


def build():
    raw = (H3 / "colab/H3_Colab_Worker.ipynb").read_bytes()
    if hashlib.sha256(raw).hexdigest() != PIN:
        raise ValueError("H3 模板有变动，请检查安装逻辑与授权设置后再更新 PIN。")
    notebook = json.loads(raw)
    cells = notebook["cells"]
    cells[0]["source"] = INTRO.splitlines(keepends=True)
    models = "".join(cells[2]["source"])
    for flag in ("H3", "ENHANCED", "IMAGE"):
        models = models.replace(
            f"INSTALL_{flag} = True  #@param", f"INSTALL_{flag} = False  #@param"
        )
    cells[2]["source"] = models.splitlines(keepends=True)
    start = "".join(cells[3]["source"])
    start = start.replace('ENABLE_TOKEN = True  #@param {type:"boolean"}', "ENABLE_TOKEN = True")
    start = start.replace(
        "#@markdown 默认保护 HTTP 和 WebSocket。关闭保护后任何知道公网地址的人都可使用此算力。",
        "#@markdown Forma 使用带令牌保护的 HTTP 和 WebSocket 连接。",
    )
    cells[3]["source"] = start.splitlines(keepends=True)
    cells.insert(
        3,
        {
            "cell_type": "code",
            "metadata": {"cellView": "form"},
            "source": install_cell().splitlines(keepends=True),
        },
    )
    for i, cell in enumerate(cells):
        if cell["cell_type"] == "code":
            cell.update(outputs=[], execution_count=None)
            compile("".join(cell["source"]), f"cell-{i}", "exec")
    return notebook


if __name__ == "__main__":
    (HERE / "H3_Forma.ipynb").write_text(json.dumps(build(), ensure_ascii=False, indent=1) + "\n")
