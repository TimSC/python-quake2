"""Gibs, debris and explosions (Yamagi's g_misc.c): the pieces a body or a
brush breaks into, how they fly and fade, and the explosions that replace
what blew up. Yamagi limits how many are thrown a frame.

The vectors keep the port's types (lists, float32 arrays): where the gibs fly
depends on the rounding.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game import utils
from quake2.game.api import SVC_TEMP_ENTITY
from quake2.game.damage import GIB_ORGANIC, MAX_DEBRIS, MAX_GIBS
from quake2.game.edict import (
    ANIM_DEATH,
    DAMAGE_NO,
    DAMAGE_YES,
    FL_NO_KNOCKBACK,
    MOVETYPE_BOUNCE,
    MOVETYPE_TOSS,
    SOLID_BBOX,
    SOLID_NOT,
    SVF_DEADMONSTER,
    SVF_MONSTER,
    Edict,
)
from quake2.game.random_numbers import crandom, random
from quake2.game.state import FRAMETIME
from quake2.shared import vectors
from quake2.shared.collision import CollisionSurface, Plane
from quake2.shared.contents import MASK_SHOT
from quake2.shared.effects import EF_FLIES, EF_GIB, TempEvent
from quake2.shared.game_api import ATTN_NORM, CHAN_VOICE, Multicast
from quake2.shared.vectors import YAW

if TYPE_CHECKING:
    from quake2.game.main import Game


def random_avelocity(game: "Game", ent: Edict, scale: float) -> None:
    ent.avelocity[0] = random(game) * scale
    ent.avelocity[1] = random(game) * scale
    ent.avelocity[2] = random(game) * scale


def _temp_explosion(game: "Game", ent: Edict, event: int) -> None:
    gi = game.gi
    gi.write_byte(SVC_TEMP_ENTITY)
    gi.write_byte(event)
    gi.write_position(ent.s.origin)
    gi.multicast(ent.s.origin, Multicast.PVS)


def velocity_for_damage(game: "Game", damage: int, v: Any) -> None:
    """A gib's random velocity, up, faster for more damage."""
    v[0] = 100.0 * crandom(game)
    v[1] = 100.0 * crandom(game)
    v[2] = 200.0 + 100.0 * random(game)
    vectors.vector_scale(v, 0.7 if damage < 50 else 1.2, v)


def clip_gib_velocity(ent: Edict) -> None:
    """No more than 300 across; between 200 and 500 up."""
    if not ent:
        return
    velocity = ent.velocity
    for i in (0, 1):
        if velocity[i] < -300:
            velocity[i] = -300
        elif velocity[i] > 300:
            velocity[i] = 300
    if velocity[2] < 200:
        velocity[2] = 200  # always some upwards
    elif velocity[2] > 500:
        velocity[2] = 500


def gib_think(game: "Game", self: Edict) -> None:
    """A bit of meat squashes on the floor, then goes."""
    if not self:
        return
    self.s.frame += 1
    self.nextthink = game.level.time + FRAMETIME
    if self.s.frame == 10:
        self.think = utils.free_edict
        self.nextthink = game.level.time + 8 + random(game) * 10


def gib_touch(game: "Game", self: Edict, other: Edict, plane: Plane | None,
              surf: CollisionSurface | None) -> None:
    """A gib lands (once on the ground): it lies along the floor."""
    if not self or not self.groundentity:
        return
    right = [0, 0, 0]
    self.touch = None
    if plane:
        game.gi.sound(self, CHAN_VOICE, game.gi.soundindex("misc/fhit3.wav"), 1,
                      ATTN_NORM, 0)
        normal_angles = utils.vector_to_angles(plane.normal)
        vectors.angle_vectors(normal_angles, None, right, None)
        self.s.angles[:] = utils.vector_to_angles(right)
        if self.s.modelindex == game.sm_meat_index:
            self.s.frame += 1
            self.think = gib_think
            self.nextthink = game.level.time + FRAMETIME


def gib_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
            point: Any) -> None:
    if self:
        utils.free_edict(game, self)


def _gib_motion(ent: Edict, gib_type: int) -> float:
    # organic gibs fall and land; the rest bounce: the velocity's scale
    if gib_type == GIB_ORGANIC:
        ent.movetype = MOVETYPE_TOSS
        ent.touch = gib_touch
        return 0.5
    ent.movetype = MOVETYPE_BOUNCE
    return 1.0


def throw_gib(game: "Game", self: Edict, gibname: str | None, damage: int, gib_type: int) -> None:
    """A gib from somewhere in an entity's box (at most MAX_GIBS a frame)."""
    if not self or gibname is None:
        return
    damage_velocity = np.zeros(3, dtype=np.float32)
    origin = np.zeros(3, dtype=np.float32)
    size = np.zeros(3, dtype=np.float32)
    if game.gibs_this_frame >= MAX_GIBS:
        return
    gib = utils.spawn_optional(game)
    if not gib:
        return
    game.gibs_this_frame += 1
    vectors.vector_scale(self.size, 0.5, size)
    vectors.vector_add(self.absmin, size, origin)
    for i in range(3):
        gib.s.origin[i] = origin[i] + crandom(game) * size[i]
    game.gi.setmodel(gib, gibname)
    gib.solid = SOLID_BBOX
    gib.svflags = SVF_DEADMONSTER
    gib.s.effects |= EF_GIB
    gib.flags |= FL_NO_KNOCKBACK
    gib.takedamage = DAMAGE_YES
    gib.die = gib_die
    gib.health = 250
    scale = _gib_motion(gib, gib_type)
    velocity_for_damage(game, damage, damage_velocity)
    vectors.vector_ma(self.velocity, scale, damage_velocity, gib.velocity)
    clip_gib_velocity(gib)
    random_avelocity(game, gib, 600)
    gib.think = utils.free_edict
    gib.nextthink = game.level.time + 10 + random(game) * 10
    game.gi.linkentity(gib)


