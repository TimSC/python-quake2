"""The game's own definitions (Yamagi's game/header/local.h): its constants and
flags, the random numbers, the save and spawn fields, and the structures of
the game's state: a mover's and a monster's state, a client's persistent and
respawn data, the game's and the level's, and the spawn temporaries.

The entity and the client are in ``game.header.game``. The items are
``g_items.Item`` and ``g_items.ArmorInfo``, the monster frames
``game.monster.frames``.

The flags stay plain ints: they're cleared with ``&= ~FLAG``, which an
``IntFlag`` would limit to its own bits.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import dataclasses
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import IntEnum
from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.engine import rand, shared

if TYPE_CHECKING:
    from quake2.game.main import Game

GAMEVERSION = "baseq2"

# the protocol's bytes the game writes into messages
SVC_MUZZLEFLASH = 1
SVC_MUZZLEFLASH2 = 2
SVC_TEMP_ENTITY = 3
SVC_LAYOUT = 4
SVC_INVENTORY = 5
SVC_STUFFTEXT = 11

# view pitching times
DAMAGE_TIME = 0.5
FALL_TIME = 0.3

# edict.spawnflags: where the entity is left out
SPAWNFLAG_NOT_EASY = 0x00000100
SPAWNFLAG_NOT_MEDIUM = 0x00000200
SPAWNFLAG_NOT_HARD = 0x00000400
SPAWNFLAG_NOT_DEATHMATCH = 0x00000800
SPAWNFLAG_NOT_COOP = 0x00001000

# edict.flags
FL_FLY = 0x00000001
FL_SWIM = 0x00000002
FL_IMMUNE_LASER = 0x00000004
FL_INWATER = 0x00000008
FL_GODMODE = 0x00000010
FL_NOTARGET = 0x00000020
FL_IMMUNE_SLIME = 0x00000040
FL_IMMUNE_LAVA = 0x00000080
FL_PARTIALGROUND = 0x00000100
FL_WATERJUMP = 0x00000200
FL_TEAMSLAVE = 0x00000400
FL_NO_KNOCKBACK = 0x00000800
FL_POWER_ARMOR = 0x00001000
FL_COOP_TAKEN = 0x00002000  # another client has taken it already
FL_RESPAWN = 0x80000000

FRAMETIME = 0.1

DEFAULT_BULLET_HSPREAD = 300
DEFAULT_BULLET_VSPREAD = 500
DEFAULT_SHOTGUN_HSPREAD = 1000
DEFAULT_SHOTGUN_VSPREAD = 500
DEFAULT_DEATHMATCH_SHOTGUN_COUNT = 12
DEFAULT_SHOTGUN_COUNT = 12
DEFAULT_SSHOTGUN_COUNT = 20

MELEE_DISTANCE = 80
BODY_QUEUE_SIZE = 8

# the memory tags: what's freed (gi.free_tags) for a new game, a new level
TAG_GAME = 765
TAG_LEVEL = 766


class TakeDamage(IntEnum):
    """edict.takedamage."""

    NO = 0
    YES = 1
    AIM = 2  # auto targeting recognizes it


DAMAGE_NO = TakeDamage.NO.value
DAMAGE_YES = TakeDamage.YES.value
DAMAGE_AIM = TakeDamage.AIM.value

# deal_damage's dflags
DAMAGE_RADIUS = 1  # indirect (from a nearby explosion)
DAMAGE_NO_ARMOR = 2  # armor does not protect from it
DAMAGE_ENERGY = 4  # from an energy weapon
DAMAGE_NO_KNOCKBACK = 8  # moves the view angles, not the velocity
DAMAGE_BULLET = 16  # from a bullet (for ricochets)
DAMAGE_NO_PROTECTION = 32  # kills godmode, armor, everything


class WeaponState(IntEnum):
    READY = 0
    ACTIVATING = 1
    DROPPING = 2
    FIRING = 3


class Ammo(IntEnum):
    """An ammo item's tag."""

    BULLETS = 0
    SHELLS = 1
    ROCKETS = 2
    GRENADES = 3
    CELLS = 4
    SLUGS = 5


