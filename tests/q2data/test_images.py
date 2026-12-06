import io
import struct

import numpy as np
import pytest
from PIL import Image as PILImage

from q2data import FormatError, miptex, pcx, pictures
from q2data import image as q2image
from q2data import wal as q2wal
from tests.q2data.builders import gradient_palette, pattern


@pytest.mark.parametrize("width, height", [(16, 8), (15, 9), (1 + 1, 3), (320, 240)])
def test_pcx_round_trip(width, height):
    pixels = pattern(width, height)
    palette = gradient_palette()
    image = pcx.load_pcx(pcx.write_pcx(pixels, palette))
    assert (image.width, image.height) == (width, height)
    assert np.array_equal(image.pixels, pixels)
    assert np.array_equal(image.palette, palette)
    assert image.warnings == []


def test_pcx_pillow_and_manual_decoders_agree():
    pixels = pattern(32, 16, seed=3)
    data = pcx.write_pcx(pixels, gradient_palette())
    header = pcx.read_pcx_header(data)
    assert header.bytes_per_line == 32  # Pillow takes this one
    fast = pcx.load_pcx(data).pixels
    manual, _ = pcx._rle_lines(data, pcx.PCX_HEADER.size, 16, 32, 32)
    assert np.array_equal(fast, manual)


def test_pcx_truncated_data_is_an_issue_not_an_error():
    data = pcx.write_pcx(pattern(15, 9), gradient_palette())
    # drop the palette and some of the picture
    image = pcx.load_pcx(data[:200])
    assert image.width == 15
    assert "possible size issues" in image.warnings


def test_pcx_missing_palette_marker():
    data = bytearray(pcx.write_pcx(pattern(15, 9), gradient_palette()))
    data[-769] = 0
    assert "has no palette marker" in pcx.load_pcx(bytes(data)).warnings


def test_pcx_bad_header():
    data = pcx.write_pcx(pattern(4, 4), gradient_palette())
    with pytest.raises(FormatError, match="bad PCX"):
        pcx.load_pcx(b"\x0b" + data[1:])
    with pytest.raises(FormatError):
        pcx.load_pcx(data[:50])


def _rle(raw: bytes) -> bytes:
    """Encode bytes as PCX runs (no run crosses the end of the input)."""
    out = bytearray()
    for value in raw:
        out += bytes((0xC1, value))
    return bytes(out)


def test_pcx_24_bit():
    width, height = 3, 2
    rgb = np.arange(width * height * 3, dtype=np.uint8).reshape(height, width, 3)
    body = b"".join(_rle(bytes(rgb[y, :, plane])) for y in range(height) for plane in range(3))
    header = pcx.PCX_HEADER.pack(0x0A, 5, 1, 8, 0, 0, width - 1, height - 1, 72, 72,
                                    b"\0" * 48, 0, 3, width, 1, b"\0" * 58)
    image = pcx.load_pcx(header + body)
    assert image.pixels.shape == (height, width, 4)
    assert np.array_equal(image.pixels[..., :3], rgb)
    assert (image.pixels[..., 3] == 255).all()


def test_pcx_1_bit():
    width, height = 10, 2
    header_palette = bytes([0, 0, 0, 255, 255, 255]) + b"\0" * 42
    header = pcx.PCX_HEADER.pack(0x0A, 5, 1, 1, 0, 0, width - 1, height - 1, 72, 72,
                                    header_palette, 0, 1, 2, 1, b"\0" * 58)
    rows = bytes([0b10100000, 0b01000000, 0b11111111, 0b11000000])
    image = pcx.load_pcx(header + _rle(rows))
    assert image.pixels.tolist() == [[1, 0, 1, 0, 0, 0, 0, 0, 0, 1], [1] * 10]
    assert image.palette[1].tolist() == [255, 255, 255]


def test_pcx_one_pixel_high_is_rejected():
    # Quake II refuses PCX files whose ymax - ymin is 0
    with pytest.raises(FormatError, match="bad PCX"):
        pcx.load_pcx(pcx.write_pcx(pattern(4, 1), gradient_palette()))


