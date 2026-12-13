"""Optional local Bambu Studio estimates for Forma's own validated geometry."""

from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import printing

MATERIALS = ("Bambu PLA Basic", "Bambu PLA Matte", "Bambu PLA Lite", "Bambu PETG HF")
PROCESS = "0.20mm Standard"
PLATE = "Textured PEI Plate"
TIMEOUT = 150
INVALID = "无法核对 Bambu Studio 的试切结果，未保存。请在切片软件中手动检查。"


@dataclass(frozen=True)
class Preset:
    executable: Path
    machine: Path
    process: Path
    filament: Path


def _profiles(root, kind, prefix):
    for path in sorted((root / kind).glob(prefix + "*.json")):
        if path.is_symlink() or ";" in str(path) or not path.is_file():
            continue
        try:
            doc = json.loads(path.read_bytes())
            if (
                doc.get("name") != path.stem
                or doc.get("type") != kind
                or doc.get("instantiation") != "true"
                or doc.get("from") != "system"
            ):
                continue
            yield path, doc
        except (OSError, ValueError, AttributeError, RecursionError):
            continue


def _compatible(root, kind, name):
    found = {}
    for path, doc in _profiles(root, kind, name + " @BBL "):
        printers = doc.get("compatible_printers")
        if isinstance(printers, list):
            for printer in printers:
                if isinstance(printer, str):
                    found.setdefault(printer, path)
    return found


def presets():
    """Expose names only. File paths always originate from the installed resource tree."""
    exe = printing.studio_path()
    if not exe or exe.name != "AppRun":
        return {}
    exe = exe.resolve()
    root = exe.parent / "resources/profiles/BBL"
    processes = _compatible(root, "process", PROCESS)
    filaments = {m: _compatible(root, "filament", m) for m in MATERIALS}
    result = {}
    for path, machine in _profiles(root, "machine", "Bambu Lab "):
        name = path.stem
        match = re.fullmatch(r"Bambu Lab ([A-Z][A-Za-z0-9 ]{0,35}) 0\.4 nozzle", name)
        if not match or machine.get("nozzle_diameter") != ["0.4"] or name not in processes:
            continue
        for material, available in filaments.items():
            if name in available:
                result[match[1], material] = Preset(exe, path, processes[name], available[name])
    return result


def choices():
    profiles = {}
    for machine, material in presets():
        profiles.setdefault(machine, []).append(material)
    return profiles


def _expand(path):
    """The Linux CLI accepts a child profile without loading its parents. Resolve them first."""
    chain = []
    seen = set()
    try:
        while True:
            if path in seen or len(chain) >= 24 or path.is_symlink() or not path.is_file():
                raise ValueError
            seen.add(path)
            doc = json.loads(path.read_bytes())
            if not isinstance(doc, dict) or doc.get("name") != path.stem:
                raise ValueError
            parent = doc.pop("inherits", "")
            chain.append(doc)
            if not parent:
                break
            if not isinstance(parent, str) or not re.fullmatch(r"[\w .@()+-]{1,160}", parent):
                raise ValueError
            path = path.parent / (parent + ".json")
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError("安装的切片配置不完整、继承异常或已变化，请重新检查安装。") from exc
    merged = {}
    for item in reversed(chain):
        merged.update(item)
    return merged


def _prepare(root, preset, tree):
    sources = (preset.machine, preset.process, preset.filament)
    docs = [_expand(src) for src in sources]
    machine, process, filament = docs
    process["curr_bed_type"] = PLATE
    baseline = hashlib.sha256(json.dumps(docs, sort_keys=True).encode()).hexdigest()
    process.update(
        enable_support=str(int(tree)), support_type="tree(auto)" if tree else "normal(auto)"
    )
    for src, doc in zip(sources, docs, strict=True):
        (root / src.name).write_text(json.dumps(doc), encoding="utf8")
    return {**machine, **process, **filament}, baseline


CHECK_FIELDS = (
    "sparse_infill_density",
    "inner_wall_speed",
    "outer_wall_speed",
    "sparse_infill_speed",
    "wall_loops",
    "filament_density",
    "filament_diameter",
    "filament_max_volumetric_speed",
    "machine_max_speed_x",
)


def _verify_settings(expected, meta):
    # Some profiles carry arrays for multiple motion/extrusion variants.
    # Match the active default entry and check mass independently of the label.
    for key in CHECK_FIELDS:
        value = expected[key]
        if isinstance(value, list):
            value = value[0]
        actual = re.split("[,;]", meta[key])[0]
        if not math.isclose(float(str(value).rstrip("%")), float(actual.rstrip("%")), rel_tol=1e-5):
            raise ValueError(INVALID)
    density = float(meta["filament_density"])
    diameter = float(meta["filament_diameter"])
    mass = math.pi * (diameter / 2) ** 2 * meta["length"] / 1000 * density
    if not (
        0 < density < 10
        and 0 < diameter < 5
        and 0 < meta["mass"] < 1_000_000
        and math.isclose(mass, meta["mass"], rel_tol=0.005, abs_tol=0.02)
    ):
        raise ValueError(INVALID)


