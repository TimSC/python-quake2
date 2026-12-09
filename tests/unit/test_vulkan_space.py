import math

import numpy as np
import pytest

from quake2.client.renderer.vulkan.sky import sky_rays
from quake2.client.renderer.vulkan.space import (
    PlanetMaps,
    bake_space,
    integrate_planet,
    sky_box_colour,
    sun_disc_share,
)


def planet_maps() -> PlanetMaps:
    albedo = np.ones((4, 8, 4), dtype=np.float32)
    normal = np.zeros((4, 8, 4), dtype=np.float32)
    normal[..., 2] = 1.0  # flat: the bump's z along the sphere's normal
    return PlanetMaps(albedo, normal)


def test_the_sun_discs_soft_edge_gives_q2rtxs_share_of_its_colour() -> None:
    # A wide disc is mostly at full weight; Q2RTX's narrow edge ramp leaves
    # a one degree sun only a sliver of its colour.
    assert sun_disc_share(math.cos(math.radians(2.5))) == pytest.approx(0.570, abs=1e-3)
    assert sun_disc_share(math.cos(math.radians(0.5))) == pytest.approx(0.0026, abs=1e-4)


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
    np.testing.assert_allclose(direct, sun_disc_share(math.cos(math.radians(2.5))))
    _, hidden = bake_space(rays, np.array([-1.0, 0, 0]), np.ones(3), faces, planet_maps(),
                           math.cos(math.radians(2.5)))
    np.testing.assert_allclose(hidden, 0)


def test_sky_box_colour_reads_the_face_each_direction_points_at() -> None:
    faces = tuple(np.full((2, 2, 4), index * 50, dtype=np.uint8) for index in range(6))
    colour = sky_box_colour(faces, sky_rays(2).reshape(-1, 3))
    np.testing.assert_allclose(colour[::4, 0], np.arange(6) * 50 / 255)
