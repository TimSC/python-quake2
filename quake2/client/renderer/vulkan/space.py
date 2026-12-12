"""Q2RTX's view from space (``physical_sky_space``, ``physical_sky_space.comp``),
baked into the port's sky cube on the CPU.

The maps set in orbit (boss2, space) turn it on from their ``maps/*.cfg``.
Instead of an atmosphere around the viewer, the sky is the map's sky box,
dimmed, with a planet hanging in it: a sphere textured from the media pack's
``env/planet_albedo.tga`` and ``env/planet_normal.tga``, lit by the sun, with
an ocean that glints and city lights on its night side, wrapped in a thin
scattering atmosphere (O'Neil's, as GPU Gems 2 gives it).
"""

import math
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from q2data.pictures import load_picture
from quake2.client.renderer.vulkan.sky import sun_disc_texels

# The planet as physical_sky_space.comp places it: the camera one unit from
# its centre, which lies along -X of the sky's frame.
PLANET_POSITION = np.array([-1.0, 0.0, 0.0])
PLANET_OUTER_RADIUS = 0.4
PLANET_RADIUS_RATIO = 0.945
PLANET_ATMOSPHERE_BRIGHTNESS = 0.2
PLANET_ATMOSPHERE_ALPHA = 0.2
# O'Neil's scattering constants
INVERSE_WAVELENGTH = np.array([5.6020, 9.4733, 19.6438])  # [1/.650 1/.570 1/.475]^4
RAYLEIGH = 0.0025
MIE = 0.001
SUN_ENERGY = 20.0
SCALE_DEPTH = 0.25
MIE_G = -0.990
SAMPLES = 2
# How bright the sky box is behind the planet
BACKGROUND_SCALE = 0.1
# Q2RTX's environment scale in space, which replaces physical_sky_brightness's
ENVIRONMENT_SCALE = 0.3
# where physical_sky_space.comp's sun disc starts fading (sun_disc_texels)
SUN_EDGE_OFFSET = 0.5


@dataclass(slots=True)
class PlanetMaps:
    """The planet's textures, as linear floats: the albedo with its city
    lights in alpha, and the normal map with its ocean mask in alpha."""

    albedo: np.ndarray
    normal: np.ndarray

    @classmethod
    def load(cls, read: Callable[[str], bytes]) -> "PlanetMaps":
        # Q2RTX loads both as sRGB, the normal map too, so both colours are
        # brought to linear; the alpha channels stay as stored.
        return cls(*(_srgb_to_linear(load_picture(read(f"env/planet_{name}.tga")).to_rgba())
                     for name in ("albedo", "normal")))


def _srgb_to_linear(pixels: np.ndarray) -> np.ndarray:
    values = pixels.astype(np.float32) / 255
    rgb = values[..., :3]
    values[..., :3] = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    return values


def sky_box_colour(faces: tuple[np.ndarray, ...], directions: np.ndarray) -> np.ndarray:
    """The sky box's stored colour (0..1) along each direction, bilinearly
    filtered as world.comp's sky() reads it."""
    x, y, z = directions[..., 0], directions[..., 1], directions[..., 2]
    ax, ay, az = np.abs(x), np.abs(y), np.abs(z)
    face = np.where((ax >= ay) & (ax >= az), np.where(x >= 0, 0, 1),
                    np.where(ay >= az, np.where(y >= 0, 2, 3), np.where(z >= 0, 4, 5)))
    major = np.choose(face, [ax, ax, ay, ay, az, az])
    s = np.choose(face, [-y, y, x, -x, -y, -y]) / major
    t = np.choose(face, [z, z, z, z, -x, x]) / major
    colour = np.zeros(directions.shape[:-1] + (3,))
    for index, pixels in enumerate(faces):
        chosen = face == index
        if not np.any(chosen):
            continue
        height, width = pixels.shape[:2]
        u = np.clip((s[chosen] * 0.5 + 0.5) * width - 0.5, 0, width - 1)
        v = np.clip((-t[chosen] * 0.5 + 0.5) * height - 0.5, 0, height - 1)
        u0, v0 = u.astype(np.intp), v.astype(np.intp)
        u1, v1 = np.minimum(u0 + 1, width - 1), np.minimum(v0 + 1, height - 1)
        fu, fv = (u - u0)[:, None], (v - v0)[:, None]
        texels = pixels[..., :3].astype(np.float64) / 255
        top = texels[v0, u0] * (1 - fu) + texels[v0, u1] * fu
        bottom = texels[v1, u0] * (1 - fu) + texels[v1, u1] * fu
        colour[chosen] = top * (1 - fv) + bottom * fv
    return colour