def _metadata(path):
    # Read comments only. No machine instructions, original filenames or raw logs
    # are exposed by the API or added to a backup.
    keys = {
        *CHECK_FIELDS,
        "curr_bed_type",
        "printer_settings_id",
        "print_settings_id",
        "filament_settings_id",
        "layer_height",
        "nozzle_diameter",
        "enable_support",
        "support_type",
    }
    data = {}
    used = False
    with path.open("rb") as src:
        for raw in src:
            if not raw.startswith(b"; "):
                continue
            line = raw[2:].decode("utf-8", errors="replace").strip()
            if line.startswith("FEATURE: Support"):
                used = True
            elif line.startswith("total layer number:"):
                data["layers"] = int(line.partition(":")[2])
            elif line.startswith("total filament length [mm]"):
                data["length"] = float(line.partition(":")[2])
            elif line.startswith("total filament weight [g]"):
                data["mass"] = float(line.partition(":")[2])
            elif "total estimated time:" in line:
                duration = line.partition("total estimated time:")[2].strip()
                units = {"d": 86400, "h": 3600, "m": 60, "s": 1}
                if re.fullmatch(r"(?:\d+[dhms]\s*)+", duration):
                    data["seconds"] = sum(
                        int(n) * units[unit] for n, unit in re.findall(r"(\d+)([dhms])", duration)
                    )
            elif line.startswith("BambuStudio "):
                version = re.fullmatch(r"BambuStudio (\d{1,3}(?:\.\d{1,3}){3})", line)
                if version:
                    data["version"] = ".".join(str(int(n)) for n in version[1].split("."))
            else:
                key, sep, value = line.partition(" = ")
                if sep and key in keys:
                    data[key] = value.strip('"')
    data["used_support"] = used
    return data


def _warning(plate):
    text = plate.get("warning_message", "")
    if not text:
        return ""
    if isinstance(text, str) and "floating regions" in text.lower():
        return "切片器提示局部悬空，请检查摆放方向与支撑。"
    return "切片器返回警告，请在 Bambu Studio 中逐层核对。"


def _result(root, preset, settings, report, digest, expected, baseline):
    try:
        info = json.loads((root / "result.json").read_bytes())
        [plate] = info["sliced_plates"]
        [obj] = plate["objects"]
        meta = _metadata(root / "plate_1.gcode")
        _verify_settings(expected, meta)
        support = settings["support"] == "tree"
        if (
            info["return_code"] != 0
            or plate["id"] != 1
            or obj["triangle_count"] != report["triangles"]
            or not math.isclose(obj["bbox"]["height"], report["dimensions_mm"][2], abs_tol=0.005)
            or meta["curr_bed_type"] != PLATE
            or meta["printer_settings_id"] != preset.machine.stem
            or meta["print_settings_id"] != preset.process.stem
            or meta["filament_settings_id"] != preset.filament.stem
            or float(meta["nozzle_diameter"]) != 0.4
            or float(meta["layer_height"]) != 0.2
            or not math.isclose(info["layer_height"], 0.2, abs_tol=1e-6)
            or meta["enable_support"] != str(int(support))
            or support
            and meta["support_type"] != "tree(auto)"
            or not support
            and meta["used_support"]
            or not 0 < meta["length"] < 100_000_000
            or not 0 < meta["layers"] < 100_000
            or not 0 < meta["seconds"] < 31_536_000
        ):
            raise ValueError
        return {
            "kind": "slice",
            **settings,
            "nozzle_mm": 0.4,
            "layer_mm": 0.2,
            "engine": "Bambu Studio " + meta["version"],
            "stl_sha256": digest,
            "layers": meta["layers"],
            "seconds": meta["seconds"],
            "filament_mm": meta["length"],
            "filament_g": meta["mass"],
            "plate": PLATE,
            "profile_sha256": baseline,
            "infill_percent": float(meta["sparse_infill_density"].rstrip("%")),
            "used_support": meta["used_support"],
            "warning": _warning(plate),
        }
    except (
        OSError,
        AttributeError,
        IndexError,
        KeyError,
        TypeError,
        ValueError,
        OverflowError,
        RecursionError,
    ) as exc:
        raise ValueError(INVALID) from exc


def run(folder, report, settings):
    if (
        not isinstance(settings, dict)
        or settings.keys() != {"machine", "material", "support"}
        or not all(isinstance(value, str) for value in settings.values())
        or settings["support"] not in ("none", "tree")
    ):
        raise ValueError("请选择机型、匹配的耗材和支撑方式。")
    preset = presets().get((settings["machine"], settings["material"]))
    if not preset:
        raise ValueError("未找到匹配的本机 Bambu Studio 配置，请刷新后重新选择。")
    with tempfile.TemporaryDirectory(prefix="forma-slice-") as name:
        root = Path(name).resolve()
        model = root / "model.stl"
        digest = printing.verified_stl(folder, report, model)
        expected, baseline = _prepare(root, preset, settings["support"] == "tree")
        # No inherited login, display, network token, user profile or printer.
        env = dict.fromkeys(
            ("HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "TMPDIR"), str(root)
        )
        env.update(LC_ALL="C", PATH="/usr/bin:/bin")
        try:
            completed = subprocess.run(
                [
                    preset.executable,
                    "--outputdir",
                    root,
                    "--load-settings",
                    str(root / preset.machine.name) + ";" + str(root / preset.process.name),
                    "--load-filaments",
                    root / preset.filament.name,
                    "--orient",
                    "0",
                    "--slice",
                    "0",
                    model,
                ],
                cwd=root,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=TIMEOUT,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError(
                "试切超时，已停止本次计算。请检查模型复杂度或在切片软件中复核。"
            ) from exc
        if completed.returncode:
            raise ValueError(
                "Bambu Studio 未完成试切。请检查模型是否超出平台、机型与材料配置或可用空间。"
            )
        return _result(root, preset, settings, report, digest, expected, baseline)