def test_to_rgba_with_transparency():
    image = q2image.Image(2, 1, np.array([[0, 255]], np.uint8), gradient_palette())
    rgba = image.to_rgba(transparent_index=255)
    assert rgba[0, 0].tolist() == [0, 255, 0, 255]
    assert rgba[0, 1].tolist() == [255, 0, 127, 0]


def test_load_palette():
    data = pcx.write_pcx(pattern(4, 4), gradient_palette())
    assert np.array_equal(pcx.load_palette(data), gradient_palette())


def _wal(width=16, height=8):
    mips = [pattern(max(width >> i, 1), max(height >> i, 1), seed=i) for i in range(4)]
    return q2wal.Wal("e1u1/test", width, height, "e1u1/test2", 1, 2, 3, mips)


def test_wal_round_trip():
    wal = _wal()
    loaded = q2wal.load_wal(q2wal.write_wal(wal))
    assert (loaded.name, loaded.anim_name, loaded.flags, loaded.contents, loaded.value) == \
        ("e1u1/test", "e1u1/test2", 1, 2, 3)
    assert len(loaded.mips) == 4
    for a, b in zip(loaded.mips, wal.mips, strict=True):
        assert np.array_equal(a, b)
    assert q2wal.wal_size(q2wal.write_wal(wal)) == (16, 8)


def test_wal_errors():
    data = q2wal.write_wal(_wal())
    with pytest.raises(FormatError, match="small header"):
        q2wal.load_wal(data[:50])
    with pytest.raises(FormatError, match="small body"):
        q2wal.load_wal(data[:q2wal.WAL_HEADER.size + 100])


def test_m8():
    palette = gradient_palette()
    indices = np.array([[0, 1, 2, 255], [3, 4, 5, 6]], np.uint8)
    data = miptex.write_m8(indices, palette, "name", "anim", 7, 8, 9)
    texture = miptex.load_m8(data)
    assert (texture.name, texture.anim_name) == ("name", "anim")
    assert (texture.width, texture.height) == (4, 2)
    assert (texture.flags, texture.contents, texture.value) == (7, 8, 9)
    assert texture.rgba[0, 1].tolist() == [1, 254, 0, 255]
    assert texture.rgba[0, 3, 3] == 0  # index 255 is transparent
    assert miptex.m8_size(data) == (4, 2)
    with pytest.raises(FormatError, match="magic"):
        miptex.load_m8(struct.pack("<I", 1) + data[4:])
    with pytest.raises(FormatError, match="magic"):
        miptex.m8_size(struct.pack("<I", 1) + data[4:])
    with pytest.raises(FormatError, match="small header"):
        miptex.load_m8(data[:100])
    with pytest.raises(FormatError, match="small body"):
        miptex.load_m8(data[:-1])


def test_m32():
    rgba = np.arange(16, dtype=np.uint8).reshape(2, 2, 4)
    texture = miptex.MipTexture("n", 2, 2, "a", 1, 2, 3, rgba)
    data = miptex.write_m32(texture)
    loaded = miptex.load_m32(data)
    assert (loaded.name, loaded.anim_name, loaded.flags, loaded.contents, loaded.value) == (
        "n", "a", 1, 2, 3)
    assert np.array_equal(loaded.rgba, rgba)
    assert miptex.m32_size(data) == (2, 2)
    with pytest.raises(FormatError, match="small body"):
        miptex.load_m32(data[:-8])
    with pytest.raises(FormatError, match="magic"):
        miptex.load_m32(struct.pack("<i", 1) + data[4:])
    with pytest.raises(FormatError, match="small header"):
        miptex.m32_size(data[:100])


@pytest.mark.parametrize("fmt", ["PNG", "TGA", "BMP"])
def test_load_rgba(fmt):
    rgba = np.zeros((3, 5, 4), np.uint8)
    rgba[..., 0] = 200
    rgba[..., 3] = 255
    rgba[1, 2] = (1, 2, 3, 255)
    buffer = io.BytesIO()
    PILImage.fromarray(rgba).save(buffer, fmt)
    image = pictures.load_picture(buffer.getvalue())
    assert (image.width, image.height) == (5, 3)
    assert image.pixels[1, 2].tolist() == [1, 2, 3, 255]
    assert pictures.picture_size(buffer.getvalue()) == (5, 3)


