"""Bake a ground-level sky from Q2RTX's precomputed_sky.glsl lookup tables."""

import math
import struct
import time
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from q2data.errors import FormatError
from quake2.client.renderer.vulkan.sky import cube_lookup, sky_rays, sun_disc_texels
from quake2.client.renderer.vulkan.sky_layers import (
    CloudSettings,
    SkyLayers,
    march_clouds,
    overlay,
)

GROUND_RADIUS = 6360.0
CAMERA_RADIUS = GROUND_RADIUS + 0.1
FACE_EDGE = 128
DEFAULT_CLOUDS = CloudSettings()
# where physical_sky.comp's sun disc starts fading (sun_disc_texels)
SUN_EDGE_OFFSET = 0.875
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


def animate_sun(azimuth: float, elevation: float, elapsed: float,
                speed: float) -> tuple[float, float]:
    """Q2RTX's sun_animate: the manual sun's azimuth and elevation (degrees)
    after elapsed seconds. At speed 1 the sun climbs a degree every 3.6
    seconds and swings round once in a day; past the zenith it comes down
    on the other side, its azimuth turned half round."""
    milliseconds = elapsed * 1000.0 * speed
    # C's fmod, which keeps the dividend's sign, as Q2RTX's
    azimuth = math.fmod(azimuth + milliseconds / (24.0 * 60.0 * 60.0), 360.0)
    climbed = math.fmod(elevation + milliseconds / (60.0 * 60.0), 360.0)
    if climbed > 270.0:
        elevation = -(360.0 - climbed)
    elif climbed > 180.0:
        elevation = -(climbed - 180.0)
        azimuth = math.fmod(azimuth + 180.0, 360.0)
    elif climbed > 90.0:
        elevation = 180.0 - climbed
        azimuth = math.fmod(azimuth + 180.0, 360.0)
    else:
        elevation = climbed
    return azimuth, max(-90.0, min(90.0, elevation))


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


def _linear(
    table: np.ndarray, x: np.ndarray, y: np.ndarray, z: float | np.ndarray = 0.0
) -> np.ndarray:
    """Sample texel-center coordinates as a clamped, linear Vulkan sampler."""
    depth, height, width, _ = table.shape
    x = np.clip(x, 0, width - 1)
    y = np.clip(y, 0, height - 1)
    z = np.clip(np.broadcast_to(np.asarray(z, dtype=np.float64), np.shape(x)), 0, depth - 1)
    x0, y0, z0 = x.astype(np.intp), y.astype(np.intp), z.astype(np.intp)
    x1, y1 = np.minimum(x0 + 1, width - 1), np.minimum(y0 + 1, height - 1)
    z1 = np.minimum(z0 + 1, depth - 1)
    fx, fy, fz = (x - x0)[..., None], (y - y0)[..., None], (z - z0)[..., None]

    def slice_at(layer: np.ndarray) -> np.ndarray:
        top = table[layer, y0, x0] * (1 - fx) + table[layer, y0, x1] * fx
        bottom = table[layer, y1, x0] * (1 - fx) + table[layer, y1, x1] * fx
        return np.asarray(top * (1 - fy) + bottom * fy)

    first = slice_at(z0)
    if depth == 1:
        return first
    return np.asarray(first + (slice_at(z1) - first) * fz)


def _top_distance(radius: float, cosine: np.ndarray, top: float) -> np.ndarray:
    return np.sqrt(np.maximum(0.0, top**2 - radius**2 * (1 - cosine**2))) - radius * cosine


def _rgbe(linear: np.ndarray) -> np.ndarray:
    """Preserve bright highlights and dim twilight in one four-byte atlas texel."""
    _, exponent = np.frexp(np.max(linear, axis=-1))
    exponent = np.clip(exponent, -127, 127)
    rgb = np.clip(np.rint(np.ldexp(linear, 8 - exponent[..., None])), 0, 255)
    return np.concatenate((rgb.astype(np.uint8), (exponent + 128)[..., None].astype(np.uint8)),
                          axis=-1)


