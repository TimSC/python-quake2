"""What the client, server, renderers and game share (Yamagi's shared.h):
the limits, the flags and numbers that go over the network or into the maps
and save games, and the structs of the game's API: cvars, traces, the
player's movement, the entities' and the player's states.

Every value here is part of the protocol, the map format, the save games or
the game's API, so they are the C's. The structs' field names are the
C's too: the save games find them by name.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any

import numpy as np

# the angles' indexes
PITCH = 0  # up and down
YAW = 1  # left and right
ROLL = 2  # falling over

MAX_STRING_CHARS = 2048  # a command line's length (the tokenizer's)
MAX_STRING_TOKENS = 80  # a command line's tokens
MAX_TOKEN_CHARS = 1024  # a token's length

MAX_QPATH = 64  # a game path's length
MAX_OSPATH = 4096  # a file system path's length
# The latched cvars' length in the save games (server.ssv): the C saved
# MAX_OSPATH bytes, 128 on Linux before Yamagi raised it.
LATCH_CVAR_SAVELENGTH = 128

# a level's limits
MAX_CLIENTS = 256
MAX_EDICTS = 1024  # the protocol's
MAX_LIGHTSTYLES = 256
MAX_MODELS = 256  # sent as bytes
MAX_SOUNDS = 256  # sent as bytes
MAX_IMAGES = 256
MAX_ITEMS = 256
MAX_GENERAL = MAX_CLIENTS * 2  # the general config strings

# the game's print levels
PRINT_LOW = 0  # pickup messages
PRINT_MEDIUM = 1  # death messages
PRINT_HIGH = 2  # critical messages
PRINT_CHAT = 3  # chat messages

# the errors' kinds
ERR_FATAL = 0  # the process ends
ERR_DROP = 1  # to the console, disconnected
ERR_DISCONNECT = 2  # disconnected, the server kept

# the engine's print levels
PRINT_ALL = 0
PRINT_DEVELOPER = 1  # only with "developer 1"
PRINT_ALERT = 2


class Multicast(IntEnum):
    """Who gi.multicast() sends to; the _R kinds reliably."""

    ALL = 0
    PHS = 1  # those who could hear the origin
    PVS = 2  # those who could see it
    ALL_R = 3
    PHS_R = 4
    PVS_R = 5


# the info strings' limits (see common.infostring)
MAX_INFO_KEY = 64
MAX_INFO_VALUE = 64
MAX_INFO_KEYVAL = (MAX_INFO_KEY - 1) + (MAX_INFO_VALUE - 1) + 3  # two backslashes and the NUL
MAX_INFO_STRING = 512

# the attributes a directory listing skips or needs
SFF_ARCH = 0x01
SFF_HIDDEN = 0x02
SFF_RDONLY = 0x04
SFF_SUBDIR = 0x08
SFF_SYSTEM = 0x10

# the cvars' flags
CVAR_ARCHIVE = 1  # saved in config.cfg
CVAR_USERINFO = 2  # in the userinfo
CVAR_SERVERINFO = 4  # in the serverinfo
CVAR_NOSET = 8  # set only on the command line
CVAR_LATCH = 16  # changed when the server restarts


@dataclass(slots=True, eq=False)
class Cvar:
    """A console variable. Only the cvar functions change it."""

    name: str | None = None
    string: str | None = None
    latched_string: str | None = None  # for CVAR_LATCH: the value to come
    flags: int | None = None
    modified: bool | None = None  # set each time it changes
    value: float | None = None
    default_string: str | None = None


# the brushes' contents; lower bits are stronger
CONTENTS_SOLID = 1  # an eye is never valid in a solid
CONTENTS_WINDOW = 2  # translucent, but not watery
CONTENTS_AUX = 4
CONTENTS_LAVA = 8
CONTENTS_SLIME = 16
CONTENTS_WATER = 32
CONTENTS_MIST = 64
LAST_VISIBLE_CONTENTS = 64
# the rest are invisible, and don't eat brushes
CONTENTS_AREAPORTAL = 0x8000
CONTENTS_PLAYERCLIP = 0x10000
CONTENTS_MONSTERCLIP = 0x20000
# the currents, which may go with any other contents
CONTENTS_CURRENT_0 = 0x40000
CONTENTS_CURRENT_90 = 0x80000
CONTENTS_CURRENT_180 = 0x100000
CONTENTS_CURRENT_270 = 0x200000
CONTENTS_CURRENT_UP = 0x400000
CONTENTS_CURRENT_DOWN = 0x800000
CONTENTS_ORIGIN = 0x1000000  # removed before an entity is compiled
CONTENTS_MONSTER = 0x2000000  # never on a brush; only in the game
CONTENTS_DEADMONSTER = 0x4000000
CONTENTS_DETAIL = 0x8000000  # brushes added after the vis leafs
CONTENTS_TRANSLUCENT = 0x10000000  # set if any surface has transparency
CONTENTS_LADDER = 0x20000000

# the surfaces' flags
SURF_LIGHT = 0x1  # the value is the light's strength
SURF_PLANEBACK = 0x2  # the renderer's: the face is on the plane's back
SURF_SLICK = 0x2  # in the game's physics
SURF_SKY = 0x4  # not drawn, the sky box drawn instead
SURF_WARP = 0x8  # turbulent water
SURF_TRANS33 = 0x10
SURF_TRANS66 = 0x20
SURF_FLOWING = 0x40  # scrolls towards the angle
SURF_NODRAW = 0x80  # the texture isn't needed

# the contents' masks
MASK_ALL = -1
MASK_SOLID = CONTENTS_SOLID | CONTENTS_WINDOW
MASK_PLAYERSOLID = CONTENTS_SOLID | CONTENTS_PLAYERCLIP | CONTENTS_WINDOW | CONTENTS_MONSTER
MASK_DEADSOLID = CONTENTS_SOLID | CONTENTS_PLAYERCLIP | CONTENTS_WINDOW
MASK_MONSTERSOLID = CONTENTS_SOLID | CONTENTS_MONSTERCLIP | CONTENTS_WINDOW | CONTENTS_MONSTER
MASK_WATER = CONTENTS_WATER | CONTENTS_LAVA | CONTENTS_SLIME
MASK_OPAQUE = CONTENTS_SOLID | CONTENTS_SLIME | CONTENTS_LAVA
MASK_SHOT = CONTENTS_SOLID | CONTENTS_MONSTER | CONTENTS_WINDOW | CONTENTS_DEADMONSTER
MASK_CURRENT = (CONTENTS_CURRENT_0 | CONTENTS_CURRENT_90 | CONTENTS_CURRENT_180
                | CONTENTS_CURRENT_270 | CONTENTS_CURRENT_UP | CONTENTS_CURRENT_DOWN)

# what gi.BoxEdicts() returns: solid or trigger entities
AREA_SOLID = 1
AREA_TRIGGERS = 2


def _vec3() -> np.ndarray:
    return np.zeros(3, dtype=np.float32)


@dataclass(slots=True, eq=False)
class Plane:
    """A plane: points p with normal . p == dist."""

    normal: np.ndarray = field(default_factory=_vec3)
    dist: float = 0.0
    type: int = 0  # 0 to 2: along that axis, for the quick side tests
    signbits: int | None = None  # the normal's negative axes: x 1, y 2, z 4
    pad: list[Any] = field(default_factory=lambda: [None, None])
    # The normal as a list of Python floats for mathlib.box_on_plane_side(),
    # set only for the renderer's frustum (None: use the normal).
    normal_l: list[float] | None = None


@dataclass(slots=True, eq=False)
class InlineModel:
    """A map's brush model ("*1", ...) to collide with."""

    mins: np.ndarray = field(default_factory=_vec3)
    maxs: np.ndarray = field(default_factory=_vec3)
    origin: np.ndarray = field(default_factory=_vec3)  # for sounds or lights
    headnode: int | None = None


