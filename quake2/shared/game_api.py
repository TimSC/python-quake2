"""The game's API's definitions (Yamagi's shared.h): the print levels, the
multicasts, the cvars, the sound channels and attenuations, the stats,
the dmflags, and the entity and player states the server sends.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from dataclasses import dataclass, field
from enum import IntEnum

import numpy as np

from quake2.shared.movement import PmoveState
from quake2.shared.vectors import zero_vector

# the game's print levels
PRINT_LOW = 0  # pickup messages
PRINT_MEDIUM = 1  # death messages
PRINT_HIGH = 2  # critical messages
PRINT_CHAT = 3  # chat messages


class Multicast(IntEnum):
    """Who gi.multicast() sends to; the _R kinds reliably."""

    ALL = 0
    PHS = 1  # those who could hear the origin
    PVS = 2  # those who could see it
    ALL_R = 3
    PHS_R = 4
    PVS_R = 5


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


# what gi.BoxEdicts() returns: solid or trigger entities
AREA_SOLID = 1
AREA_TRIGGERS = 2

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


@dataclass(slots=True, eq=False)
class EntityState:
    """What the server sends the clients about an entity, for them to draw
    it."""

    number: int = 0  # the entity's index
    origin: np.ndarray = field(default_factory=zero_vector)
    angles: np.ndarray = field(default_factory=zero_vector)
    old_origin: np.ndarray = field(default_factory=zero_vector)  # for the lerp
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
    viewangles: np.ndarray = field(default_factory=zero_vector)  # for fixed views
    viewoffset: np.ndarray = field(default_factory=zero_vector)  # added to the origin
    # added to the view's direction: the weapons' kicks, the pain, ...
    kick_angles: np.ndarray = field(default_factory=zero_vector)
    gunangles: np.ndarray = field(default_factory=zero_vector)
    gunoffset: np.ndarray = field(default_factory=zero_vector)
    gunindex: int = 0  # 0: no weapon model
    gunframe: int = 0
    blend: np.ndarray = field(default_factory=lambda: np.zeros(4, dtype=np.float32))  # RGBA
    fov: float = 90.0  # horizontal
    rdflags: int = 0  # RDF_
    stats: list[int] = field(default_factory=lambda: [0] * MAX_STATS)  # shorts, for the HUD

    def clear(self) -> None:
        """Everything as new (the C's memset)."""
        self.pmove = PmoveState()
        self.viewangles = zero_vector()
        self.viewoffset = zero_vector()
        self.kick_angles = zero_vector()
        self.gunangles = zero_vector()
        self.gunoffset = zero_vector()
        self.gunindex = 0
        self.gunframe = 0
        self.blend = np.zeros(4, dtype=np.float32)
        self.fov = 90.0
        self.rdflags = 0
        self.stats = [0] * MAX_STATS