def _sample(texture: np.ndarray, u: np.ndarray, v: np.ndarray) -> np.ndarray:
    """A repeating, bilinearly filtered lookup at normalized coordinates."""
    height, width = texture.shape[:2]
    x = u * width - 0.5
    y = v * height - 0.5
    x0, y0 = np.floor(x), np.floor(y)
    fx, fy = (x - x0)[:, None], (y - y0)[:, None]
    x0, y0 = x0.astype(np.intp) % width, y0.astype(np.intp) % height
    x1, y1 = (x0 + 1) % width, (y0 + 1) % height
    top = texture[y0, x0] * (1 - fx) + texture[y0, x1] * fx
    bottom = texture[y1, x0] * (1 - fx) + texture[y1, x1] * fx
    return np.asarray(top * (1 - fy) + bottom * fy)


def _ggx(view: np.ndarray, light: np.ndarray, normal: np.ndarray, roughness: float,
         f0: float) -> np.ndarray:
    """brdf.glsl's GGX_times_NdotL, for a grey F0."""
    half = light - view
    half /= np.maximum(np.linalg.norm(half, axis=-1, keepdims=True), 1e-12)
    n_dot_l = np.maximum(0.0, normal @ light)
    v_dot_h = np.maximum(0.0, -np.einsum("...i,...i", view, half))
    n_dot_v = np.maximum(0.0, -np.einsum("...i,...i", normal, view))
    n_dot_h = np.clip(np.einsum("...i,...i", normal, half), 0.0, 1.0)
    fresnel = np.clip(f0 + (1 - f0) * (1 - v_dot_h) ** 5, 0.0, 1.0)
    alpha = roughness**2
    g1 = n_dot_l / (n_dot_l + np.sqrt(alpha**2 + (1 - alpha**2) * n_dot_l**2))
    g2 = 1.0 / (n_dot_v + np.sqrt(alpha**2 + (1 - alpha**2) * n_dot_v**2))
    a = max(roughness, 0.02) ** 2
    d = a**2 / (math.pi * (n_dot_h**2 * a**2 + (1 - n_dot_h**2)) ** 2)
    return np.asarray(np.where((n_dot_l > 0) & (v_dot_h > 0), fresnel * d * g1 * g2, 0.0))


def _surface(maps: PlanetMaps, views: np.ndarray, normals: np.ndarray, sun: np.ndarray,
             sun_colour: np.ndarray) -> np.ndarray:
    """planetSurfaceColor: the planet's ground, ocean and city lights."""
    n = normals
    u = np.arctan2(n[:, 1], -n[:, 0]) / math.pi + (n[:, 1] < 0)
    v = np.arccos(np.clip(n[:, 2], -1, 1)) / math.pi
    albedo_texel = _sample(maps.albedo, u, v)
    albedo = 0.1 * albedo_texel[:, :3]
    city_lights = 0.09 * np.array([0.98, 0.85, 0.5]) * albedo_texel[:, 3:]
    normal_texel = _sample(maps.normal, u, v)
    bump = normal_texel[:, :3].copy()
    ocean = normal_texel[:, 3:]
    n_dot_l = (n @ sun)[:, None]
    up = np.array([0.0, 1.0, 0.0])
    right = np.cross(up, n)
    right /= np.maximum(np.linalg.norm(right, axis=-1, keepdims=True), 1e-12)
    bump[:, :2] *= 0.75 * np.minimum(1.0, n_dot_l + 0.2)
    normal = right * bump[:, :1] + up * bump[:, 1:2] + bump[:, 2:] * n
    albedo = albedo + (0.001 * np.array([0.0, 0.01, 0.3]) - albedo) * ocean
    normal = normal + (n - normal) * ocean
    glint = np.where(ocean[:, 0] > 0, _ggx(views, sun, normal, 0.4, 0.02), 0.0)[:, None]
    diffuse = np.maximum(0.0, normal @ sun + 0.3 * n_dot_l[:, 0])[:, None] * sun_colour * albedo
    t = np.clip((n_dot_l + 0.3) / 0.4, 0, 1)
    night = 1 - t * t * (3 - 2 * t)
    return np.asarray(diffuse + ocean * glint * sun_colour + night * city_lights)