@dataclass(slots=True, eq=False)
class CollisionSurface:
    """A surface a trace hits: its texture's name, flags and value."""

    name: str = ""  # empty as the C's zeroed statics (the null surface's)
    flags: int = 0
    value: int = 0


@dataclass(slots=True, eq=False)
class MapSurface:
    """A map's surface: the one traces see, and the texture's full name."""

    c: CollisionSurface = field(default_factory=CollisionSurface)
    rname: str | None = None


@dataclass(slots=True, eq=False)
class Trace:
    """A box swept through the world, and what it hit."""

    allsolid: bool = False  # all in a solid: the plane isn't valid
    startsolid: bool = False  # it started in a solid
    fraction: float = 1.0  # of the move done; 1.0: nothing hit
    endpos: np.ndarray = field(default_factory=_vec3)
    plane: Plane = field(default_factory=Plane)  # the surface's normal where it hit
    surface: CollisionSurface = field(default_factory=CollisionSurface)
    contents: int = 0  # the contents on the other side
    ent: Any = None  # the entity hit (not set by the collision model)

    def copy(self) -> "Trace":
        """A copy, as the C's struct assignment: the plane by value, the
        surface and the entity by reference."""
        plane = Plane(np.array(self.plane.normal, dtype=np.float32), self.plane.dist,
                      self.plane.type, self.plane.signbits, list(self.plane.pad))
        return Trace(self.allsolid, self.startsolid, self.fraction,
                     np.array(self.endpos, dtype=np.float32), plane, self.surface,
                     self.contents, self.ent)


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
    viewangles: np.ndarray = field(default_factory=_vec3)  # clamped
    viewheight: float = 0.0
    mins: np.ndarray = field(default_factory=_vec3)  # the bounding box
    maxs: np.ndarray = field(default_factory=_vec3)
    groundentity: Any = None
    watertype: int = 0
    waterlevel: int = 0
    # the world: trace(start, mins, maxs, end) and pointcontents(point)
    trace: Callable[..., Trace] | None = None
    pointcontents: Callable[[Any], int] | None = None


