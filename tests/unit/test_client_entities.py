"""Putting entities into the view: animation frames, shells and the field of view."""

import math

import numpy as np
import pytest

# imported the way the game imports the client (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.client import entities
from quake2.shared.effects import EF_ANIM01, EF_ANIM23, EF_ANIM_ALL, EF_ANIM_ALLFAST, EF_COLOR_SHELL, EF_PENT, EF_QUAD, RF_SHELL_BLUE, RF_SHELL_DOUBLE, RF_SHELL_GREEN, RF_SHELL_HALF_DAM, RF_SHELL_RED


@pytest.mark.parametrize(("effects", "time", "expected"), [
    (EF_ANIM01, 1500, 1),  # two frames a second
    (EF_ANIM23, 1500, 3),
    (EF_ANIM_ALL, 1500, 3),
    (EF_ANIM_ALLFAST, 1550, 15),  # ten frames a second
    (0, 1500, 7),  # its own frame
])
def test_animation_frame(effects, time, expected):
    assert entities.animation_frame(effects, 7, time) == expected


def test_powerups_become_shells():
    effects, renderfx = entities.powerup_shells(EF_QUAD | EF_PENT | 1, 0)
    assert effects == EF_COLOR_SHELL | 1
    assert renderfx == RF_SHELL_RED | RF_SHELL_BLUE


@pytest.mark.parametrize(("shells", "expected"), [
    (RF_SHELL_HALF_DAM | RF_SHELL_RED, RF_SHELL_RED),
    (RF_SHELL_HALF_DAM, RF_SHELL_HALF_DAM),
    (RF_SHELL_DOUBLE, RF_SHELL_DOUBLE),
    # double gives way, and red becomes purple
    (RF_SHELL_DOUBLE | RF_SHELL_RED, RF_SHELL_RED | RF_SHELL_BLUE),
    # blue becomes cyan
    (RF_SHELL_DOUBLE | RF_SHELL_BLUE, RF_SHELL_BLUE | RF_SHELL_GREEN),
    # blue and green: green
    (RF_SHELL_DOUBLE | RF_SHELL_BLUE | RF_SHELL_GREEN,
     RF_SHELL_GREEN),
])
def test_rogue_shell_colors(shells, expected):
    assert entities.rogue_shell_colors(shells) == expected


def test_adapt_fov_keeps_4_3_and_widens_16_9():
    assert entities.adapt_fov(90, 640, 480) == pytest.approx(90)
    expected = math.degrees(2 * math.atan(16 / 9 * 0.75))
    assert entities.adapt_fov(90, 1920, 1080) == pytest.approx(expected)
    assert entities.adapt_fov(90, 0, 480) == 90


def test_the_players_model_stands_behind_the_eye_for_a_path_tracer():
    from quake2.client.scene import Entity

    # Q2RTX's client: upright, and 15 units back along the yaw
    ent = Entity()
    ent.origin[:] = (100, 50, 20)
    ent.oldorigin[:] = (90, 50, 20)
    ent.angles[:] = (30, 90, 5)
    entities._stand_behind_the_eye(ent)
    assert ent.angles.tolist() == [0, 90, 5]
    np.testing.assert_allclose(ent.origin, (100, 35, 20), atol=1e-5)
    np.testing.assert_allclose(ent.oldorigin, (90, 35, 20), atol=1e-5)
