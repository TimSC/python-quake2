"""The brushes' contents, the surfaces' flags and the contents' masks
(Yamagi's shared.h): stored in the maps, so they are the C's.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""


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
