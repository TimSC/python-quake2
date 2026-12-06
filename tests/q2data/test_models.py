import struct

import numpy as np
import pytest

from q2data import FormatError, md2, sp2
from tests.q2data.builders import cube_model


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