# edict.deadflag
DEAD_NO = 0
DEAD_DYING = 1
DEAD_DEAD = 2
DEAD_RESPAWNABLE = 3

# range
RANGE_MELEE = 0
RANGE_NEAR = 1
RANGE_MID = 2
RANGE_FAR = 3

# gib types
GIB_ORGANIC = 0
GIB_METALLIC = 1

# the gibs and debris a frame (Yamagi's)
MAX_GIBS = 20
MAX_DEBRIS = 20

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

# armor types
ARMOR_NONE = 0
ARMOR_JACKET = 1
ARMOR_COMBAT = 2
ARMOR_BODY = 3
ARMOR_SHARD = 4

# power armor types
POWER_ARMOR_NONE = 0
POWER_ARMOR_SCREEN = 1
POWER_ARMOR_SHIELD = 2

# handedness
RIGHT_HANDED = 0
LEFT_HANDED = 1
CENTER_HANDED = 2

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

# player_noise's types
PNOISE_SELF = 0
PNOISE_WEAPON = 1
PNOISE_IMPACT = 2


class MoveType(IntEnum):
    """edict.movetype."""

    NONE = 0  # never moves
    NOCLIP = 1  # origin and angles change with no interaction
    PUSH = 2  # no clip to the world, pushes on box contact
    STOP = 3  # no clip to the world, stops on box contact
    WALK = 4  # gravity
    STEP = 5  # gravity, special edge handling
    FLY = 6
    TOSS = 7  # gravity
    FLYMISSILE = 8  # extra size to monsters
    BOUNCE = 9


MOVETYPE_NONE = MoveType.NONE.value
MOVETYPE_NOCLIP = MoveType.NOCLIP.value
MOVETYPE_PUSH = MoveType.PUSH.value
MOVETYPE_STOP = MoveType.STOP.value
MOVETYPE_WALK = MoveType.WALK.value
MOVETYPE_STEP = MoveType.STEP.value
MOVETYPE_FLY = MoveType.FLY.value
MOVETYPE_TOSS = MoveType.TOSS.value
MOVETYPE_FLYMISSILE = MoveType.FLYMISSILE.value
MOVETYPE_BOUNCE = MoveType.BOUNCE.value

# item.flags
IT_WEAPON = 1  # use makes it the weapon
IT_AMMO = 2
IT_ARMOR = 4
IT_STAY_COOP = 8
IT_KEY = 16
IT_POWERUP = 32
IT_INSTANT_USE = 64  # used on pickup, with the dmflag (Yamagi's)

# item spawnflags
ITEM_TRIGGER_SPAWN = 0x00000001
ITEM_NO_TOUCH = 0x00000002
DROPPED_ITEM = 0x00010000
DROPPED_PLAYER_ITEM = 0x00020000
ITEM_TARGETS_USED = 0x00040000

# a weapon's view model index (item.weapmodel)
WEAP_BLASTER = 1
WEAP_SHOTGUN = 2
WEAP_SUPERSHOTGUN = 3
WEAP_MACHINEGUN = 4
WEAP_CHAINGUN = 5
WEAP_GRENADES = 6
WEAP_GRENADELAUNCHER = 7
WEAP_ROCKETLAUNCHER = 8
WEAP_HYPERBLASTER = 9
WEAP_RAILGUN = 10
WEAP_BFG = 11

