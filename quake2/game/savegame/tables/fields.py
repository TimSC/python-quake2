"""The fields the spawns set and the save games store (Yamagi's
savegame/tables/*fields.h), in the C's order: the save files keep it.

Copyright (C) 1997-2001 Id Software, Inc.; Copyright (C) 2011 Yamagi
Burmeister; GPL version 2 or later.
"""

from dataclasses import dataclass
from enum import IntEnum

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


# an entity's: the map's keys, and its pointers saved by name or index
ENTITY = (
    Field("classname", FieldType.LSTRING),
    Field("model", FieldType.LSTRING),
    Field("spawnflags", FieldType.INT),
    Field("speed", FieldType.FLOAT),
    Field("accel", FieldType.FLOAT),
    Field("decel", FieldType.FLOAT),
    Field("target", FieldType.LSTRING),
    Field("targetname", FieldType.LSTRING),
    Field("pathtarget", FieldType.LSTRING),
    Field("deathtarget", FieldType.LSTRING),
    Field("killtarget", FieldType.LSTRING),
    Field("combattarget", FieldType.LSTRING),
    Field("message", FieldType.LSTRING),
    Field("team", FieldType.LSTRING),
    Field("wait", FieldType.FLOAT),
    Field("delay", FieldType.FLOAT),
    Field("random", FieldType.FLOAT),
    Field("move_origin", FieldType.VECTOR),
    Field("move_angles", FieldType.VECTOR),
    Field("style", FieldType.INT),
    Field("count", FieldType.INT),
    Field("health", FieldType.INT),
    Field("sounds", FieldType.INT),
    Field("light", FieldType.IGNORE, path=None),
    Field("dmg", FieldType.INT),
    Field("mass", FieldType.INT),
    Field("volume", FieldType.FLOAT),
    Field("attenuation", FieldType.FLOAT),
    Field("map", FieldType.LSTRING),
    Field("origin", FieldType.VECTOR, path="s.origin"),
    Field("angles", FieldType.VECTOR, path="s.angles"),
    Field("angle", FieldType.ANGLEHACK, path="s.angles"),
    Field("goalentity", FieldType.EDICT, flags=FFL_NOSPAWN),
    Field("movetarget", FieldType.EDICT, flags=FFL_NOSPAWN),
    Field("enemy", FieldType.EDICT, flags=FFL_NOSPAWN),
    Field("oldenemy", FieldType.EDICT, flags=FFL_NOSPAWN),
    Field("activator", FieldType.EDICT, flags=FFL_NOSPAWN),
    Field("groundentity", FieldType.EDICT, flags=FFL_NOSPAWN),
    Field("teamchain", FieldType.EDICT, flags=FFL_NOSPAWN),
    Field("teammaster", FieldType.EDICT, flags=FFL_NOSPAWN),
    Field("owner", FieldType.EDICT, flags=FFL_NOSPAWN),
    Field("mynoise", FieldType.EDICT, flags=FFL_NOSPAWN),
    Field("mynoise2", FieldType.EDICT, flags=FFL_NOSPAWN),
    Field("target_ent", FieldType.EDICT, flags=FFL_NOSPAWN),
    Field("chain", FieldType.EDICT, flags=FFL_NOSPAWN),
    Field("prethink", FieldType.FUNCTION, flags=FFL_NOSPAWN),
    Field("think", FieldType.FUNCTION, flags=FFL_NOSPAWN),
    Field("blocked", FieldType.FUNCTION, flags=FFL_NOSPAWN),
    Field("touch", FieldType.FUNCTION, flags=FFL_NOSPAWN),
    Field("use", FieldType.FUNCTION, flags=FFL_NOSPAWN),
    Field("pain", FieldType.FUNCTION, flags=FFL_NOSPAWN),
    Field("die", FieldType.FUNCTION, flags=FFL_NOSPAWN),
    Field("stand", FieldType.FUNCTION, path="monsterinfo.stand", flags=FFL_NOSPAWN),
    Field("idle", FieldType.FUNCTION, path="monsterinfo.idle", flags=FFL_NOSPAWN),
    Field("search", FieldType.FUNCTION, path="monsterinfo.search", flags=FFL_NOSPAWN),
    Field("walk", FieldType.FUNCTION, path="monsterinfo.walk", flags=FFL_NOSPAWN),
    Field("run", FieldType.FUNCTION, path="monsterinfo.run", flags=FFL_NOSPAWN),
    Field("dodge", FieldType.FUNCTION, path="monsterinfo.dodge", flags=FFL_NOSPAWN),
    Field("attack", FieldType.FUNCTION, path="monsterinfo.attack", flags=FFL_NOSPAWN),
    Field("melee", FieldType.FUNCTION, path="monsterinfo.melee", flags=FFL_NOSPAWN),
    Field("sight", FieldType.FUNCTION, path="monsterinfo.sight", flags=FFL_NOSPAWN),
    Field("checkattack", FieldType.FUNCTION, path="monsterinfo.checkattack", flags=FFL_NOSPAWN),
    Field("currentmove", FieldType.MMOVE, path="monsterinfo.currentmove", flags=FFL_NOSPAWN),
    Field("endfunc", FieldType.FUNCTION, path="moveinfo.endfunc", flags=FFL_NOSPAWN),
    Field("item", FieldType.ITEM),
)

# the level's pointers
LEVEL = (
    Field("changemap", FieldType.LSTRING),
    Field("sight_client", FieldType.EDICT),
    Field("sight_entity", FieldType.EDICT),
    Field("sound_entity", FieldType.EDICT),
    Field("sound2_entity", FieldType.EDICT),
)

# a client's items (the coop respawn's since the third version)
CLIENT = (
    Field("pers.weapon", FieldType.ITEM),
    Field("pers.lastweapon", FieldType.ITEM),
    Field("newweapon", FieldType.ITEM),
    Field("resp.coop_respawn.weapon", FieldType.ITEM, save_ver=3),
    Field("resp.coop_respawn.lastweapon", FieldType.ITEM, save_ver=3),
)

# the map's keys that set no entity field (SpawnTemp)
SPAWN_TEMP = (
    Field("lip", FieldType.INT),
    Field("distance", FieldType.INT),
    Field("height", FieldType.INT),
    Field("noise", FieldType.LSTRING),
    Field("pausetime", FieldType.FLOAT),
    Field("item", FieldType.LSTRING),
    Field("gravity", FieldType.LSTRING),
    Field("sky", FieldType.LSTRING),
    Field("skyrotate", FieldType.FLOAT),
    Field("skyaxis", FieldType.VECTOR),
    Field("minyaw", FieldType.FLOAT),
    Field("maxyaw", FieldType.FLOAT),
    Field("minpitch", FieldType.FLOAT),
    Field("maxpitch", FieldType.FLOAT),
    Field("music", FieldType.LSTRING),
    Field("nextmap", FieldType.LSTRING),
)
