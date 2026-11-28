"""The miscellaneous entities (Yamagi's g_misc.c): area portals, gibs and
debris, explosions, path corners and combat points, lights, walls, falling
and exploding brushes, barrels, the map's props (the black hole, the
Easter eggs, the commander's body, banners, dead soldiers, the vipers and
their bomb, the Strogg ship, the satellite dish, lights, gibs), the clock
and its characters, and the teleporters.

The spawn functions and the callbacks keep their C names: the spawn table and
the save games find them by name.

The vectors keep the port's types (lists, float32 arrays): where the gibs fly
depends on the rounding.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
import time
from typing import Any

import numpy as np

from common.header import shared
from common.header.shared import YAW
from common.shared import rand
from common.shared import shared as shared_c
from common.shared.shared import TO_SHORT, vec3_origin
from game import g_combat, g_func, g_main, g_monster, g_utils
from game.header import local
from game.header.game import (
    SOLID_BBOX,
    SOLID_BSP,
    SOLID_NOT,
    SOLID_TRIGGER,
    SVF_DEADMONSTER,
    SVF_MONSTER,
    SVF_NOCLIENT,
)
from game.header.local import FRAMETIME, GIB_ORGANIC, svc_temp_entity
from game.monster.misc import move as m_move

DAMAGE_NO = local.damage_t.DAMAGE_NO.value
DAMAGE_YES = local.damage_t.DAMAGE_YES.value
MULTICAST_PVS = shared.multicast_t.MULTICAST_PVS.value
NEVER = 100000000  # a pause that lasts

# the gibs and debris thrown this frame: Yamagi's limits (MAX_GIBS,
# MAX_DEBRIS), reset each frame by g_main
gibsthisframe = 0
debristhisframe = 0

# spawnflags
PATH_TELEPORT = 1
COMBAT_HOLD = 1
START_OFF = 1  # a light's
WALL_TRIGGER_SPAWN = 1
WALL_TOGGLE = 2
WALL_START_ON = 4
WALL_ANIMATED = 8
WALL_ANIMATED_FAST = 16
OBJECT_TRIGGER_SPAWN = 1
EXPLOSIVE_TRIGGER_SPAWN = 1
ANIMATED = 2  # an object's or explosive's
ANIMATED_FAST = 4
# a dead soldier's pose: its frame by spawnflag (else frame 0, on its back)
DEADSOLDIER_FRAMES = ((2, 1), (4, 2), (8, 3), (16, 4), (32, 5))

# the props whose frames loop: the last frame to reach, and where they go
# back to
EASTERTANK_FRAMES = (293, 254)
EASTERCHICK_FRAMES = (247, 208)
EASTERCHICK2_FRAMES = (287, 248)
BLACKHOLE_FRAMES = (19, 0)

# target_character's frames
TARGET_CHAR_DASH = 10
TARGET_CHAR_COLON = 11
TARGET_CHAR_BLANK = 12

# func_clock's spawnflags, styles and string
FUNC_CLOCK_SF_UP = 1
FUNC_CLOCK_SF_DOWN = 2
FUNC_CLOCK_SF_OFF = 4
FUNC_CLOCK_SF_MULUSE = 8
CLOCK_TYPE_S = 0
CLOCK_TYPE_MS = 1
CLOCK_TYPE_HMS = 2
CLOCK_MESSAGE_SIZE = 16
CLOCK_UP_DEFAULT = 3600


def _random_avelocity(ent: Any, scale: float) -> None:
    ent.avelocity[0] = local.random() * scale
    ent.avelocity[1] = local.random() * scale
    ent.avelocity[2] = local.random() * scale


def _temp_explosion(ent: Any, event: int) -> None:
    gi = g_main.gi
    gi.WriteByte(svc_temp_entity)
    gi.WriteByte(event)
    gi.WritePosition(ent.s.origin)
    gi.multicast(ent.s.origin, MULTICAST_PVS)


def _loop_frames(self: Any, frames: tuple[int, int]) -> None:
    # on to the last frame, then back
    last, restart = frames
    if self.s.frame + 1 < last:
        self.s.frame += 1
    else:
        self.s.frame = restart
    self.nextthink = g_main.level.time + FRAMETIME


def _prop(ent: Any, mins: tuple[int, int, int], maxs: tuple[int, int, int], model: str,
          solid: int = SOLID_BBOX) -> None:
    # a still model
    ent.movetype = local.MOVETYPE_NONE
    ent.solid = solid
    shared.VectorSet(ent.mins, *mins)
    shared.VectorSet(ent.maxs, *maxs)
    ent.s.modelindex = g_main.gi.modelindex(model)


# func_group: brushes grouped for the editor (an info_null)

# func_areaportal: divides the world into areas, joined while it's open

def Use_Areaportal(ent: Any, other: Any, activator: Any) -> None:  # noqa: N802
    if not ent:
        return
    ent.count ^= 1  # open, or close
    g_main.gi.SetAreaPortalState(ent.style, ent.count)


def SP_func_areaportal(ent: Any) -> None:  # noqa: N802
    if not ent:
        return
    ent.use = Use_Areaportal
    ent.count = 0  # always closed at the start


# gibs

def velocity_for_damage(damage: int, v: Any) -> None:
    """A gib's random velocity, up, faster for more damage."""
    v[0] = 100.0 * local.crandom()
    v[1] = 100.0 * local.crandom()
    v[2] = 200.0 + 100.0 * local.random()
    shared_c.VectorScale(v, 0.7 if damage < 50 else 1.2, v)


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
    self.nextthink = g_main.level.time + FRAMETIME
    if self.s.frame == 10:
        self.think = g_utils.free_edict
        self.nextthink = g_main.level.time + 8 + local.random() * 10


def gib_touch(self: Any, other: Any, plane: Any, surf: Any) -> None:
    """A gib lands (once on the ground): it lies along the floor."""
    if not self or not self.groundentity:
        return
    right = [0, 0, 0]
    self.touch = None
    if plane:
        g_main.gi.sound(self, shared.CHAN_VOICE, g_main.gi.soundindex("misc/fhit3.wav"), 1,
                        shared.ATTN_NORM, 0)
        normal_angles = g_utils.vector_to_angles(plane.normal)
        shared_c.AngleVectors(normal_angles, None, right, None)
        self.s.angles[:] = g_utils.vector_to_angles(right)
        if self.s.modelindex == g_main.sm_meat_index:
            self.s.frame += 1
            self.think = gib_think
            self.nextthink = g_main.level.time + FRAMETIME