# the entities' effects (EntityState.effects): handled by the client, all
# the time; an entity with effects is sent even without a model
EF_ROTATE = 0x00000001  # the bonus items'
EF_GIB = 0x00000002  # leaves a trail
EF_BLASTER = 0x00000008  # a red light and a trail
EF_ROCKET = 0x00000010  # a red light and a trail
EF_GRENADE = 0x00000020
EF_HYPERBLASTER = 0x00000040
EF_BFG = 0x00000080
EF_COLOR_SHELL = 0x00000100
EF_POWERSCREEN = 0x00000200
EF_ANIM01 = 0x00000400  # frames 0 and 1 in turn, at 2 Hz
EF_ANIM23 = 0x00000800  # frames 2 and 3 in turn, at 2 Hz
EF_ANIM_ALL = 0x00001000  # all the frames in turn, at 2 Hz
EF_ANIM_ALLFAST = 0x00002000  # all the frames in turn, at 10 Hz
EF_FLIES = 0x00004000
EF_QUAD = 0x00008000
EF_PENT = 0x00010000
EF_TELEPORTER = 0x00020000  # a particle fountain
EF_FLAG1 = 0x00040000
EF_FLAG2 = 0x00080000
# the Reckoning's
EF_IONRIPPER = 0x00100000
EF_GREENGIB = 0x00200000
EF_BLUEHYPERBLASTER = 0x00400000
EF_SPINNINGLIGHTS = 0x00800000
EF_PLASMA = 0x01000000
EF_TRAP = 0x02000000
# Ground Zero's
EF_TRACKER = 0x04000000
EF_DOUBLE = 0x08000000
EF_SPHERETRANS = 0x10000000
EF_TAGTRAIL = 0x20000000
EF_HALF_DAMAGE = 0x40000000
EF_TRACKERTRAIL = 0x80000000

# the entities' render flags (EntityState.renderfx)
RF_MINLIGHT = 1  # always some light (the view's weapon)
RF_VIEWERMODEL = 2  # not drawn from the player's eyes, only in mirrors
RF_WEAPONMODEL = 4  # drawn only from the player's eyes
RF_FULLBRIGHT = 8  # always at full brightness
RF_DEPTHHACK = 16  # the view's weapon, kept from the walls
RF_TRANSLUCENT = 32
RF_FRAMELERP = 64
RF_BEAM = 128
RF_CUSTOMSKIN = 256  # the skin is an index into the image precache
RF_GLOW = 512  # pulsing light, for the bonus items
RF_SHELL_RED = 1024
RF_SHELL_GREEN = 2048
RF_SHELL_BLUE = 4096
RF_NOSHADOW = 8192
# Ground Zero's
RF_IR_VISIBLE = 0x00008000
RF_SHELL_DOUBLE = 0x00010000
RF_SHELL_HALF_DAM = 0x00020000
RF_USE_DISGUISE = 0x00040000

# the view's flags (PlayerState.rdflags)
RDF_UNDERWATER = 1  # the screen warped
RDF_NOWORLDMODEL = 2  # the player configuration menu's
RDF_IRGOGGLES = 4
RDF_UVGOGGLES = 8

# the player's muzzle flashes and effects
MZ_BLASTER = 0
MZ_MACHINEGUN = 1
MZ_SHOTGUN = 2
MZ_CHAINGUN1 = 3
MZ_CHAINGUN2 = 4
MZ_CHAINGUN3 = 5
MZ_RAILGUN = 6
MZ_ROCKET = 7
MZ_GRENADE = 8
MZ_LOGIN = 9
MZ_LOGOUT = 10
MZ_RESPAWN = 11
MZ_BFG = 12
MZ_SSHOTGUN = 13
MZ_HYPERBLASTER = 14
MZ_ITEMRESPAWN = 15
# the Reckoning's
MZ_IONRIPPER = 16
MZ_BLUEHYPERBLASTER = 17
MZ_PHALANX = 18
MZ_SILENCED = 128  # a bit ORed with the others
# Ground Zero's
MZ_ETF_RIFLE = 30
MZ_UNUSED = 31
MZ_SHOTGUN2 = 32
MZ_HEATBEAM = 33
MZ_BLASTER2 = 34
MZ_TRACKER = 35
MZ_NUKE1 = 36
MZ_NUKE2 = 37
MZ_NUKE4 = 38
MZ_NUKE8 = 39