# means of death, for the obituaries
MOD_UNKNOWN = 0
MOD_BLASTER = 1
MOD_SHOTGUN = 2
MOD_SSHOTGUN = 3
MOD_MACHINEGUN = 4
MOD_CHAINGUN = 5
MOD_GRENADE = 6
MOD_G_SPLASH = 7
MOD_ROCKET = 8
MOD_R_SPLASH = 9
MOD_HYPERBLASTER = 10
MOD_RAILGUN = 11
MOD_BFG_LASER = 12
MOD_BFG_BLAST = 13
MOD_BFG_EFFECT = 14
MOD_HANDGRENADE = 15
MOD_HG_SPLASH = 16
MOD_WATER = 17
MOD_SLIME = 18
MOD_LAVA = 19
MOD_CRUSH = 20
MOD_TELEFRAG = 21
MOD_FALLING = 22
MOD_SUICIDE = 23
MOD_HELD_GRENADE = 24
MOD_EXPLOSIVE = 25
MOD_BARREL = 26
MOD_BOMB = 27
MOD_EXIT = 28
MOD_SPLASH = 29
MOD_TARGET_LASER = 30
MOD_TRIGGER_HURT = 31
MOD_HIT = 32
MOD_TARGET_BLASTER = 33
MOD_FRIENDLY_FIRE = 0x8000000

# the skill cvar's levels
SKILL_EASY = 0
SKILL_MEDIUM = 1
SKILL_HARD = 2
SKILL_HARDPLUS = 3

# client.anim_priority
ANIM_BASIC = 0  # stand, run
ANIM_WAVE = 1
ANIM_JUMP = 2
ANIM_PAIN = 3
ANIM_ATTACK = 4
ANIM_DEATH = 5
ANIM_REVERSE = 6

VEC_UP = np.array([0, -1, 0], dtype=np.float32)  # the editors' angles for straight up


def random() -> Any:
    """0 to 1, as the C's ((randk() & 0x7fff) / (float)0x7fff): a float32."""
    return (rand.randk() & 0x7FFF) / np.float32(0x7FFF)


def crandom() -> Any:
    """-1 to 1."""
    return 2.0 * (random() - 0.5)


# the spawn and save fields


FFL_NOSPAWN = 1  # saved, but not set from the map


class FieldType(IntEnum):
    INT = 0
    FLOAT = 1
    LSTRING = 2  # a string on disk, in memory
    VECTOR = 3
    ANGLEHACK = 4  # a map's "angle": the yaw
    EDICT = 5  # an index on disk, the entity in memory
    ITEM = 6  # an index on disk, the item in memory
    FUNCTION = 7
    MMOVE = 8
    IGNORE = 9


@dataclass(slots=True, eq=False)
class Field:
    """A spawn or save field: the key or saved name, and its path in the
    object ("monsterinfo.currentmove"); no path for one that's ignored. A
    save game older than save_ver doesn't have it (Yamagi's)."""

    name: str
    type: FieldType
    path: str | None = ""
    flags: int = 0
    save_ver: int = 0

    def __post_init__(self) -> None:
        if self.path == "":
            self.path = self.name


def _vec3() -> np.ndarray:
    return np.zeros(3, dtype=np.float32)


@dataclass(slots=True, eq=False)
class MoveInfo:
    """A mover's move (g_func)."""

    # fixed data
    start_origin: np.ndarray = field(default_factory=_vec3)
    start_angles: np.ndarray = field(default_factory=_vec3)
    end_origin: np.ndarray = field(default_factory=_vec3)
    end_angles: np.ndarray = field(default_factory=_vec3)
    sound_start: Any = 0
    sound_middle: Any = 0
    sound_end: Any = 0
    accel: float = 0.0
    speed: float = 0.0
    decel: float = 0.0
    distance: float = 0.0
    wait: float = 0.0
    # state data
    state: int = 0
    dir: np.ndarray = field(default_factory=_vec3)
    current_speed: float = 0.0
    move_speed: float = 0.0
    next_speed: float = 0.0
    remaining_distance: float = 0.0
    decel_distance: float = 0.0
    endfunc: Callable[["Game", Any], None] | None = None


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
    saved_goal: np.ndarray = field(default_factory=_vec3)
    search_time: float = 0.0
    trail_time: float = 0.0
    last_sighting: np.ndarray = field(default_factory=_vec3)
    attack_state: int = 0
    lefty: int = 0
    idle_time: float = 0.0
    linkcount: int = 0
    power_armor_type: int = 0
    power_armor_power: int = 0


