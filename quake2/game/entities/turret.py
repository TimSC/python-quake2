"""The turrets (Yamagi's g_turret.c): a big gun (turret_breach) on a base
(turret_base), aimed and fired by its driver (turret_driver, an infantry
model), who rides round with it.

The spawn functions and callbacks keep their C names: the spawn table and the
save games find them by name.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game import combat, items, shots, utils
from quake2.game.damage import MOD_CRUSH
from quake2.game.edict import (
    DAMAGE_AIM,
    FL_NO_KNOCKBACK,
    FL_TEAMSLAVE,
    MOVETYPE_PUSH,
    SOLID_BBOX,
    SOLID_BSP,
    SVF_MONSTER,
    Edict,
)
from quake2.game.monsters import ai, common, infantry
from quake2.game.monsters.info import AI_DUCKED, AI_LOST_SIGHT, AI_STAND_GROUND
from quake2.game.random_numbers import random
from quake2.game.state import FRAMETIME
from quake2.shared import vectors
from quake2.shared.contents import MASK_MONSTERSOLID
from quake2.shared.effects import RF_FRAMELERP
from quake2.shared.game_api import ATTN_NORM, CHAN_WEAPON
from quake2.shared.vectors import ORIGIN, PITCH, YAW

if TYPE_CHECKING:
    from quake2.game.main import Game

# the driver tells the gun to fire by this spawnflag (the C's FIXME)
FIRE = 65536
DEFAULT_SPEED = 50
DEFAULT_DAMAGE = 10
DEFAULT_PITCH = (-30, 30)
DEFAULT_MAX_YAW = 360
ROCKET_RADIUS = 150
CRUSH_KNOCKBACK = 10


def _normalize_angles(angles: Any) -> None:
    # pitch and yaw into 0 to 360
    for i in (0, 1):
        while angles[i] > 360:
            angles[i] -= 360
        while angles[i] < 0:
            angles[i] += 360


def _snap_to_eighths(x: float) -> float:
    # the network sends positions in eighths of a unit
    x *= 8.0
    x += 0.5 if x > 0.0 else -0.5
    return 0.125 * int(x)


def _wrap(angle: Any) -> Any:
    if angle < -180:
        return angle + 360
    if angle > 180:
        return angle - 360
    return angle


def turret_blocked(game: "Game", self: Edict, other: Edict) -> None:
    """Whatever blocks a turret is crushed, on behalf of its driver."""
    if not self or not other or not other.takedamage:
        return
    attacker = self.teammaster.owner or self.teammaster
    combat.deal_damage(game, other, self, attacker, ORIGIN, other.s.origin, ORIGIN,
                         self.teammaster.dmg, CRUSH_KNOCKBACK, 0, MOD_CRUSH)


def _fire(game: "Game", self: Edict) -> None:
    forward = np.zeros(3, dtype=np.float32)
    right = np.zeros(3, dtype=np.float32)
    up = np.zeros(3, dtype=np.float32)
    start = np.zeros(3, dtype=np.float32)
    vectors.angle_vectors(self.s.angles, forward, right, up)
    vectors.vector_ma(self.s.origin, self.move_origin[0], forward, start)
    vectors.vector_ma(start, self.move_origin[1], right, start)
    vectors.vector_ma(start, self.move_origin[2], up, start)
    # whole numbers, as the C's ints (the port kept the fractions)
    damage = int(100 + random(game) * 50)
    speed = int(550 + 50 * game.skill.value)
    shots.fire_rocket(game, self.teammaster.owner, start, forward, damage, speed, ROCKET_RADIUS,
                      damage)
    game.gi.positioned_sound(start, self, CHAN_WEAPON,
                             game.gi.soundindex("weapons/rocklf1a.wav"), 1,
                             ATTN_NORM, 0)


def _clamp_aim(self: Edict) -> None:
    # the aim held within the gun's pitch and yaw limits (pos1 and pos2)
    aim = self.move_angles
    _normalize_angles(aim)
    if aim[PITCH] > 180:
        aim[PITCH] -= 360
    if aim[PITCH] > self.pos1[PITCH]:
        aim[PITCH] = self.pos1[PITCH]
    elif aim[PITCH] < self.pos2[PITCH]:
        aim[PITCH] = self.pos2[PITCH]
    if aim[YAW] < self.pos1[YAW] or aim[YAW] > self.pos2[YAW]:
        to_min = _wrap(abs(self.pos1[YAW] - aim[YAW]))
        to_max = _wrap(abs(self.pos2[YAW] - aim[YAW]))
        aim[YAW] = self.pos1[YAW] if abs(to_min) < abs(to_max) else self.pos2[YAW]


def _carry_driver(self: Edict, driver: Edict) -> None:
    # the driver turns with the gun, and moves to stay behind it
    driver.avelocity[0] = self.avelocity[0]
    driver.avelocity[1] = self.avelocity[1]
    target = np.zeros(3, dtype=np.float32)
    move = np.zeros(3, dtype=np.float32)
    angle = (self.s.angles[1] + driver.move_origin[1]) * (math.pi * 2 / 360)
    target[0] = _snap_to_eighths(self.s.origin[0] + math.cos(angle) * driver.move_origin[0])
    target[1] = _snap_to_eighths(self.s.origin[1] + math.sin(angle) * driver.move_origin[0])
    target[2] = driver.s.origin[2]
    vectors.vector_subtract(target, driver.s.origin, move)
    driver.velocity[0] = move[0] * 1.0 / FRAMETIME
    driver.velocity[1] = move[1] * 1.0 / FRAMETIME
    angle = self.s.angles[PITCH] * (math.pi * 2 / 360)
    height = _snap_to_eighths(self.s.origin[2] + driver.move_origin[0] * math.tan(angle)
                              + driver.move_origin[2])
    driver.velocity[2] = (height - driver.s.origin[2]) * 1.0 / FRAMETIME


def turret_breach_think(game: "Game", self: Edict) -> None:
    """Turn the gun toward its aim, at its speed, with its base; carry the
    driver round; fire when the driver says."""
    if not self:
        return
    current = np.zeros(3, dtype=np.float32)
    vectors.vector_copy(self.s.angles, current)
    _normalize_angles(current)
    _clamp_aim(self)

    delta = np.zeros(3, dtype=np.float32)
    vectors.vector_subtract(self.move_angles, current, delta)
    delta[0] = _wrap(delta[0])
    delta[1] = _wrap(delta[1])
    delta[2] = 0
    turn = self.speed * FRAMETIME
    for i in (0, 1):
        if delta[i] > turn:
            delta[i] = turn
        if delta[i] < -1 * turn:
            delta[i] = -1 * turn
    vectors.vector_scale(delta, 1.0 / FRAMETIME, self.avelocity)
    self.nextthink = game.level.time + FRAMETIME

    ent = self.teammaster
    while ent:
        ent.avelocity[1] = self.avelocity[1]
        ent = ent.teamchain
    if self.owner:
        _carry_driver(self, self.owner)
        if self.spawnflags & FIRE:
            _fire(game, self)
            self.spawnflags &= ~FIRE


def turret_breach_finish_init(game: "Game", self: Edict) -> None:
    """The muzzle's offset, from the gun's target (then freed)."""
    if not self:
        return
    if not self.target:
        game.gi.dprintf(f"{self.classname} at {utils.vtos(self.s.origin)} needs a target\n")
    else:
        self.target_ent = utils.pick_target(game, self.target)
        vectors.vector_subtract(self.target_ent.s.origin, self.s.origin, self.move_origin)
        utils.free_edict(game, self.target_ent)
    self.teammaster.dmg = self.dmg
    self.think = turret_breach_think
    self.think(game, self)


def spawn_turret_breach(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.solid = SOLID_BSP
    self.movetype = MOVETYPE_PUSH
    game.gi.setmodel(self, self.model)
    if not self.speed:
        self.speed = DEFAULT_SPEED
    if not self.dmg:
        self.dmg = DEFAULT_DAMAGE
    st = game.spawn_temp
    if not st.minpitch:
        st.minpitch = DEFAULT_PITCH[0]
    if not st.maxpitch:
        st.maxpitch = DEFAULT_PITCH[1]
    if not st.maxyaw:
        st.maxyaw = DEFAULT_MAX_YAW
    # pitches are the other way up
    self.pos1[PITCH] = -1 * st.minpitch
    self.pos1[YAW] = st.minyaw
    self.pos2[PITCH] = -1 * st.maxpitch
    self.pos2[YAW] = st.maxyaw
    self.ideal_yaw = self.s.angles[YAW]
    self.move_angles[YAW] = self.ideal_yaw
    self.blocked = turret_blocked
    self.think = turret_breach_finish_init
    self.nextthink = game.level.time + FRAMETIME
    game.gi.linkentity(self)


def spawn_turret_base(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.solid = SOLID_BSP
    self.movetype = MOVETYPE_PUSH
    game.gi.setmodel(self, self.model)
    self.blocked = turret_blocked
    game.gi.linkentity(self)


def turret_driver_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
                      point: Any) -> None:
    """The gun levels and stops; the driver leaves its team and dies as an
    infantry."""
    if not self or not inflictor or not attacker:
        return
    gun = self.target_ent
    gun.move_angles[0] = 0
    ent = gun.teammaster
    while ent.teamchain is not self:
        ent = ent.teamchain
    ent.teamchain = None
    self.teammaster = None
    self.flags &= ~FL_TEAMSLAVE
    gun.owner = None
    gun.teammaster.owner = None
    infantry.infantry_die(game, self, inflictor, attacker, damage, point)


def turret_driver_think(game: "Game", self: Edict) -> None:
    """Aim the gun at the enemy; fire once the driver has seen it for its
    reaction time (by skill)."""
    if not self:
        return
    level = game.level
    info = self.monsterinfo
    self.nextthink = level.time + FRAMETIME
    if self.enemy and (not self.enemy.inuse or self.enemy.health <= 0):
        self.enemy = None
    if not self.enemy:
        if not ai.find_target(game, self):
            return
        info.trail_time = level.time
        info.aiflags &= ~AI_LOST_SIGHT
    elif ai.visible(game, self, self.enemy):
        if info.aiflags & AI_LOST_SIGHT:
            info.trail_time = level.time
            info.aiflags &= ~AI_LOST_SIGHT
    else:
        info.aiflags |= AI_LOST_SIGHT
        return

    target = np.zeros(3, dtype=np.float32)
    to_target = np.zeros(3, dtype=np.float32)
    vectors.vector_copy(self.enemy.s.origin, target)
    target[2] += self.enemy.viewheight
    vectors.vector_subtract(target, self.target_ent.s.origin, to_target)
    self.target_ent.move_angles[:] = utils.vector_to_angles(to_target)

    if level.time < info.attack_finished:
        return
    reaction_time = (3 - game.skill.value) * 1.0
    if level.time - info.trail_time < reaction_time:
        return
    info.attack_finished = level.time + reaction_time + 1.0
    self.target_ent.spawnflags |= FIRE


def turret_driver_link(game: "Game", self: Edict) -> None:
    """Join the gun's team, last, at its distance and angle from the gun."""
    if not self:
        return
    self.think = turret_driver_think
    self.nextthink = game.level.time + FRAMETIME
    gun = self.target_ent = utils.pick_target(game, self.target)
    gun.owner = self
    gun.teammaster.owner = self
    vectors.vector_copy(gun.s.angles, self.s.angles)

    offset = np.zeros(3, dtype=np.float32)
    offset[0] = gun.s.origin[0] - self.s.origin[0]
    offset[1] = gun.s.origin[1] - self.s.origin[1]
    offset[2] = 0
    self.move_origin[0] = vectors.vector_length(offset)
    vectors.vector_subtract(self.s.origin, gun.s.origin, offset)
    angles = utils.vector_to_angles(offset)
    _normalize_angles(angles)
    self.move_origin[1] = angles[1]
    self.move_origin[2] = self.s.origin[2] - gun.s.origin[2]

    ent = gun.teammaster
    while ent.teamchain:
        ent = ent.teamchain
    ent.teamchain = self
    self.teammaster = gun.teammaster
    self.flags |= FL_TEAMSLAVE