def throw_head(game: "Game", self: Edict, gibname: str | None, damage: int, gib_type: int) -> None:
    """The entity itself becomes its head, thrown."""
    if not self or gibname is None:
        return
    damage_velocity = np.zeros(3, dtype=np.float32)
    self.s.skinnum = 0
    self.s.frame = 0
    vectors.vector_clear(self.mins)
    vectors.vector_clear(self.maxs)
    self.s.modelindex2 = 0
    game.gi.setmodel(self, gibname)
    self.solid = SOLID_BBOX
    self.s.effects |= EF_GIB
    self.s.effects &= ~EF_FLIES
    self.s.sound = 0
    self.flags |= FL_NO_KNOCKBACK
    self.svflags &= ~SVF_MONSTER
    self.takedamage = DAMAGE_YES
    self.targetname = None
    self.die = gib_die
    self.clipmask = MASK_SHOT
    scale = _gib_motion(self, gib_type)
    velocity_for_damage(game, damage, damage_velocity)
    vectors.vector_ma(self.velocity, scale, damage_velocity, self.velocity)
    clip_gib_velocity(self)
    self.avelocity[YAW] = crandom(game) * 600
    self.think = utils.free_edict
    self.nextthink = game.level.time + 10 + random(game) * 10
    game.gi.linkentity(self)


def throw_client_head(game: "Game", self: Edict, damage: int) -> None:
    """A gibbed player (or a body in the queue) becomes a head or skull."""
    if not self:
        return
    damage_velocity = np.zeros(3, dtype=np.float32)
    if game.random.randk() & 1:
        gibname = "models/objects/gibs/head2/tris.md2"
        self.s.skinnum = 1  # the player's skin
    else:
        gibname = "models/objects/gibs/skull/tris.md2"
        self.s.skinnum = 0
    self.s.origin[2] += 32
    self.s.frame = 0
    game.gi.setmodel(self, gibname)
    vectors.vector_set(self.mins, -16, -16, 0)
    vectors.vector_set(self.maxs, 16, 16, 16)
    self.takedamage = DAMAGE_NO
    self.solid = SOLID_BBOX
    self.s.effects = EF_GIB
    self.s.sound = 0
    self.flags |= FL_NO_KNOCKBACK
    self.clipmask = MASK_SHOT
    self.movetype = MOVETYPE_BOUNCE
    velocity_for_damage(game, damage, damage_velocity)
    vectors.vector_add(self.velocity, damage_velocity, self.velocity)
    if self.client:  # the bodies in the queue have none
        self.client.anim_priority = ANIM_DEATH
        self.client.anim_end = self.s.frame
    else:
        self.think = None
        self.nextthink = 0
    game.gi.linkentity(self)


def debris_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
               point: Any) -> None:
    if self:
        utils.free_edict(game, self)


def throw_debris(game: "Game", self: Edict, modelname: str | None, speed: float,
                 origin: Any) -> None:
    """A chunk thrown from a point (at most MAX_DEBRIS a frame)."""
    if not self or modelname is None:
        return
    v = np.zeros(3, dtype=np.float32)
    if game.debris_this_frame >= MAX_DEBRIS:
        return
    chunk = utils.spawn_optional(game)
    if not chunk:
        return
    game.debris_this_frame += 1
    vectors.vector_copy(origin, chunk.s.origin)
    game.gi.setmodel(chunk, modelname)
    v[0] = 100 * crandom(game)
    v[1] = 100 * crandom(game)
    v[2] = 100 + 100 * crandom(game)
    vectors.vector_ma(self.velocity, speed, v, chunk.velocity)
    chunk.movetype = MOVETYPE_BOUNCE
    chunk.solid = SOLID_NOT
    random_avelocity(game, chunk, 600)
    chunk.think = utils.free_edict
    chunk.nextthink = game.level.time + 5 + random(game) * 5
    chunk.s.frame = 0
    chunk.flags = 0
    chunk.classname = "debris"
    chunk.takedamage = DAMAGE_YES
    chunk.die = debris_die
    chunk.health = 250
    game.gi.linkentity(chunk)


def become_explosion1(game: "Game", self: Edict) -> None:
    if not self:
        return
    _temp_explosion(game, self, TempEvent.EXPLOSION1)
    utils.free_edict(game, self)


def become_explosion2(game: "Game", self: Edict) -> None:
    if not self:
        return
    _temp_explosion(game, self, TempEvent.EXPLOSION2)
    utils.free_edict(game, self)