# the monsters' muzzle flashes (their offsets are in common.monster_flashes)
MZ2_TANK_BLASTER_1 = 1
MZ2_TANK_BLASTER_2 = 2
MZ2_TANK_BLASTER_3 = 3
MZ2_TANK_MACHINEGUN_1 = 4
MZ2_TANK_MACHINEGUN_2 = 5
MZ2_TANK_MACHINEGUN_3 = 6
MZ2_TANK_MACHINEGUN_4 = 7
MZ2_TANK_MACHINEGUN_5 = 8
MZ2_TANK_MACHINEGUN_6 = 9
MZ2_TANK_MACHINEGUN_7 = 10
MZ2_TANK_MACHINEGUN_8 = 11
MZ2_TANK_MACHINEGUN_9 = 12
MZ2_TANK_MACHINEGUN_10 = 13
MZ2_TANK_MACHINEGUN_11 = 14
MZ2_TANK_MACHINEGUN_12 = 15
MZ2_TANK_MACHINEGUN_13 = 16
MZ2_TANK_MACHINEGUN_14 = 17
MZ2_TANK_MACHINEGUN_15 = 18
MZ2_TANK_MACHINEGUN_16 = 19
MZ2_TANK_MACHINEGUN_17 = 20
MZ2_TANK_MACHINEGUN_18 = 21
MZ2_TANK_MACHINEGUN_19 = 22
MZ2_TANK_ROCKET_1 = 23
MZ2_TANK_ROCKET_2 = 24
MZ2_TANK_ROCKET_3 = 25
MZ2_INFANTRY_MACHINEGUN_1 = 26
MZ2_INFANTRY_MACHINEGUN_2 = 27
MZ2_INFANTRY_MACHINEGUN_3 = 28
MZ2_INFANTRY_MACHINEGUN_4 = 29
MZ2_INFANTRY_MACHINEGUN_5 = 30
MZ2_INFANTRY_MACHINEGUN_6 = 31
MZ2_INFANTRY_MACHINEGUN_7 = 32
MZ2_INFANTRY_MACHINEGUN_8 = 33
MZ2_INFANTRY_MACHINEGUN_9 = 34
MZ2_INFANTRY_MACHINEGUN_10 = 35
MZ2_INFANTRY_MACHINEGUN_11 = 36
MZ2_INFANTRY_MACHINEGUN_12 = 37
MZ2_INFANTRY_MACHINEGUN_13 = 38
MZ2_SOLDIER_BLASTER_1 = 39
MZ2_SOLDIER_BLASTER_2 = 40
MZ2_SOLDIER_SHOTGUN_1 = 41
MZ2_SOLDIER_SHOTGUN_2 = 42
MZ2_SOLDIER_MACHINEGUN_1 = 43
MZ2_SOLDIER_MACHINEGUN_2 = 44
MZ2_GUNNER_MACHINEGUN_1 = 45
MZ2_GUNNER_MACHINEGUN_2 = 46
MZ2_GUNNER_MACHINEGUN_3 = 47
MZ2_GUNNER_MACHINEGUN_4 = 48
MZ2_GUNNER_MACHINEGUN_5 = 49
MZ2_GUNNER_MACHINEGUN_6 = 50
MZ2_GUNNER_MACHINEGUN_7 = 51
MZ2_GUNNER_MACHINEGUN_8 = 52
MZ2_GUNNER_GRENADE_1 = 53
MZ2_GUNNER_GRENADE_2 = 54
MZ2_GUNNER_GRENADE_3 = 55
MZ2_GUNNER_GRENADE_4 = 56
MZ2_CHICK_ROCKET_1 = 57
MZ2_FLYER_BLASTER_1 = 58
MZ2_FLYER_BLASTER_2 = 59
MZ2_MEDIC_BLASTER_1 = 60
MZ2_GLADIATOR_RAILGUN_1 = 61
MZ2_HOVER_BLASTER_1 = 62
MZ2_ACTOR_MACHINEGUN_1 = 63
MZ2_SUPERTANK_MACHINEGUN_1 = 64
MZ2_SUPERTANK_MACHINEGUN_2 = 65
MZ2_SUPERTANK_MACHINEGUN_3 = 66
MZ2_SUPERTANK_MACHINEGUN_4 = 67
MZ2_SUPERTANK_MACHINEGUN_5 = 68
MZ2_SUPERTANK_MACHINEGUN_6 = 69
MZ2_SUPERTANK_ROCKET_1 = 70
MZ2_SUPERTANK_ROCKET_2 = 71
MZ2_SUPERTANK_ROCKET_3 = 72
MZ2_BOSS2_MACHINEGUN_L1 = 73
MZ2_BOSS2_MACHINEGUN_L2 = 74
MZ2_BOSS2_MACHINEGUN_L3 = 75
MZ2_BOSS2_MACHINEGUN_L4 = 76
MZ2_BOSS2_MACHINEGUN_L5 = 77
MZ2_BOSS2_ROCKET_1 = 78
MZ2_BOSS2_ROCKET_2 = 79
MZ2_BOSS2_ROCKET_3 = 80
MZ2_BOSS2_ROCKET_4 = 81
MZ2_FLOAT_BLASTER_1 = 82
MZ2_SOLDIER_BLASTER_3 = 83
MZ2_SOLDIER_SHOTGUN_3 = 84
MZ2_SOLDIER_MACHINEGUN_3 = 85
MZ2_SOLDIER_BLASTER_4 = 86
MZ2_SOLDIER_SHOTGUN_4 = 87
MZ2_SOLDIER_MACHINEGUN_4 = 88
MZ2_SOLDIER_BLASTER_5 = 89
MZ2_SOLDIER_SHOTGUN_5 = 90
MZ2_SOLDIER_MACHINEGUN_5 = 91
MZ2_SOLDIER_BLASTER_6 = 92
MZ2_SOLDIER_SHOTGUN_6 = 93
MZ2_SOLDIER_MACHINEGUN_6 = 94
MZ2_SOLDIER_BLASTER_7 = 95
MZ2_SOLDIER_SHOTGUN_7 = 96
MZ2_SOLDIER_MACHINEGUN_7 = 97
MZ2_SOLDIER_BLASTER_8 = 98
MZ2_SOLDIER_SHOTGUN_8 = 99
MZ2_SOLDIER_MACHINEGUN_8 = 100
MZ2_MAKRON_BFG = 101
MZ2_MAKRON_BLASTER_1 = 102
MZ2_MAKRON_BLASTER_2 = 103
MZ2_MAKRON_BLASTER_3 = 104
MZ2_MAKRON_BLASTER_4 = 105
MZ2_MAKRON_BLASTER_5 = 106
MZ2_MAKRON_BLASTER_6 = 107
MZ2_MAKRON_BLASTER_7 = 108
MZ2_MAKRON_BLASTER_8 = 109
MZ2_MAKRON_BLASTER_9 = 110
MZ2_MAKRON_BLASTER_10 = 111
MZ2_MAKRON_BLASTER_11 = 112
MZ2_MAKRON_BLASTER_12 = 113
MZ2_MAKRON_BLASTER_13 = 114
MZ2_MAKRON_BLASTER_14 = 115
MZ2_MAKRON_BLASTER_15 = 116
MZ2_MAKRON_BLASTER_16 = 117
MZ2_MAKRON_BLASTER_17 = 118
MZ2_MAKRON_RAILGUN_1 = 119
MZ2_JORG_MACHINEGUN_L1 = 120
MZ2_JORG_MACHINEGUN_L2 = 121
MZ2_JORG_MACHINEGUN_L3 = 122
MZ2_JORG_MACHINEGUN_L4 = 123
MZ2_JORG_MACHINEGUN_L5 = 124
MZ2_JORG_MACHINEGUN_L6 = 125
MZ2_JORG_MACHINEGUN_R1 = 126
MZ2_JORG_MACHINEGUN_R2 = 127
MZ2_JORG_MACHINEGUN_R3 = 128
MZ2_JORG_MACHINEGUN_R4 = 129
MZ2_JORG_MACHINEGUN_R5 = 130
MZ2_JORG_MACHINEGUN_R6 = 131
MZ2_JORG_BFG_1 = 132
MZ2_BOSS2_MACHINEGUN_R1 = 133
MZ2_BOSS2_MACHINEGUN_R2 = 134
MZ2_BOSS2_MACHINEGUN_R3 = 135
MZ2_BOSS2_MACHINEGUN_R4 = 136
MZ2_BOSS2_MACHINEGUN_R5 = 137
MZ2_CARRIER_MACHINEGUN_L1 = 138
MZ2_CARRIER_MACHINEGUN_R1 = 139
MZ2_CARRIER_GRENADE = 140
MZ2_TURRET_MACHINEGUN = 141
MZ2_TURRET_ROCKET = 142
MZ2_TURRET_BLASTER = 143
MZ2_STALKER_BLASTER = 144
MZ2_DAEDALUS_BLASTER = 145
MZ2_MEDIC_BLASTER_2 = 146
MZ2_CARRIER_RAILGUN = 147
MZ2_WIDOW_DISRUPTOR = 148
MZ2_WIDOW_BLASTER = 149
MZ2_WIDOW_RAIL = 150
MZ2_WIDOW_PLASMABEAM = 151
MZ2_CARRIER_MACHINEGUN_L2 = 152
MZ2_CARRIER_MACHINEGUN_R2 = 153
MZ2_WIDOW_RAIL_LEFT = 154
MZ2_WIDOW_RAIL_RIGHT = 155
MZ2_WIDOW_BLASTER_SWEEP1 = 156
MZ2_WIDOW_BLASTER_SWEEP2 = 157
MZ2_WIDOW_BLASTER_SWEEP3 = 158
MZ2_WIDOW_BLASTER_SWEEP4 = 159
MZ2_WIDOW_BLASTER_SWEEP5 = 160
MZ2_WIDOW_BLASTER_SWEEP6 = 161
MZ2_WIDOW_BLASTER_SWEEP7 = 162
MZ2_WIDOW_BLASTER_SWEEP8 = 163
MZ2_WIDOW_BLASTER_SWEEP9 = 164
MZ2_WIDOW_BLASTER_100 = 165
MZ2_WIDOW_BLASTER_90 = 166
MZ2_WIDOW_BLASTER_80 = 167
MZ2_WIDOW_BLASTER_70 = 168
MZ2_WIDOW_BLASTER_60 = 169
MZ2_WIDOW_BLASTER_50 = 170
MZ2_WIDOW_BLASTER_40 = 171
MZ2_WIDOW_BLASTER_30 = 172
MZ2_WIDOW_BLASTER_20 = 173
MZ2_WIDOW_BLASTER_10 = 174
MZ2_WIDOW_BLASTER_0 = 175
MZ2_WIDOW_BLASTER_10L = 176
MZ2_WIDOW_BLASTER_20L = 177
MZ2_WIDOW_BLASTER_30L = 178
MZ2_WIDOW_BLASTER_40L = 179
MZ2_WIDOW_BLASTER_50L = 180
MZ2_WIDOW_BLASTER_60L = 181
MZ2_WIDOW_BLASTER_70L = 182
MZ2_WIDOW_RUN_1 = 183
MZ2_WIDOW_RUN_2 = 184
MZ2_WIDOW_RUN_3 = 185
MZ2_WIDOW_RUN_4 = 186
MZ2_WIDOW_RUN_5 = 187
MZ2_WIDOW_RUN_6 = 188
MZ2_WIDOW_RUN_7 = 189
MZ2_WIDOW_RUN_8 = 190
MZ2_CARRIER_ROCKET_1 = 191
MZ2_CARRIER_ROCKET_2 = 192
MZ2_CARRIER_ROCKET_3 = 193
MZ2_CARRIER_ROCKET_4 = 194
MZ2_WIDOW2_BEAMER_1 = 195
MZ2_WIDOW2_BEAMER_2 = 196
MZ2_WIDOW2_BEAMER_3 = 197
MZ2_WIDOW2_BEAMER_4 = 198
MZ2_WIDOW2_BEAMER_5 = 199
MZ2_WIDOW2_BEAM_SWEEP_1 = 200
MZ2_WIDOW2_BEAM_SWEEP_2 = 201
MZ2_WIDOW2_BEAM_SWEEP_3 = 202
MZ2_WIDOW2_BEAM_SWEEP_4 = 203
MZ2_WIDOW2_BEAM_SWEEP_5 = 204
MZ2_WIDOW2_BEAM_SWEEP_6 = 205
MZ2_WIDOW2_BEAM_SWEEP_7 = 206
MZ2_WIDOW2_BEAM_SWEEP_8 = 207
MZ2_WIDOW2_BEAM_SWEEP_9 = 208
MZ2_WIDOW2_BEAM_SWEEP_10 = 209
MZ2_WIDOW2_BEAM_SWEEP_11 = 210


