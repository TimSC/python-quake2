"""Tests for the DDS decoder, over DDS files built byte by byte here.

The q2data tests never read the proprietary game data, so each test assembles
a minimal DDS (header, optional DX10 header, tightly packed pixels) and checks
what :func:`q2data.dds.load_dds` makes of it. The formats mirror the ones
Q2RTX's ``LoadImageFromDDS`` accepts.
"""

import struct

import numpy as np
import pytest

from q2data.dds import load_dds
from q2data.errors import FormatError

_MASK_BGR = (0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000)
_MASK_RGBA = (0x000000FF, 0x0000FF00, 0x00FF0000, 0xFF000000)
_MASK_R32 = (0xFFFFFFFF, 0, 0, 0)

_DXGI_R32G32B32A32_FLOAT = 2
_DXGI_R32_FLOAT = 41
_DXGI_B8G8R8A8_UNORM = 87


def _build_dds(
    width: int,
    height: int,
    pixels: bytes,
    *,
    depth: int = 1,
    dxgi: int | None = None,
    masks: tuple[int, int, int, int] | None = None,
    cube: bool = False,
    array_size: int = 1,
    row_pitch: int | None = None,
) -> bytes:
    """Assemble a minimal DDS: 128-byte header, optional DX10 header, pixels.

    Set ``dxgi`` for a DX10 header or ``masks`` for a legacy bit-mask header.
    ``row_pitch`` pads each row, which sets the pitch flag.
    """
    buf = bytearray(128)
    struct.pack_into("<I", buf, 0, 0x20534444)  # "DDS "
    struct.pack_into("<I", buf, 4, 124)  # header size minus the magic
    flags = 0x1007  # CAPS | HEIGHT | WIDTH | PIXELFORMAT
    if row_pitch:
        flags |= 0x8  # PITCH
    struct.pack_into("<I", buf, 8, flags)
    struct.pack_into("<I", buf, 12, height)
    struct.pack_into("<I", buf, 16, width)
    struct.pack_into("<I", buf, 20, row_pitch or 0)
    struct.pack_into("<I", buf, 24, depth)
    struct.pack_into("<I", buf, 28, 1)  # one mip level
    struct.pack_into("<I", buf, 76, 32)  # pixel format size

    tail = b""
    if dxgi is not None:
        struct.pack_into("<I", buf, 80, 0x4)  # DDPF_FOURCC
        buf[84:88] = b"DX10"
        struct.pack_into("<I", buf, 88, 32)  # RGBBitCount
        dx10 = bytearray(20)
        struct.pack_into("<I", dx10, 0, dxgi)
        struct.pack_into("<I", dx10, 4, 3)  # resource dimension: 2D
        struct.pack_into("<I", dx10, 8, 0x4 if cube else 0)  # misc: TEXTURECUBE
        struct.pack_into("<I", dx10, 12, array_size)
        tail = bytes(dx10)
    else:
        assert masks is not None
        struct.pack_into("<I", buf, 80, 0x41)  # DDPF_RGB | DDPF_ALPHAPIXELS
        struct.pack_into("<I", buf, 88, 32)  # RGBBitCount
        for offset, mask in zip((92, 96, 100, 104), masks, strict=True):
            struct.pack_into("<I", buf, offset, mask)
        if cube:
            struct.pack_into("<I", buf, 112, 0xFE00)  # caps2: cubemap, all faces

    return bytes(buf) + tail + pixels


def test_b8g8r8a8_is_swapped_to_rgba():
    # Two pixels stored BGR(A): (B,G,R,A). Decoded they must read as RGBA.
    file_pixels = bytes([10, 20, 30, 255, 40, 50, 60, 255])
    data = _build_dds(2, 1, file_pixels, dxgi=_DXGI_B8G8R8A8_UNORM)
    image = load_dds(data)
    assert image.channels == 4
    assert image.pixels.dtype == np.uint8
    assert image.pixels.shape == (1, 2, 4)
    assert image.pixels[0, 0].tolist() == [30, 20, 10, 255]
    assert image.pixels[0, 1].tolist() == [60, 50, 40, 255]


def test_r32_float_is_one_float_channel():
    values = np.array([0.25, -1.5, 3.0, 100.0], dtype=np.float32)
    data = _build_dds(2, 2, values.tobytes(), dxgi=_DXGI_R32_FLOAT)
    image = load_dds(data)
    assert image.channels == 1
    assert image.pixels.dtype == np.float32
    assert image.pixels.shape == (2, 2, 1)
    np.testing.assert_array_equal(image.pixels[:, :, 0], values.reshape(2, 2))


def test_r32g32b32a32_float_keeps_component_order():
    values = np.arange(2 * 2 * 4, dtype=np.float32).reshape(2, 2, 4) * 0.5
    data = _build_dds(2, 2, values.tobytes(), dxgi=_DXGI_R32G32B32A32_FLOAT)
    image = load_dds(data)
    assert image.channels == 4
    assert image.pixels.dtype == np.float32
    np.testing.assert_array_equal(image.pixels, values)


