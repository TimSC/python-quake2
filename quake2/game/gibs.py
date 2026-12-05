"""Gibs, debris and explosions (Yamagi's g_misc.c): the pieces a body or a
brush breaks into, how they fly and fade, and the explosions that replace
what blew up. Yamagi limits how many are thrown a frame.

The vectors keep the port's types (lists, float32 arrays): where the gibs fly
depends on the rounding.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import Any

import numpy as np

from quake2.engine import rand, shared, vectors
from quake2.engine.shared import YAW
from quake2.game import local, main, utils
from quake2.game.edict import (
    SOLID_BBOX,
    SOLID_NOT,
    SVF_DEADMONSTER,
    SVF_MONSTER,
)
from quake2.game.local import DAMAGE_NO, DAMAGE_YES, FRAMETIME, GIB_ORGANIC, SVC_TEMP_ENTITY

# the gibs and debris thrown this frame: Yamagi's limits (MAX_GIBS,
# MAX_DEBRIS), reset each frame by g_main
gibsthisframe = 0

debristhisframe = 0

def random_avelocity(ent: Any, scale: float) -> None:
    ent.avelocity[0] = local.random() * scale
    ent.avelocity[1] = local.random() * scale
    ent.avelocity[2] = local.random() * scale

def _temp_explosion(ent: Any, event: int) -> None:
    gi = main.gi
    gi.write_byte(SVC_TEMP_ENTITY)
    gi.write_byte(event)
    gi.write_position(ent.s.origin)
    gi.multicast(ent.s.origin, shared.Multicast.PVS)

def velocity_for_damage(damage: int, v: Any) -> None:
    """A gib's random velocity, up, faster for more damage."""
    v[0] = 100.0 * local.crandom()
    v[1] = 100.0 * local.crandom()
    v[2] = 200.0 + 100.0 * local.random()
    vectors.vector_scale(v, 0.7 if damage < 50 else 1.2, v)

def clip_gib_velocity(ent: Any) -> None:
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

def gib_think(self: Any) -> None:
    """A bit of meat squashes on the floor, then goes."""
    if not self:
        return
    self.s.frame += 1
    self.nextthink = main.level.time + FRAMETIME
    if self.s.frame == 10:
        self.think = utils.free_edict
        self.nextthink = main.level.time + 8 + local.random() * 10

def gib_touch(self: Any, other: Any, plane: Any, surf: Any) -> None:
    """A gib lands (once on the ground): it lies along the floor."""
    if not self or not self.groundentity:
        return
    right = [0, 0, 0]
    self.touch = None
    if plane:
        main.gi.sound(self, shared.CHAN_VOICE, main.gi.soundindex("misc/fhit3.wav"), 1,
                        shared.ATTN_NORM, 0)
        normal_angles = utils.vector_to_angles(plane.normal)
        vectors.angle_vectors(normal_angles, None, right, None)
        self.s.angles[:] = utils.vector_to_angles(right)
        if self.s.modelindex == main.sm_meat_index:
            self.s.frame += 1
            self.think = gib_think
            self.nextthink = main.level.time + FRAMETIME

