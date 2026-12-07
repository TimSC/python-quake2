import struct

import numpy as np
import pytest

from q2data import FormatError, md2, md3, sp2
from tests.q2data.builders import cube_model, md3_model


def test_md2_round_trip():
    model = cube_model(frames=3)
    data = md2.write_md2(model)
    loaded = md2.load_md2(data)
    assert loaded.skins == model.skins
    assert (loaded.skin_width, loaded.skin_height) == (64, 64)
    assert np.array_equal(loaded.texcoords, model.texcoords)
    assert np.array_equal(loaded.triangles, model.triangles)
    assert np.array_equal(loaded.glcmds, model.glcmds)
    assert [f.name for f in loaded.frames] == ["frame0", "frame1", "frame2"]
    for a, b in zip(loaded.frames, model.frames, strict=True):
        assert np.array_equal(a.vertices, b.vertices)
        assert np.allclose(a.scale, b.scale) and np.allclose(a.translate, b.translate)
    assert md2.write_md2(loaded) == data


def test_md2_positions():
    frame = cube_model().frames[0]
    positions = frame.positions()
    assert positions.shape == (8, 3)
    assert np.allclose(positions.min(axis=0), -8.0)
    assert np.allclose(positions.max(axis=0), -8.0 + 16.0)


def test_md2_header_checks():
    data = md2.write_md2(cube_model())
    with pytest.raises(FormatError, match="not an MD2"):
        md2.load_md2(b"XXXX" + data[4:])
    with pytest.raises(FormatError, match="wrong version"):
        md2.load_md2(data[:4] + struct.pack("<i", 7) + data[8:])
    with pytest.raises(FormatError, match="too small"):
        md2.load_md2(data[:-4])


def test_md2_header_fields():
    header = md2.read_header(md2.write_md2(cube_model(frames=2)))
    assert (header.num_xyz, header.num_st, header.num_tris, header.num_frames) == (8, 8, 12, 2)
    assert header.frame_size == 40 + 8 * 4


def test_sp2_round_trip():
    sprite = sp2.Sp2([sp2.Sp2Frame(32, 32, 16, 16, "sprites/s_bubble.pcx"),
                         sp2.Sp2Frame(64, 48, 0, 0, "sprites/s_bubble2.pcx")])
    loaded = sp2.load_sp2(sp2.write_sp2(sprite))
    assert loaded == sprite


def test_sp2_errors():
    data = sp2.write_sp2(sp2.Sp2([sp2.Sp2Frame(1, 1, 0, 0, "a.pcx")]))
    with pytest.raises(FormatError, match="wrong version"):
        sp2.load_sp2(data[:4] + struct.pack("<i", 1) + data[8:])
    with pytest.raises(FormatError, match="outside"):
        sp2.load_sp2(data[:-1])


def test_md2_layout_errors():
    data = md2.write_md2(cube_model())
    header = md2.read_header(data)
    with pytest.raises(FormatError, match="too short"):
        md2.load_md2(data[:10])

    def with_field(name, value):
        index = 2 + list(md2.Md2Header.__dataclass_fields__).index(name)
        values = list(md2.HEADER.unpack_from(data))
        values[index] = value
        return md2.HEADER.pack(*values) + data[md2.HEADER.size:]

    with pytest.raises(FormatError, match="skins lie outside"):
        md2.load_md2(with_field("num_skins", 1000))
    with pytest.raises(FormatError, match="frame size is too small"):
        md2.load_md2(with_field("frame_size", 8))
    with pytest.raises(FormatError, match="frames lie outside"):
        md2.load_md2(with_field("ofs_frames", len(data)))
    with pytest.raises(FormatError, match="frame vertices"):
        md2.load_md2(with_field("num_frames", header.num_frames + 1000))


def test_sp2_header_errors():
    with pytest.raises(FormatError, match="too short"):
        sp2.load_sp2(b"ID")
    with pytest.raises(FormatError, match="not a sprite"):
        sp2.load_sp2(b"XXXX" + bytes(8))


def test_md3_round_trip() -> None:
    model = md3_model(frames=3)
    data = md3.write_md3(model)
    loaded = md3.load_md3(data)
    assert loaded.name == "models/test/tris.md3"
    assert [f.name for f in loaded.frames] == ["frame0", "frame1", "frame2"]
    assert np.array_equal(loaded.frames[2].translate, model.frames[2].translate)
    assert [(m.name, m.skins) for m in loaded.meshes] == [
        ("top", ["models/test/top.tga"]), ("bottom", ["models/test/a.tga", "models/test/b.tga"])]
    for a, b in zip(loaded.meshes, model.meshes, strict=True):
        assert np.array_equal(a.triangles, b.triangles)
        assert np.array_equal(a.texcoords, b.texcoords)
        assert np.array_equal(a.vertices, b.vertices)
    assert md3.write_md3(loaded) == data


def test_md3_positions_and_normals() -> None:
    top, bottom = md3_model().meshes
    assert top.positions(1).tolist()[2] == [16.5, 16.5, 0.5]  # in 1/64 units, unscaled
    assert np.allclose(top.normals(0), (0, 0, 1))
    assert np.allclose(bottom.normals(0), (0, 0, -1), atol=1e-6)
    # a quarter turn around z, a quarter turn down from +z: +y
    assert np.allclose(md3.decode_normals(np.array((64, 64), np.uint8)), (0, 1, 0), atol=1e-6)


def test_md3_checks() -> None:
    data = md3.write_md3(md3_model())
    with pytest.raises(FormatError, match="not an MD3"):
        md3.load_md3(b"IDP2" + data[4:])
    with pytest.raises(FormatError, match="wrong version"):
        md3.load_md3(data[:4] + struct.pack("<i", 16) + data[8:])
    with pytest.raises(FormatError, match="too short"):
        md3.load_md3(data[:20])
    with pytest.raises(FormatError, match="bad mesh size"):
        md3.load_md3(data[:-4])  # the last mesh runs past the end

    broken = md3_model()
    broken.meshes[1].triangles[0, 1] = 3  # the triangle mesh has three vertices
    with pytest.raises(FormatError, match="bad triangle index"):
        md3.load_md3(md3.write_md3(broken))
