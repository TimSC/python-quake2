import math
import struct

import numpy as np
import pytest

from q2data.errors import FormatError
from quake2.client.renderer.vulkan.sky import sky_rays
from quake2.client.renderer.vulkan.atmosphere import (
    PLANETS,
    SUN_PRESET_AZIMUTH_ELEVATION,
    SUN_PRESET_DAWN,
    SUN_PRESET_DUSK,
    SUN_PRESET_EVENING,
    SUN_PRESET_FAST_TIME,
    SUN_PRESET_MORNING,
    SUN_PRESET_NIGHT,
    SUN_PRESET_NONE,
    SUN_PRESET_NOON,
    Atmosphere,
    _linear,
    _rgbe,
    direction_to_sun,
    preset_sun_direction,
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
        sky_rays(1)[:, 0, 0], [[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0],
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
    assert nighttime == (0, 0, 0)
    # Q2RTX's sun colour: the sky's light over the disc's texels, and the
    # disc's own, the transmittance (0.5) by its soft edge's share
    assert daytime == pytest.approx(tuple(atmosphere.sun_light((0, 0, 1), 1.0) * (2, 1, 0.5)))
    assert len(faces) == 6
    assert all(face.shape == (4, 4, 4) and face.dtype == np.uint8 for face in faces)


def test_q2rtxs_sun_is_its_transmittance_by_the_soft_edged_discs_share() -> None:
    # No air glow: the sun's light is the disc's alone. Q2RTX's one degree
    # Earth sun fades out past its edge (physical_sky.comp's offset 0.875),
    # which leaves 0.88 of the transmittance at a face's middle (overhead).
    atmosphere = Atmosphere(
        PLANETS[0],
        np.zeros((32, 128, 256, 4), dtype=np.float32),
        np.broadcast_to(np.float32(0.5), (1, 64, 256, 4)),
        np.broadcast_to(np.float32(0.1), (1, 16, 64, 4)),
    )
    np.testing.assert_allclose(atmosphere.sun_light((0, 0, 1), 1.0), 0.5 * 0.88, rtol=0.02)
    # below the horizon nothing is added up
    np.testing.assert_array_equal(atmosphere.sun_light((0, 0, -1), 1.0), 0.0)


def test_direction_to_sun_puts_the_sun_overhead_at_the_equinox_noon() -> None:
    # Day 79 is the spring equinox; at local noon on the equator the sun is straight up.
    assert direction_to_sun(79.0, 12.0, 0.0) == pytest.approx((0.0, 0.0, 1.0), abs=1e-9)


def test_direction_to_sun_is_a_unit_vector_all_year_and_day() -> None:
    for day in (0.0, 79.0, 200.0, 350.0):
        for hour in (0.0, 6.0, 12.0, 18.0):
            x, y, z = direction_to_sun(day, hour, 32.9)
            assert x * x + y * y + z * z == pytest.approx(1.0, abs=1e-9)


def test_direction_to_sun_round_trips_through_azimuth_and_elevation() -> None:
    x, y, z = direction_to_sun(200.0, 9.0, 32.9)
    azimuth = math.atan2(y, x)
    elevation = math.asin(max(-1.0, min(1.0, z)))
    back = (math.cos(elevation) * math.cos(azimuth),
            math.cos(elevation) * math.sin(azimuth),
            math.sin(elevation))
    assert back == pytest.approx((x, y, z), abs=1e-9)


def test_sun_preset_table_matches_q2rtx() -> None:
    # The fixed presets' (azimuth, elevation) in degrees, from Q2RTX's switch.
    assert SUN_PRESET_AZIMUTH_ELEVATION == {
        SUN_PRESET_NIGHT: (0.0, -90.0),
        SUN_PRESET_DAWN: (0.0, -3.0),
        SUN_PRESET_MORNING: (-15.0, 25.0),
        SUN_PRESET_NOON: (-75.0, 80.0),
        SUN_PRESET_EVENING: (190.0, 15.0),
        SUN_PRESET_DUSK: (205.0, -6.0),
    }


def test_preset_sun_direction_fixed_and_manual() -> None:
    # The fixed presets take their direction from the table; preset 0 falls back to the
    # manually entered azimuth and elevation, ignoring the clock.
    for preset, expected in SUN_PRESET_AZIMUTH_ELEVATION.items():
        assert preset_sun_direction(preset, 32.9, 345.0, 45.0, 0.0) == expected
    assert preset_sun_direction(SUN_PRESET_NONE, 32.9, 345.0, 45.0, 0.0) == (345.0, 45.0)


def test_preset_sun_direction_fast_time_reads_utc() -> None:
    # Epoch 0 is 1970-01-01 00:00 UTC: day 0 at midnight. Fast time runs the day twelve
    # times as fast, so midnight stays midnight; the sun comes from that time.
    latitude = 32.9
    x, y, z = direction_to_sun(0.0, 0.0, latitude)
    expected = (math.degrees(math.atan2(y, x)),
                math.degrees(math.asin(max(-1.0, min(1.0, z)))))
    assert preset_sun_direction(SUN_PRESET_FAST_TIME, latitude, 345.0, 45.0, 0.0) == \
        pytest.approx(expected)


def test_the_animated_sun_climbs_and_comes_down_the_other_side() -> None:
    from quake2.client.renderer.vulkan.atmosphere import animate_sun

    assert animate_sun(10.0, 20.0, 0.0, 1.0) == (10.0, 20.0)
    # a degree of elevation every 3.6 seconds at speed 1, twice as fast at 2
    azimuth, elevation = animate_sun(10.0, 20.0, 36.0, 1.0)
    assert elevation == pytest.approx(30.0) and azimuth == pytest.approx(10.0 + 36000 / 86400)
    assert animate_sun(10.0, 20.0, 18.0, 2.0) == pytest.approx((azimuth, elevation))
    # past the zenith: coming down, the azimuth turned half round
    azimuth, elevation = animate_sun(10.0, 80.0, 72.0, 1.0)
    assert elevation == pytest.approx(80.0) and azimuth == pytest.approx(190.0 + 72000 / 86400)
    # below the horizon after half a turn
    _, elevation = animate_sun(0.0, 0.0, 3600 * 0.25, 1.0)
    assert elevation == pytest.approx(-70.0)


def test_sky_luminance_averages_the_baked_texels() -> None:
    from quake2.client.renderer.vulkan.atmosphere import encode_sky, sky_luminance

    radiance = np.zeros((6, 2, 2, 3))
    radiance[0, 0, 0] = 24.0  # one bright texel of 24
    assert sky_luminance(encode_sky(radiance)) == pytest.approx(1.0, rel=0.01)
