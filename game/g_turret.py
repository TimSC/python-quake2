"""The turrets (Yamagi's g_turret.c): a big gun (turret_breach) on a base
(turret_base), aimed and fired by its driver (turret_driver, an infantry
model), who rides round with it.

The spawn functions and callbacks keep their C names: the spawn table and the
save games find them by name.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from typing import Any

import numpy as np

from common.header import shared
from common.header.shared import PITCH, YAW
from common.shared import shared as shared_c
from common.shared.shared import vec3_origin
from game import g_ai, g_combat, g_items, g_main, g_monster, g_utils, g_weapon
from game.header import local
from game.header.game import SOLID_BBOX, SOLID_BSP, SVF_MONSTER
from game.monster.infantry import infantry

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


def turret_blocked(self: Any, other: Any) -> None:
    """Whatever blocks a turret is crushed, on behalf of its driver."""
    if not self or not other or not other.takedamage:
        return
    attacker = self.teammaster.owner or self.teammaster
    g_combat.deal_damage(other, self, attacker, vec3_origin, other.s.origin, vec3_origin,
                         self.teammaster.dmg, CRUSH_KNOCKBACK, 0, local.MOD_CRUSH)


def _fire(self: Any) -> None:
    forward = np.zeros(3, dtype=np.float32)
    right = np.zeros(3, dtype=np.float32)
    up = np.zeros(3, dtype=np.float32)
    start = np.zeros(3, dtype=np.float32)
    shared_c.AngleVectors(self.s.angles, forward, right, up)
    shared_c.VectorMA(self.s.origin, self.move_origin[0], forward, start)
    shared_c.VectorMA(start, self.move_origin[1], right, start)
    shared_c.VectorMA(start, self.move_origin[2], up, start)
    # whole numbers, as the C's ints (the port kept the fractions)
    damage = int(100 + local.random() * 50)
    speed = int(550 + 50 * g_main.skill.value)
    g_weapon.fire_rocket(self.teammaster.owner, start, forward, damage, speed, ROCKET_RADIUS,
                         damage)
    g_main.gi.positioned_sound(start, self, shared.CHAN_WEAPON,
                               g_main.gi.soundindex("weapons/rocklf1a.wav"), 1,
                               shared.ATTN_NORM, 0)


def _clamp_aim(self: Any) -> None:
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


def _carry_driver(self: Any, driver: Any) -> None:
    # the driver turns with the gun, and moves to stay behind it
    driver.avelocity[0] = self.avelocity[0]
    driver.avelocity[1] = self.avelocity[1]
    target = np.zeros(3, dtype=np.float32)
    move = np.zeros(3, dtype=np.float32)
    angle = (self.s.angles[1] + driver.move_origin[1]) * (math.pi * 2 / 360)
    target[0] = _snap_to_eighths(self.s.origin[0] + math.cos(angle) * driver.move_origin[0])
    target[1] = _snap_to_eighths(self.s.origin[1] + math.sin(angle) * driver.move_origin[0])
    target[2] = driver.s.origin[2]
    shared.VectorSubtract(target, driver.s.origin, move)
    driver.velocity[0] = move[0] * 1.0 / local.FRAMETIME
    driver.velocity[1] = move[1] * 1.0 / local.FRAMETIME
    angle = self.s.angles[PITCH] * (math.pi * 2 / 360)
    height = _snap_to_eighths(self.s.origin[2] + driver.move_origin[0] * math.tan(angle)
                              + driver.move_origin[2])
    driver.velocity[2] = (height - driver.s.origin[2]) * 1.0 / local.FRAMETIME


def turret_breach_think(self: Any) -> None:
    """Turn the gun toward its aim, at its speed, with its base; carry the
    driver round; fire when the driver says."""
    if not self:
        return
    current = np.zeros(3, dtype=np.float32)
    shared.VectorCopy(self.s.angles, current)
    _normalize_angles(current)
    _clamp_aim(self)

    delta = np.zeros(3, dtype=np.float32)
    shared.VectorSubtract(self.move_angles, current, delta)
    delta[0] = _wrap(delta[0])
    delta[1] = _wrap(delta[1])
    delta[2] = 0
    turn = self.speed * local.FRAMETIME
    for i in (0, 1):
        if delta[i] > turn:
            delta[i] = turn
        if delta[i] < -1 * turn:
            delta[i] = -1 * turn
    shared_c.VectorScale(delta, 1.0 / local.FRAMETIME, self.avelocity)
    self.nextthink = g_main.level.time + local.FRAMETIME

    ent = self.teammaster
    while ent:
        ent.avelocity[1] = self.avelocity[1]
        ent = ent.teamchain
    if self.owner:
        _carry_driver(self, self.owner)
        if self.spawnflags & FIRE:
            _fire(self)
            self.spawnflags &= ~FIRE


def turret_breach_finish_init(self: Any) -> None:
    """The muzzle's offset, from the gun's target (then freed)."""
    if not self:
        return
    if not self.target:
        g_main.gi.dprintf(f"{self.classname} at {g_utils.vtos(self.s.origin)} needs a target\n")
    else:
        self.target_ent = g_utils.pick_target(self.target)
        shared.VectorSubtract(self.target_ent.s.origin, self.s.origin, self.move_origin)
        g_utils.free_edict(self.target_ent)
    self.teammaster.dmg = self.dmg
    self.think = turret_breach_think
    self.think(self)


def SP_turret_breach(self: Any) -> None:  # noqa: N802
    if not self:
        return
    self.solid = SOLID_BSP
    self.movetype = local.MOVETYPE_PUSH
    g_main.gi.setmodel(self, self.model)
    if not self.speed:
        self.speed = DEFAULT_SPEED
    if not self.dmg:
        self.dmg = DEFAULT_DAMAGE
    st = g_main.st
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
    self.nextthink = g_main.level.time + local.FRAMETIME
    g_main.gi.linkentity(self)


def SP_turret_base(self: Any) -> None:  # noqa: N802
    if not self:
        return
    self.solid = SOLID_BSP
    self.movetype = local.MOVETYPE_PUSH
    g_main.gi.setmodel(self, self.model)
    self.blocked = turret_blocked
    g_main.gi.linkentity(self)


def turret_driver_die(self: Any, inflictor: Any, attacker: Any, damage: int,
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
    self.flags &= ~local.FL_TEAMSLAVE
    gun.owner = None
    gun.teammaster.owner = None
    infantry.infantry_die(self, inflictor, attacker, damage, point)


def turret_driver_think(self: Any) -> None:
    """Aim the gun at the enemy; fire once the driver has seen it for its
    reaction time (by skill)."""
    if not self:
        return
    level = g_main.level
    info = self.monsterinfo
    self.nextthink = level.time + local.FRAMETIME
    if self.enemy and (not self.enemy.inuse or self.enemy.health <= 0):
        self.enemy = None
    if not self.enemy:
        if not g_ai.find_target(self):
            return
        info.trail_time = level.time
        info.aiflags &= ~local.AI_LOST_SIGHT
    elif g_ai.visible(self, self.enemy):
        if info.aiflags & local.AI_LOST_SIGHT:
            info.trail_time = level.time
            info.aiflags &= ~local.AI_LOST_SIGHT
    else:
        info.aiflags |= local.AI_LOST_SIGHT
        return

    target = np.zeros(3, dtype=np.float32)
    to_target = np.zeros(3, dtype=np.float32)
    shared.VectorCopy(self.enemy.s.origin, target)
    target[2] += self.enemy.viewheight
    shared.VectorSubtract(target, self.target_ent.s.origin, to_target)
    self.target_ent.move_angles[:] = g_utils.vector_to_angles(to_target)

    if level.time < info.attack_finished:
        return
    reaction_time = (3 - g_main.skill.value) * 1.0
    if level.time - info.trail_time < reaction_time:
        return
    info.attack_finished = level.time + reaction_time + 1.0
    self.target_ent.spawnflags |= FIRE


def turret_driver_link(self: Any) -> None:
    """Join the gun's team, last, at its distance and angle from the gun."""
    if not self:
        return
    self.think = turret_driver_think
    self.nextthink = g_main.level.time + local.FRAMETIME
    gun = self.target_ent = g_utils.pick_target(self.target)
    gun.owner = self
    gun.teammaster.owner = self
    shared.VectorCopy(gun.s.angles, self.s.angles)

    offset = np.zeros(3, dtype=np.float32)
    offset[0] = gun.s.origin[0] - self.s.origin[0]
    offset[1] = gun.s.origin[1] - self.s.origin[1]
    offset[2] = 0
    self.move_origin[0] = shared_c.VectorLength(offset)
    shared.VectorSubtract(self.s.origin, gun.s.origin, offset)
    angles = g_utils.vector_to_angles(offset)
    _normalize_angles(angles)
    self.move_origin[1] = angles[1]
    self.move_origin[2] = self.s.origin[2] - gun.s.origin[2]

    ent = gun.teammaster
    while ent.teamchain:
        ent = ent.teamchain
    ent.teamchain = self
    self.teammaster = gun.teammaster
    self.flags |= local.FL_TEAMSLAVE


