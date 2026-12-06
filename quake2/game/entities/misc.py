"""The miscellaneous entities (Yamagi's g_misc.c, with gibs.py, props.py and
clock.py): area portals, path corners and combat points, the viewthing,
lights, walls, falling and exploding brushes, and the teleporters.

The spawn functions and the callbacks keep their C names: the spawn table and
the save games find them by name.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game import combat, gibs, utils
from quake2.game.damage import MOD_CRUSH, MOD_EXPLOSIVE
from quake2.game.edict import (
    DAMAGE_NO,
    DAMAGE_YES,
    FL_FLY,
    FL_SWIM,
    MOVETYPE_NONE,
    MOVETYPE_PUSH,
    MOVETYPE_TOSS,
    SOLID_BBOX,
    SOLID_BSP,
    SOLID_NOT,
    SOLID_TRIGGER,
    SVF_NOCLIENT,
    Edict,
)
from quake2.game.monsters.info import AI_COMBAT_POINT, AI_STAND_GROUND
from quake2.game.random_numbers import crandom
from quake2.game.state import FRAMETIME
from quake2.shared import vectors
from quake2.shared.collision import CollisionSurface, Plane
from quake2.shared.contents import MASK_MONSTERSOLID
from quake2.shared.effects import (
    EF_ANIM_ALL,
    EF_ANIM_ALLFAST,
    EF_TELEPORTER,
    RF_FRAMELERP,
    EntityEvent,
)
from quake2.shared.limits import CS_LIGHTS
from quake2.shared.movement import PMF_TIME_TELEPORT
from quake2.shared.vectors import ORIGIN, to_short

if TYPE_CHECKING:
    from quake2.game.main import Game

NEVER = 100000000  # a pause that lasts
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


def use_areaportal(game: "Game", ent: Edict, other: Edict, activator: Edict | None) -> None:
    if not ent:
        return
    ent.count ^= 1  # open, or close
    game.gi.set_area_portal_state(ent.style, ent.count)


def spawn_func_areaportal(game: "Game", ent: Edict) -> None:
    if not ent:
        return
    ent.use = use_areaportal
    ent.count = 0  # always closed at the start


def path_corner_touch(game: "Game", self: Edict, other: Edict, plane: Plane | None,
                      surf: CollisionSurface | None) -> None:
    if not self or not other:
        return
    if other.movetarget is not self or other.enemy:
        return
    if self.pathtarget:
        target = self.target
        self.target = self.pathtarget
        utils.use_targets(game, self, other)
        self.target = target
    following = utils.pick_target(game, self.target) if self.target else None
    v = [0, 0, 0]
    if following and following.spawnflags & PATH_TELEPORT:
        vectors.vector_copy(following.s.origin, v)
        v[2] += following.mins[2]
        v[2] -= other.mins[2]
        vectors.vector_copy(v, other.s.origin)
        following = utils.pick_target(game, following.target)
        other.s.event = EntityEvent.OTHER_TELEPORT
    other.goalentity = other.movetarget = following
    if self.wait:
        other.monsterinfo.pausetime = game.level.time + self.wait
        other.monsterinfo.stand(game, other)
        return
    if not other.movetarget:
        other.monsterinfo.pausetime = game.level.time + NEVER
        other.monsterinfo.stand(game, other)
    else:
        vectors.vector_subtract(other.goalentity.s.origin, other.s.origin, v)
        other.ideal_yaw = utils.vector_to_yaw(v)


def spawn_path_corner(game: "Game", self: Edict) -> None:
    if not self:
        return
    if not self.targetname:
        game.gi.dprintf("path_corner with no targetname at %s\n", utils.vtos(self.s.origin))
        utils.free_edict(game, self)
        return
    self.solid = SOLID_TRIGGER
    self.touch = path_corner_touch
    vectors.vector_set(self.mins, -8, -8, -8)
    vectors.vector_set(self.maxs, 8, 8, 8)
    self.svflags |= SVF_NOCLIENT
    game.gi.linkentity(self)


def _combat_activator(other: Edict) -> Edict:
    # the player the monster is after, or else the monster
    for candidate in (other.enemy, other.oldenemy, other.activator):
        if candidate and candidate.client:
            return candidate
    return other


def point_combat_touch(game: "Game", self: Edict, other: Edict, plane: Plane | None,
                       surf: CollisionSurface | None) -> None:
    if not self or not other or other.movetarget is not self:
        return
    info = other.monsterinfo
    if self.target:
        other.target = self.target
        other.goalentity = other.movetarget = utils.pick_target(game, other.target)
        if other.goalentity:
            v = np.zeros(3, dtype=np.float32)
            vectors.vector_subtract(other.goalentity.s.origin, other.s.origin, v)
            other.ideal_yaw = utils.vector_to_yaw(v)
        else:
            game.gi.dprintf("%s at %s target %s does not exist\n", self.classname,
                            utils.vtos(self.s.origin), self.target)
            other.movetarget = self
        self.target = None
    elif self.spawnflags & COMBAT_HOLD and not other.flags & (FL_SWIM | FL_FLY):
        info.pausetime = game.level.time + NEVER
        info.aiflags |= AI_STAND_GROUND
        info.stand(game, other)
    if other.movetarget is self:
        other.target = None
        other.movetarget = None
        other.goalentity = other.enemy
        info.aiflags &= ~AI_COMBAT_POINT
    if self.pathtarget:
        target = self.target
        self.target = self.pathtarget
        utils.use_targets(game, self, _combat_activator(other))
        self.target = target


def spawn_point_combat(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.deathmatch.value:
        utils.free_edict(game, self)
        return
    self.solid = SOLID_TRIGGER
    self.touch = point_combat_touch
    vectors.vector_set(self.mins, -8, -8, -16)
    vectors.vector_set(self.maxs, 8, 8, 16)
    self.svflags = SVF_NOCLIENT
    game.gi.linkentity(self)


def viewthing_think(game: "Game", ent: Edict) -> None:
    if not ent:
        return
    ent.s.frame = (ent.s.frame + 1) % 7
    ent.nextthink = game.level.time + FRAMETIME


def spawn_viewthing(game: "Game", ent: Edict) -> None:
    if not ent:
        return
    game.gi.dprintf("viewthing spawned\n")
    ent.movetype = MOVETYPE_NONE
    ent.solid = SOLID_BBOX
    ent.s.renderfx = RF_FRAMELERP
    vectors.vector_set(ent.mins, -16, -16, -24)
    vectors.vector_set(ent.maxs, 16, 16, 32)
    ent.s.modelindex = game.gi.modelindex("models/objects/banner/tris.md2")
    game.gi.linkentity(ent)
    ent.nextthink = game.level.time + 0.5
    ent.think = viewthing_think


def spawn_info_null(game: "Game", self: Edict) -> None:
    """A point for the spotlights to aim at."""
    if self:
        utils.free_edict(game, self)


def spawn_info_notnull(game: "Game", self: Edict) -> None:
    """A point for the lightning to aim at."""
    if not self:
        return
    vectors.vector_copy(self.s.origin, self.absmin)
    vectors.vector_copy(self.s.origin, self.absmax)


def _light_style(game: "Game", self: Edict, on: bool) -> None:
    game.gi.configstring(CS_LIGHTS + self.style, "m" if on else "a")


def light_use(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    if not self:
        return
    if self.spawnflags & START_OFF:
        _light_style(game, self, True)
        self.spawnflags &= ~START_OFF
    else:
        _light_style(game, self, False)
        self.spawnflags |= START_OFF


def spawn_light(game: "Game", self: Edict) -> None:
    if not self:
        return
    # none in deathmatch: they'd send messages to everyone
    if not self.targetname or game.deathmatch.value:
        utils.free_edict(game, self)
        return
    if self.style >= 32:
        self.use = light_use
        _light_style(game, self, not self.spawnflags & START_OFF)


def func_wall_use(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    if not self:
        return
    if self.solid == SOLID_NOT:
        self.solid = SOLID_BSP
        self.svflags &= ~SVF_NOCLIENT
        utils.kill_box(game, self)
    else:
        self.solid = SOLID_NOT
        self.svflags |= SVF_NOCLIENT
    game.gi.linkentity(self)
    if not self.spawnflags & WALL_TOGGLE:
        self.use = None


def _animated(self: Edict, slow: int, fast: int) -> None:
    if self.spawnflags & slow:
        self.s.effects |= EF_ANIM_ALL
    if self.spawnflags & fast:
        self.s.effects |= EF_ANIM_ALLFAST


def spawn_func_wall(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.movetype = MOVETYPE_PUSH
    game.gi.setmodel(self, self.model)
    _animated(self, WALL_ANIMATED, WALL_ANIMATED_FAST)
    if not self.spawnflags & (WALL_TRIGGER_SPAWN | WALL_TOGGLE | WALL_START_ON):
        self.solid = SOLID_BSP
        game.gi.linkentity(self)
        return
    # it must be TRIGGER_SPAWN
    self.spawnflags |= WALL_TRIGGER_SPAWN
    # START_ON needs TOGGLE
    if self.spawnflags & WALL_START_ON and not self.spawnflags & WALL_TOGGLE:
        game.gi.dprintf("func_wall START_ON without TOGGLE\n")
        self.spawnflags |= WALL_TOGGLE
    self.use = func_wall_use
    if self.spawnflags & WALL_START_ON:
        self.solid = SOLID_BSP
    else:
        self.solid = SOLID_NOT
        self.svflags |= SVF_NOCLIENT
    game.gi.linkentity(self)


def func_object_touch(game: "Game", self: Edict, other: Edict, plane: Plane | None,
                      surf: CollisionSurface | None) -> None:
    # it squashes only what it falls on
    if not plane or plane.normal[2] < 1.0 or other.takedamage == DAMAGE_NO:
        return
    combat.deal_damage(game, other, self, self, ORIGIN, self.s.origin, ORIGIN, self.dmg, 1,
                         0, MOD_CRUSH)


def func_object_release(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.movetype = MOVETYPE_TOSS
    self.touch = func_object_touch


def func_object_use(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    if not self:
        return
    self.solid = SOLID_BSP
    self.svflags &= ~SVF_NOCLIENT
    self.use = None
    utils.kill_box(game, self)
    func_object_release(game, self)


def spawn_func_object(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.setmodel(self, self.model)
    for i in range(3):
        self.mins[i] += 1
        self.maxs[i] -= 1
    if not self.dmg:
        self.dmg = 100
    self.movetype = MOVETYPE_PUSH
    if self.spawnflags == 0:
        self.solid = SOLID_BSP
        self.think = func_object_release
        self.nextthink = game.level.time + 2 * FRAMETIME
    else:
        self.solid = SOLID_NOT
        self.use = func_object_use
        self.svflags |= SVF_NOCLIENT
    _animated(self, ANIMATED, ANIMATED_FAST)
    self.clipmask = MASK_MONSTERSOLID
    game.gi.linkentity(self)


def _chunks(game: "Game", self: Edict, origin: Any, size: Any, count: int, model: str,
            speed: float) -> None:
    chunk_origin = [0, 0, 0]
    for _ in range(count):
        for i in range(3):
            chunk_origin[i] = origin[i] + crandom(game) * size[i]
        gibs.throw_debris(game, self, model, speed, chunk_origin)


def func_explosive_explode(game: "Game", self: Edict, inflictor: Edict, attacker: Edict,
                           damage: int, point: Any) -> None:
    if not self or not inflictor or not attacker:
        return
    origin = [0, 0, 0]
    size = [0, 0, 0]
    # a brush model's origin is 0, 0, 0: its middle
    vectors.vector_scale(self.size, 0.5, size)
    vectors.vector_add(self.absmin, size, origin)
    vectors.vector_copy(origin, self.s.origin)
    self.takedamage = DAMAGE_NO
    if self.dmg:
        combat.deal_radius_damage(game, self, attacker, self.dmg, None, self.dmg + 40,
                                    MOD_EXPLOSIVE)
    vectors.vector_subtract(self.s.origin, inflictor.s.origin, self.velocity)
    vectors.vector_normalize(self.velocity)
    vectors.vector_scale(self.velocity, 150, self.velocity)
    # the chunks start toward the middle
    vectors.vector_scale(size, 0.5, size)
    mass = self.mass or 75
    if mass >= 100:
        _chunks(game, self, origin, size, min(mass // 100, 8), "models/objects/debris1/tris.md2",
                1)
    _chunks(game, self, origin, size, min(mass // 25, 16), "models/objects/debris2/tris.md2", 2)
    utils.use_targets(game, self, attacker)
    if self.dmg:
        gibs.become_explosion1(game, self)
    else:
        utils.free_edict(game, self)


def func_explosive_use(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    func_explosive_explode(game, self, self, other, self.health, ORIGIN)


def func_explosive_spawn(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    self.solid = SOLID_BSP
    self.svflags &= ~SVF_NOCLIENT
    self.use = None
    utils.kill_box(game, self)
    game.gi.linkentity(self)


def spawn_func_explosive(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.deathmatch.value:
        utils.free_edict(game, self)
        return
    self.movetype = MOVETYPE_PUSH
    game.gi.modelindex("models/objects/debris1/tris.md2")
    game.gi.modelindex("models/objects/debris2/tris.md2")
    game.gi.setmodel(self, self.model)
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
    game.gi.linkentity(self)


def teleporter_touch(game: "Game", self: Edict, other: Edict, plane: Plane | None,
                     surf: CollisionSurface | None) -> None:
    if not self or not other or not other.client:
        return
    dest = utils.find(game, None, "targetname", self.target)
    if not dest:
        game.gi.dprintf("Couldn't find destination\n")
        return
    gi = game.gi
    client = other.client
    # unlinked, so it can't get in kill_box's way
    gi.unlinkentity(other)
    vectors.vector_copy(dest.s.origin, other.s.origin)
    vectors.vector_copy(dest.s.origin, other.s.old_origin)
    other.s.origin[2] += 10
    # still, a moment
    vectors.vector_clear(other.velocity)
    client.ps.pmove.pm_time = 160 >> 3
    client.ps.pmove.pm_flags |= PMF_TIME_TELEPORT
    # the splash, at the disc and on the player
    self.owner.s.event = EntityEvent.PLAYER_TELEPORT
    other.s.event = EntityEvent.PLAYER_TELEPORT
    for i in range(3):
        client.ps.pmove.delta_angles[i] = to_short(
            vectors.angle_to_short(dest.s.angles[i] - client.resp.cmd_angles[i]))
    vectors.vector_clear(other.s.angles)
    vectors.vector_clear(client.ps.viewangles)
    vectors.vector_clear(client.v_angle)
    utils.kill_box(game, other)
    gi.linkentity(other)


def spawn_misc_teleporter(game: "Game", ent: Edict) -> None:
    if not ent:
        return
    if not ent.target:
        game.gi.dprintf("teleporter without a target.\n")
        utils.free_edict(game, ent)
        return
    gi = game.gi
    gi.setmodel(ent, "models/objects/dmspot/tris.md2")
    ent.s.skinnum = 1
    ent.s.effects = EF_TELEPORTER
    ent.s.sound = gi.soundindex("world/amb10.wav")
    ent.solid = SOLID_BBOX
    vectors.vector_set(ent.mins, -32, -32, -24)
    vectors.vector_set(ent.maxs, 32, 32, -16)
    gi.linkentity(ent)
    trigger = utils.spawn(game)
    trigger.touch = teleporter_touch
    trigger.solid = SOLID_TRIGGER
    trigger.target = ent.target
    trigger.owner = ent
    vectors.vector_copy(ent.s.origin, trigger.s.origin)
    vectors.vector_set(trigger.mins, -8, -8, 8)
    vectors.vector_set(trigger.maxs, 8, 8, 24)
    gi.linkentity(trigger)


def spawn_misc_teleporter_dest(game: "Game", ent: Edict) -> None:
    if not ent:
        return
    game.gi.setmodel(ent, "models/objects/dmspot/tris.md2")
    ent.s.skinnum = 0
    ent.solid = SOLID_BBOX
    vectors.vector_set(ent.mins, -32, -32, -24)
    vectors.vector_set(ent.maxs, 32, 32, -16)
    game.gi.linkentity(ent)
