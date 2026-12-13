import io
import json
import stat
import struct
import zipfile

import pytest
from PIL import Image, PngImagePlugin

from pipeline.mesh_input import MAX_BYTES, import_mesh


def ply(alpha=False, x=1.0, face=(3, 0, 1, 2)):
    header = (
        b"ply\nformat binary_little_endian 1.0\ncomment https://github.com/mikedh/trimesh\n"
        b"element vertex 3\nproperty float x\nproperty float y\nproperty float z\n"
        b"property uchar red\nproperty uchar green\nproperty uchar blue\n"
    )
    if alpha:
        header += b"property uchar alpha\n"
    header += b"element face 1\nproperty list uchar int vertex_indices\nend_header\n"
    color = bytes([120, 200, 255, 255][: 4 if alpha else 3])
    vertices = b"".join(struct.pack("<3f", *v) + color for v in [(0, 0, 0), (x, 0, 0), (0, 1, 0)])
    return header + vertices + struct.pack("<B3i", *face)


def png(size=(32, 32)):
    data = io.BytesIO()
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("comment", "ignore me")
    Image.new("RGBA", size, (51, 85, 192, 100)).save(data, "PNG", pnginfo=metadata)
    return data.getvalue()


def bundle(members):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members.items():
            z.writestr(name, data)
    return stream


@pytest.fixture
def members():
    return {
        "raw.ply": ply(alpha=True),
        "source.png": png(),
        "cutout.png": png(),
        "manifest.json": json.dumps(
            {
                "format": "forma-3d-v1",
                "resolution": 192,
                "vertices": 99,
                "faces": 100,
                "extra": "ignore",
            }
        ),
    }


@pytest.mark.parametrize("alpha", (False, True))
def test_colored_ply(tmp_path, alpha):
    data = ply(alpha=alpha)
    stream = io.BytesIO(data)
    stream.seek(10)
    assert import_mesh(stream, tmp_path) == {
        "format": "ply",
        "vertices": 3,
        "faces": 1,
        "resolution": None,
    }
    assert list(tmp_path.iterdir()) == [tmp_path / "raw.ply"]
    assert (tmp_path / "raw.ply").read_bytes() == data


def test_bundle_normalizes_images_and_uses_mesh_counts(tmp_path, members):
    assert import_mesh(bundle(members), tmp_path) == {
        "format": "forma-3d-v1",
        "vertices": 3,
        "faces": 1,
        "resolution": 192,
    }
    assert {p.name for p in tmp_path.iterdir()} == {"source.png", "cutout.png", "raw.ply"}
    assert (tmp_path / "raw.ply").read_bytes() == members["raw.ply"]
    for name in ("source.png", "cutout.png"):
        with Image.open(tmp_path / name) as image:
            assert image.format == "PNG"
            assert image.getpixel((0, 0)) == (51, 85, 192, 100)
            assert "comment" not in image.info


@pytest.mark.parametrize(
    "invalid",
    [
        b"not a mesh",
        b"PK\x03\x04broken",
        ply()[:-1],
        ply() + b"junk",
        ply().replace(b"uchar red", b"uchar unused"),
        ply().replace(b"vertex 3", b"vertex 700000"),
        ply().replace(b"face 1", b"face 1250000"),
        ply(x=float("inf")),
        ply(x=float("nan")),
        ply(x=0.0),
        ply(face=(4, 0, 1, 2)),
        ply(face=(3, 0, 1, 3)),
        ply(face=(3, 0, -1, 2)),
        ply(face=(3, 0, 1, 1)),
    ],
    ids=[
        "unknown",
        "broken-zip",
        "truncated",
        "trailing",
        "no-color",
        "huge-vertices",
        "huge-faces",
        "inf",
        "nan",
        "flat",
        "quad",
        "overflow",
        "negative",
        "repeated",
    ],
)
def test_invalid_input(tmp_path, invalid):
    with pytest.raises(ValueError, match="[一-龥]"):
        import_mesh(io.BytesIO(invalid), tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "name,content",
    [
        ("../outside", b"x"),
        ("extra", b"x"),
        ("source.png", None),
        ("raw.ply", b"not a mesh"),
        ("cutout.png", png()[:-20]),
        ("source.png", png((2049, 10))),
        ("source.png", b"not PNG"),
        ("manifest.json", b"[]"),
        ("manifest.json", b"{"),
        ("manifest.json", b"x" * 16385),
        ("manifest.json", b'{"format":"other","resolution":128}'),
        ("manifest.json", b'{"format":"forma-3d-v1","resolution":512}'),
        ("manifest.json", b'{"format":"forma-3d-v1","resolution":128.0}'),
        ("manifest.json", b'{"format":"forma-3d-v1","resolution":[]}'),
    ],
    ids=[
        "path",
        "extra",
        "missing",
        "bad-mesh",
        "truncated-png",
        "long-edge",
        "bad-png",
        "array",
        "broken-json",
        "oversized-manifest",
        "version",
        "unsupported-res",
        "float-res",
        "array-res",
    ],
)
def test_reject_bundle_without_writing(tmp_path, members, name, content):
    output = tmp_path / "job"
    if content is None:
        members.pop(name)
    else:
        members[name] = content
    with pytest.raises(ValueError, match="[一-龥]"):
        import_mesh(bundle(members), output)
    assert not list(tmp_path.iterdir())


def test_symlink_member(tmp_path, members):
    info = zipfile.ZipInfo("raw.ply")
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    members[info] = members.pop("raw.ply")
    with pytest.raises(ValueError, match="普通文件"):
        import_mesh(bundle(members), tmp_path)
    assert not list(tmp_path.iterdir())


def test_upload_limit(tmp_path):
    with (tmp_path / "large").open("w+b") as stream:
        stream.truncate(MAX_BYTES + 1)
        with pytest.raises(ValueError, match="32 MiB"):
            import_mesh(stream, tmp_path)


def test_write_error_rolls_back_and_preserves_existing_files(tmp_path, members):
    prior = tmp_path / "cutout.png"
    prior.write_bytes(b"original")
    with pytest.raises(ValueError, match="保存"):
        import_mesh(bundle(members), tmp_path)
    assert list(tmp_path.iterdir()) == [prior]
    assert prior.read_bytes() == b"original"