def spawn_turret_driver(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.deathmatch.value:
        utils.free_edict(game, self)
        return
    self.movetype = MOVETYPE_PUSH
    self.solid = SOLID_BBOX
    self.s.modelindex = game.gi.modelindex("models/monsters/infantry/tris.md2")
    vectors.vector_set(self.mins, -16, -16, -24)
    vectors.vector_set(self.maxs, 16, 16, 32)
    self.health = 100
    self.gib_health = 0
    self.mass = 200
    self.viewheight = 24
    self.die = turret_driver_die
    self.monsterinfo.stand = infantry.infantry_stand
    self.flags |= FL_NO_KNOCKBACK
    game.level.total_monsters += 1
    self.svflags |= SVF_MONSTER
    self.s.renderfx |= RF_FRAMELERP
    self.takedamage = DAMAGE_AIM
    self.use = common.monster_use
    self.clipmask = MASK_MONSTERSOLID
    vectors.vector_copy(self.s.origin, self.s.old_origin)
    self.monsterinfo.aiflags |= AI_STAND_GROUND | AI_DUCKED
    item = game.spawn_temp.item
    if item:
        self.item = items.find_item_by_classname(game, item)
        if not self.item:
            game.gi.dprintf(f"{self.classname} at {utils.vtos(self.s.origin)} "
                            f"has bad item: {item}\n")
    self.think = turret_driver_link
    self.nextthink = game.level.time + FRAMETIME
    game.gi.linkentity(self)
