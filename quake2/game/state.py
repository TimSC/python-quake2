"""The game's and the level's state (from Yamagi's game/header/local.h),
the map's keys that set no entity field, and the game-wide constants: the
frame time, the skill levels, the memory tags and the cross-level triggers.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from quake2.game.edict import Edict, GameClient
from quake2.shared.vectors import zero_vector

GAMEVERSION = "baseq2"

FRAMETIME = 0.1

BODY_QUEUE_SIZE = 8

# the memory tags: what's freed (gi.free_tags) for a new game, a new level
TAG_GAME = 765
TAG_LEVEL = 766

# game.serverflags: the units' cross-level triggers
SFL_CROSS_TRIGGER_1 = 0x00000001
SFL_CROSS_TRIGGER_2 = 0x00000002
SFL_CROSS_TRIGGER_3 = 0x00000004
SFL_CROSS_TRIGGER_4 = 0x00000008
SFL_CROSS_TRIGGER_5 = 0x00000010
SFL_CROSS_TRIGGER_6 = 0x00000020
SFL_CROSS_TRIGGER_7 = 0x00000040
SFL_CROSS_TRIGGER_8 = 0x00000080
SFL_CROSS_TRIGGER_MASK = 0x000000FF

# the skill cvar's levels
SKILL_EASY = 0
SKILL_MEDIUM = 1
SKILL_HARD = 2
SKILL_HARDPLUS = 3


@dataclass(slots=True, eq=False)
class GameLocals:
    """The whole game's state, kept across levels and in the save games'
    game file."""

    helpmessage1: str = ""
    helpmessage2: str = ""
    helpchanged: int = 0  # the help icon flashes while not 0; the sound for 1 to 3
    clients: list[GameClient] | None = None  # [maxclients]
    # for coop respawns; not in level, which a save game's restore overwrites
    spawnpoint: str = ""
    # latched cvars
    maxclients: int = 0
    maxentities: int = 0
    serverflags: int = 0  # cross-level triggers
    num_items: int = 0
    autosaved: bool = False


@dataclass(slots=True, eq=False)
class LevelLocals:
    """The level's state: cleared as each map is entered, and in the save
    games' level file."""

    framenum: int = 0
    time: float = 0.0
    level_name: str = ""  # the map's title (Outer Base, ...)
    mapname: str = ""  # the server's name for it (base1, ...)
    nextmap: str = ""  # where the fraglimit goes
    # the intermission
    intermissiontime: float = 0.0  # when it started
    changemap: str | None = None
    exitintermission: int = 0
    intermission_origin: np.ndarray = field(default_factory=zero_vector)
    intermission_angle: np.ndarray = field(default_factory=zero_vector)
    sight_client: Edict | None = None  # changed each frame, for coop
    sight_entity: Edict | None = None
    sight_entity_framenum: int = 0
    sound_entity: Edict | None = None
    sound_entity_framenum: int = 0
    sound2_entity: Edict | None = None
    sound2_entity_framenum: int = 0
    pic_health: int = 0
    total_secrets: int = 0
    found_secrets: int = 0
    total_goals: int = 0
    found_goals: int = 0
    total_monsters: int = 0
    killed_monsters: int = 0
    current_entity: Edict | None = None  # the entity run_frame is running
    body_que: int = 0  # dead bodies
    power_cubes: int = 0  # for coop


@dataclass(slots=True, eq=False)
class SpawnTemp:
    """The map's keys that set no entity field while playing."""

    # the world's
    sky: str | None = None
    skyrotate: float = 0.0
    skyaxis: np.ndarray = field(default_factory=zero_vector)
    nextmap: str | None = None
    lip: int = 0
    distance: int = 0
    height: int = 0
    noise: str | None = None
    pausetime: float = 0.0
    item: str | None = None
    gravity: str | None = None
    minyaw: float = 0.0
    maxyaw: float = 0.0
    minpitch: float = 0.0
    maxpitch: float = 0.0
    music: str | None = None  # Yamagi's


def reset(state: Any) -> None:
    """A state's fields set back to a fresh one's, in place: the level's and
    the spawn temporaries are reused, as the C's memset."""
    fresh = type(state)()
    for name in state.__slots__:
        setattr(state, name, getattr(fresh, name))
