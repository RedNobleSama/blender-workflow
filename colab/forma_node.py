"""ComfyUI V1 output node. Install next to forma_3d.py as forma_triposr/__init__.py."""

import hashlib
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

_MODEL_ROOT = Path("/content/forma-triposr")
_FILENAME = re.compile(r"forma-[a-f0-9]{32}\.png")


class FormaTripoSR:
    CATEGORY = "Forma"
    FUNCTION = "generate"
    RETURN_TYPES = ()
    OUTPUT_NODE = True

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "filename": ("STRING",),
                "resolution": ("INT", {"default": 128, "min": 96, "max": 256, "step": 32}),
            }
        }

    @classmethod
    def VALIDATE_INPUTS(cls, filename, resolution):
        if not isinstance(filename, str) or not _FILENAME.fullmatch(filename):
            return "请使用 Forma 上传的 PNG 文件名。"
        if type(resolution) is not int or resolution not in {96, 128, 192, 256}:
            return "重建分辨率必须是 96、128、192 或 256。"
        return True

    @classmethod
    def IS_CHANGED(cls, filename, resolution):
        # The image and its output live outside ComfyUI's in-memory node cache.
        return float("nan")

    def generate(self, filename, resolution):
        validation = self.VALIDATE_INPUTS(filename, resolution)
        if validation is not True:
            raise ValueError(validation)

        import comfy.model_management as mm
        import folder_paths

        from .forma_3d import reconstruct

        source = Path(folder_paths.get_input_directory()) / filename
        if source.is_symlink() or not source.is_file():
            raise ValueError("找不到上传的 PNG 文件。")
        output = Path(folder_paths.get_output_directory()) / source.with_suffix(".ply").name
        with Image.open(source, formats=("PNG",)) as image:
            if (
                image.mode != "RGBA"
                or image.width != image.height
                or image.width > 1024
                or image.is_animated
            ):
                raise ValueError("请上传边长不超过 1024 像素的单帧 RGBA 方形 PNG。")
            mask = image.getchannel("A").point(lambda value: 255 if value > 100 else 0)
            bounds = mask.getbbox()
            if not bounds:
                raise ValueError("输入图片没有可见主体。")
            left, top, right, bottom = bounds
            offset = max(abs(left + right - image.width), abs(top + bottom - image.height))
            if offset > max(2, image.width // 10):
                raise ValueError("请将抠图后的主体居中再上传。")

            mm.throw_exception_if_processing_interrupted()
            mm.unload_all_models()
            mm.soft_empty_cache()
            output.parent.mkdir(parents=True, exist_ok=True)
            # Publish only complete results and keep any earlier mesh if inference fails.
            with TemporaryDirectory(dir=output.parent) as work:
                staged = Path(work) / output.name
                reconstruct(image, staged, resolution, root=_MODEL_ROOT, device="cuda")
                mm.throw_exception_if_processing_interrupted()
                with staged.open("rb") as stream:
                    digest = hashlib.sha256()
                    while block := stream.read(2**20):
                        digest.update(block)
                staged.replace(output)

        result = {
            "filename": output.name,
            "type": "output",
            "subfolder": "",
            "sha256": digest.hexdigest(),
        }
        return {"ui": {"forma_mesh": [result]}, "result": ()}


NODE_CLASS_MAPPINGS = {"FormaTripoSR": FormaTripoSR}