def SP_turret_driver(self: Any) -> None:  # noqa: N802
    if not self:
        return
    if g_main.deathmatch.value:
        g_utils.free_edict(self)
        return
    self.movetype = local.MOVETYPE_PUSH
    self.solid = SOLID_BBOX
    self.s.modelindex = g_main.gi.modelindex("models/monsters/infantry/tris.md2")
    shared.VectorSet(self.mins, -16, -16, -24)
    shared.VectorSet(self.maxs, 16, 16, 32)
    self.health = 100
    self.gib_health = 0
    self.mass = 200
    self.viewheight = 24
    self.die = turret_driver_die
    self.monsterinfo.stand = infantry.infantry_stand
    self.flags |= local.FL_NO_KNOCKBACK
    g_main.level.total_monsters += 1
    self.svflags |= SVF_MONSTER
    self.s.renderfx |= shared.RF_FRAMELERP
    self.takedamage = local.damage_t.DAMAGE_AIM.value
    self.use = g_monster.monster_use
    self.clipmask = shared.MASK_MONSTERSOLID
    shared.VectorCopy(self.s.origin, self.s.old_origin)
    self.monsterinfo.aiflags |= local.AI_STAND_GROUND | local.AI_DUCKED
    item = g_main.st.item
    if item:
        self.item = g_items.find_item_by_classname(item)
        if not self.item:
            g_main.gi.dprintf(f"{self.classname} at {g_utils.vtos(self.s.origin)} "
                              f"has bad item: {item}\n")
    self.think = turret_driver_link
    self.nextthink = g_main.level.time + local.FRAMETIME
    g_main.gi.linkentity(self)