@dataclass(slots=True, eq=False)
class ClientPersistent:
    """A client's data that stays across level loads."""

    userinfo: str = ""
    netname: str = ""
    hand: int = 0
    connected: bool = False
    # saved and restored from the entity on a level change
    health: int = 0
    max_health: int = 0
    savedFlags: int = 0  # noqa: N815 (a save game field)
    selected_item: int = 0
    inventory: list[int] = field(default_factory=lambda: [0] * shared.MAX_ITEMS)
    # ammo capacities
    max_bullets: int = 0
    max_shells: int = 0
    max_rockets: int = 0
    max_grenades: int = 0
    max_cells: int = 0
    max_slugs: int = 0
    weapon: Any = None
    lastweapon: Any = None
    power_cubes: int = 0  # for the cubes in coop
    score: int = 0  # for the unit's total in coop
    game_helpchanged: int = 0
    helpchanged: int = 0
    spectator: bool = False

    def copy(self) -> "ClientPersistent":
        """The C's struct assignment: the inventory copied, the items shared."""
        return dataclasses.replace(self, inventory=list(self.inventory))


@dataclass(slots=True, eq=False)
class ClientRespawn:
    """A client's data that stays across deathmatch respawns."""

    coop_respawn: ClientPersistent = field(default_factory=ClientPersistent)  # pers on a respawn
    enterframe: int = 0  # level.framenum the client entered the game
    score: int = 0  # frags
    cmd_angles: np.ndarray = field(default_factory=_vec3)  # the last command's angles
    spectator: bool = False


@dataclass(slots=True)
class EnemyCheck:
    """What ai_checkattack last found of a monster's enemy (the C's statics):
    check_attack and ai_run read it for the same monster after."""

    visible: bool = False
    in_front: bool = False
    range: int = 0
    yaw: float = 0.0


@dataclass(slots=True, eq=False)
class GameLocals:
    """The whole game's state, kept across levels and in the save games'
    game file."""

    helpmessage1: str = ""
    helpmessage2: str = ""
    helpchanged: int = 0  # the help icon flashes while not 0; the sound for 1 to 3
    clients: Any = None  # [maxclients]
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
    intermission_origin: np.ndarray = field(default_factory=_vec3)
    intermission_angle: np.ndarray = field(default_factory=_vec3)
    sight_client: Any = None  # changed each frame, for coop
    sight_entity: Any = None
    sight_entity_framenum: int = 0
    sound_entity: Any = None
    sound_entity_framenum: int = 0
    sound2_entity: Any = None
    sound2_entity_framenum: int = 0
    pic_health: int = 0
    total_secrets: int = 0
    found_secrets: int = 0
    total_goals: int = 0
    found_goals: int = 0
    total_monsters: int = 0
    killed_monsters: int = 0
    current_entity: Any = None  # the entity run_frame is running
    body_que: int = 0  # dead bodies
    power_cubes: int = 0  # for coop


@dataclass(slots=True, eq=False)
class SpawnTemp:
    """The map's keys that set no entity field while playing."""

    # the world's
    sky: str | None = None
    skyrotate: float = 0.0
    skyaxis: np.ndarray = field(default_factory=_vec3)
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


def item_index(item: Any) -> int:
    """An item's index in the item list (the C's ITEM_INDEX)."""
    from quake2.game import items  # here, as g_items imports this module

    return items.items.index(item)


def reset(state: Any) -> None:
    """A state's fields set back to a fresh one's, in place: the level's and
    the spawn temporaries are reused, as the C's memset."""
    fresh = type(state)()
    for name in state.__slots__:
        setattr(state, name, getattr(fresh, name))