class TempEvent(IntEnum):
    """The temporary entities: effects at a place apart from any entity,
    sent as their own messages. The numbers are the protocol's (and 22 is
    used in a map: never renumber)."""

    GUNSHOT = 0
    BLOOD = 1
    BLASTER = 2
    RAILTRAIL = 3
    SHOTGUN = 4
    EXPLOSION1 = 5
    EXPLOSION2 = 6
    ROCKET_EXPLOSION = 7
    GRENADE_EXPLOSION = 8
    SPARKS = 9
    SPLASH = 10
    BUBBLETRAIL = 11
    SCREEN_SPARKS = 12
    SHIELD_SPARKS = 13
    BULLET_SPARKS = 14
    LASER_SPARKS = 15
    PARASITE_ATTACK = 16
    ROCKET_EXPLOSION_WATER = 17
    GRENADE_EXPLOSION_WATER = 18
    MEDIC_CABLE_ATTACK = 19
    BFG_EXPLOSION = 20
    BFG_BIGEXPLOSION = 21
    BOSSTPORT = 22
    BFG_LASER = 23
    GRAPPLE_CABLE = 24
    WELDING_SPARKS = 25
    GREENBLOOD = 26
    BLUEHYPERBLASTER = 27
    PLASMA_EXPLOSION = 28
    TUNNEL_SPARKS = 29
    # Ground Zero's
    BLASTER2 = 30
    RAILTRAIL2 = 31
    FLAME = 32
    LIGHTNING = 33
    DEBUGTRAIL = 34
    PLAIN_EXPLOSION = 35
    FLASHLIGHT = 36
    FORCEWALL = 37
    HEATBEAM = 38
    MONSTER_HEATBEAM = 39
    STEAM = 40
    BUBBLETRAIL2 = 41
    MOREBLOOD = 42
    HEATBEAM_SPARKS = 43
    HEATBEAM_STEAM = 44
    CHAINFIST_SMOKE = 45
    ELECTRIC_SPARKS = 46
    TRACKER_EXPLOSION = 47
    TELEPORT_EFFECT = 48
    DBALL_GOAL = 49
    WIDOWBEAMOUT = 50
    NUKEBLAST = 51
    WIDOWSPLASH = 52
    EXPLOSION1_BIG = 53
    EXPLOSION1_NP = 54
    FLECHETTE = 55


