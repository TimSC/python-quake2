"""The items' kinds and flags (from Yamagi's game/header/local.h): an
item's flags and spawnflags, the ammo, armor and power armor types, the
weapons' view models and a weapon's state.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from enum import IntEnum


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
