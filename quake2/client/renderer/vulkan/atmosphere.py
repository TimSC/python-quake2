"""Bake a ground-level sky from Q2RTX's precomputed_sky.glsl lookup tables."""

import math
import struct
import time
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from q2data.errors import FormatError
from quake2.client.renderer.warp import ST_TO_VEC

GROUND_RADIUS = 6360.0
CAMERA_RADIUS = GROUND_RADIUS + 0.1
FACE_EDGE = 128
# Photometric conversion used by the precomputed Q2RTX tables.
SPECTRAL_RATIO = (0.98242786222 / 0.683, 0.69954398112 / 0.683, 0.66475012354 / 0.683)


@dataclass(frozen=True, slots=True)
class Planet:
    name: str
    top_radius: float
    irradiance: tuple[float, float, float]
    rayleigh: tuple[float, float, float]
    mie_g: float
    sun_color: tuple[float, float, float]
    ground: tuple[float, float, float]
    # The preset's angular diameter of the sun in degrees; UpdatePhysicalSkyCVars sets
    # sun_angle to it, and Q2RTX clamps it to 1..10 degrees.
    angular_diameter: float


PLANETS = (
    Planet("earth", 6420.0, (1.474, 1.8504, 1.9120), (0.00580234, 0.01355776, 0.0331),
           0.8, (1.45, 1.29, 1.27), (0.3, 0.15, 0.14), 1.0),
    Planet("stroggos", 6520.0, (2.474, 1.8504, 1.0120), (0.02709832, 0.04142236, 0.06472243),
           0.9, (0.315, 0.137, 0.033), (0.133, 0.101, 0.047), 5.0),
)


# Q2RTX's sun presets (the SUN_PRESET_* enum in physical_sky.c). sun_preset picks one;
# CURRENT_TIME and FAST_TIME take the sun's direction from the clock, the fixed ones from
# the table below. 0 keeps the map's sky box and the manually entered sun_elevation and
# sun_azimuth.
SUN_PRESET_NONE = 0
SUN_PRESET_CURRENT_TIME = 1
SUN_PRESET_FAST_TIME = 2
SUN_PRESET_NIGHT = 3
SUN_PRESET_DAWN = 4
SUN_PRESET_MORNING = 5
SUN_PRESET_NOON = 6
SUN_PRESET_EVENING = 7
SUN_PRESET_DUSK = 8

# The fixed presets' direction as (azimuth, elevation) in degrees, the values of Q2RTX's
# switch in vkpt_physical_sky_update. Azimuth is compass degrees east of north, as
# sun_azimuth; elevation is above the horizon. The table gives each preset its own
# direction without consulting the clock.
SUN_PRESET_AZIMUTH_ELEVATION = {
    SUN_PRESET_NIGHT: (0.0, -90.0),
    SUN_PRESET_DAWN: (0.0, -3.0),
    SUN_PRESET_MORNING: (-15.0, 25.0),
    SUN_PRESET_NOON: (-75.0, 80.0),
    SUN_PRESET_EVENING: (190.0, 15.0),
    SUN_PRESET_DUSK: (205.0, -6.0),
}


