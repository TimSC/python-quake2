import struct

import numpy as np
import pytest

from q2data.errors import FormatError
from quake2.client.renderer.vulkan.atmosphere import (
    PLANETS,
    Atmosphere,
    _linear,
    _rays,
    _rgbe,
    read_lut,
)


def test_atmosphere_tables_read_dx10_rgba32f_volume_data() -> None:
    header = bytearray(148)
    header[:4] = b"DDS "
    header[84:88] = b"DX10"
    struct.pack_into("<7I", header, 4, 124, 0, 2, 2, 0, 2, 1)
    struct.pack_into("<4I", header, 128, 2, 3, 0, 1)
    values = np.arange(32, dtype="<f4").reshape(2, 2, 2, 4)
    content = bytes(header) + values.tobytes()
    table = read_lut(content, (2, 2, 2))
    np.testing.assert_array_equal(table, values)
    np.testing.assert_array_equal(
        _linear(table, np.asarray(0.5), np.asarray(0.5), 0.5),
        values.mean(axis=(0, 1, 2)),
    )
    with pytest.raises(FormatError):
        read_lut(content[:-1], (2, 2, 2))
    values[0, 0, 0, 0] = np.nan
    with pytest.raises(FormatError):
        read_lut(bytes(header) + values.tobytes(), (2, 2, 2))


def test_atmosphere_uses_world_face_order_and_preserves_hdr_magnitudes() -> None:
    np.testing.assert_array_equal(
        _rays(1)[:, 0, 0], [[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0],
                            [0, 0, 1], [0, 0, -1]],
    )
    radiance = np.array([[0.001, 0.002, 0.003], [2.0, 5.0, 64.0]])
    encoded = _rgbe(radiance)
    decoded = np.ldexp(encoded[:, :3].astype(float), encoded[:, 3:4].astype(int) - 136)
    np.testing.assert_allclose(decoded, radiance, rtol=0.01)


def test_baked_sky_removes_direct_irradiance_below_horizon() -> None:
    atmosphere = Atmosphere(
        PLANETS[0],
        np.broadcast_to(np.float32(0.25), (32, 128, 256, 4)),
        np.broadcast_to(np.float32(0.5), (1, 64, 256, 4)),
        np.broadcast_to(np.float32(0.1), (1, 16, 64, 4)),
    )
    faces, daytime = atmosphere.bake((0, 0, 1), (2, 1, 0.5), edge=4)
    _, nighttime = atmosphere.bake((0, 0, -1), (2, 1, 0.5), edge=4)
    assert daytime == (1, 0.5, 0.25) and nighttime == (0, 0, 0)
    assert len(faces) == 6
    assert all(face.shape == (4, 4, 4) and face.dtype == np.uint8 for face in faces)
