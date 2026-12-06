"""Damage (from Yamagi's game/header/local.h): ``deal_damage``'s flags, the
means of death for the obituaries, the gib types and the gibs a frame, and
the bullets' and pellets' spreads.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

DEFAULT_BULLET_HSPREAD = 300
DEFAULT_BULLET_VSPREAD = 500
DEFAULT_SHOTGUN_HSPREAD = 1000
DEFAULT_SHOTGUN_VSPREAD = 500
DEFAULT_DEATHMATCH_SHOTGUN_COUNT = 12
DEFAULT_SHOTGUN_COUNT = 12
DEFAULT_SSHOTGUN_COUNT = 20

# deal_damage's dflags
DAMAGE_RADIUS = 1  # indirect (from a nearby explosion)
DAMAGE_NO_ARMOR = 2  # armor does not protect from it
DAMAGE_ENERGY = 4  # from an energy weapon
DAMAGE_NO_KNOCKBACK = 8  # moves the view angles, not the velocity
DAMAGE_BULLET = 16  # from a bullet (for ricochets)
DAMAGE_NO_PROTECTION = 32  # kills godmode, armor, everything

# gib types
GIB_ORGANIC = 0
GIB_METALLIC = 1

# the gibs and debris a frame (Yamagi's)
MAX_GIBS = 20
MAX_DEBRIS = 20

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