def direction_to_sun(day_of_year: float, time_of_day: float, latitude: float) -> tuple[float,
                                                                                       float,
                                                                                       float]:
    """The sun's direction for a day of the year and an hour, in the sky box's frame (+z up).

    Q2RTX's CalculateDirectionToSun: the sun sits at zenith at local noon, tipped by the
    axial tilt's seasonal term, and swings around the earth's axis through the day. The
    result is unit length.
    """
    # Elevation at local noon in degrees, then to radians: the latitude's noon sun tipped
    # by the axial tilt's seasonal term from the spring equinox (day 79).
    altitude_at_noon = math.radians(
        90.0 - latitude + 23.439 * math.sin((day_of_year - 79.0) / 365.25 * 2.0 * math.pi))
    altitude_of_earth_axis = math.radians(180.0 - latitude)
    # X north, Y zenith, Z east.
    noon = (math.cos(altitude_at_noon), math.sin(altitude_at_noon), 0.0)
    axis = (math.cos(altitude_of_earth_axis), math.sin(altitude_of_earth_axis), 0.0)
    angle_from_noon = (time_of_day - 12.0) / 24.0 * 2.0 * math.pi
    # Rotating the noon vector about the earth's axis by the hour angle, as a quaternion
    # (Q2RTX's rotationQuat and its inverse). At noon the angle is 0 and the sun stays at
    # zenith.
    half_angle = -0.5 * angle_from_noon
    sin_half, cos_half = math.sin(half_angle), math.cos(half_angle)
    rotation = (cos_half, axis[0] * sin_half, axis[1] * sin_half, axis[2] * sin_half)
    # A unit quaternion's inverse is its conjugate; Q2RTX divides by the (unit) length.
    length_squared = sum(c * c for c in rotation)
    inverse = tuple(c / length_squared
                    for c in (rotation[0], -rotation[1], -rotation[2], -rotation[3]))
    sun = _quat_mult(inverse, (0.0, *noon))
    sun = _quat_mult(sun, rotation)
    length = math.sqrt(sum(c * c for c in sun))
    sun = tuple(c / length for c in sun)
    # Q2RTX hands the rotated vector's components over as (x, z, y); that puts zenith on
    # +z, the frame the sky box and SunLight use.
    return sun[1], sun[3], sun[2]