def gib_die(self: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    if self:
        utils.free_edict(self)

def _gib_motion(ent: Any, gib_type: int) -> float:
    # organic gibs fall and land; the rest bounce: the velocity's scale
    if gib_type == GIB_ORGANIC:
        ent.movetype = local.MOVETYPE_TOSS
        ent.touch = gib_touch
        return 0.5
    ent.movetype = local.MOVETYPE_BOUNCE
    return 1.0

def throw_gib(self: Any, gibname: str | None, damage: int, gib_type: int) -> None:
    """A gib from somewhere in an entity's box (at most MAX_GIBS a frame)."""
    global gibsthisframe
    if not self or gibname is None:
        return
    damage_velocity = np.zeros(3, dtype=np.float32)
    origin = np.zeros(3, dtype=np.float32)
    size = np.zeros(3, dtype=np.float32)
    if gibsthisframe >= local.MAX_GIBS:
        return
    gib = utils.spawn_optional()
    if not gib:
        return
    gibsthisframe += 1
    vectors.vector_scale(self.size, 0.5, size)
    vectors.vector_add(self.absmin, size, origin)
    for i in range(3):
        gib.s.origin[i] = origin[i] + local.crandom() * size[i]
    main.gi.setmodel(gib, gibname)
    gib.solid = SOLID_BBOX
    gib.svflags = SVF_DEADMONSTER
    gib.s.effects |= shared.EF_GIB
    gib.flags |= local.FL_NO_KNOCKBACK
    gib.takedamage = DAMAGE_YES
    gib.die = gib_die
    gib.health = 250
    scale = _gib_motion(gib, gib_type)
    velocity_for_damage(damage, damage_velocity)
    vectors.vector_ma(self.velocity, scale, damage_velocity, gib.velocity)
    clip_gib_velocity(gib)
    random_avelocity(gib, 600)
    gib.think = utils.free_edict
    gib.nextthink = main.level.time + 10 + local.random() * 10
    main.gi.linkentity(gib)

def throw_head(self: Any, gibname: str | None, damage: int, gib_type: int) -> None:
    """The entity itself becomes its head, thrown."""
    if not self or gibname is None:
        return
    damage_velocity = np.zeros(3, dtype=np.float32)
    self.s.skinnum = 0
    self.s.frame = 0
    vectors.vector_clear(self.mins)
    vectors.vector_clear(self.maxs)
    self.s.modelindex2 = 0
    main.gi.setmodel(self, gibname)
    self.solid = SOLID_BBOX
    self.s.effects |= shared.EF_GIB
    self.s.effects &= ~shared.EF_FLIES
    self.s.sound = 0
    self.flags |= local.FL_NO_KNOCKBACK
    self.svflags &= ~SVF_MONSTER
    self.takedamage = DAMAGE_YES
    self.targetname = None
    self.die = gib_die
    self.clipmask = shared.MASK_SHOT
    scale = _gib_motion(self, gib_type)
    velocity_for_damage(damage, damage_velocity)
    vectors.vector_ma(self.velocity, scale, damage_velocity, self.velocity)
    clip_gib_velocity(self)
    self.avelocity[YAW] = local.crandom() * 600
    self.think = utils.free_edict
    self.nextthink = main.level.time + 10 + local.random() * 10
    main.gi.linkentity(self)

def throw_client_head(self: Any, damage: int) -> None:
    """A gibbed player (or a body in the queue) becomes a head or skull."""
    if not self:
        return
    damage_velocity = np.zeros(3, dtype=np.float32)
    if rand.randk() & 1:
        gibname = "models/objects/gibs/head2/tris.md2"
        self.s.skinnum = 1  # the player's skin
    else:
        gibname = "models/objects/gibs/skull/tris.md2"
        self.s.skinnum = 0
    self.s.origin[2] += 32
    self.s.frame = 0
    main.gi.setmodel(self, gibname)
    vectors.vector_set(self.mins, -16, -16, 0)
    vectors.vector_set(self.maxs, 16, 16, 16)
    self.takedamage = DAMAGE_NO
    self.solid = SOLID_BBOX
    self.s.effects = shared.EF_GIB
    self.s.sound = 0
    self.flags |= local.FL_NO_KNOCKBACK
    self.clipmask = shared.MASK_SHOT
    self.movetype = local.MOVETYPE_BOUNCE
    velocity_for_damage(damage, damage_velocity)
    vectors.vector_add(self.velocity, damage_velocity, self.velocity)
    if self.client:  # the bodies in the queue have none
        self.client.anim_priority = local.ANIM_DEATH
        self.client.anim_end = self.s.frame
    else:
        self.think = None
        self.nextthink = 0
    main.gi.linkentity(self)

def debris_die(self: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    if self:
        utils.free_edict(self)

def throw_debris(self: Any, modelname: str | None, speed: float, origin: Any) -> None:
    """A chunk thrown from a point (at most MAX_DEBRIS a frame)."""
    global debristhisframe
    if not self or modelname is None:
        return
    v = np.zeros(3, dtype=np.float32)
    if debristhisframe >= local.MAX_DEBRIS:
        return
    chunk = utils.spawn_optional()
    if not chunk:
        return
    debristhisframe += 1
    vectors.vector_copy(origin, chunk.s.origin)
    main.gi.setmodel(chunk, modelname)
    v[0] = 100 * local.crandom()
    v[1] = 100 * local.crandom()
    v[2] = 100 + 100 * local.crandom()
    vectors.vector_ma(self.velocity, speed, v, chunk.velocity)
    chunk.movetype = local.MOVETYPE_BOUNCE
    chunk.solid = SOLID_NOT
    random_avelocity(chunk, 600)
    chunk.think = utils.free_edict
    chunk.nextthink = main.level.time + 5 + local.random() * 5
    chunk.s.frame = 0
    chunk.flags = 0
    chunk.classname = "debris"
    chunk.takedamage = DAMAGE_YES
    chunk.die = debris_die
    chunk.health = 250
    main.gi.linkentity(chunk)

def become_explosion1(self: Any) -> None:
    if not self:
        return
    _temp_explosion(self, shared.TempEvent.EXPLOSION1)
    utils.free_edict(self)

def become_explosion2(self: Any) -> None:
    if not self:
        return
    _temp_explosion(self, shared.TempEvent.EXPLOSION2)
    utils.free_edict(self)