def test_depth_makes_a_3d_texture():
    # 3 slices of a 2x1 B8G8R8A8 texture; each pixel is B=100, G=0, R=<slice>.
    slices = []
    for red in (10, 20, 30):
        slices.append(bytes([100, 0, red, 255]) * 2)
    data = _build_dds(2, 1, b"".join(slices), depth=3, dxgi=_DXGI_B8G8R8A8_UNORM)
    image = load_dds(data)
    assert image.depth == 3
    assert image.pixels.shape == (3, 1, 2, 4)
    # Swapped to RGBA: red is the slice's value, blue stays 100.
    assert image.pixels[0, 0, 0].tolist() == [10, 0, 100, 255]
    assert image.pixels[2, 0, 1].tolist() == [30, 0, 100, 255]


def test_dx10_cubemap_has_six_layers():
    face = bytes([1, 2, 3, 255]) * 4
    data = _build_dds(2, 2, face * 6, dxgi=_DXGI_B8G8R8A8_UNORM, cube=True)
    image = load_dds(data)
    assert image.is_cube
    assert image.layers == 6
    assert image.pixels.shape == (6, 2, 2, 4)


def test_dx10_array_uses_array_size():
    face = bytes([7, 8, 9, 255]) * 4
    data = _build_dds(2, 2, face * 3, dxgi=_DXGI_B8G8R8A8_UNORM, array_size=3)
    image = load_dds(data)
    assert not image.is_cube
    assert image.layers == 3
    assert image.pixels.shape == (3, 2, 2, 4)


def test_legacy_bgr_mask_is_swapped():
    # A pixel whose bytes are B,G,R,A = 10,20,30,255.
    file_pixels = bytes([10, 20, 30, 255])
    data = _build_dds(1, 1, file_pixels, masks=_MASK_BGR)
    image = load_dds(data)
    assert image.pixels[0, 0].tolist() == [30, 20, 10, 255]


def test_legacy_rgba_mask_is_not_swapped():
    # Bytes already R,G,B,A = 30,20,10,255.
    file_pixels = bytes([30, 20, 10, 255])
    data = _build_dds(1, 1, file_pixels, masks=_MASK_RGBA)
    image = load_dds(data)
    assert image.pixels[0, 0].tolist() == [30, 20, 10, 255]


def test_legacy_cubemap_from_caps2():
    face = bytes([5, 6, 7, 255])
    data = _build_dds(1, 1, face * 6, masks=_MASK_BGR, cube=True)
    image = load_dds(data)
    assert image.is_cube
    assert image.layers == 6
    assert image.pixels.shape == (6, 1, 1, 4)


def test_legacy_full_mask_is_r32_float():
    values = np.array([1.5, 2.5], dtype=np.float32)
    data = _build_dds(2, 1, values.tobytes(), masks=_MASK_R32)
    image = load_dds(data)
    assert image.channels == 1
    assert image.pixels.dtype == np.float32
    np.testing.assert_array_equal(image.pixels[0, :, 0], values)


def test_pitched_rows_drop_the_padding():
    # One row of two B8G8R8A8 pixels, then 8 bytes of padding.
    row = bytes([1, 2, 3, 255, 4, 5, 6, 255])
    data = _build_dds(2, 1, row + b"\x00" * 8, dxgi=_DXGI_B8G8R8A8_UNORM, row_pitch=16)
    image = load_dds(data)
    assert image.pixels.shape == (1, 2, 4)
    assert image.pixels[0, 0].tolist() == [3, 2, 1, 255]
    assert image.pixels[0, 1].tolist() == [6, 5, 4, 255]


def test_pixels_own_their_data():
    # The result must not reference the input bytes, which may be freed.
    values = np.array([1.0, 2.0, 3.0, 4.0], dtype=np.float32)
    data = _build_dds(1, 1, values.tobytes(), dxgi=_DXGI_R32G32B32A32_FLOAT)
    image = load_dds(data)
    assert image.pixels.flags.owndata
    np.testing.assert_array_equal(image.pixels[0, 0], values)


def test_bad_magic_is_rejected():
    data = bytearray(_build_dds(1, 1, bytes(4), dxgi=_DXGI_B8G8R8A8_UNORM))
    struct.pack_into("<I", data, 0, 0x12345678)
    with pytest.raises(FormatError, match="not a DDS"):
        load_dds(bytes(data))


def test_truncated_file_is_rejected():
    # Exactly two rows of two B8G8R8A8 pixels, then cut a row's worth short.
    data = _build_dds(2, 2, bytes(16), dxgi=_DXGI_B8G8R8A8_UNORM)
    with pytest.raises(FormatError, match="truncated"):
        load_dds(data[:-8])


def test_short_header_is_rejected():
    with pytest.raises(FormatError, match="too short"):
        load_dds(b"DDS")


def test_unsupported_dxgi_format_is_rejected():
    data = _build_dds(1, 1, bytes(16), dxgi=99)  # BC7, which we do not decode
    with pytest.raises(FormatError, match="unsupported DDS pixel format"):
        load_dds(data)


def test_unsupported_mask_is_rejected():
    data = _build_dds(1, 1, bytes(4), masks=(0x1, 0x2, 0x4, 0x8))
    with pytest.raises(FormatError, match="unsupported DDS pixel mask"):
        load_dds(data)
