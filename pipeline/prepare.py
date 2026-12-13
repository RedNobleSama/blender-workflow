"""Local prompt translation and alpha matting before 3D inference."""

import json
import re
from pathlib import Path
from typing import BinaryIO

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

ROOT = Path(__file__).resolve().parents[1]
TRANSLATOR = ROOT / "models/zh_en"
SEGMENTER = ROOT / "models/isnet-general-use.onnx"
STYLE = "single object, 3d product render, full view, centered, white background, soft studio light"
EXCLUDE = "cropped, multiple objects, text, watermark, blurry, busy background, pedestal, frame"


def session(path: Path):
    import onnxruntime as ort

    if not path.is_file():
        raise RuntimeError(f"缺少 {path.name}，请执行 scripts/setup.sh。")
    options = ort.SessionOptions()
    options.intra_op_num_threads = 6
    options.inter_op_num_threads = 1
    return ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])


def english(text: str) -> str:
    """Run a quantized Marian encoder and greedy decoder for Chinese descriptions."""
    if not re.search(r"[\u3400-\u9fff]", text):
        return text.strip()
    import sentencepiece as sp

    vocab = json.loads((TRANSLATOR / "vocab.json").read_text())
    tokens = {idx: word for word, idx in vocab.items()}
    source = sp.SentencePieceProcessor(model_file=str(TRANSLATOR / "source.spm"))
    target = sp.SentencePieceProcessor(model_file=str(TRANSLATOR / "target.spm"))
    pieces = source.encode(text.strip(), out_type=str)
    ids = [vocab.get(p, vocab["<unk>"]) for p in pieces[:510]] + [vocab["</s>"]]
    inputs = np.array([ids], dtype=np.int64)
    mask = np.ones_like(inputs)
    encoder = session(TRANSLATOR / "encoder_model_quantized.onnx")
    (hidden,) = encoder.run(["last_hidden_state"], {"input_ids": inputs, "attention_mask": mask})
    decoder = session(TRANSLATOR / "decoder_model_quantized.onnx")
    output = [vocab["<pad>"]]
    for _ in range(min(78, len(ids) * 3 + 10)):
        (logits,) = decoder.run(
            ["logits"],
            {
                "input_ids": np.array([output], dtype=np.int64),
                "encoder_attention_mask": mask,
                "encoder_hidden_states": hidden,
            },
        )
        scores = logits[0, -1]
        scores[vocab["<pad>"]] = -np.inf
        idx = int(np.argmax(scores))
        if idx == vocab["</s>"]:
            break
        output.append(idx)
    translated = target.decode([tokens[i] for i in output[1:]]).strip().rstrip(".")
    if not translated:
        raise ValueError("中文翻译结果为空，请换个描述或使用英文。")
    return translated


def save_input(file, output: Path | BinaryIO):
    try:
        with Image.open(file, formats=("PNG", "JPEG", "WEBP")) as img:
            if min(img.size) < 32 or img.width * img.height > 24_000_000:
                raise ValueError("图片短边至少 32 像素，总像素不能超过 2400 万。")
            img = ImageOps.exif_transpose(img)
            img.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
            img.convert("RGBA").save(output, format="PNG")
    except (Image.DecompressionBombError, UnidentifiedImageError, OSError, SyntaxError) as e:
        raise ValueError("请选择可以正常读取的 PNG、JPG 或 WebP 图片。") from e


def cutout(
    source: Path | BinaryIO,
    output: Path | BinaryIO,
    *,
    mask_path: Path | None = None,
    custom_mask: Path | None = None,
    fill: int = 85,
) -> str:
    with Image.open(source) as img:
        obj = img.convert("RGBA")
    alpha = obj.getchannel("A")
    method = "alpha"
    if type(fill) is not int or not 55 <= fill <= 95:
        raise ValueError("主体占比应在 55% 到 95% 之间。")
    if custom_mask is not None:
        method = "manual"
        with Image.open(custom_mask, formats=("PNG",)) as edit:
            if edit.size != obj.size or edit.is_animated:
                raise ValueError("蒙版与原图尺寸不符。")
            alpha = edit.convert("L")
        # Do not expose RGB data behind fully transparent input pixels.
        alpha = Image.fromarray(np.minimum(np.asarray(obj.getchannel("A")), np.asarray(alpha)))
        obj.putalpha(alpha)
    elif alpha.getextrema()[0] >= 245:
        method = "IS-Net"
        net = session(SEGMENTER)
        resized = obj.convert("RGB").resize((1024, 1024), Image.Resampling.LANCZOS)
        pixels = np.asarray(resized, dtype=np.float32)
        if pixels.max() - pixels.min() < 1:
            raise ValueError("没有识别到主体，请换一张背景简洁的物体图。")
        batch = (pixels / pixels.max() - 0.5).transpose(2, 0, 1)[None]
        pred = net.run([net.get_outputs()[0].name], {net.get_inputs()[0].name: batch})[0][0, 0]
        if pred.max() < 0.15 or np.ptp(pred) < 0.1:
            raise ValueError("未检测到清晰的前景，请换图或使用透明背景 PNG。")
        mask = ((pred - pred.min()) / np.ptp(pred) * 255).astype(np.uint8)
        alpha = Image.fromarray(mask).resize(obj.size, Image.Resampling.LANCZOS)
        obj.putalpha(alpha.point(lambda x: 0 if x < 12 else x))
    box = alpha.point(lambda v: 255 if v > 100 else 0).getbbox()
    if not box or min(box[2] - box[0], box[3] - box[1]) < 8:
        raise ValueError("主体太小或图片完全透明，请使用完整的单体图片。")
    if mask_path is not None:
        # Always edit in original pixel coordinates, never on the centered crop.
        obj.getchannel("A").save(mask_path, format="PNG")
    # Match TripoSR's foreground ratio, keeping a few soft pixels at the silhouette.
    x0, y0, x1, y1 = box
    obj = obj.crop((x0 - 2, y0 - 2, x1 + 2, y1 + 2))
    side = round(max(obj.size) / (fill / 100))
    frame = Image.new("RGBA", (side, side))
    frame.paste(obj, ((side - obj.width) // 2, (side - obj.height) // 2))
    frame.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
    frame.save(output, format="PNG")
    return method
