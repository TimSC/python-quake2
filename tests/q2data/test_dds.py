"""Tests for the DDS decoder, over DDS files built byte by byte here.

The q2data tests never read the proprietary game data, so each test assembles
a minimal DDS (header, optional DX10 header, tightly packed pixels) and checks
what :func:`q2data.dds.load_dds` makes of it. The first formats mirror the
ones Q2RTX's ``LoadImageFromDDS`` accepts; the rest are the other common
uncompressed and block-compressed formats, and :func:`q2data.dds.write_dds`.
"""

import io
import struct

import numpy as np
import pytest
from PIL import Image

from q2data.dds import DdsImage, load_dds, write_dds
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
    fourcc: bytes | int | None = None,
    bit_count: int = 32,
    mips: int = 1,
) -> bytes:
    """Assemble a minimal DDS: 128-byte header, optional DX10 header, pixels.

    Set ``dxgi`` for a DX10 header, ``fourcc`` for a legacy FourCC header, or
    ``masks`` (with ``bit_count``) for a legacy bit-mask header.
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
    struct.pack_into("<I", buf, 28, mips)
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
    elif fourcc is not None:
        struct.pack_into("<I", buf, 80, 0x4)  # DDPF_FOURCC
        if isinstance(fourcc, bytes):
            buf[84:88] = fourcc
        else:
            struct.pack_into("<I", buf, 84, fourcc)
        if cube:
            struct.pack_into("<I", buf, 112, 0xFE00)  # caps2: cubemap, all faces
    else:
        assert masks is not None
        struct.pack_into("<I", buf, 80, 0x41)  # DDPF_RGB | DDPF_ALPHAPIXELS
        struct.pack_into("<I", buf, 88, bit_count)  # RGBBitCount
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
    data = _build_dds(1, 1, bytes(16), dxgi=95)  # BC6H, which we do not decode
    with pytest.raises(FormatError, match="unsupported DDS pixel format"):
        load_dds(data)


def test_unsupported_mask_is_rejected():
    data = _build_dds(1, 1, bytes(4), masks=(0x1, 0x2, 0x4, 0x8))
    with pytest.raises(FormatError, match="unsupported DDS pixel mask"):
        load_dds(data)


# Block-compressed formats. A BC1 block is two RGB565 end colours and sixteen
# 2-bit indices; BC3 puts an alpha block (two end alphas and sixteen 3-bit
# indices) in front of it.
_RED_565 = 0xF800
_BLUE_565 = 0x001F


def _bc1_block(color0: int, color1: int, indices: list[int]) -> bytes:
    bits = sum(index << (2 * texel) for texel, index in enumerate(indices))
    return struct.pack("<HHI", color0, color1, bits)


def _alpha_block(alpha0: int, alpha1: int, indices: list[int]) -> bytes:
    bits = sum(index << (3 * texel) for texel, index in enumerate(indices))
    return bytes([alpha0, alpha1]) + bits.to_bytes(6, "little")


def test_dxt1_decodes_end_colours():
    # The top row picks colour 0, the others colour 1.
    block = _bc1_block(_RED_565, _BLUE_565, [0] * 4 + [1] * 12)
    image = load_dds(_build_dds(4, 4, block, fourcc=b"DXT1"))
    assert image.format == "DXT1"
    assert image.pixels.dtype == np.uint8
    assert image.pixels.shape == (4, 4, 4)
    assert image.pixels[0, 0].tolist() == [255, 0, 0, 255]
    assert image.pixels[3, 3].tolist() == [0, 0, 255, 255]


def test_dxt1_three_colour_mode_has_transparent_black():
    # colour 0 <= colour 1 selects three colours plus transparent black (3).
    block = _bc1_block(_BLUE_565, _RED_565, [3] * 16)
    image = load_dds(_build_dds(4, 4, block, fourcc=b"DXT1"))
    assert image.pixels[0, 0].tolist() == [0, 0, 0, 0]


def test_dxt5_interpolates_alpha():
    # Eight-alpha mode (alpha 0 > alpha 1): index 0 is alpha 0, 1 is alpha 1.
    alpha = _alpha_block(255, 0, [0] * 8 + [1] * 8)
    color = _bc1_block(_RED_565, _BLUE_565, [0] * 16)
    image = load_dds(_build_dds(4, 4, alpha + color, fourcc=b"DXT5"))
    assert image.pixels[0, 0].tolist() == [255, 0, 0, 255]
    assert image.pixels[3, 0].tolist() == [255, 0, 0, 0]


def test_bc4_and_bc5_decode_to_one_and_three_channels():
    bc4 = load_dds(_build_dds(4, 4, _alpha_block(200, 10, [0] * 16), dxgi=80))
    assert bc4.channels == 1
    assert bc4.pixels.shape == (4, 4, 1)
    assert int(bc4.pixels[0, 0, 0]) == 200
    two = _alpha_block(200, 10, [0] * 16) + _alpha_block(50, 10, [0] * 16)
    bc5 = load_dds(_build_dds(4, 4, two, fourcc=b"ATI2"))
    assert bc5.pixels.shape == (4, 4, 3)
    assert bc5.pixels[0, 0, :2].tolist() == [200, 50]


def test_blocks_are_cropped_to_the_image_size():
    # A 5x3 image needs 2x1 blocks; the decoded pixels are 5x3.
    blocks = _bc1_block(_RED_565, 0, [0] * 16) + _bc1_block(_BLUE_565, 0, [0] * 16)
    image = load_dds(_build_dds(5, 3, blocks, fourcc=b"DXT1"))
    assert image.pixels.shape == (3, 5, 4)
    assert image.pixels[0, 0].tolist() == [255, 0, 0, 255]
    assert image.pixels[2, 4].tolist() == [0, 0, 255, 255]


def test_compressed_cubemap_faces_skip_their_mip_chains():
    # Each 4x4 face holds three levels (4x4, 2x2, 1x1), one 8-byte block each.
    # Face i's top level is solid colour i; its lower levels are red filler.
    colours = [0x0001 << i for i in range(6)]
    filler = _bc1_block(_RED_565, 0, [0] * 16) * 2
    faces = b"".join(_bc1_block(c, 0, [0] * 16) + filler for c in colours)
    image = load_dds(_build_dds(4, 4, faces, dxgi=71, cube=True, mips=3))
    assert image.is_cube
    assert image.mip_levels == 3
    assert image.pixels.shape == (6, 4, 4, 4)
    expected = load_dds(_build_dds(4, 4, _bc1_block(colours[5], 0, [0] * 16), dxgi=71))
    np.testing.assert_array_equal(image.pixels[5], expected.pixels)


def test_uncompressed_cubemap_faces_skip_their_mip_chains():
    # 2x2 B8G8R8A8 faces with two levels: 16 bytes, then 4 bytes of filler.
    faces = b"".join(bytes([0, 0, face, 255]) * 4 + bytes(4) for face in range(6))
    image = load_dds(_build_dds(2, 2, faces, dxgi=_DXGI_B8G8R8A8_UNORM, cube=True, mips=2))
    assert image.pixels[:, 0, 0, 0].tolist() == list(range(6))


@pytest.mark.parametrize(
    ("header", "stored", "expected"),
    [
        ({"dxgi": 28}, bytes([1, 2, 3, 4]), [1, 2, 3, 4]),  # R8G8B8A8, kept
        ({"dxgi": 88}, bytes([1, 2, 3, 4]), [3, 2, 1]),  # B8G8R8X8, padding dropped
        ({"masks": (0xFF0000, 0xFF00, 0xFF, 0), "bit_count": 24}, bytes([1, 2, 3]), [3, 2, 1]),
        ({"masks": (0xFF, 0, 0, 0), "bit_count": 8}, bytes([7]), [7]),  # L8
        ({"masks": (0xFF, 0, 0, 0xFF00), "bit_count": 16}, bytes([7, 9]), [7, 9]),  # L8A8
    ],
)
def test_more_8_bit_formats(header, stored, expected):
    image = load_dds(_build_dds(1, 1, stored, **header))
    assert image.pixels[0, 0].tolist() == expected
    assert image.channels == len(expected)


def test_half_floats_stay_float16():
    values = np.array([0.5, -2.0, 1.0, 65504.0], np.float16)
    image = load_dds(_build_dds(1, 1, values.astype("<f2").tobytes(), dxgi=10))
    assert image.pixels.dtype == np.float16
    np.testing.assert_array_equal(image.pixels[0, 0], values)


def test_numbered_fourcc_formats():
    # D3DFMT_A32B32G32R32F (116), stored R, G, B, A.
    values = np.array([1.0, 2.0, 3.0, 4.0], np.float32)
    image = load_dds(_build_dds(1, 1, values.tobytes(), fourcc=116))
    assert image.format == "A32B32G32R32F"
    np.testing.assert_array_equal(image.pixels[0, 0], values)


def test_unsupported_fourcc_is_rejected():
    with pytest.raises(FormatError, match="FourCC 'XYZW'"):
        load_dds(_build_dds(1, 1, bytes(16), fourcc=b"XYZW"))


# write_dds: uncompressed textures in, the same pixels back.
@pytest.mark.parametrize(
    ("dtype", "channels", "format_name"),
    [
        (np.uint8, 4, "B8G8R8A8_UNORM"),
        (np.uint8, 3, "B8G8R8X8_UNORM"),
        (np.uint8, 1, "R8_UNORM"),
        (np.uint16, 2, "R16G16_UNORM"),
        (np.float16, 4, "R16G16B16A16_FLOAT"),
        (np.float32, 1, "R32_FLOAT"),
        (np.float32, 4, "R32G32B32A32_FLOAT"),
    ],
)
def test_write_dds_round_trips(dtype, channels, format_name):
    rng = np.random.default_rng(1)
    pixels = (rng.random((3, 5, channels)) * 200).astype(dtype)
    image = load_dds(write_dds(DdsImage(pixels, 5, 3, channels)))
    assert image.format == format_name
    assert image.pixels.dtype == dtype
    np.testing.assert_array_equal(image.pixels, pixels)


@pytest.mark.parametrize(
    ("format_name", "stored"),
    [
        ("R8G8B8A8_UNORM", [10, 20, 30, 40]),  # stored as given
        ("B8G8R8A8_UNORM_SRGB", [30, 20, 10, 40]),  # stored blue first
    ],
)
def test_write_dds_takes_a_format(format_name, stored):
    pixels = np.array([[[10, 20, 30, 40]]], np.uint8)
    data = write_dds(DdsImage(pixels, 1, 1, 4), format=format_name)
    assert list(data[-4:]) == stored
    image = load_dds(data)
    assert image.format == format_name
    np.testing.assert_array_equal(image.pixels, pixels)


@pytest.mark.parametrize(
    ("format_name", "message"),
    [
        ("R32_FLOAT", "R32_FLOAT needs float32 pixels with 1 channels, not uint8 with 4"),
        ("BC1_UNORM", "block compression is not written"),
        ("NOT_A_FORMAT", "unknown DDS format"),
    ],
)
def test_write_dds_rejects_a_format_the_pixels_do_not_fit(format_name, message):
    pixels = np.zeros((1, 1, 4), np.uint8)
    with pytest.raises(FormatError, match=message):
        write_dds(DdsImage(pixels, 1, 1, 4), format=format_name)


def test_write_dds_keeps_cubemaps_and_volumes():
    cube = np.arange(6 * 2 * 2 * 4, dtype=np.uint8).reshape(6, 2, 2, 4)
    image = load_dds(write_dds(DdsImage(cube, 2, 2, 4, layers=6, is_cube=True)))
    assert image.is_cube and image.layers == 6
    np.testing.assert_array_equal(image.pixels, cube)
    volume = np.arange(3 * 2 * 2, dtype=np.float32).reshape(3, 2, 2, 1)
    image = load_dds(write_dds(DdsImage(volume, 2, 2, 1, depth=3)))
    assert image.depth == 3
    np.testing.assert_array_equal(image.pixels, volume)


def test_write_dds_rejects_what_it_cannot_store():
    with pytest.raises(FormatError, match="no DDS format"):
        write_dds(DdsImage(np.zeros((1, 1, 1), np.int32), 1, 1, 1))
    with pytest.raises(FormatError, match="expected"):
        write_dds(DdsImage(np.zeros((2, 1, 4), np.uint8), 1, 1, 4))


# Pillow's own DDS reader decodes a plain 2D DXT file, which checks the block
# decoding end to end. Any bytes are valid BC1 and BC3 blocks, so random ones
# stand in for a real texture; the file says it has mip levels, as texture
# tools write, but holds only the top one, which is all a 2D texture needs.
@pytest.mark.parametrize(("fourcc", "block_bytes"), [(b"DXT1", 8), (b"DXT5", 16)])
def test_random_dxt_blocks_match_pillow(fourcc, block_bytes):
    width, height = 36, 20  # 9x5 blocks
    blocks = np.random.default_rng(2).bytes(9 * 5 * block_bytes)
    data = _build_dds(width, height, blocks, fourcc=fourcc, mips=6)
    image = load_dds(data)
    assert image.pixels.shape == (height, width, 4)
    assert image.mip_levels == 6
    with Image.open(io.BytesIO(data)) as reference:
        np.testing.assert_array_equal(image.pixels, np.asarray(reference.convert("RGBA")))