def _quat_mult(a: tuple[float, float, float, float],
               b: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    """The Hamilton product, as Q2RTX's quatMult."""
    return (
        a[0] * b[0] - a[1] * b[1] - a[2] * b[2] - a[3] * b[3],
        a[0] * b[1] + a[1] * b[0] + a[2] * b[3] - a[3] * b[2],
        a[0] * b[2] + a[2] * b[0] + a[3] * b[1] - a[1] * b[3],
        a[0] * b[3] + a[3] * b[0] + a[1] * b[2] - a[2] * b[1],
    )


def preset_sun_direction(preset: int, latitude: float, azimuth: float, elevation: float,
                         latched_time: float) -> tuple[float, float]:
    """The sun's direction as (azimuth, elevation) in degrees, for a sun_preset.

    Q2RTX's active_sun_preset and CalculateDirectionToSun: the clock presets read the
    time latched when the map loaded, the fixed ones the table above, and 0 the manually
    entered azimuth and elevation. (Q2RTX also runs the current-time preset as fast time
    in a multiplayer game; the renderer has no read-only way to see the game's
    maxclients, so that rule is left out.)
    """
    if preset in (SUN_PRESET_CURRENT_TIME, SUN_PRESET_FAST_TIME):
        fast_time = preset == SUN_PRESET_FAST_TIME
        # Q2RTX reads the time latched when the map loaded: UTC for fast time, the local
        # time otherwise.
        now = time.gmtime(latched_time) if fast_time else time.localtime(latched_time)
        # Python's tm_yday counts from 1, Q2RTX's C tm_yday from 0, so subtract one to
        # land on the same day of the year its equinox constant expects.
        day_of_year = float(now.tm_yday - 1)
        # Q2RTX's time of day is the hour and minute; fast time runs a day twelve times
        # as fast, and the local time drops an hour in DST.
        time_of_day = now.tm_hour + now.tm_min / 60.0
        if fast_time:
            time_of_day *= 12.0
        elif now.tm_isdst:
            time_of_day -= 1.0
        x, y, z = direction_to_sun(day_of_year, time_of_day, latitude)
        return math.degrees(math.atan2(y, x)), math.degrees(math.asin(max(-1.0, min(1.0, z))))
    if preset in SUN_PRESET_AZIMUTH_ELEVATION:
        return SUN_PRESET_AZIMUTH_ELEVATION[preset]
    return azimuth, elevation


def read_lut(data: bytes, shape: tuple[int, int, int]) -> np.ndarray:
    """Read the pack's single-level DX10 RGBA32F tables, including volume slices."""
    depth, height, width = shape
    if len(data) < 148 or data[:4] != b"DDS " or data[84:88] != b"DX10":
        raise FormatError("Atmosphere lookup table has no DX10 DDS header")
    header_size, _, stored_height, stored_width, _, stored_depth, mipmaps = (
        struct.unpack_from("<7I", data, 4)
    )
    format_code, _, _, layers = struct.unpack_from("<4I", data, 128)
    if (header_size != 124 or format_code != 2 or layers != 1 or mipmaps > 1
            or (max(1, stored_depth), stored_height, stored_width) != shape
            or len(data) != 148 + depth * height * width * 16):
        raise FormatError("Atmosphere lookup table has an unexpected shape or pixel format")
    table = np.frombuffer(data, dtype="<f4", offset=148).reshape(depth, height, width, 4)
    if not np.isfinite(table).all():
        raise FormatError("Atmosphere lookup table contains non-finite values")
    return table


def _linear(table: np.ndarray, x: np.ndarray, y: np.ndarray, z: float = 0.0) -> np.ndarray:
    """Sample texel-center coordinates as a clamped, linear Vulkan sampler."""
    depth, height, width, _ = table.shape
    x = np.clip(x, 0, width - 1)
    y = np.clip(y, 0, height - 1)
    z = max(0.0, min(depth - 1, z))
    x0, y0, z0 = x.astype(np.intp), y.astype(np.intp), int(z)
    x1, y1 = np.minimum(x0 + 1, width - 1), np.minimum(y0 + 1, height - 1)
    z1 = min(z0 + 1, depth - 1)
    fx, fy = (x - x0)[..., None], (y - y0)[..., None]

    def slice_at(layer: int) -> np.ndarray:
        top = table[layer, y0, x0] * (1 - fx) + table[layer, y0, x1] * fx
        bottom = table[layer, y1, x0] * (1 - fx) + table[layer, y1, x1] * fx
        return np.asarray(top * (1 - fy) + bottom * fy)

    first = slice_at(z0)
    return np.asarray(first + (slice_at(z1) - first) * (z - z0)) if z != z0 else first


def _top_distance(radius: float, cosine: np.ndarray, top: float) -> np.ndarray:
    return np.sqrt(np.maximum(0.0, top**2 - radius**2 * (1 - cosine**2))) - radius * cosine


def _rays(edge: int) -> np.ndarray:
    coords = (np.arange(edge, dtype=np.float64) + 0.5) * (2 / edge) - 1
    s, t = np.meshgrid(coords, -coords)
    components = (s, t, np.ones_like(s))
    faces = np.array([
        np.stack([np.sign(axis) * components[abs(axis) - 1] for axis in axes], axis=-1)
        for axes in ST_TO_VEC
    ])
    return np.asarray(faces / np.linalg.norm(faces, axis=-1, keepdims=True))


def _rgbe(linear: np.ndarray) -> np.ndarray:
    """Preserve bright highlights and dim twilight in one four-byte atlas texel."""
    _, exponent = np.frexp(np.max(linear, axis=-1))
    exponent = np.clip(exponent, -127, 127)
    rgb = np.clip(np.rint(np.ldexp(linear, 8 - exponent[..., None])), 0, 255)
    return np.concatenate((rgb.astype(np.uint8), (exponent + 128)[..., None].astype(np.uint8)),
                          axis=-1)


@dataclass(slots=True)
class Atmosphere:
    planet: Planet
    scattering: np.ndarray
    transmittance: np.ndarray
    irradiance: np.ndarray

    @classmethod
    def load(cls, read: Callable[[str], bytes], planet: Planet) -> "Atmosphere":
        suffix = f"_{planet.name}.dds"
        return cls(
            planet,
            read_lut(read("env/inscatter" + suffix), (32, 128, 256)),
            read_lut(read("env/transmittance" + suffix), (1, 64, 256)),
            read_lut(read("env/irradiance" + suffix), (1, 16, 64)),
        )

    def bake(
        self, direction: tuple[float, float, float], color: tuple[float, float, float],
        edge: int = FACE_EDGE,
    ) -> tuple[tuple[np.ndarray, ...], tuple[float, float, float]]:
        """Bake sky radiance and return the matching attenuated solar irradiance."""
        planet = self.planet
        rays = _rays(edge)
        view = rays[..., 2]
        zenith = direction[2]
        sun_view = np.clip(rays @ direction, -1, 1)
        horizontal = math.sqrt(planet.top_radius**2 - GROUND_RADIUS**2)
        horizon = math.sqrt(CAMERA_RADIUS**2 - GROUND_RADIUS**2)
        min_top = planet.top_radius - CAMERA_RADIUS
        to_top = _top_distance(CAMERA_RADIUS, view, planet.top_radius)
        discriminant = (CAMERA_RADIUS * view)**2 - horizon**2
        ground = (view < 0) & (discriminant >= 0)
        to_ground = -CAMERA_RADIUS * view - np.sqrt(np.maximum(0.0, discriminant))
        ground_fraction = (to_ground - (CAMERA_RADIUS - GROUND_RADIUS)) / (
            horizon - (CAMERA_RADIUS - GROUND_RADIUS)
        )
        sky_fraction = (to_top - min_top) / (horizon + horizontal - min_top)
        # The lower and upper halves of the Y axis separately parameterize ground and sky rays.
        table_y = np.where(ground, 63 - 63 * ground_fraction, 64 + 63 * sky_fraction)
        table_z = 31 * horizon / horizontal
        atmosphere_height = planet.top_radius - GROUND_RADIUS
        sun_distance = float(_top_distance(GROUND_RADIUS, np.asarray(zenith), planet.top_radius))
        a = (sun_distance - atmosphere_height) / (horizontal - atmosphere_height)
        stretch = 0.41582 * GROUND_RADIUS / (horizontal - atmosphere_height)
        sun_x = 31 * max(0.0, 1 - a / stretch) / (1 + a)
        angle = 3.5 * (sun_view + 1)
        slab = np.floor(angle)
        low = _linear(self.scattering, 32 * slab + sun_x, table_y, table_z)
        high = _linear(self.scattering, 32 * (slab + 1) + sun_x, table_y, table_z)
        combined = low + (high - low) * (angle - slab)[..., None]

        rayleigh = np.asarray(planet.rayleigh)
        mie_ratio = combined[..., 3:4] / np.maximum(combined[..., :1], 1e-12)
        mie = combined[..., :3] * mie_ratio * rayleigh[0] / rayleigh
        phase = 1 + sun_view**2
        molecular = (3 / (16 * math.pi)) * phase
        g = planet.mie_g
        aerosol = 3 / (8 * math.pi) * ((1 - g*g) / (2 + g*g)) * phase / (
            1 + g*g - 2*g*sun_view
        )**1.5
        normalization = 0.5 / (math.pi * np.asarray(planet.irradiance) * SPECTRAL_RATIO)
        radiance = (combined[..., :3] * molecular[..., None] + mie * aerosol[..., None])
        radiance *= normalization

        light_distance = _top_distance(CAMERA_RADIUS, np.asarray(zenith), planet.top_radius)
        direct_x = 255 * (light_distance - min_top) / (horizon + horizontal - min_top)
        direct = _linear(self.transmittance, np.asarray(direct_x),
                         np.asarray(63 * horizon / horizontal))[:3]
        direct = direct if zenith > -horizon / CAMERA_RADIUS else np.zeros(3)
        ambient = _linear(self.irradiance, np.asarray(31.5 * (zenith + 1)), np.asarray(
            15 * (CAMERA_RADIUS - GROUND_RADIUS) / atmosphere_height,
        ))[:3] * normalization
        ground_light = ambient + max(0.0, zenith) * direct
        radiance[ground] += np.asarray(planet.ground) * ground_light / math.pi
        irradiance = direct * color
        return tuple(_rgbe(np.maximum(radiance * color, 0.0))), (
            float(irradiance[0]), float(irradiance[1]), float(irradiance[2]),
        )
