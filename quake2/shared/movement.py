"""The player's movement as the game, the server and the client's
prediction share it (Yamagi's shared.h): its state, the user commands
and the Pmove the movement code works on.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any

import numpy as np

from quake2.shared.collision import Trace
from quake2.shared.vectors import zero_vector


class PmType(IntEnum):
    """How the player moves."""

    NORMAL = 0  # accelerates and turns
    SPECTATOR = 1
    DEAD = 2  # neither accelerates nor turns
    GIB = 3  # a different bounding box
    FREEZE = 4


# the movement's flags (PmoveState.pm_flags)
PMF_DUCKED = 1
PMF_JUMP_HELD = 2
PMF_ON_GROUND = 4
PMF_TIME_WATERJUMP = 8  # pm_time is the water jump's time
PMF_TIME_LAND = 16  # pm_time is the time before jumping again
PMF_TIME_TELEPORT = 32  # pm_time is the time not moving
PMF_NO_PREDICTION = 64  # prediction off for a while (the grappling hook)


@dataclass(slots=True, eq=False)
class PmoveState:
    """What the client needs to predict the player's movement. Sent exactly
    from the server to the client, so the prediction stays in step: no
    floats. Game code changing it causes prediction errors."""

    pm_type: int = PmType.NORMAL
    origin: np.ndarray = field(default_factory=lambda: np.zeros(3, dtype=np.int16))  # 12.3
    velocity: np.ndarray = field(default_factory=lambda: np.zeros(3, dtype=np.int16))  # 12.3
    pm_flags: int = 0  # PMF_
    pm_time: int = 0  # in 8 ms units
    gravity: int = 0
    # added to the command's angles for the view's; changed by spawns,
    # rotating objects and teleporters
    delta_angles: np.ndarray = field(default_factory=lambda: np.zeros(3, dtype=np.int16))


# the buttons' bits
BUTTON_ATTACK = 1
BUTTON_USE = 2
BUTTON_ANY = 128  # any key at all


@dataclass(slots=True, eq=False)
class UserCmd:
    """A move the client sends the server each frame."""

    msec: int = 0
    buttons: int = 0
    angles: list[int] = field(default_factory=lambda: [0, 0, 0])  # shorts
    forwardmove: int = 0
    sidemove: int = 0
    upmove: int = 0
    impulse: int = 0
    lightlevel: int = 0  # under the player

    def reset(self) -> None:
        self.msec = 0
        self.buttons = 0
        self.angles = [0, 0, 0]
        self.forwardmove = 0
        self.sidemove = 0
        self.upmove = 0
        self.impulse = 0
        self.lightlevel = 0

MAXTOUCH = 32


@dataclass(slots=True, eq=False)
class Pmove:
    """A player's move: the state and command in, the results out, and the
    world to move in."""

    s: PmoveState = field(default_factory=PmoveState)  # in and out
    cmd: UserCmd = field(default_factory=UserCmd)
    snapinitial: bool = False  # s was changed outside pmove
    # the results
    numtouch: int = 0
    touchents: list[Any] = field(default_factory=lambda: [None] * MAXTOUCH)
    viewangles: np.ndarray = field(default_factory=zero_vector)  # clamped
    viewheight: float = 0.0
    mins: np.ndarray = field(default_factory=zero_vector)  # the bounding box
    maxs: np.ndarray = field(default_factory=zero_vector)
    groundentity: Any = None
    watertype: int = 0
    waterlevel: int = 0
    # the world: trace(start, mins, maxs, end) and pointcontents(point)
    trace: Callable[..., Trace] | None = None
    pointcontents: Callable[[Any], int] | None = None