# the splashes' colours
SPLASH_UNKNOWN = 0
SPLASH_SPARKS = 1
SPLASH_BLUE_WATER = 2
SPLASH_BROWN_WATER = 3
SPLASH_SLIME = 4
SPLASH_LAVA = 5
SPLASH_BLOOD = 6

# the sound channels: 0 never replaces a sound; 1 to 7 replace the sound
# playing on that channel
CHAN_AUTO = 0
CHAN_WEAPON = 1
CHAN_VOICE = 2
CHAN_ITEM = 3
CHAN_BODY = 4
# the channels' modifier bits
CHAN_NO_PHS_ADD = 8  # sent to every client, not just those who could hear it
CHAN_RELIABLE = 16  # sent reliably, not in the datagram

# the sounds' attenuations
ATTN_NONE = 0  # full volume all over the level
ATTN_NORM = 1
ATTN_IDLE = 2
ATTN_STATIC = 3  # fades very quickly with distance

# the player's stats' indexes (PlayerState.stats)
STAT_HEALTH_ICON = 0
STAT_HEALTH = 1
STAT_AMMO_ICON = 2
STAT_AMMO = 3
STAT_ARMOR_ICON = 4
STAT_ARMOR = 5
STAT_SELECTED_ICON = 6
STAT_PICKUP_ICON = 7
STAT_PICKUP_STRING = 8
STAT_TIMER_ICON = 9
STAT_TIMER = 10
STAT_HELPICON = 11
STAT_SELECTED_ITEM = 12
STAT_LAYOUTS = 13
STAT_FRAGS = 14
STAT_FLASHES = 15  # cleared each frame: 1 health, 2 armour
STAT_CHASE = 16
STAT_SPECTATOR = 17
MAX_STATS = 32

