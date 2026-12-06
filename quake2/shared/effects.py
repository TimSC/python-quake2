"""The entities' effects, render flags and events, the muzzle flashes and
the temporary entities (Yamagi's shared.h): sent to the clients, so they
are the protocol's.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from enum import IntEnum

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