def test_load_rgba_rejects_garbage():
    with pytest.raises(FormatError):
        pictures.load_picture(b"not an image")


def _pcx_header(width, height, bits, planes, bpl, header_palette=b"\0" * 48):
    return pcx.PCX_HEADER.pack(0x0A, 5, 1, bits, 0, 0, width - 1, height - 1, 72, 72,
                               header_palette, 0, planes, bpl, 1, b"\0" * 58)


def test_is_pcx():
    assert pcx.is_pcx(pcx.write_pcx(pattern(4, 2), gradient_palette()))
    assert not pcx.is_pcx(b"\x0a\x03") and not pcx.is_pcx(b"\x0a")


@pytest.mark.parametrize("bits, rows, expected", [
    # as Yamagi: the highest bits are the leftmost pixel
    (2, bytes([0b00011011, 0b11000000]), [0, 1, 2, 3, 3]),
    (4, bytes([0x1F, 0xA0, 0x70]), [1, 15, 10, 0, 7]),
])
def test_pcx_2_and_4_bit(bits, rows, expected):
    width = len(expected)
    data = _pcx_header(width, 2, bits, 1, len(rows)) + _rle(rows) * 2
    image = pcx.load_pcx(data)
    assert image.pixels.tolist() == [expected, expected]
    assert image.palette.shape == (256, 3)
    assert "uncommon" in image.warnings[-1]


def test_pcx_32_bit_has_alpha():
    width, height = 2, 2
    rgba = np.arange(width * height * 4, dtype=np.uint8).reshape(height, width, 4)
    body = b"".join(_rle(bytes(rgba[y, :, plane])) for y in range(height) for plane in range(4))
    image = pcx.load_pcx(_pcx_header(width, height, 8, 4, width) + body)
    assert np.array_equal(image.pixels, rgba)


def test_pcx_unsupported_depth():
    with pytest.raises(FormatError, match="planes: 2, bits: 8"):
        pcx.load_pcx(_pcx_header(2, 2, 8, 2, 2) + _rle(bytes(8)))


def test_pcx_run_past_the_line_is_an_issue():
    # a run longer than the line buffer fills it and stops there, as Quake II
    width, height, bpl = 4, 2, 5  # bpl != width: not Pillow's decoder
    body = bytes((0xC0 | 20, 7)) + _rle(bytes(bpl))
    image = pcx.load_pcx(_pcx_header(width, height, 8, 1, bpl) + body
                         + b"\x0c" + gradient_palette().tobytes())
    assert image.pixels.tolist() == [[7] * 4, [0] * 4]
    assert "possible size issues" in image.warnings


def test_pcx_24_bit_truncated_is_an_issue():
    image = pcx.load_pcx(_pcx_header(3, 2, 8, 3, 3) + _rle(bytes(4)))
    assert "possible size issues" in image.warnings


def test_load_palette_too_short():
    with pytest.raises(FormatError, match="palette"):
        pcx.load_palette(bytes(100))


def test_to_rgba_passes_rgba_through_and_needs_a_palette():
    rgba = np.zeros((1, 2, 4), np.uint8)
    assert q2image.Image(2, 1, rgba).to_rgba() is rgba
    with pytest.raises(ValueError, match="palette"):
        q2image.Image(2, 1, np.zeros((1, 2), np.uint8)).to_rgba()


def test_picture_size_rejects_garbage():
    with pytest.raises(FormatError):
        pictures.picture_size(b"not an image")


def test_wal_without_smaller_mips():
    wal = _wal()
    wal.mips = wal.mips[:1]
    loaded = q2wal.load_wal(q2wal.write_wal(wal))
    assert len(loaded.mips) == 1
    assert np.array_equal(loaded.pixels, wal.mips[0])
    assert q2wal.wal_size(q2wal.write_wal(wal)) == (16, 8)
    with pytest.raises(FormatError, match="small header"):
        q2wal.wal_size(b"\0" * 10)
