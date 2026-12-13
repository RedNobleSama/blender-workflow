"""Geometry-only, millimetre exports. No slicing, printer communication or g-code."""

from __future__ import annotations

import hashlib
import os
import shutil
import struct
import zipfile
from pathlib import Path

import numpy as np

from .geometry import read_glb
from .prepare import ROOT

STL_RECORD = np.dtype([("normal", "<f4", (3,)), ("triangle", "<f4", (3, 3)), ("attr", "<u2")])

CONTENT_TYPES = b"""<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
</Types>"""
RELATIONSHIPS = b"""<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>"""
MODEL = b"""<?xml version="1.0" encoding="UTF-8"?>
<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
<metadata name="Application">Forma</metadata>
<resources><object id="1" type="model" name="Forma"><mesh><vertices>
"""
END = b"""</triangles></mesh></object></resources><build><item objectid="1"/></build></model>"""


def studio_path():
    configured = os.environ.get("FORMA_BAMBU_STUDIO")
    if configured:
        candidates = [Path(configured)] if Path(configured).is_absolute() else []
    else:
        candidates = [ROOT / ".runtime/bambu-studio/AppRun"]
        for name in ("bambu-studio", "bambustudio", "BambuStudio"):
            if found := shutil.which(name):
                candidates.append(Path(found))
    return next((p for p in candidates if p.is_file() and os.access(p, os.X_OK)), None)


def _stl(out, xyz, faces, update):
    out.write(b"Forma | geometry only | millimeters | Z up".ljust(80, b"\0"))
    out.write(struct.pack("<I", len(faces)))
    for start in range(0, len(faces), 32768):
        pts = xyz[faces[start : start + 32768]]
        records = np.zeros(len(pts), dtype=STL_RECORD)
        records["triangle"] = pts
        a, b, c = pts.transpose(1, 0, 2).astype(np.float64)
        normals = np.cross(b - a, c - a)
        lengths = np.linalg.norm(normals, axis=1)
        if not np.all(lengths > 0):
            raise ValueError("缩放后出现退化三角面，请在 Blender 中检查模型。")
        records["normal"] = normals / lengths[:, None]
        out.write(records.tobytes())
        update("写入 STL", start + len(pts), len(faces))


def _package(out, xyz, faces, update):
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=4) as archive:
        archive.writestr("[Content_Types].xml", CONTENT_TYPES)
        archive.writestr("_rels/.rels", RELATIONSHIPS)
        with archive.open("3D/3dmodel.model", "w") as xml:
            xml.write(MODEL)
            for start in range(0, len(xyz), 16384):
                rows = xyz[start : start + 16384].tolist()
                xml.write(
                    "".join(
                        f'<vertex x="{x:.9g}" y="{y:.9g}" z="{z:.9g}"/>\n' for x, y, z in rows
                    ).encode()
                )
                update("写入 3MF 顶点", start + len(rows), len(xyz))
            xml.write(b"</vertices><triangles>\n")
            for start in range(0, len(faces), 16384):
                rows = faces[start : start + 16384].tolist()
                xml.write(
                    "".join(
                        f'<triangle v1="{a}" v2="{b}" v3="{c}"/>\n' for a, b, c in rows
                    ).encode()
                )
                update("写入 3MF 三角面", start + len(rows), len(faces))
            xml.write(END)


def _verified_geometry(folder: Path, report: dict):
    if not report["closed"]:
        raise ValueError("模型未通过封闭性检查，已保留 Blender 和 GLB。")
    mesh = read_glb(folder / "model.glb")
    if mesh.digest != report["digest"]:
        raise ValueError("导出模型已变化，请重新执行检查。")
    xyz = mesh.points * np.float32(1000)
    xyz[:, 2] -= xyz[:, 2].min()
    return xyz, mesh.faces


def verified_stl(folder: Path, report: dict, target: Path):
    """Rebuild the published geometry for the slicer, never pass it an editable project."""
    source = folder / "model.stl"
    xyz, faces = _verified_geometry(folder, report)
    if (
        source.is_symlink()
        or not source.is_file()
        or source.stat().st_size != 84 + 50 * len(faces)
        or len(faces) != report.get("triangles")
        or not np.allclose(np.ptp(xyz, axis=0), report["dimensions_mm"], rtol=0, atol=0.001)
    ):
        raise ValueError("打印文件或模型尺寸与成品记录不一致，请重新导出。")
    with target.open("xb") as stream:
        _stl(stream, xyz, faces, lambda *_: None)
    with target.open("rb") as copy, source.open("rb") as published:
        digest = hashlib.file_digest(copy, "sha256").hexdigest()
        if digest != hashlib.file_digest(published, "sha256").hexdigest():
            raise ValueError("STL 与当前成品网格不一致，请重新导出。")
    return digest


def export_print(folder: Path, report: dict, update):
    xyz, faces = _verified_geometry(folder, report)
    stl = folder / ".part.stl"
    package = folder / ".part.3mf"
    try:
        with stl.open("wb") as stream:
            _stl(stream, xyz, faces, update)
        _package(package, xyz, faces, update)
        update("校验打印文件", 0, 1)
        if stl.stat().st_size != 84 + 50 * len(faces):
            raise ValueError("STL 文件写入不完整。")
        with zipfile.ZipFile(package) as archive:
            if archive.testzip():
                raise ValueError("3MF 校验失败。")
        update("校验打印文件", 1, 1)
        stl.replace(folder / "model.stl")
        package.replace(folder / "model.3mf")
    finally:
        stl.unlink(missing_ok=True)
        package.unlink(missing_ok=True)