def gib_die(self: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    if self:
        g_utils.free_edict(self)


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
    gib = g_utils.spawn_optional()
    if not gib:
        return
    gibsthisframe += 1
    shared_c.VectorScale(self.size, 0.5, size)
    shared.VectorAdd(self.absmin, size, origin)
    for i in range(3):
        gib.s.origin[i] = origin[i] + local.crandom() * size[i]
    g_main.gi.setmodel(gib, gibname)
    gib.solid = SOLID_BBOX
    gib.svflags = SVF_DEADMONSTER
    gib.s.effects |= shared.EF_GIB
    gib.flags |= local.FL_NO_KNOCKBACK
    gib.takedamage = DAMAGE_YES
    gib.die = gib_die
    gib.health = 250
    scale = _gib_motion(gib, gib_type)
    velocity_for_damage(damage, damage_velocity)
    shared_c.VectorMA(self.velocity, scale, damage_velocity, gib.velocity)
    clip_gib_velocity(gib)
    _random_avelocity(gib, 600)
    gib.think = g_utils.free_edict
    gib.nextthink = g_main.level.time + 10 + local.random() * 10
    g_main.gi.linkentity(gib)


def throw_head(self: Any, gibname: str | None, damage: int, gib_type: int) -> None:
    """The entity itself becomes its head, thrown."""
    if not self or gibname is None:
        return
    damage_velocity = np.zeros(3, dtype=np.float32)
    self.s.skinnum = 0
    self.s.frame = 0
    shared.VectorClear(self.mins)
    shared.VectorClear(self.maxs)
    self.s.modelindex2 = 0
    g_main.gi.setmodel(self, gibname)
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
    shared_c.VectorMA(self.velocity, scale, damage_velocity, self.velocity)
    clip_gib_velocity(self)
    self.avelocity[YAW] = local.crandom() * 600
    self.think = g_utils.free_edict
    self.nextthink = g_main.level.time + 10 + local.random() * 10
    g_main.gi.linkentity(self)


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
    g_main.gi.setmodel(self, gibname)
    shared.VectorSet(self.mins, -16, -16, 0)
    shared.VectorSet(self.maxs, 16, 16, 16)
    self.takedamage = DAMAGE_NO
    self.solid = SOLID_BBOX
    self.s.effects = shared.EF_GIB
    self.s.sound = 0
    self.flags |= local.FL_NO_KNOCKBACK
    self.clipmask = shared.MASK_SHOT
    self.movetype = local.MOVETYPE_BOUNCE
    velocity_for_damage(damage, damage_velocity)
    shared.VectorAdd(self.velocity, damage_velocity, self.velocity)
    if self.client:  # the bodies in the queue have none
        self.client.anim_priority = local.ANIM_DEATH
        self.client.anim_end = self.s.frame
    else:
        self.think = None
        self.nextthink = 0
    g_main.gi.linkentity(self)


# debris

def debris_die(self: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    if self:
        g_utils.free_edict(self)


def throw_debris(self: Any, modelname: str | None, speed: float, origin: Any) -> None:
    """A chunk thrown from a point (at most MAX_DEBRIS a frame)."""
    global debristhisframe
    if not self or modelname is None:
        return
    v = np.zeros(3, dtype=np.float32)
    if debristhisframe >= local.MAX_DEBRIS:
        return
    chunk = g_utils.spawn_optional()
    if not chunk:
        return
    debristhisframe += 1
    shared.VectorCopy(origin, chunk.s.origin)
    g_main.gi.setmodel(chunk, modelname)
    v[0] = 100 * local.crandom()
    v[1] = 100 * local.crandom()
    v[2] = 100 + 100 * local.crandom()
    shared_c.VectorMA(self.velocity, speed, v, chunk.velocity)
    chunk.movetype = local.MOVETYPE_BOUNCE
    chunk.solid = SOLID_NOT
    _random_avelocity(chunk, 600)
    chunk.think = g_utils.free_edict
    chunk.nextthink = g_main.level.time + 5 + local.random() * 5
    chunk.s.frame = 0
    chunk.flags = 0
    chunk.classname = "debris"
    chunk.takedamage = DAMAGE_YES
    chunk.die = debris_die
    chunk.health = 250
    g_main.gi.linkentity(chunk)


def become_explosion1(self: Any) -> None:
    if not self:
        return
    _temp_explosion(self, shared.temp_event_t.TE_EXPLOSION1.value)
    g_utils.free_edict(self)


def become_explosion2(self: Any) -> None:
    if not self:
        return
    _temp_explosion(self, shared.temp_event_t.TE_EXPLOSION2.value)
    g_utils.free_edict(self)


# path_corner: the next is its target; its pathtarget is used when a monster
# going to it gets there; TELEPORT takes the monster to the next at once

def path_corner_touch(self: Any, other: Any, plane: Any, surf: Any) -> None:
    if not self or not other:
        return
    if other.movetarget is not self or other.enemy:
        return
    if self.pathtarget:
        target = self.target
        self.target = self.pathtarget
        g_utils.use_targets(self, other)
        self.target = target
    following = g_utils.pick_target(self.target) if self.target else None
    v = [0, 0, 0]
    if following and following.spawnflags & PATH_TELEPORT:
        shared.VectorCopy(following.s.origin, v)
        v[2] += following.mins[2]
        v[2] -= other.mins[2]
        shared.VectorCopy(v, other.s.origin)
        following = g_utils.pick_target(following.target)
        other.s.event = shared.EV_OTHER_TELEPORT
    other.goalentity = other.movetarget = following
    if self.wait:
        other.monsterinfo.pausetime = g_main.level.time + self.wait
        other.monsterinfo.stand(other)
        return
    if not other.movetarget:
        other.monsterinfo.pausetime = g_main.level.time + NEVER
        other.monsterinfo.stand(other)
    else:
        shared.VectorSubtract(other.goalentity.s.origin, other.s.origin, v)
        other.ideal_yaw = g_utils.vector_to_yaw(v)


def SP_path_corner(self: Any) -> None:  # noqa: N802
    if not self:
        return
    if not self.targetname:
        g_main.gi.dprintf("path_corner with no targetname at %s\n", g_utils.vtos(self.s.origin))
        g_utils.free_edict(self)
        return
    self.solid = SOLID_TRIGGER
    self.touch = path_corner_touch
    shared.VectorSet(self.mins, -8, -8, -8)
    shared.VectorSet(self.maxs, 8, 8, 8)
    self.svflags |= SVF_NOCLIENT
    g_main.gi.linkentity(self)


# point_combat: a monster heads here when first woken, before going after
# who woke it; with HOLD it stays

def _combat_activator(other: Any) -> Any:
    # the player the monster is after, or else the monster
    for candidate in (other.enemy, other.oldenemy, other.activator):
        if candidate and candidate.client:
            return candidate
    return other


def point_combat_touch(self: Any, other: Any, plane: Any, surf: Any) -> None:
    if not self or not other or other.movetarget is not self:
        return
    info = other.monsterinfo
    if self.target:
        other.target = self.target
        other.goalentity = other.movetarget = g_utils.pick_target(other.target)
        if other.goalentity:
            v = np.zeros(3, dtype=np.float32)
            shared.VectorSubtract(other.goalentity.s.origin, other.s.origin, v)
            other.ideal_yaw = g_utils.vector_to_yaw(v)
        else:
            g_main.gi.dprintf("%s at %s target %s does not exist\n", self.classname,
                              g_utils.vtos(self.s.origin), self.target)
            other.movetarget = self
        self.target = None
    elif self.spawnflags & COMBAT_HOLD and not other.flags & (local.FL_SWIM | local.FL_FLY):
        info.pausetime = g_main.level.time + NEVER
        info.aiflags |= local.AI_STAND_GROUND
        info.stand(other)
    if other.movetarget is self:
        other.target = None
        other.movetarget = None
        other.goalentity = other.enemy
        info.aiflags &= ~local.AI_COMBAT_POINT
    if self.pathtarget:
        target = self.target
        self.target = self.pathtarget
        g_utils.use_targets(self, _combat_activator(other))
        self.target = target


def SP_point_combat(self: Any) -> None:  # noqa: N802
    if not self:
        return
    if g_main.deathmatch.value:
        g_utils.free_edict(self)
        return
    self.solid = SOLID_TRIGGER
    self.touch = point_combat_touch
    shared.VectorSet(self.mins, -8, -8, -16)
    shared.VectorSet(self.maxs, 8, 8, 16)
    self.svflags = SVF_NOCLIENT
    g_main.gi.linkentity(self)


# viewthing: for the debugging level

def TH_viewthing(ent: Any) -> None:  # noqa: N802
    if not ent:
        return
    ent.s.frame = (ent.s.frame + 1) % 7
    ent.nextthink = g_main.level.time + FRAMETIME


def SP_viewthing(ent: Any) -> None:  # noqa: N802
    if not ent:
        return
    g_main.gi.dprintf("viewthing spawned\n")
    ent.movetype = local.MOVETYPE_NONE
    ent.solid = SOLID_BBOX
    ent.s.renderfx = shared.RF_FRAMELERP
    shared.VectorSet(ent.mins, -16, -16, -24)
    shared.VectorSet(ent.maxs, 16, 16, 32)
    ent.s.modelindex = g_main.gi.modelindex("models/objects/banner/tris.md2")
    g_main.gi.linkentity(ent)
    ent.nextthink = g_main.level.time + 0.5
    ent.think = TH_viewthing


def SP_info_null(self: Any) -> None:  # noqa: N802
    """A point for the spotlights to aim at."""
    if self:
        g_utils.free_edict(self)


def SP_info_notnull(self: Any) -> None:  # noqa: N802
    """A point for the lightning to aim at."""
    if not self:
        return
    shared.VectorCopy(self.s.origin, self.absmin)
    shared.VectorCopy(self.s.origin, self.absmax)


# light: not drawn; a switchable one (a style of 32 and up) turns on and off

def _light_style(self: Any, on: bool) -> None:
    g_main.gi.configstring(shared.CS_LIGHTS + self.style, "m" if on else "a")


def light_use(self: Any, other: Any, activator: Any) -> None:
    if not self:
        return
    if self.spawnflags & START_OFF:
        _light_style(self, True)
        self.spawnflags &= ~START_OFF
    else:
        _light_style(self, False)
        self.spawnflags |= START_OFF


def SP_light(self: Any) -> None:  # noqa: N802
    if not self:
        return
    # none in deathmatch: they'd send messages to everyone
    if not self.targetname or g_main.deathmatch.value:
        g_utils.free_edict(self)
        return
    if self.style >= 32:
        self.use = light_use
        _light_style(self, not self.spawnflags & START_OFF)


# func_wall: a wall, unless it's spawned on a trigger, or toggled

def func_wall_use(self: Any, other: Any, activator: Any) -> None:
    if not self:
        return
    if self.solid == SOLID_NOT:
        self.solid = SOLID_BSP
        self.svflags &= ~SVF_NOCLIENT
        g_utils.kill_box(self)
    else:
        self.solid = SOLID_NOT
        self.svflags |= SVF_NOCLIENT
    g_main.gi.linkentity(self)
    if not self.spawnflags & WALL_TOGGLE:
        self.use = None


def _animated(self: Any, slow: int, fast: int) -> None:
    if self.spawnflags & slow:
        self.s.effects |= shared.EF_ANIM_ALL
    if self.spawnflags & fast:
        self.s.effects |= shared.EF_ANIM_ALLFAST


def SP_func_wall(self: Any) -> None:  # noqa: N802
    if not self:
        return
    self.movetype = local.MOVETYPE_PUSH
    g_main.gi.setmodel(self, self.model)
    _animated(self, WALL_ANIMATED, WALL_ANIMATED_FAST)
    if not self.spawnflags & (WALL_TRIGGER_SPAWN | WALL_TOGGLE | WALL_START_ON):
        self.solid = SOLID_BSP
        g_main.gi.linkentity(self)
        return
    # it must be TRIGGER_SPAWN
    self.spawnflags |= WALL_TRIGGER_SPAWN
    # START_ON needs TOGGLE
    if self.spawnflags & WALL_START_ON and not self.spawnflags & WALL_TOGGLE:
        g_main.gi.dprintf("func_wall START_ON without TOGGLE\n")
        self.spawnflags |= WALL_TOGGLE
    self.use = func_wall_use
    if self.spawnflags & WALL_START_ON:
        self.solid = SOLID_BSP
    else:
        self.solid = SOLID_NOT
        self.svflags |= SVF_NOCLIENT
    g_main.gi.linkentity(self)


# func_object: a brush model that falls when what holds it up goes

def func_object_touch(self: Any, other: Any, plane: Any, surf: Any) -> None:
    # it squashes only what it falls on
    if not plane or plane.normal[2] < 1.0 or other.takedamage == DAMAGE_NO:
        return
    g_combat.deal_damage(other, self, self, vec3_origin, self.s.origin, vec3_origin, self.dmg, 1,
                         0, local.MOD_CRUSH)


def func_object_release(self: Any) -> None:
    if not self:
        return
    self.movetype = local.MOVETYPE_TOSS
    self.touch = func_object_touch


def func_object_use(self: Any, other: Any, activator: Any) -> None:
    if not self:
        return
    self.solid = SOLID_BSP
    self.svflags &= ~SVF_NOCLIENT
    self.use = None
    g_utils.kill_box(self)
    func_object_release(self)


def SP_func_object(self: Any) -> None:  # noqa: N802
    if not self:
        return
    g_main.gi.setmodel(self, self.model)
    for i in range(3):
        self.mins[i] += 1
        self.maxs[i] -= 1
    if not self.dmg:
        self.dmg = 100
    self.movetype = local.MOVETYPE_PUSH
    if self.spawnflags == 0:
        self.solid = SOLID_BSP
        self.think = func_object_release
        self.nextthink = g_main.level.time + 2 * FRAMETIME
    else:
        self.solid = SOLID_NOT
        self.use = func_object_use
        self.svflags |= SVF_NOCLIENT
    _animated(self, ANIMATED, ANIMATED_FAST)
    self.clipmask = shared.MASK_MONSTERSOLID
    g_main.gi.linkentity(self)


# func_explosive: a brush model that explodes or breaks apart

def _chunks(self: Any, origin: Any, size: Any, count: int, model: str, speed: float) -> None:
    chunk_origin = [0, 0, 0]
    for _ in range(count):
        for i in range(3):
            chunk_origin[i] = origin[i] + local.crandom() * size[i]
        throw_debris(self, model, speed, chunk_origin)


def func_explosive_explode(self: Any, inflictor: Any, attacker: Any, damage: int,
                           point: Any) -> None:
    if not self or not inflictor or not attacker:
        return
    origin = [0, 0, 0]
    size = [0, 0, 0]
    # a brush model's origin is 0, 0, 0: its middle
    shared_c.VectorScale(self.size, 0.5, size)
    shared.VectorAdd(self.absmin, size, origin)
    shared.VectorCopy(origin, self.s.origin)
    self.takedamage = DAMAGE_NO
    if self.dmg:
        g_combat.deal_radius_damage(self, attacker, self.dmg, None, self.dmg + 40,
                                    local.MOD_EXPLOSIVE)
    shared.VectorSubtract(self.s.origin, inflictor.s.origin, self.velocity)
    shared_c.VectorNormalize(self.velocity)
    shared_c.VectorScale(self.velocity, 150, self.velocity)
    # the chunks start toward the middle
    shared_c.VectorScale(size, 0.5, size)
    mass = self.mass or 75
    if mass >= 100:
        _chunks(self, origin, size, min(mass // 100, 8), "models/objects/debris1/tris.md2", 1)
    _chunks(self, origin, size, min(mass // 25, 16), "models/objects/debris2/tris.md2", 2)
    g_utils.use_targets(self, attacker)
    if self.dmg:
        become_explosion1(self)
    else:
        g_utils.free_edict(self)


def func_explosive_use(self: Any, other: Any, activator: Any) -> None:
    func_explosive_explode(self, self, other, self.health, vec3_origin)


def func_explosive_spawn(self: Any, other: Any, activator: Any) -> None:
    self.solid = SOLID_BSP
    self.svflags &= ~SVF_NOCLIENT
    self.use = None
    g_utils.kill_box(self)
    g_main.gi.linkentity(self)


def SP_func_explosive(self: Any) -> None:  # noqa: N802
    if not self:
        return
    if g_main.deathmatch.value:
        g_utils.free_edict(self)
        return
    self.movetype = local.MOVETYPE_PUSH
    g_main.gi.modelindex("models/objects/debris1/tris.md2")
    g_main.gi.modelindex("models/objects/debris2/tris.md2")
    g_main.gi.setmodel(self, self.model)
    if self.spawnflags & EXPLOSIVE_TRIGGER_SPAWN:
        self.svflags |= SVF_NOCLIENT
        self.solid = SOLID_NOT
        self.use = func_explosive_spawn
    else:
        self.solid = SOLID_BSP
        if self.targetname:
            self.use = func_explosive_use
    _animated(self, ANIMATED, ANIMATED_FAST)
    if self.use != func_explosive_use:
        if not self.health:
            self.health = 100
        self.die = func_explosive_explode
        self.takedamage = DAMAGE_YES
    g_main.gi.linkentity(self)


# misc_explobox: a barrel that's pushed about, and explodes

def barrel_touch(self: Any, other: Any, plane: Any, surf: Any) -> None:
    if not self or not other:
        return
    if not other.groundentity or other.groundentity is self:
        return
    v = [0, 0, 0]
    ratio = float(other.mass) / float(self.mass)
    shared.VectorSubtract(self.s.origin, other.s.origin, v)
    m_move.walk_move(self, g_utils.vector_to_yaw(v), 20 * ratio * FRAMETIME)


def _barrel_chunk(self: Any, model: str, speed: float, org: Any) -> None:
    for i in range(3):
        org[i] = self.s.origin[i] + local.crandom() * self.size[i]
    throw_debris(self, model, speed, org)


def barrel_explode(self: Any) -> None:
    if not self:
        return
    org = [0, 0, 0]
    save = [0, 0, 0]
    g_combat.deal_radius_damage(self, self.activator, self.dmg, None, self.dmg + 40,
                                local.MOD_BARREL)
    shared.VectorCopy(self.s.origin, save)
    shared_c.VectorMA(self.absmin, 0.5, self.size, self.s.origin)
    # a few big chunks
    speed = 1.5 * float(self.dmg) / 200.0
    for _ in range(2):
        _barrel_chunk(self, "models/objects/debris1/tris.md2", speed, org)
    # the bottom corners
    speed = 1.75 * float(self.dmg) / 200.0
    for dx, dy in ((0, 0), (1, 0), (0, 1), (1, 1)):
        shared.VectorCopy(self.absmin, org)
        if dx:
            org[0] += self.size[0]
        if dy:
            org[1] += self.size[1]
        throw_debris(self, "models/objects/debris3/tris.md2", speed, org)
    # a bunch of little chunks
    speed = 2 * self.dmg / 200
    for _ in range(8):
        _barrel_chunk(self, "models/objects/debris2/tris.md2", speed, org)
    shared.VectorCopy(save, self.s.origin)
    if self.groundentity:
        become_explosion2(self)
    else:
        become_explosion1(self)


def barrel_delay(self: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    if not self or not attacker:
        return
    self.takedamage = DAMAGE_NO
    self.nextthink = g_main.level.time + 2 * FRAMETIME
    self.think = barrel_explode
    self.activator = attacker


def SP_misc_explobox(self: Any) -> None:  # noqa: N802
    if not self:
        return
    if g_main.deathmatch.value:
        g_utils.free_edict(self)
        return
    for model in ("debris1", "debris2", "debris3"):
        g_main.gi.modelindex(f"models/objects/{model}/tris.md2")
    self.solid = SOLID_BBOX
    self.movetype = local.MOVETYPE_STEP
    self.model = "models/objects/barrels/tris.md2"
    self.s.modelindex = g_main.gi.modelindex(self.model)
    shared.VectorSet(self.mins, -16, -16, 0)
    shared.VectorSet(self.maxs, 16, 16, 40)
    if not self.mass:
        self.mass = 400
    if not self.health:
        self.health = 10
    if not self.dmg:
        self.dmg = 150
    self.die = barrel_delay
    self.takedamage = DAMAGE_YES
    self.monsterinfo.aiflags = local.AI_NOSTEP
    self.touch = barrel_touch
    self.think = g_monster.M_droptofloor
    self.nextthink = g_main.level.time + 2 * FRAMETIME
    g_main.gi.linkentity(self)


# misc_blackhole

def misc_blackhole_use(ent: Any, other: Any, activator: Any) -> None:
    if ent:
        g_utils.free_edict(ent)


def misc_blackhole_think(self: Any) -> None:
    if self:
        _loop_frames(self, BLACKHOLE_FRAMES)


def misc_blackhole_transparent(ent: Any) -> None:
    ent.s.renderfx = shared.RF_TRANSLUCENT | shared.RF_NOSHADOW
    ent.prethink = None
    g_main.gi.linkentity(ent)


def SP_misc_blackhole(ent: Any) -> None:  # noqa: N802
    if not ent:
        return
    _prop(ent, (-64, -64, 0), (64, 64, 8), "models/objects/black/tris.md2", SOLID_NOT)
    ent.s.renderfx = shared.RF_TRANSLUCENT
    ent.use = misc_blackhole_use
    ent.think = misc_blackhole_think
    ent.prethink = misc_blackhole_transparent
    ent.nextthink = g_main.level.time + 2 * FRAMETIME
    g_main.gi.linkentity(ent)


# the Easter eggs: a tank and two chicks, looping their animations

def misc_eastertank_think(self: Any) -> None:
    if self:
        _loop_frames(self, EASTERTANK_FRAMES)


def _easter(ent: Any, mins: tuple[int, int, int], model: str, frames: tuple[int, int],
            think: Any) -> None:
    _prop(ent, mins, (32, 32, 32), model)
    ent.s.frame = frames[1]
    ent.think = think
    ent.nextthink = g_main.level.time + 2 * FRAMETIME
    g_main.gi.linkentity(ent)


def SP_misc_eastertank(ent: Any) -> None:  # noqa: N802
    if ent:
        _easter(ent, (-32, -32, -16), "models/monsters/tank/tris.md2", EASTERTANK_FRAMES,
                misc_eastertank_think)


def misc_easterchick_think(self: Any) -> None:
    if self:
        _loop_frames(self, EASTERCHICK_FRAMES)


def SP_misc_easterchick(ent: Any) -> None:  # noqa: N802
    if ent:
        _easter(ent, (-32, -32, 0), "models/monsters/bitch/tris.md2", EASTERCHICK_FRAMES,
                misc_easterchick_think)


def misc_easterchick2_think(self: Any) -> None:
    if self:
        _loop_frames(self, EASTERCHICK2_FRAMES)


def SP_misc_easterchick2(ent: Any) -> None:  # noqa: N802
    if ent:
        _easter(ent, (-32, -32, 0), "models/monsters/bitch/tris.md2", EASTERCHICK2_FRAMES,
                misc_easterchick2_think)


# monster_commander_body: the Tank Commander's headless body, not a monster

def commander_body_think(self: Any) -> None:
    if not self:
        return
    if self.s.frame + 1 < 24:
        self.s.frame += 1
        self.nextthink = g_main.level.time + FRAMETIME
    else:
        self.nextthink = 0
    if self.s.frame == 22:
        g_main.gi.sound(self, shared.CHAN_BODY, g_main.gi.soundindex("tank/thud.wav"), 1,
                        shared.ATTN_NORM, 0)


def commander_body_use(self: Any, other: Any, activator: Any) -> None:
    if not self:
        return
    self.think = commander_body_think
    self.nextthink = g_main.level.time + FRAMETIME
    g_main.gi.sound(self, shared.CHAN_BODY, g_main.gi.soundindex("tank/pain.wav"), 1,
                    shared.ATTN_NORM, 0)


def commander_body_drop(self: Any) -> None:
    if not self:
        return
    self.movetype = local.MOVETYPE_TOSS
    self.s.origin[2] += 2


def commander_body_die(self: Any, inflictor: Any, attacker: Any, damage: int,
                       point: Any) -> None:
    """With g_commanderbody_nogod, Yamagi's: it can be gibbed."""
    if not self or self.health > self.gib_health:
        return
    g_main.gi.sound(self, shared.CHAN_BODY, g_main.gi.soundindex("tank/pain.wav"), 1,
                    shared.ATTN_NORM, 0)
    throw_gib(self, "models/objects/gibs/sm_meat/tris.md2", damage, GIB_ORGANIC)
    for _ in range(4):
        throw_gib(self, "models/objects/gibs/sm_metal/tris.md2", damage, local.GIB_METALLIC)
    throw_gib(self, "models/objects/gibs/chest/tris.md2", damage, GIB_ORGANIC)
    throw_head(self, "models/objects/gibs/gear/tris.md2", damage, local.GIB_METALLIC)
    self.deadflag = local.DEAD_DEAD


def SP_monster_commander_body(self: Any) -> None:  # noqa: N802
    if not self:
        return
    self.movetype = local.MOVETYPE_NONE
    self.solid = SOLID_BBOX
    self.model = "models/monsters/commandr/tris.md2"
    self.s.modelindex = g_main.gi.modelindex(self.model)
    shared.VectorSet(self.mins, -32, -32, 0)
    shared.VectorSet(self.maxs, 32, 32, 48)
    self.use = commander_body_use
    self.takedamage = DAMAGE_YES
    self.s.renderfx |= shared.RF_FRAMELERP
    if g_main.g_commanderbody_nogod.value:
        self.deadflag = local.DEAD_DEAD
        self.svflags |= SVF_MONSTER | SVF_DEADMONSTER
        self.die = commander_body_die
    else:
        self.flags = local.FL_GODMODE
    g_main.gi.linkentity(self)
    g_main.gi.soundindex("tank/thud.wav")
    g_main.gi.soundindex("tank/pain.wav")
    self.think = commander_body_drop
    self.nextthink = g_main.level.time + 5 * FRAMETIME


# misc_banner: 128 tall, from its origin up

def misc_banner_think(ent: Any) -> None:
    if not ent:
        return
    ent.s.frame = (ent.s.frame + 1) % 16
    ent.nextthink = g_main.level.time + FRAMETIME


def SP_misc_banner(ent: Any) -> None:  # noqa: N802
    if not ent:
        return
    ent.movetype = local.MOVETYPE_NONE
    ent.solid = SOLID_NOT
    ent.s.modelindex = g_main.gi.modelindex("models/objects/banner/tris.md2")
    ent.s.frame = rand.randk() % 16
    g_main.gi.linkentity(ent)
    ent.think = misc_banner_think
    ent.nextthink = g_main.level.time + FRAMETIME


# misc_deadsoldier: the dead player model, in a pose

def misc_deadsoldier_die(self: Any, inflictor: Any, attacker: Any, damage: int,
                         point: Any) -> None:
    if not self or self.health > -80:
        return
    g_main.gi.sound(self, shared.CHAN_BODY, g_main.gi.soundindex("misc/udeath.wav"), 1,
                    shared.ATTN_NORM, 0)
    for _ in range(4):
        throw_gib(self, "models/objects/gibs/sm_meat/tris.md2", damage, GIB_ORGANIC)
    throw_head(self, "models/objects/gibs/head2/tris.md2", damage, GIB_ORGANIC)


def SP_misc_deadsoldier(ent: Any) -> None:  # noqa: N802
    if not ent:
        return
    if g_main.deathmatch.value:
        g_utils.free_edict(ent)
        return
    ent.movetype = local.MOVETYPE_NONE
    ent.solid = SOLID_BBOX
    ent.s.modelindex = g_main.gi.modelindex("models/deadbods/dude/tris.md2")
    ent.s.frame = next((frame for flag, frame in DEADSOLDIER_FRAMES if ent.spawnflags & flag),
                       0)
    shared.VectorSet(ent.mins, -16, -16, 0)
    shared.VectorSet(ent.maxs, 16, 16, 16)
    ent.deadflag = local.DEAD_DEAD
    ent.takedamage = DAMAGE_YES
    ent.svflags |= SVF_MONSTER | SVF_DEADMONSTER
    ent.die = misc_deadsoldier_die
    ent.monsterinfo.aiflags |= local.AI_GOOD_GUY
    g_main.gi.linkentity(ent)


# misc_viper and misc_strogg_ship: the fly-bys, trains along their paths

def _flyby_use(self: Any, other: Any, activator: Any) -> None:
    self.svflags &= ~SVF_NOCLIENT
    self.use = g_func.train_use
    g_func.train_use(self, other, activator)


def misc_viper_use(self: Any, other: Any, activator: Any) -> None:
    if self and other and activator:
        _flyby_use(self, other, activator)


def _flyby(ent: Any, model: str, use: Any) -> None:
    if not ent.speed:
        ent.speed = 300
    ent.movetype = local.MOVETYPE_PUSH
    ent.solid = SOLID_NOT
    ent.s.modelindex = g_main.gi.modelindex(model)
    shared.VectorSet(ent.mins, -16, -16, 0)
    shared.VectorSet(ent.maxs, 16, 16, 32)
    ent.think = g_func.func_train_find
    ent.nextthink = g_main.level.time + FRAMETIME
    ent.use = use
    ent.svflags |= SVF_NOCLIENT
    ent.moveinfo.accel = ent.moveinfo.decel = ent.moveinfo.speed = ent.speed
    g_main.gi.linkentity(ent)


def SP_misc_viper(ent: Any) -> None:  # noqa: N802
    if not ent:
        return
    if not ent.target:
        g_main.gi.dprintf("misc_viper without a target at %s\n", g_utils.vtos(ent.absmin))
        g_utils.free_edict(ent)
        return
    _flyby(ent, "models/ships/viper/tris.md2", misc_viper_use)


def SP_misc_bigviper(ent: Any) -> None:  # noqa: N802
    """The big viper of Paul's intro, standing still."""
    _prop(ent, (-176, -120, -24), (176, 120, 72), "models/ships/bigviper/tris.md2")
    g_main.gi.linkentity(ent)


# misc_viper_bomb: dropped by the viper; "dmg" is its blast

def misc_viper_bomb_touch(self: Any, other: Any, plane: Any, surf: Any) -> None:
    if not self:
        return
    g_utils.use_targets(self, self.activator)
    self.s.origin[2] = self.absmin[2] + 1
    g_combat.deal_radius_damage(self, self, self.dmg, None, self.dmg + 40, local.MOD_BOMB)
    become_explosion2(self)


def misc_viper_bomb_prethink(self: Any) -> None:
    """A falling bomb noses down and spins."""
    if not self:
        return
    v = [0, 0, 0]
    self.groundentity = None
    diff = self.timestamp - g_main.level.time
    if diff < -1.0:
        diff = -1.0
    shared_c.VectorScale(self.moveinfo.dir, 1.0 + diff, v)
    v[2] = diff
    roll = self.s.angles[2]
    self.s.angles[:] = g_utils.vector_to_angles(v)
    self.s.angles[2] = roll + 10


def misc_viper_bomb_use(self: Any, other: Any, activator: Any) -> None:
    if not self or not activator:
        return
    self.solid = SOLID_BBOX
    self.svflags &= ~SVF_NOCLIENT
    self.s.effects |= shared.EF_ROCKET
    self.use = None
    self.movetype = local.MOVETYPE_TOSS
    self.prethink = misc_viper_bomb_prethink
    self.touch = misc_viper_bomb_touch
    self.activator = activator
    # it falls along the viper's way, at its speed
    viper = g_utils.find(None, "classname", "misc_viper")
    shared_c.VectorScale(viper.moveinfo.dir, viper.moveinfo.speed, self.velocity)
    self.timestamp = g_main.level.time
    shared.VectorCopy(viper.moveinfo.dir, self.moveinfo.dir)


def SP_misc_viper_bomb(self: Any) -> None:  # noqa: N802
    if not self:
        return
    self.movetype = local.MOVETYPE_NONE
    self.solid = SOLID_NOT
    shared.VectorSet(self.mins, -8, -8, -8)
    shared.VectorSet(self.maxs, 8, 8, 8)
    self.s.modelindex = g_main.gi.modelindex("models/objects/bomb/tris.md2")
    if not self.dmg:
        self.dmg = 1000
    self.use = misc_viper_bomb_use
    self.svflags |= SVF_NOCLIENT
    g_main.gi.linkentity(self)


def misc_strogg_ship_use(self: Any, other: Any, activator: Any) -> None:
    if self and activator:
        _flyby_use(self, other, activator)


def SP_misc_strogg_ship(ent: Any) -> None:  # noqa: N802
    if not ent:
        return
    if not ent.target:
        g_main.gi.dprintf("%s without a target at %s\n", ent.classname, g_utils.vtos(ent.absmin))
        g_utils.free_edict(ent)
        return
    _flyby(ent, "models/ships/strogg1/tris.md2", misc_strogg_ship_use)


# misc_satellite_dish: turns once when used

def misc_satellite_dish_think(self: Any) -> None:
    if not self:
        return
    self.s.frame += 1
    if self.s.frame < 38:
        self.nextthink = g_main.level.time + FRAMETIME


def misc_satellite_dish_use(self: Any, other: Any, activator: Any) -> None:
    if not self:
        return
    self.s.frame = 0
    self.think = misc_satellite_dish_think
    self.nextthink = g_main.level.time + FRAMETIME


def SP_misc_satellite_dish(ent: Any) -> None:  # noqa: N802
    if not ent:
        return
    _prop(ent, (-64, -64, 0), (64, 64, 128), "models/objects/satellite/tris.md2")
    ent.use = misc_satellite_dish_use
    g_main.gi.linkentity(ent)


def _mine_light(ent: Any, model: str) -> None:
    ent.movetype = local.MOVETYPE_NONE
    ent.solid = SOLID_BBOX
    ent.s.modelindex = g_main.gi.modelindex(model)
    g_main.gi.linkentity(ent)


def SP_light_mine1(ent: Any) -> None:  # noqa: N802
    if ent:
        _mine_light(ent, "models/objects/minelite/light1/tris.md2")


def SP_light_mine2(ent: Any) -> None:  # noqa: N802
    if ent:
        _mine_light(ent, "models/objects/minelite/light2/tris.md2")


# misc_gib_arm, misc_gib_leg and misc_gib_head: for the target_spawners

def _misc_gib(ent: Any, model: str) -> None:
    g_main.gi.setmodel(ent, model)
    ent.solid = SOLID_BBOX
    ent.s.effects |= shared.EF_GIB
    ent.takedamage = DAMAGE_YES
    ent.die = gib_die
    ent.movetype = local.MOVETYPE_TOSS
    ent.svflags |= SVF_MONSTER
    ent.deadflag = local.DEAD_DEAD
    _random_avelocity(ent, 200)
    ent.think = g_utils.free_edict
    ent.nextthink = g_main.level.time + 30
    g_main.gi.linkentity(ent)


def SP_misc_gib_arm(ent: Any) -> None:  # noqa: N802
    if ent:
        _misc_gib(ent, "models/objects/gibs/arm/tris.md2")


def SP_misc_gib_leg(ent: Any) -> None:  # noqa: N802
    if ent:
        _misc_gib(ent, "models/objects/gibs/leg/tris.md2")


def SP_misc_gib_head(ent: Any) -> None:  # noqa: N802
    if ent:
        _misc_gib(ent, "models/objects/gibs/head/tris.md2")


# target_character: a character of a target_string (on the same team);
# "count" is its place in the string, from 1

def _character_frame(c: str) -> int:
    if "0" <= c <= "9":
        return ord(c) - ord("0")
    if c == "-":
        return TARGET_CHAR_DASH
    if c == ":":
        return TARGET_CHAR_COLON
    return TARGET_CHAR_BLANK


def SP_target_character(self: Any) -> None:  # noqa: N802
    if not self:
        return
    self.movetype = local.MOVETYPE_PUSH
    g_main.gi.setmodel(self, self.model)
    self.solid = SOLID_BSP
    self.s.frame = TARGET_CHAR_BLANK
    g_main.gi.linkentity(self)


def _show_string(master: Any, text: str | None) -> None:
    # each character of the team shows its place in the string
    length = len(text) if text else 0
    ent = master
    while ent and ent.inuse:
        if ent.count > 0:
            n = ent.count - 1
            ent.s.frame = _character_frame(text[n] if n < length else " ")
        ent = ent.teamchain


def target_string_use(self: Any, other: Any, activator: Any) -> None:
    _show_string(self.teammaster, self.message)


def SP_target_string(self: Any) -> None:  # noqa: N802
    self.use = target_string_use


# func_clock: shows the time of day on its target_string, or with TIMER_UP
# or TIMER_DOWN counts "count" seconds and then fires its pathtarget; with
# START_OFF it starts when used. "style": 0 "xx", 1 "xx:xx", 2 "xx:xx:xx".

def _clock_reset(self: Any) -> None:
    if not self:
        return
    self.activator = None
    if self.spawnflags & FUNC_CLOCK_SF_UP:
        self.health = 0
    elif self.spawnflags & FUNC_CLOCK_SF_DOWN:
        self.health = self.count


def _clock_counter(style: int, t: int, size: int) -> str:
    if not size:
        return ""
    if style == CLOCK_TYPE_S:
        text = f"{t:2d}"
    elif style == CLOCK_TYPE_MS:
        text = f"{int(t / 60):2d}:{int(math.fmod(t, 60)):02d}"
    elif style == CLOCK_TYPE_HMS:
        hours = int(t / 3600)
        text = f"{hours:2d}:{int((t - hours * 3600) / 60):02d}:{int(math.fmod(t, 60)):02d}"
    else:
        text = ""
    return text[:size - 1]


def _clock_time_of_day(size: int) -> str:
    if not size:
        return ""
    now = time.localtime()
    return f"{now.tm_hour:2d}:{now.tm_min:02d}:{now.tm_sec:02d}"[:size - 1]


def ent_is_target_string(ent: Any) -> bool:
    return bool(ent and ent.inuse and ent.classname and ent.classname == "target_string")


def _clock_string(self: Any) -> bool:
    # the clock's target_string, found again if it went
    if ent_is_target_string(self.enemy):
        return True
    self.enemy = g_utils.find(None, "targetname", self.target)
    if not ent_is_target_string(self.enemy):
        self.enemy = None
        return False
    return True


def func_clock_think(self: Any) -> None:
    if not self:
        return
    flags = self.spawnflags
    if _clock_string(self):
        if flags & (FUNC_CLOCK_SF_UP | FUNC_CLOCK_SF_DOWN):
            text = _clock_counter(self.style, self.health, CLOCK_MESSAGE_SIZE)
        else:
            text = _clock_time_of_day(CLOCK_MESSAGE_SIZE)
        _show_string(self.enemy.teammaster, text)
    if flags & FUNC_CLOCK_SF_UP:
        self.health += 1
    elif flags & FUNC_CLOCK_SF_DOWN:
        self.health -= 1
    finished = ((flags & FUNC_CLOCK_SF_UP and self.health > self.count)
                or (flags & FUNC_CLOCK_SF_DOWN and self.health < 0))
    if finished:
        if self.pathtarget:
            target, message = self.target, self.message
            self.target = self.pathtarget
            self.message = None
            g_utils.use_targets(self, self.activator)
            self.target, self.message = target, message
        if not flags & FUNC_CLOCK_SF_MULUSE:
            self.think = g_utils.free_edict
            self.nextthink = g_main.level.time + 1
            return
        _clock_reset(self)
        if flags & FUNC_CLOCK_SF_OFF:
            return
    self.nextthink = g_main.level.time + 1


def func_clock_use(self: Any, other: Any, activator: Any) -> None:
    if not self or not self.think:
        return
    if not self.spawnflags & FUNC_CLOCK_SF_MULUSE:
        self.use = None
    if self.activator:
        return
    self.activator = activator
    self.think(self)


def SP_func_clock(self: Any) -> None:  # noqa: N802
    if not self:
        return
    origin = g_utils.vtos(self.s.origin)
    if not self.target:
        g_main.gi.dprintf("%s with no target at %s\n", self.classname, origin)
        g_utils.free_edict(self)
        return
    if self.spawnflags & FUNC_CLOCK_SF_DOWN and self.count <= 0:
        g_main.gi.dprintf("%s with no count at %s\n", self.classname, origin)
        g_utils.free_edict(self)
        return
    if self.spawnflags & FUNC_CLOCK_SF_UP and self.count <= 0:
        self.count = CLOCK_UP_DEFAULT
    _clock_reset(self)
    self.think = func_clock_think
    if self.spawnflags & FUNC_CLOCK_SF_OFF:
        self.use = func_clock_use
    else:
        self.nextthink = g_main.level.time + 1


# misc_teleporter: its disc takes a player to its misc_teleporter_dest

def teleporter_touch(self: Any, other: Any, plane: Any, surf: Any) -> None:
    if not self or not other or not other.client:
        return
    dest = g_utils.find(None, "targetname", self.target)
    if not dest:
        g_main.gi.dprintf("Couldn't find destination\n")
        return
    gi = g_main.gi
    client = other.client
    # unlinked, so it can't get in kill_box's way
    gi.unlinkentity(other)
    shared.VectorCopy(dest.s.origin, other.s.origin)
    shared.VectorCopy(dest.s.origin, other.s.old_origin)
    other.s.origin[2] += 10
    # still, a moment
    shared.VectorClear(other.velocity)
    client.ps.pmove.pm_time = 160 >> 3
    client.ps.pmove.pm_flags |= shared.PMF_TIME_TELEPORT
    # the splash, at the disc and on the player
    self.owner.s.event = shared.EV_PLAYER_TELEPORT
    other.s.event = shared.EV_PLAYER_TELEPORT
    for i in range(3):
        client.ps.pmove.delta_angles[i] = TO_SHORT(
            shared.ANGLE2SHORT(dest.s.angles[i] - client.resp.cmd_angles[i]))
    shared.VectorClear(other.s.angles)
    shared.VectorClear(client.ps.viewangles)
    shared.VectorClear(client.v_angle)
    g_utils.kill_box(other)
    gi.linkentity(other)


def SP_misc_teleporter(ent: Any) -> None:  # noqa: N802
    if not ent:
        return
    if not ent.target:
        g_main.gi.dprintf("teleporter without a target.\n")
        g_utils.free_edict(ent)
        return
    gi = g_main.gi
    gi.setmodel(ent, "models/objects/dmspot/tris.md2")
    ent.s.skinnum = 1
    ent.s.effects = shared.EF_TELEPORTER
    ent.s.sound = gi.soundindex("world/amb10.wav")
    ent.solid = SOLID_BBOX
    shared.VectorSet(ent.mins, -32, -32, -24)
    shared.VectorSet(ent.maxs, 32, 32, -16)
    gi.linkentity(ent)
    trigger = g_utils.spawn()
    trigger.touch = teleporter_touch
    trigger.solid = SOLID_TRIGGER
    trigger.target = ent.target
    trigger.owner = ent
    shared.VectorCopy(ent.s.origin, trigger.s.origin)
    shared.VectorSet(trigger.mins, -8, -8, 8)
    shared.VectorSet(trigger.maxs, 8, 8, 24)
    gi.linkentity(trigger)


def SP_misc_teleporter_dest(ent: Any) -> None:  # noqa: N802
    if not ent:
        return
    g_main.gi.setmodel(ent, "models/objects/dmspot/tris.md2")
    ent.s.skinnum = 0
    ent.solid = SOLID_BBOX
    shared.VectorSet(ent.mins, -32, -32, -24)
    shared.VectorSet(ent.maxs, 32, 32, -16)
    g_main.gi.linkentity(ent)