def encode_sky(radiance: np.ndarray) -> tuple[np.ndarray, ...]:
    """A sky cube's linear radiance (6, edge, edge, 3) as the faces the
    tracer takes, RGBE bytes."""
    return tuple(_rgbe(np.maximum(radiance, 0.0)))


def sky_luminance(faces: tuple[np.ndarray, ...]) -> float:
    """The mean luminance of a baked sky's texels, as Q2RTX's sky colour
    (sky_buffer_resolve.comp) averages a grid of them."""
    total = 0.0
    count = 0
    for face in faces:
        texels = face.reshape(-1, 4).astype(np.float64)
        radiance = texels[:, :3] * np.exp2(texels[:, 3:] - 136)
        total += float((radiance @ np.array([0.2126, 0.7152, 0.0722])).sum())
        count += len(texels)
    return total / max(count, 1)


@dataclass(slots=True)
class Atmosphere:
    planet: Planet
    inscatter: np.ndarray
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

    # Q2RTX's precomputed_sky.glsl, for points anywhere in the atmosphere:
    # arrays of radii r, view cosines mu (to the zenith), sun cosines mu_s
    # and view-sun cosines nu, as Bruneton's precomputed scattering names
    # them. The bake below is the ground-level case.

    @property
    def _horizontal(self) -> float:
        """The distance to the top of the atmosphere along the ground."""
        return math.sqrt(self.planet.top_radius**2 - GROUND_RADIUS**2)

    @property
    def _normalization(self) -> np.ndarray:
        """SKY_IRRADIANCE_TO_RADIANCE over the star's irradiance in luminance."""
        return 0.5 / (math.pi * np.asarray(self.planet.irradiance) * SPECTRAL_RATIO)

    def transmittance_to_top(self, r: np.ndarray, mu: np.ndarray) -> np.ndarray:
        """GetTransmittanceToTopAtmosphereBoundary."""
        top = self.planet.top_radius
        horizontal = self._horizontal
        to_horizon = np.sqrt(np.maximum(0.0, r * r - GROUND_RADIUS**2))
        to_top = np.maximum(
            0.0, -r * mu + np.sqrt(np.maximum(0.0, r * r * (mu * mu - 1) + top * top)))
        above = top - r
        u = (to_top - above) / (to_horizon + horizontal - above)
        v = to_horizon / horizontal
        return _linear(self.transmittance, u * 255, v * 63)[..., :3]

    def transmittance_along(
        self, r: np.ndarray, mu: np.ndarray, distance: np.ndarray, ground: np.ndarray
    ) -> np.ndarray:
        """GetTransmittance: from (r, mu) to a point distance along the ray,
        as the ratio of the two transmittances to the top (reversed where
        the ray meets the ground)."""
        end_r = np.clip(np.sqrt(distance * distance + 2 * r * mu * distance + r * r),
                        GROUND_RADIUS, self.planet.top_radius)
        end_mu = np.clip((r * mu + distance) / end_r, -1.0, 1.0)
        g = ground[..., None]
        numerator = np.where(g, self.transmittance_to_top(end_r, -end_mu),
                             self.transmittance_to_top(r, mu))
        denominator = np.where(g, self.transmittance_to_top(r, -mu),
                               self.transmittance_to_top(end_r, end_mu))
        ratio = np.divide(numerator, denominator, out=np.ones_like(numerator),
                          where=denominator > 0)
        return np.minimum(ratio, 1.0)

    def scattering(
        self, r: np.ndarray, mu: np.ndarray, mu_s: np.ndarray, nu: np.ndarray,
        ground: np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray]:
        """Sample4D: the Rayleigh and single Mie scattering of the 4D table
        (GetScatteringUVWZ's parameterization, as texel coordinates)."""
        top = self.planet.top_radius
        horizontal = self._horizontal
        to_horizon = np.sqrt(np.maximum(0.0, r * r - GROUND_RADIUS**2))
        discriminant = -r * r * (1 - mu * mu) + GROUND_RADIUS**2
        to_ground = -r * mu - np.sqrt(np.maximum(0.0, discriminant))
        near = r - GROUND_RADIUS
        span = to_horizon - near
        ground_fraction = np.divide(to_ground - near, span, out=np.zeros_like(r),
                                    where=span != 0)
        to_top = -r * mu + np.sqrt(np.maximum(0.0, discriminant + horizontal**2))
        sky_fraction = (to_top - (top - r)) / (to_horizon + horizontal - (top - r))
        # the table's lower half holds the rays that meet the ground
        y = np.where(ground, 63 - 63 * ground_fraction, 64 + 63 * sky_fraction)
        z = 31 * to_horizon / horizontal
        height = top - GROUND_RADIUS
        sun_distance = np.maximum(0.0, -GROUND_RADIUS * mu_s + np.sqrt(
            np.maximum(0.0, GROUND_RADIUS**2 * (mu_s * mu_s - 1) + top * top)))
        a = (sun_distance - height) / (horizontal - height)
        stretch = 0.41582 * GROUND_RADIUS / (horizontal - height)
        sun_x = 31 * np.maximum(1 - a / stretch, 0.0) / (1 + a)
        angle = 3.5 * (nu + 1)
        slab = np.floor(angle)
        low = _linear(self.inscatter, 32 * slab + sun_x, y, z)
        high = _linear(self.inscatter, 32 * (slab + 1) + sun_x, y, z)
        combined = low + (high - low) * (angle - slab)[..., None]
        rayleigh = np.asarray(self.planet.rayleigh)
        # GetMieFromVec4, with Q2RTX's grey Mie scattering
        ratio = np.divide(combined[..., 3:4], combined[..., :1],
                          out=np.zeros_like(combined[..., :1]), where=combined[..., :1] != 0)
        return combined[..., :3], combined[..., :3] * ratio * rayleigh[0] / rayleigh

    def _phases(self, nu: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        g = self.planet.mie_g
        molecular = 3 / (16 * math.pi) * (1 + nu * nu)
        aerosol = (3 / (8 * math.pi) * (1 - g * g) / (2 + g * g) * (1 + nu * nu)
                   / (1 + g * g - 2 * g * nu) ** 1.5)
        return molecular[..., None], aerosol[..., None]

    def _ground(self, r: np.ndarray, mu: np.ndarray) -> np.ndarray:
        """RayIntersectsGround."""
        return np.asarray((mu < 0) & (r * r * (mu * mu - 1) + GROUND_RADIUS**2 >= 0))

    def sky_radiance(
        self, camera: np.ndarray, view: np.ndarray, sun: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """GetSkyRadiance from points inside the atmosphere: the sky's
        radiance along view, and the transmittance to the top (none for a
        ray that meets the ground)."""
        r = np.linalg.norm(camera, axis=-1)
        mu = np.einsum("...i,...i", camera, view) / r
        mu_s = camera @ sun / r
        nu = view @ sun
        ground = self._ground(r, mu)
        transmittance = np.where(ground[..., None], 0.0, self.transmittance_to_top(r, mu))
        rayleigh, mie = self.scattering(r, mu, mu_s, nu, ground)
        molecular, aerosol = self._phases(nu)
        radiance = (rayleigh * molecular + mie * aerosol) * self._normalization
        return radiance, transmittance

    def sky_radiance_to_point(
        self, camera: np.ndarray, point: np.ndarray, sun: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """GetSkyRadianceToPoint: the light scattered in between a camera and
        a point, and the transmittance between them. As Q2RTX, the view ray
        is bent away from the sun (CorrectViewRay) and, near the horizon,
        blended between two fixed angles to hide the table's seam."""
        view = point - camera
        distance = np.linalg.norm(view, axis=-1)
        view = view / np.maximum(distance, 1e-12)[..., None]
        if sun[2] != 1:
            axis = np.array([sun[0], sun[1], 0.0]) / math.hypot(sun[0], sun[1])
            ortho = np.array([axis[1], -axis[0], 0.0])
            along = (view @ axis) * 0.75 - 0.25
            view = (along[..., None] * axis + (view @ ortho)[..., None] * ortho
                    + view[..., 2:3] * np.array([0.0, 0.0, 1.0]))
        r = np.linalg.norm(camera, axis=-1)
        mu = np.einsum("...i,...i", camera, view) / r
        mu_s = camera @ sun / r
        nu = view @ sun

        def between(cosine: np.ndarray) -> tuple[np.ndarray, ...]:
            ground = self._ground(r, cosine)
            transmittance = self.transmittance_along(r, cosine, distance, ground)
            rayleigh, mie = self.scattering(r, cosine, mu_s, nu, ground)
            end_r = np.clip(np.sqrt(distance**2 + 2 * r * cosine * distance + r * r),
                            GROUND_RADIUS, self.planet.top_radius)
            end_mu = (r * cosine + distance) / end_r
            end_mu_s = (r * mu_s + distance * nu) / end_r
            far_rayleigh, far_mie = self.scattering(end_r, end_mu, end_mu_s, nu, ground)
            return transmittance, rayleigh, mie, far_rayleigh, far_mie

        exact = between(mu)
        upper, lower = 0.02, -0.06
        seam = (mu <= upper) & (mu >= lower)
        if np.any(seam):
            above = between(np.full_like(mu, upper))
            below = between(np.full_like(mu, lower))
            blend = ((upper - mu) / (upper - lower))[..., None]
            exact = tuple(np.where(seam[..., None], a + (b - a) * blend, e)
                          for e, a, b in zip(exact, above, below, strict=True))
        transmittance, rayleigh, mie, far_rayleigh, far_mie = exact
        rayleigh = rayleigh - transmittance * far_rayleigh
        mie = mie - transmittance * far_mie
        # Bruneton's hack against artefacts with the sun below the horizon
        t = np.clip(mu_s / 0.01, 0.0, 1.0)
        mie = mie * (t * t * (3 - 2 * t))[..., None]
        molecular, aerosol = self._phases(nu)
        return (rayleigh * molecular + mie * aerosol) * self._normalization, transmittance

    def sky_irradiance(self, point: np.ndarray, sun: np.ndarray) -> np.ndarray:
        """GetSkyIrradiance: the sky's light on a point, in radiance units."""
        r = np.linalg.norm(point, axis=-1)
        mu_s = point @ sun / r
        height = self.planet.top_radius - GROUND_RADIUS
        irradiance = _linear(self.irradiance, 63 * (mu_s * 0.5 + 0.5),
                             15 * (r - GROUND_RADIUS) / height)[..., :3]
        return np.asarray(irradiance * self._normalization)

    def bake(
        self, direction: tuple[float, float, float], color: tuple[float, float, float],
        edge: int = FACE_EDGE, layers: SkyLayers | None = None,
        clouds: CloudSettings = DEFAULT_CLOUDS, diameter: float = 1.0,
    ) -> tuple[tuple[np.ndarray, ...], tuple[float, float, float]]:
        """Bake sky radiance and return the sun's light, as Q2RTX's sun
        colour adds it up over the sun's disc (sun_light). With layers, the
        clouds and the terrain are drawn as Q2RTX's physical sky does;
        without, the ground is the planet's flat colour. diameter is the
        sun's angular diameter in degrees."""
        planet = self.planet
        rays = sky_rays(edge)
        zenith = direction[2]
        radiance, ground = self._sky_radiance(rays, direction)
        if layers is None:
            atmosphere_height = planet.top_radius - GROUND_RADIUS
            normalization = 0.5 / (math.pi * np.asarray(planet.irradiance) * SPECTRAL_RATIO)
            ambient = _linear(self.irradiance, np.asarray(31.5 * (zenith + 1)), np.asarray(
                15 * (CAMERA_RADIUS - GROUND_RADIUS) / atmosphere_height,
            ))[:3] * normalization
            ground_light = ambient + max(0.0, zenith) * self._sun_transmittance(zenith)
            radiance[ground] += np.asarray(planet.ground) * ground_light / math.pi
        else:
            overlay(self, layers, clouds, rays, radiance, np.asarray(direction))
        irradiance = self.sun_light(direction, diameter, layers, clouds, edge) * np.asarray(color)
        return encode_sky(radiance * color), (
            float(irradiance[0]), float(irradiance[1]), float(irradiance[2]),
        )

    def _sky_radiance(
        self, rays: np.ndarray, direction: tuple[float, float, float] | np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray]:
        """The air's radiance along each ray (Q2RTX's GetSkyRadiance), and
        which rays see the ground."""
        planet = self.planet
        view = rays[..., 2]
        zenith = direction[2]
        sun_view = np.clip(rays @ np.asarray(direction), -1, 1)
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
        low = _linear(self.inscatter, 32 * slab + sun_x, table_y, table_z)
        high = _linear(self.inscatter, 32 * (slab + 1) + sun_x, table_y, table_z)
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
        radiance = combined[..., :3] * molecular[..., None] + mie * aerosol[..., None]
        return radiance * normalization, ground

    def _sun_transmittance(self, zenith: float) -> np.ndarray:
        """The air's transmittance towards the sun, zero once it has set."""
        planet = self.planet
        horizontal = math.sqrt(planet.top_radius**2 - GROUND_RADIUS**2)
        horizon = math.sqrt(CAMERA_RADIUS**2 - GROUND_RADIUS**2)
        min_top = planet.top_radius - CAMERA_RADIUS
        light_distance = _top_distance(CAMERA_RADIUS, np.asarray(zenith), planet.top_radius)
        direct_x = 255 * (light_distance - min_top) / (horizon + horizontal - min_top)
        direct = _linear(self.transmittance, np.asarray(direct_x),
                         np.asarray(63 * horizon / horizontal))[:3]
        return np.asarray(direct) if zenith > -horizon / CAMERA_RADIUS else np.zeros(3)

    def sun_light(
        self, direction: tuple[float, float, float], diameter: float,
        layers: SkyLayers | None = None, clouds: CloudSettings = DEFAULT_CLOUDS,
        edge: int = FACE_EDGE,
    ) -> np.ndarray:
        """Q2RTX's sun colour, before the sun's own colour: physical_sky.comp
        adds up, over the texels of its sky cube that its sun disc reaches,
        their radiance (the air's and the disc's, with the clouds over them)
        times its estimate of their solid angle (sun_disc_texels), and
        sky_buffer_resolve.comp takes that as the sun's light. Texels the
        terrain covers (in the bake's cube, edge texels a side) don't count.
        diameter is in degrees, which Q2RTX holds between 1 and 10."""
        sun = np.asarray(direction, dtype=np.float64)
        transmittance = self._sun_transmittance(float(sun[2]))
        if not transmittance.any():
            return np.zeros(3)
        half_angle = math.radians(max(1.0, min(10.0, diameter))) / 2
        rays, weight, solid_angle = sun_disc_texels(sun, half_angle, SUN_EDGE_OFFSET)
        disc = 2 * math.pi * (1 - math.cos(half_angle))
        radiance, _ = self._sky_radiance(rays, sun)
        radiance += transmittance * (weight / disc)[:, None]
        if layers is not None:
            if clouds.draw:
                cloudy = np.flatnonzero(rays[:, 2] > -0.02)
                colour, clear = march_clouds(self, layers.clouds, rays[cloudy], sun, clouds)
                radiance[cloudy] = (colour * (1 - clear[:, None])
                                    + radiance[cloudy] * clear[:, None])
            terrain = layers.terrain(edge)
            # the terrain cubes are looked up with y and z swapped, as Q2RTX does
            open_sky = terrain.coverage[cube_lookup(edge, rays[:, [0, 2, 1]])] <= 0
            radiance, solid_angle = radiance[open_sky], solid_angle[open_sky]
        return np.asarray((radiance * solid_angle[:, None]).sum(axis=0))
