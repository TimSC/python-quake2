"""The standing Makron (Yamagi's monster/boss3/boss3.c): it cycles in place
until it's used, then teleports away (the end of the first unit).

The functions keep their C names: the save games name the callbacks, and the
spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import Any

from quake2.engine import shared
from quake2.game import local, main, utils
from quake2.game.edict import SOLID_BBOX
from quake2.game.monsters import boss32_frames


def boss3_use(ent: Any, other: Any, activator: Any) -> None:
    if not ent:
        return
    gi = main.game.gi
    gi.write_byte(local.SVC_TEMP_ENTITY)
    gi.write_byte(shared.TempEvent.BOSSTPORT)
    gi.write_position(ent.s.origin)
    gi.multicast(ent.s.origin, shared.Multicast.PVS)
    utils.free_edict(ent)


def boss3_stand_think(ent: Any) -> None:
    if not ent:
        return
    if ent.s.frame == boss32_frames.FRAME_stand260:
        ent.s.frame = boss32_frames.FRAME_stand201
    else:
        ent.s.frame += 1
    ent.nextthink = main.game.level.time + local.FRAMETIME


def spawn_monster_boss3_stand(self: Any) -> None:
    if not self:
        return
    if main.game.deathmatch.value:
        utils.free_edict(self)
        return
    self.movetype = local.MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.model = "models/monsters/boss3/rider/tris.md2"
    self.s.modelindex = main.game.gi.modelindex(self.model)
    self.s.frame = boss32_frames.FRAME_stand201
    main.game.gi.soundindex("misc/bigtele.wav")
    self.mins[:] = (-32, -32, 0)
    self.maxs[:] = (32, 32, 90)
    self.use = boss3_use
    self.think = boss3_stand_think
    self.nextthink = main.game.level.time + local.FRAMETIME
    main.game.gi.linkentity(self)