# the dmflags cvar's bits
DF_NO_HEALTH = 0x00000001
DF_NO_ITEMS = 0x00000002
DF_WEAPONS_STAY = 0x00000004
DF_NO_FALLING = 0x00000008
DF_INSTANT_ITEMS = 0x00000010
DF_SAME_LEVEL = 0x00000020
DF_SKINTEAMS = 0x00000040
DF_MODELTEAMS = 0x00000080
DF_NO_FRIENDLY_FIRE = 0x00000100
DF_SPAWN_FARTHEST = 0x00000200
DF_FORCE_RESPAWN = 0x00000400
DF_NO_ARMOR = 0x00000800
DF_ALLOW_EXIT = 0x00001000
DF_INFINITE_AMMO = 0x00002000
DF_QUAD_DROP = 0x00004000
DF_FIXED_FOV = 0x00008000
# the Reckoning's
DF_QUADFIRE_DROP = 0x00010000
# Ground Zero's
DF_NO_MINES = 0x00020000
DF_NO_STACK_DOUBLE = 0x00040000
DF_NO_NUKES = 0x00080000
DF_NO_SPHERES = 0x00100000

# The config strings: what the server tells every client, each at most
# MAX_QPATH characters.
CS_NAME = 0
CS_CDTRACK = 1
CS_SKY = 2
CS_SKYAXIS = 3  # "%f %f %f"
CS_SKYROTATE = 4
CS_STATUSBAR = 5  # the status bar's layout program
CS_STATUSBAR_END = 29
CS_AIRACCEL = 29  # the air's acceleration
CS_MAXCLIENTS = 30
CS_MAPCHECKSUM = 31  # to catch changed maps
CS_MODELS = 32
CS_SOUNDS = CS_MODELS + MAX_MODELS
CS_IMAGES = CS_SOUNDS + MAX_SOUNDS
CS_LIGHTS = CS_IMAGES + MAX_IMAGES
CS_ITEMS = CS_LIGHTS + MAX_LIGHTSTYLES
CS_PLAYERSKINS = CS_ITEMS + MAX_ITEMS
CS_GENERAL = CS_PLAYERSKINS + MAX_CLIENTS
MAX_CONFIGSTRINGS = CS_GENERAL + MAX_GENERAL


