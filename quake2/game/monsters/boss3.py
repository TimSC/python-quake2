"""The standing Makron (Yamagi's monster/boss3/boss3.c): it cycles in place
until it's used, then teleports away (the end of the first unit).

The functions keep their C names: the save games name the callbacks, and the
spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING

from quake2.game import utils
from quake2.game.api import SVC_TEMP_ENTITY
from quake2.game.edict import MOVETYPE_STEP, SOLID_BBOX, Edict
from quake2.game.monsters import boss32_frames
from quake2.game.state import FRAMETIME
from quake2.shared.effects import TempEvent
from quake2.shared.game_api import Multicast

if TYPE_CHECKING:
    from quake2.game.main import Game


def boss3_use(game: "Game", ent: Edict, other: Edict, activator: Edict | None) -> None:
    if not ent:
        return
    gi = game.gi
    gi.write_byte(SVC_TEMP_ENTITY)
    gi.write_byte(TempEvent.BOSSTPORT)
    gi.write_position(ent.s.origin)
    gi.multicast(ent.s.origin, Multicast.PVS)
    utils.free_edict(game, ent)


def boss3_stand_think(game: "Game", ent: Edict) -> None:
    if not ent:
        return
    if ent.s.frame == boss32_frames.FRAME_stand260:
        ent.s.frame = boss32_frames.FRAME_stand201
    else:
        ent.s.frame += 1
    ent.nextthink = game.level.time + FRAMETIME


def spawn_monster_boss3_stand(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.deathmatch.value:
        utils.free_edict(game, self)
        return
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.model = "models/monsters/boss3/rider/tris.md2"
    self.s.modelindex = game.gi.modelindex(self.model)
    self.s.frame = boss32_frames.FRAME_stand201
    game.gi.soundindex("misc/bigtele.wav")
    self.mins[:] = (-32, -32, 0)
    self.maxs[:] = (32, 32, 90)
    self.use = boss3_use
    self.think = boss3_stand_think
    self.nextthink = game.level.time + FRAMETIME
    game.gi.linkentity(self)
