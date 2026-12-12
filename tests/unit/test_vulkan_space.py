import math

import numpy as np
import pytest

from quake2.client.renderer.vulkan.sky import sky_rays, sun_disc_texels
from quake2.client.renderer.vulkan.space import (
    SUN_EDGE_OFFSET,
    PlanetMaps,
    bake_space,
    integrate_planet,
    sky_box_colour,
)


def planet_maps() -> PlanetMaps:
    albedo = np.ones((4, 8, 4), dtype=np.float32)
    normal = np.zeros((4, 8, 4), dtype=np.float32)
    normal[..., 2] = 1.0  # flat: the bump's z along the sphere's normal
    return PlanetMaps(albedo, normal)


def soft_edge_share(cos_half_angle: float, offset: float) -> float:
    """The sun disc's soft edge, clamp((cos - cos_half) * 1000 + offset, 0, 1)
    ** 10, integrated over the sphere, as a share of the disc's solid angle."""
    inside = 1.0 - cos_half_angle
    ramp_end = min(offset + 1000 * inside, 1.0)
    full = max(0.0, inside - (1.0 - offset) / 1000)
    return (ramp_end**11 / 11000 + full) / inside


def test_q2rtx_adds_up_its_sun_over_the_texels_its_soft_edged_disc_reaches() -> None:
    half_angle = math.radians(2.5)
    disc = 2 * math.pi * (1 - math.cos(half_angle))
    # Straight up is the middle of a face of Q2RTX's cube, where its
    # estimate of a texel's solid angle is about right: the sum is the soft
    # edge's integral. A wide disc is mostly at full weight; Q2RTX's narrow
    # edge ramp leaves a one degree sun only a sliver of its colour.
    for degrees, share in ((2.5, 0.570), (0.5, 0.0026)):
        half_angle = math.radians(degrees)
        disc = 2 * math.pi * (1 - math.cos(half_angle))
        rays, edge, solid_angle = sun_disc_texels(np.array([0.0, 0, 1]), half_angle,
                                                  SUN_EDGE_OFFSET)
        assert soft_edge_share(math.cos(half_angle), SUN_EDGE_OFFSET) == pytest.approx(
            share, abs=1e-3)
        assert (edge * solid_angle).sum() / disc == pytest.approx(share, rel=0.02)
        assert np.all(rays @ [0, 0, 1] > math.cos(half_angle) - SUN_EDGE_OFFSET / 1000)
    # Halfway to a face's corner, its 1 / hres^2 / sqrt((1 + x^2)(1 + y^2))
    # overstates the texels' solid angle by (1 + x^2 + y^2)^1.5 over
    # sqrt((1 + x^2)(1 + y^2)), so the sun there is brighter. +X of the cube
    # is +X of the sky; the cube's y and z are the sky's -z and y.
    half_angle = math.radians(2.5)
    centre = sun_disc_texels(np.array([0.0, 0, 1]), half_angle, SUN_EDGE_OFFSET)
    aside = np.array([1.0, 0.5, -0.5]) / math.sqrt(1.5)
    corner = sun_disc_texels(aside, half_angle, SUN_EDGE_OFFSET)
    ratio = (corner[1] * corner[2]).sum() / (centre[1] * centre[2]).sum()
    assert ratio == pytest.approx(1.5**1.5 / 1.25, rel=0.02)


def test_the_planet_hangs_along_minus_x_with_a_hazy_rim() -> None:
    views = np.array([[-1.0, 0, 0], [1.0, 0, 0], [-0.917, 0.4, 0]])
    views /= np.linalg.norm(views, axis=-1, keepdims=True)
    sun = np.array([1.0, 0, 0])  # behind the camera: the planet's day side
    colour, alpha = integrate_planet(planet_maps(), views, sun, np.ones(3))
    assert alpha[0] == 1 and alpha[1] == 0
    assert 0 < alpha[2] < 1  # the rim: through the atmosphere, past the ground
    assert colour[0].sum() > 0


def test_the_space_sky_is_the_dimmed_sky_box_and_the_planet_can_hide_the_sun() -> None:
    faces = tuple(np.full((2, 2, 4), 255, dtype=np.uint8) for _ in range(6))
    rays = sky_rays(2)
    up = np.array([0.0, 0, 1])
    radiance, direct = bake_space(rays, up, np.ones(3), faces, planet_maps(),
                                  math.cos(math.radians(2.5)))
    assert radiance.shape == rays.shape
    np.testing.assert_allclose(radiance[4], 0.1)  # straight up: the box at a tenth
    # the disc's light and the box's tenth behind it, over the disc's texels
    _, edge, solid_angle = sun_disc_texels(up, math.radians(2.5), SUN_EDGE_OFFSET)
    disc = 2 * math.pi * (1 - math.cos(math.radians(2.5)))
    np.testing.assert_allclose(direct, (edge / disc * solid_angle).sum()
                               + 0.1 * solid_angle.sum(), rtol=1e-6)
    _, hidden = bake_space(rays, np.array([-1.0, 0, 0]), np.ones(3), faces, planet_maps(),
                           math.cos(math.radians(2.5)))
    # behind the planet, the texels show the planet instead of the disc
    assert np.all(hidden < direct * 0.01)


def test_sky_box_colour_reads_the_face_each_direction_points_at() -> None:
    faces = tuple(np.full((2, 2, 4), index * 50, dtype=np.uint8) for index in range(6))
    colour = sky_box_colour(faces, sky_rays(2).reshape(-1, 3))
    np.testing.assert_allclose(colour[::4, 0], np.arange(6) * 50 / 255)