def statusbar_space(index: int) -> int:
    """The room the status bar's layout has from config string index on:
    it may run on into the following ones, up to CS_STATUSBAR_END."""
    return (CS_STATUSBAR_END - index) * MAX_QPATH


class EntityEvent(IntEnum):
    """An entity's event (EntityState.event): sent for one frame only."""

    NONE = 0
    ITEM_RESPAWN = 1
    FOOTSTEP = 2
    FALLSHORT = 3
    FALL = 4
    FALLFAR = 5
    PLAYER_TELEPORT = 6
    OTHER_TELEPORT = 7


@dataclass(slots=True, eq=False)
class EntityState:
    """What the server sends the clients about an entity, for them to draw
    it."""

    number: int = 0  # the entity's index
    origin: np.ndarray = field(default_factory=_vec3)
    angles: np.ndarray = field(default_factory=_vec3)
    old_origin: np.ndarray = field(default_factory=_vec3)  # for the lerp
    modelindex: int = 0
    modelindex2: int = 0  # weapons, CTF flags and the like
    modelindex3: int = 0
    modelindex4: int = 0
    frame: int = 0
    skinnum: int = 0
    effects: int = 0  # EF_ (unsigned)
    renderfx: int = 0  # RF_
    # for the client's prediction: 8 * (bits 0 to 4) is the x and y radius,
    # 8 * (bits 5 to 9) the z down, 8 * (bits 10 to 15) the z up; set when
    # the entity is linked
    solid: int = 0
    sound: int = 0  # the looping sound, to be sure it stops
    event: int = 0  # muzzle flashes, footsteps and the like: one frame

    def copy_from(self, other: "EntityState") -> None:
        """The C's struct assignment: the vectors copied by value."""
        self.number = other.number
        self.origin = np.array(other.origin, dtype=np.float32)
        self.angles = np.array(other.angles, dtype=np.float32)
        self.old_origin = np.array(other.old_origin, dtype=np.float32)
        self.modelindex = other.modelindex
        self.modelindex2 = other.modelindex2
        self.modelindex3 = other.modelindex3
        self.modelindex4 = other.modelindex4
        self.frame = other.frame
        self.skinnum = other.skinnum
        self.effects = other.effects
        self.renderfx = other.renderfx
        self.solid = other.solid
        self.sound = other.sound
        self.event = other.event


@dataclass(slots=True, eq=False)
class PlayerState:
    """What the client needs, besides the movement's state, to draw the
    player's view. Sent ten times a second; the movement's state changes
    with the client's frames."""

    pmove: PmoveState = field(default_factory=PmoveState)  # for the prediction
    # not sent exactly
    viewangles: np.ndarray = field(default_factory=_vec3)  # for fixed views
    viewoffset: np.ndarray = field(default_factory=_vec3)  # added to the origin
    # added to the view's direction: the weapons' kicks, the pain, ...
    kick_angles: np.ndarray = field(default_factory=_vec3)
    gunangles: np.ndarray = field(default_factory=_vec3)
    gunoffset: np.ndarray = field(default_factory=_vec3)
    gunindex: int = 0  # 0: no weapon model
    gunframe: int = 0
    blend: np.ndarray = field(default_factory=lambda: np.zeros(4, dtype=np.float32))  # RGBA
    fov: float = 90.0  # horizontal
    rdflags: int = 0  # RDF_
    stats: list[int] = field(default_factory=lambda: [0] * MAX_STATS)  # shorts, for the HUD

    def clear(self) -> None:
        """Everything as new (the C's memset)."""
        self.pmove = PmoveState()
        self.viewangles = _vec3()
        self.viewoffset = _vec3()
        self.kick_angles = _vec3()
        self.gunangles = _vec3()
        self.gunoffset = _vec3()
        self.gunindex = 0
        self.gunframe = 0
        self.blend = np.zeros(4, dtype=np.float32)
        self.fov = 90.0
        self.rdflags = 0
        self.stats = [0] * MAX_STATS
