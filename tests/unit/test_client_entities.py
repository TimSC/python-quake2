"""Putting entities into the view: animation frames, shells and the field of view."""

import math

import pytest

# imported the way the game imports the client (through the platform layer)
import backends.unix.system  # noqa: F401
from client import cl_entities
from common.header import shared


@pytest.mark.parametrize(("effects", "time", "expected"), [
    (shared.EF_ANIM01, 1500, 1),  # two frames a second
    (shared.EF_ANIM23, 1500, 3),
    (shared.EF_ANIM_ALL, 1500, 3),
    (shared.EF_ANIM_ALLFAST, 1550, 15),  # ten frames a second
    (0, 1500, 7),  # its own frame
])
def test_animation_frame(effects, time, expected):
    assert cl_entities.animation_frame(effects, 7, time) == expected


def test_powerups_become_shells():
    effects, renderfx = cl_entities.powerup_shells(shared.EF_QUAD | shared.EF_PENT | 1, 0)
    assert effects == shared.EF_COLOR_SHELL | 1
    assert renderfx == shared.RF_SHELL_RED | shared.RF_SHELL_BLUE


@pytest.mark.parametrize(("shells", "expected"), [
    (shared.RF_SHELL_HALF_DAM | shared.RF_SHELL_RED, shared.RF_SHELL_RED),
    (shared.RF_SHELL_HALF_DAM, shared.RF_SHELL_HALF_DAM),
    (shared.RF_SHELL_DOUBLE, shared.RF_SHELL_DOUBLE),
    # double gives way, and red becomes purple
    (shared.RF_SHELL_DOUBLE | shared.RF_SHELL_RED, shared.RF_SHELL_RED | shared.RF_SHELL_BLUE),
    # blue becomes cyan
    (shared.RF_SHELL_DOUBLE | shared.RF_SHELL_BLUE, shared.RF_SHELL_BLUE | shared.RF_SHELL_GREEN),
    # blue and green: green
    (shared.RF_SHELL_DOUBLE | shared.RF_SHELL_BLUE | shared.RF_SHELL_GREEN,
     shared.RF_SHELL_GREEN),
])
def test_rogue_shell_colors(shells, expected):
    assert cl_entities.rogue_shell_colors(shells) == expected


def test_adapt_fov_keeps_4_3_and_widens_16_9():
    assert cl_entities.adapt_fov(90, 640, 480) == pytest.approx(90)
    expected = math.degrees(2 * math.atan(16 / 9 * 0.75))
    assert cl_entities.adapt_fov(90, 1920, 1080) == pytest.approx(expected)
    assert cl_entities.adapt_fov(90, 0, 480) == 90
