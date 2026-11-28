"""The standing Makron (Yamagi's monster/boss3/boss3.c): it cycles in place
until it's used, then teleports away (the end of the first unit).

The functions keep their C names: the save games name the callbacks, and the
spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import Any

from common.header import shared
from game import g_main, g_utils
from game.header import local
from game.header.game import SOLID_BBOX
from game.monster.boss3 import boss32_h


def Use_Boss3(ent: Any, other: Any, activator: Any) -> None:  # noqa: N802
    if not ent:
        return
    gi = g_main.gi
    gi.WriteByte(local.svc_temp_entity)
    gi.WriteByte(shared.temp_event_t.TE_BOSSTPORT.value)
    gi.WritePosition(ent.s.origin)
    gi.multicast(ent.s.origin, shared.multicast_t.MULTICAST_PVS.value)
    g_utils.G_FreeEdict(ent)


def Think_Boss3Stand(ent: Any) -> None:  # noqa: N802
    if not ent:
        return
    if ent.s.frame == boss32_h.FRAME_stand260:
        ent.s.frame = boss32_h.FRAME_stand201
    else:
        ent.s.frame += 1
    ent.nextthink = g_main.level.time + local.FRAMETIME


def SP_monster_boss3_stand(self: Any) -> None:  # noqa: N802
    if not self:
        return
    if g_main.deathmatch.value:
        g_utils.G_FreeEdict(self)
        return
    self.movetype = local.MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.model = "models/monsters/boss3/rider/tris.md2"
    self.s.modelindex = g_main.gi.modelindex(self.model)
    self.s.frame = boss32_h.FRAME_stand201
    g_main.gi.soundindex("misc/bigtele.wav")
    self.mins[:] = (-32, -32, 0)
    self.maxs[:] = (32, 32, 90)
    self.use = Use_Boss3
    self.think = Think_Boss3Stand
    self.nextthink = g_main.level.time + local.FRAMETIME
    g_main.gi.linkentity(self)
