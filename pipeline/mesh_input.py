"""Read a colored Trimesh PLY or a Forma bundle without extracting archive paths."""

import json
import re
import stat
import struct
import zipfile
import zlib
from io import BytesIO
from pathlib import Path
from typing import BinaryIO

import numpy as np
from PIL import Image

MIB = 1024**2
MAX_BYTES = 32 * MIB
MEMBERS = {
    "raw.ply": MAX_BYTES,
    "source.png": 17 * MIB,
    "cutout.png": 8 * MIB,
    "manifest.json": 16 * 1024,
}

# Only the two layouts emitted by Trimesh for RGB and RGBA vertices. A strict
# header keeps the data interpreted by Blender identical to the validated data.
HEADER = re.compile(
    rb"ply\nformat binary_little_endian 1\.0\n"
    rb"(?:comment [ -~]{0,512}\n)*"
    rb"element vertex ([1-9][0-9]{0,6})\n"
    rb"property float x\nproperty float y\nproperty float z\n"
    rb"property uchar red\nproperty uchar green\nproperty uchar blue\n"
    rb"(property uchar alpha\n)?"
    rb"element face ([1-9][0-9]{0,6})\n"
    rb"property list uchar int vertex_indices\nend_header\n"
)
FACE = np.dtype([("size", "u1"), ("indices", "<i4", (3,))])


def _validate_ply(data: bytes) -> tuple[int, int]:
    end = re.search(rb"^end_header\r?\n", data[:4096], re.MULTILINE)
    header = HEADER.fullmatch(data[: end.end()].replace(b"\r\n", b"\n")) if end else None
    if not header:
        raise ValueError("请选择 Trimesh 导出的带 RGB 或 RGBA 顶点色的小端二进制三角面 PLY。")
    vertices, faces = int(header[1]), int(header[3])
    if not 3 <= vertices <= 600_000 or faces > 1_200_000:
        raise ValueError("PLY 需有 3 至 60 万个顶点和 1 至 120 万个三角面。")
    stride = 16 if header[2] else 15
    offset = end.end() + stride * vertices
    if len(data) != offset + faces * FACE.itemsize:
        raise ValueError("PLY 数据长度与顶点或三角面数量不符。")
    xyz = np.ndarray((vertices, 3), dtype="<f4", buffer=data, offset=end.end(), strides=(stride, 4))
    if not np.isfinite(xyz).all() or np.abs(xyz).max() > 1e6 or np.ptp(xyz, axis=0).max() < 1e-8:
        raise ValueError("PLY 顶点坐标无效或超出范围。")
    records = np.frombuffer(data, dtype=FACE, offset=offset)
    indices = records["indices"]
    if (records["size"] != 3).any() or indices.min() < 0 or indices.max() >= vertices:
        raise ValueError("PLY 仅支持三角面，顶点索引必须在有效范围内。")
    # Bound temporary arrays even for the largest permitted mesh.
    for start in range(0, faces, 65536):
        a, b, c = xyz[indices[start : start + 65536].T].astype(np.float64)
        if (np.cross(b - a, c - a) == 0).all(axis=1).any():
            raise ValueError("PLY 包含重复顶点或共线的退化三角面。")
    return vertices, faces


def _png(data: bytes, name: str) -> bytes:
    """Verify PNG checksums, decode and re-encode without ancillary metadata."""
    try:
        with Image.open(BytesIO(data), formats=("PNG",)) as im:
            if max(im.size) > 2048 or im.is_animated:
                raise ValueError("invalid size or animation")
            im.verify()
        with Image.open(BytesIO(data), formats=("PNG",)) as im:
            rgba = im.convert("RGBA")
            rgba.info.clear()
            out = BytesIO()
            rgba.save(out, format="PNG")
            return out.getvalue()
    except (
        OSError,
        SyntaxError,
        ValueError,
        RuntimeError,
        OverflowError,
        Image.DecompressionBombError,
        EOFError,
        struct.error,
        zlib.error,
    ) as exc:
        raise ValueError(f"{name} 须为长边不超过 2048 像素的有效静态 PNG。") from exc


def _bundle(stream: BinaryIO) -> tuple[dict[str, bytes], int]:
    try:
        with zipfile.ZipFile(stream) as archive:
            items = archive.infolist()
            if len(items) != len(MEMBERS) or {item.orig_filename for item in items} != set(MEMBERS):
                raise ValueError("请选择完整的 Forma ZIP，根目录须仅包含网格、两张图片和清单。")
            if sum(item.file_size for item in items) > 48 * MIB:
                raise ValueError("Forma ZIP 解压后不能超过 48 MiB。")
            files = {}
            for item in items:
                name = item.orig_filename
                if (
                    item.filename != name
                    or item.flag_bits & 1
                    or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                    or stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG)
                    or not 0 < item.file_size <= MEMBERS[name]
                ):
                    raise ValueError(f"压缩包中的 {name} 不是受支持的普通文件，或大小超限。")
                with archive.open(item) as source:
                    files[name] = source.read(MEMBERS[name] + 1)
                if len(files[name]) != item.file_size:
                    raise ValueError("压缩包中的文件长度不正确。")
    except (
        zipfile.BadZipFile,
        EOFError,
        OSError,
        RuntimeError,
        UnicodeError,
        OverflowError,
        struct.error,
        zlib.error,
    ) as exc:
        raise ValueError("无法读取 Forma ZIP，请重新下载完整文件。") from exc
    try:
        manifest = json.loads(files.pop("manifest.json").decode("utf-8"))
    except (ValueError, RecursionError) as exc:
        raise ValueError("Forma ZIP 的清单不是有效的 UTF-8 JSON。") from exc
    if not isinstance(manifest, dict) or manifest.get("format") != "forma-3d-v1":
        raise ValueError("压缩包格式不符，请使用 Forma 导出的三维结果。")
    resolution = manifest.get("resolution")
    if type(resolution) is not int or resolution not in (96, 128, 192, 256):
        raise ValueError("清单中的重建分辨率应为 96、128、192 或 256。")
    for name in ("source.png", "cutout.png"):
        files[name] = _png(files[name], name)
    return files, resolution


def import_mesh(stream: BinaryIO, folder: Path) -> dict:
    """Validate everything before creating any files in the job directory."""
    if stream.seek(0, 2) > MAX_BYTES:
        raise ValueError("PLY 或 ZIP 文件不能超过 32 MiB。")
    stream.seek(0)
    prefix = stream.read(4)
    stream.seek(0)
    if prefix == b"PK\x03\x04":
        files, resolution = _bundle(stream)
    elif prefix in (b"ply\n", b"ply\r"):
        files, resolution = {"raw.ply": stream.read(MAX_BYTES + 1)}, None
    else:
        raise ValueError("请上传带顶点色的 PLY 或 Forma 导出的 ZIP。")
    vertices, faces = _validate_ply(files["raw.ply"])
    created = []
    try:
        folder.mkdir(exist_ok=True, parents=True)
        for name, content in files.items():
            path = folder / name
            with path.open("xb") as target:
                created.append(path)
                target.write(content)
    except OSError as exc:
        for path in created:
            path.unlink(missing_ok=True)
        raise ValueError("无法保存导入的网格，请检查目标目录和可用空间。") from exc
    return {
        "format": "ply" if resolution is None else "forma-3d-v1",
        "vertices": vertices,
        "faces": faces,
        "resolution": resolution,
    }