def _scale(cosine: np.ndarray) -> np.ndarray:
    """O'Neil's fit of the optical depth along a ray at the given angle."""
    x = 1.0 - cosine
    fit = -0.00287 + x * (0.459 + x * (3.83 + x * (-6.80 + x * 3.25)))
    return np.asarray(SCALE_DEPTH * np.exp(fit))


def _intersect(origin: np.ndarray, views: np.ndarray, radius: float) -> tuple[np.ndarray, ...]:
    """physical_sky_space.comp's intersectSphere: whether each ray, going
    towards the centre, meets the sphere, and its near and far distances."""
    b = 2.0 * (views @ origin)
    c = origin @ origin - radius * radius
    determinant = b * b - 4.0 * c
    hit = (b <= 0) & (determinant >= 0)
    root = np.sqrt(np.maximum(determinant, 0.0))
    return hit, 0.5 * (-b - root), 0.5 * (-b + root)


def integrate_planet(maps: PlanetMaps, views: np.ndarray, sun: np.ndarray,
                     sun_colour: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """integratePlanet: the planet's colour along each view and how much of
    the background it covers (one on the planet, the rim's haze around)."""
    camera = -PLANET_POSITION
    outer = PLANET_OUTER_RADIUS
    inner = outer * PLANET_RADIUS_RATIO
    scale = 1.0 / (outer - inner)
    scale_over_depth = scale / SCALE_DEPTH
    extinction = INVERSE_WAVELENGTH * RAYLEIGH * 4 * math.pi + MIE * 4 * math.pi
    on_planet, planet_near, _ = _intersect(camera, views, inner)
    in_air, air_near, air_far = _intersect(camera, views, outer)
    colour = np.zeros(views.shape)
    alpha = np.zeros(len(views))

    rows = np.flatnonzero(on_planet)
    if len(rows):
        ray = views[rows]
        far, near = planet_near[rows], air_near[rows]
        ground = camera + ray * far[:, None]
        normals = ground / np.linalg.norm(ground, axis=-1, keepdims=True)
        surface = _surface(maps, ray, normals, sun, sun_colour)
        depth = math.exp((inner - outer) / SCALE_DEPTH)
        camera_scale = _scale(np.einsum("ij,ij->i", -ray, normals))
        light_scale = _scale(normals @ sun)
        camera_offset = depth * camera_scale
        temp = light_scale + camera_scale
        length = (far - near) / SAMPLES
        point = camera + ray * (near + length * 0.5)[:, None]
        front = np.zeros((len(rows), 3))
        attenuate = np.zeros((len(rows), 3))
        for _ in range(SAMPLES):
            height = np.linalg.norm(point, axis=-1)
            density = np.exp(scale_over_depth * (inner - height))
            scatter = density * temp - camera_offset
            attenuate = np.exp(-scatter[:, None] * extinction)
            front += attenuate * (density * length * scale)[:, None]
            point = point + ray * length[:, None]
        rayleigh = front * (INVERSE_WAVELENGTH * RAYLEIGH * SUN_ENERGY + MIE * SUN_ENERGY)
        haze = (rayleigh + 0.25 * attenuate) * PLANET_ATMOSPHERE_BRIGHTNESS * sun_colour
        share = (1 - np.exp((near - far) * PLANET_ATMOSPHERE_ALPHA))[:, None]
        colour[rows] = surface + (haze - surface) * share
        alpha[rows] = 1.0

    rows = np.flatnonzero(in_air & ~on_planet)
    if len(rows):
        ray = views[rows]
        near, far = air_near[rows], air_far[rows]
        start = camera + ray * near[:, None]
        start_offset = math.exp(-1.0 / SCALE_DEPTH) * _scale(
            np.einsum("ij,ij->i", ray, start) / outer)
        length = (far - near) / SAMPLES
        point = start + ray * (length * 0.5)[:, None]
        front = np.zeros((len(rows), 3))
        for _ in range(SAMPLES):
            height = np.linalg.norm(point, axis=-1)
            density = np.exp(scale_over_depth * (inner - height))
            light_angle = (point @ sun) / height
            camera_angle = np.einsum("ij,ij->i", ray, point) / height
            scatter = start_offset + density * (_scale(light_angle) - _scale(camera_angle))
            front += np.exp(-scatter[:, None] * extinction) * (density * length * scale)[:, None]
            point = point + ray * length[:, None]
        cosine = -ray @ sun
        g = MIE_G
        mie_phase = 1.5 * ((1 - g * g) / (2 + g * g)) * (1 + cosine**2) / (
            1 + g * g - 2 * g * cosine) ** 1.5
        haze = (front * INVERSE_WAVELENGTH * RAYLEIGH * SUN_ENERGY
                + front * MIE * SUN_ENERGY * mie_phase[:, None])
        colour[rows] = haze * PLANET_ATMOSPHERE_BRIGHTNESS * sun_colour
        alpha[rows] = 1 - np.exp((near - far) * PLANET_ATMOSPHERE_ALPHA)
    return colour, alpha


def bake_space(rays: np.ndarray, sun: np.ndarray, sun_colour: np.ndarray,
               sky_box: tuple[np.ndarray, ...] | None, maps: PlanetMaps,
               sun_cos_half_angle: float) -> tuple[np.ndarray, np.ndarray]:
    """The space sky's radiance for each ray (before the environment
    scale), and the sun's irradiance as physical_sky_space.comp's sun colour
    adds it up: over the texels of its sky cube that the sun disc reaches,
    their radiance (the background, the disc's, and the planet over them)
    times Q2RTX's estimate of their solid angle (sky.sun_disc_texels)."""
    radiance = _space_radiance(rays.reshape(-1, 3), sun, sun_colour, sky_box, maps)
    half_angle = math.acos(max(-1.0, min(1.0, sun_cos_half_angle)))
    texels, edge, solid_angle = sun_disc_texels(sun, half_angle, SUN_EDGE_OFFSET)
    disc = 2 * math.pi * (1 - sun_cos_half_angle)
    disc_light = sun_colour * (edge / disc)[:, None]
    seen = _space_radiance(texels, sun, sun_colour, sky_box, maps, disc_light)
    irradiance = (seen * solid_angle[:, None]).sum(axis=0)
    return radiance.reshape(rays.shape), irradiance


def _space_radiance(views: np.ndarray, sun: np.ndarray, sun_colour: np.ndarray,
                    sky_box: tuple[np.ndarray, ...] | None, maps: PlanetMaps,
                    disc_light: np.ndarray | None = None) -> np.ndarray:
    """The space sky along each view: the sky box as the background, the
    sun disc's light (only where the sun's colour is added up), and the
    planet over them."""
    if sky_box is None:
        radiance = np.zeros(views.shape)
    else:
        radiance = BACKGROUND_SCALE * sky_box_colour(sky_box, views) ** 2.2
    if disc_light is not None:
        radiance += disc_light
    colour, alpha = integrate_planet(maps, views, sun, sun_colour)
    radiance += (colour - radiance) * alpha[:, None]
    return np.asarray(radiance)
