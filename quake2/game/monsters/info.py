"""A monster's state and what it senses (from Yamagi's game/header/local.h):
``MonsterInfo`` and its AI flags and attack states, the enemy's range, what
``ai_checkattack`` last found, and the noises the players make.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from quake2.shared.vectors import zero_vector

MELEE_DISTANCE = 80

# range
RANGE_MELEE = 0
RANGE_NEAR = 1
RANGE_MID = 2
RANGE_FAR = 3

# monsterinfo.aiflags
AI_STAND_GROUND = 0x00000001
AI_TEMP_STAND_GROUND = 0x00000002
AI_SOUND_TARGET = 0x00000004
AI_LOST_SIGHT = 0x00000008
AI_PURSUIT_LAST_SEEN = 0x00000010
AI_PURSUE_NEXT = 0x00000020
AI_PURSUE_TEMP = 0x00000040
AI_HOLD_FRAME = 0x00000080
AI_GOOD_GUY = 0x00000100
AI_BRUTAL = 0x00000200
AI_NOSTEP = 0x00000400
AI_DUCKED = 0x00000800
AI_COMBAT_POINT = 0x00001000
AI_MEDIC = 0x00002000
AI_RESURRECTING = 0x00004000

# monsterinfo.attack_state
AS_STRAIGHT = 1
AS_SLIDING = 2
AS_MELEE = 3
AS_MISSILE = 4

# player_noise's types
PNOISE_SELF = 0
PNOISE_WEAPON = 1
PNOISE_IMPACT = 2


@dataclass(slots=True, eq=False)
class MonsterInfo:
    currentmove: Any = None
    aiflags: int = 0
    nextframe: int = 0
    scale: float = 0.0
    stand: Callable[..., Any] | None = None
    idle: Callable[..., Any] | None = None
    search: Callable[..., Any] | None = None
    walk: Callable[..., Any] | None = None
    run: Callable[..., Any] | None = None
    dodge: Callable[..., Any] | None = None
    attack: Callable[..., Any] | None = None
    melee: Callable[..., Any] | None = None
    sight: Callable[..., Any] | None = None
    checkattack: Callable[..., Any] | None = None
    pausetime: float = 0.0
    attack_finished: float = 0.0
    saved_goal: np.ndarray = field(default_factory=zero_vector)
    search_time: float = 0.0
    trail_time: float = 0.0
    last_sighting: np.ndarray = field(default_factory=zero_vector)
    attack_state: int = 0
    lefty: int = 0
    idle_time: float = 0.0
    linkcount: int = 0
    power_armor_type: int = 0
    power_armor_power: int = 0


@dataclass(slots=True)
class EnemyCheck:
    """What ai_checkattack last found of a monster's enemy (the C's statics):
    check_attack and ai_run read it for the same monster after."""

    visible: bool = False
    in_front: bool = False
    range: int = 0
    yaw: float = 0.0
