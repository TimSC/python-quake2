"""The monsters' AI (Yamagi's g_ai.c): standing, walking, charging and running
at an enemy, finding one by sight or sound, and deciding when to attack.

The ai_* functions are the moves' AI functions, called each frame with the
frame's distance; they and M_CheckAttack keep their C names (the save games
and the moves name them).

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from dataclasses import dataclass
from typing import Any

import numpy as np

from common.header import shared
from common.shared import rand
from common.shared import shared as shared_c
from common.shared.shared import vec3_origin
from game import g_main, g_monster, g_utils
from game.header import local
from game.header.game import SVF_MONSTER
from game.monster.misc import move as m_move
from game.player import trail as p_trail

YAW = shared.YAW
NEAR_RANGE = 500
MID_RANGE = 1000
HEARING_RANGE = 1000
CLEAR_SHOT = (shared.CONTENTS_SOLID | shared.CONTENTS_MONSTER | shared.CONTENTS_SLIME
              | shared.CONTENTS_LAVA | shared.CONTENTS_WINDOW)


@dataclass(slots=True)
class EnemyCheck:
    """What ai_checkattack last found of a monster's enemy (the C's statics):
    M_CheckAttack and ai_run read it for the same monster after."""

    visible: bool = False
    in_front: bool = False
    range: int = 0
    yaw: float = 0.0


last_check = EnemyCheck()


def set_sight_client() -> None:
    """Picks the next living player for the monsters to look for this frame."""
    level, edicts = g_main.level, g_main.g_edicts
    start = 1 if level.sight_client is None else edicts.index(level.sight_client)
    check = start
    while True:
        check += 1
        if check > int(g_main.maxclients.value):
            check = 1
        ent = edicts[check]
        if ent.inuse and ent.health > 0 and not (ent.flags & local.FL_NOTARGET):
            level.sight_client = ent
            return
        if check == start:
            level.sight_client = None  # nobody to see
            return


def ai_move(self: Any, dist: float) -> None:
    """Moves dist along the facing."""
    if not self:
        return
    m_move.walk_move(self, self.s.angles[YAW], dist)


def ai_stand(self: Any, dist: float) -> None:
    """Stands around looking for players."""
    if not self:
        return
    info, level = self.monsterinfo, g_main.level
    v = np.zeros((3,), dtype=np.float32)
    if dist:
        m_move.walk_move(self, self.s.angles[YAW], dist)
    if info.aiflags & local.AI_STAND_GROUND:
        if self.enemy:
            shared.VectorSubtract(self.enemy.s.origin, self.s.origin, v)
            self.ideal_yaw = g_utils.vectoyaw(v)
            if self.s.angles[YAW] != self.ideal_yaw and info.aiflags & local.AI_TEMP_STAND_GROUND:
                info.aiflags &= ~(local.AI_STAND_GROUND | local.AI_TEMP_STAND_GROUND)
                info.run(self)
            m_move.change_yaw(self)
            ai_checkattack(self)
        else:
            find_target(self)
        return
    if find_target(self):
        return
    if level.time > info.pausetime:
        info.walk(self)
        return
    if not (self.spawnflags & 1) and info.idle and level.time > info.idle_time:
        if info.idle_time:
            info.idle(self)
            info.idle_time = level.time + 15 + local.random() * 15
        else:
            info.idle_time = level.time + local.random() * 15


def ai_walk(self: Any, dist: float) -> None:
    """Walks the monster's beat, looking for players."""
    if not self:
        return
    info, level = self.monsterinfo, g_main.level
    m_move.move_to_goal(self, dist)
    if find_target(self):
        return
    if info.search and level.time > info.idle_time:
        if info.idle_time:
            info.search(self)
            info.idle_time = level.time + 15 + local.random() * 15
        else:
            info.idle_time = level.time + local.random() * 15


def ai_charge(self: Any, dist: float) -> None:
    """Turns towards the enemy and moves on."""
    if not self:
        return
    v = np.zeros((3,), dtype=np.float32)
    if self.enemy:
        shared.VectorSubtract(self.enemy.s.origin, self.s.origin, v)
    self.ideal_yaw = g_utils.vectoyaw(v)
    m_move.change_yaw(self)
    if dist:
        m_move.walk_move(self, self.s.angles[YAW], dist)


def ai_turn(self: Any, dist: float) -> None:
    """Turns towards the ideal yaw without moving (but for dist)."""
    if not self:
        return
    if dist:
        m_move.walk_move(self, self.s.angles[YAW], dist)
    if find_target(self):
        return
    m_move.change_yaw(self)


def ai_range(self: Any, other: Any) -> int:
    """How far other is: RANGE_MELEE, RANGE_NEAR, RANGE_MID or RANGE_FAR."""
    if not self or not other:
        return 0
    v = np.zeros((3,), dtype=np.float32)
    shared.VectorSubtract(self.s.origin, other.s.origin, v)
    distance = shared_c.VectorLength(v)
    if distance < local.MELEE_DISTANCE:
        return local.RANGE_MELEE
    if distance < NEAR_RANGE:
        return local.RANGE_NEAR
    if distance < MID_RANGE:
        return local.RANGE_MID
    return local.RANGE_FAR


def visible(self: Any, other: Any) -> bool:
    """Whether self's eyes see other's, in front or not."""
    if not self or not other:
        return False
    spot1 = [0, 0, 0]
    spot2 = [0, 0, 0]
    shared.VectorCopy(self.s.origin, spot1)
    spot1[2] += self.viewheight
    shared.VectorCopy(other.s.origin, spot2)
    spot2[2] += other.viewheight
    trace = g_main.gi.trace(spot1, vec3_origin, vec3_origin, spot2, self, shared.MASK_OPAQUE)
    return trace.fraction == 1.0


def infront(self: Any, other: Any) -> bool:
    """Whether other is in self's field of view."""
    if not self or not other:
        return False
    vec = [0, 0, 0]
    forward = [0, 0, 0]
    shared_c.AngleVectors(self.s.angles, forward, None, None)
    shared.VectorSubtract(other.s.origin, self.s.origin, vec)
    shared_c.VectorNormalize(vec)
    return shared.DotProduct(vec, forward) > 0.3


def hunt_target(self: Any) -> None:
    """Goes after the enemy."""
    if not self:
        return
    vec = np.zeros((3,), dtype=np.float32)
    self.goalentity = self.enemy
    if self.monsterinfo.aiflags & local.AI_STAND_GROUND:
        self.monsterinfo.stand(self)
    else:
        self.monsterinfo.run(self)
    if visible(self, self.enemy):
        shared.VectorSubtract(self.enemy.s.origin, self.s.origin, vec)
    else:
        shared.VectorClear(vec)
    self.ideal_yaw = g_utils.vectoyaw(vec)
    if not (self.monsterinfo.aiflags & local.AI_STAND_GROUND):
        g_monster.attack_finished(self, 1)  # a while before the first attack


def found_target(self: Any) -> None:
    """The monster has a new enemy: to a combat point if it has one, else
    after the enemy."""
    if not self or not self.enemy or not self.enemy.inuse:
        return
    level = g_main.level
    v = np.zeros((3,), dtype=np.float32)
    if self.enemy.client:
        # the other monsters see this one for a while
        level.sight_entity = self
        level.sight_entity_framenum = level.framenum
        level.sight_entity.light_level = 128
    self.show_hostile = level.time + 1
    shared.VectorCopy(self.enemy.s.origin, self.monsterinfo.last_sighting)
    self.monsterinfo.trail_time = level.time
    if not self.combattarget:
        hunt_target(self)
        return
    combatpoint = g_utils.G_PickTarget(self.combattarget)
    if not combatpoint:
        g_main.gi.dprintf("%s at %s, combattarget %s not found\n", self.classname,
                          g_utils.vtos(self.s.origin), self.combattarget)
        hunt_target(self)
        return
    shared.VectorSubtract(combatpoint.s.origin, self.s.origin, v)
    self.ideal_yaw = g_utils.vectoyaw(v)
    # the combat target is used once, and the point is the monster's
    self.combattarget = None
    self.monsterinfo.aiflags |= local.AI_COMBAT_POINT
    self.monsterinfo.pausetime = 0
    combatpoint.targetname = None
    self.goalentity = self.movetarget = combatpoint
    self.monsterinfo.run(self)


def _noticed(self: Any, level: Any) -> tuple[Any, bool, bool]:
    """Who the monster might notice this frame: a monster that saw a player, a
    player's noise, or the player to check; whether it's heard, and whether it's
    a monster. An ambush monster (the first spawnflag) wakes on seeing a player
    only."""
    recent = level.framenum - 1
    ambush = self.spawnflags & 1
    if level.sight_entity_framenum >= recent and not ambush:
        return level.sight_entity, False, True
    if level.sound_entity_framenum >= recent:
        return level.sound_entity, True, False
    if not self.enemy and level.sound2_entity_framenum >= recent and not ambush:
        return level.sound2_entity, True, False
    return level.sight_client, False, False


def find_target(self: Any) -> bool:
    """Looks for an enemy, by sight or by sound; True if it found one."""
    if not self:
        return False
    info, level = self.monsterinfo, g_main.level
    if info.aiflags & (local.AI_GOOD_GUY | local.AI_COMBAT_POINT):
        return False  # a good guy, or on its way to a combat point
    client, heardit, monster = _noticed(self, level)
    if monster and client.enemy == self.enemy:
        return False  # the monster that saw a player is after the same one
    if not client or not client.inuse or (client.client and level.intermissiontime):
        return False
    if client == self.enemy:
        return True
    if client.client:
        if client.flags & local.FL_NOTARGET:
            return False
    elif client.svflags & SVF_MONSTER:
        if not client.enemy or client.enemy.flags & local.FL_NOTARGET:
            return False
    elif heardit:
        if client.owner.flags & local.FL_NOTARGET:
            return False
    else:
        return False
    if not heardit:
        distance = ai_range(self, client)
        if distance == local.RANGE_FAR:
            return False
        if client.light_level <= 5:
            return False  # too dark to see
        if not visible(self, client):
            return False
        if distance == local.RANGE_NEAR:
            if client.show_hostile < level.time and not infront(self, client):
                return False
        elif distance == local.RANGE_MID:
            if not infront(self, client):
                return False
        self.enemy = client
        if self.enemy.classname != "player_noise":
            info.aiflags &= ~local.AI_SOUND_TARGET
            if not self.enemy.client:
                # a monster that saw a player: after that player
                self.enemy = self.enemy.enemy
                if not self.enemy.client:
                    self.enemy = None
                    return False
    else:
        temp = np.zeros((3,), dtype=np.float32)
        if self.spawnflags & 1:
            if not visible(self, client):
                return False
        elif not g_main.gi.inPHS(self.s.origin, client.s.origin):
            return False
        shared.VectorSubtract(client.s.origin, self.s.origin, temp)
        if shared_c.VectorLength(temp) > HEARING_RANGE:
            return False
        # not through closed area portals
        if client.areanum != self.areanum and not g_main.gi.AreasConnected(self.areanum,
                                                                          client.areanum):
            return False
        self.ideal_yaw = g_utils.vectoyaw(temp)
        m_move.change_yaw(self)
        # after the sound for a while, to find the player
        info.aiflags |= local.AI_SOUND_TARGET
        self.enemy = client
    found_target(self)
    if not (info.aiflags & local.AI_SOUND_TARGET) and info.sight:
        info.sight(self, self.enemy)
    return True


def facing_ideal(self: Any) -> bool:
    if not self:
        return False
    delta = shared_c.anglemod(self.s.angles[YAW] - self.ideal_yaw)
    return not 45 < delta < 315


def M_CheckAttack(self: Any) -> bool:  # noqa: N802
    """The default checkattack: a melee attack in range, else a missile
    attack by chance (more likely nearer and on harder skills)."""
    if not self or not self.enemy or not self.enemy.inuse:
        return False
    info, level, skill = self.monsterinfo, g_main.level, g_main.skill.value
    spot1 = np.zeros((3,), dtype=np.float32)
    spot2 = np.zeros((3,), dtype=np.float32)
    if self.enemy.health > 0:
        # nothing in the way of the shot
        shared.VectorCopy(self.s.origin, spot1)
        spot1[2] += self.viewheight
        shared.VectorCopy(self.enemy.s.origin, spot2)
        spot2[2] += self.enemy.viewheight
        trace = g_main.gi.trace(spot1, None, None, spot2, self, CLEAR_SHOT)
        if trace.ent != self.enemy:
            return False
    if last_check.range == local.RANGE_MELEE:
        if skill == local.SKILL_EASY and rand.randk() & 3:
            return False  # not always in easy
        info.attack_state = local.AS_MELEE if info.melee else local.AS_MISSILE
        return True
    if not info.attack or level.time < info.attack_finished:
        return False
    if last_check.range == local.RANGE_FAR:
        return False
    if info.aiflags & local.AI_STAND_GROUND:
        chance = 0.4
    elif last_check.range == local.RANGE_NEAR:
        chance = 0.1
    elif last_check.range == local.RANGE_MID:
        chance = 0.02
    else:
        return False
    if skill == local.SKILL_EASY:
        chance *= 0.5
    elif skill >= local.SKILL_HARD:
        chance *= 2
    if local.random() < chance:
        info.attack_state = local.AS_MISSILE
        info.attack_finished = level.time + 2 * local.random()
        return True
    if self.flags & local.FL_FLY:
        info.attack_state = local.AS_SLIDING if local.random() < 0.3 else local.AS_STRAIGHT
    return False


def ai_run_melee(self: Any) -> None:
    if not self:
        return
    self.ideal_yaw = last_check.yaw
    m_move.change_yaw(self)
    if facing_ideal(self) and self.monsterinfo.melee:
        self.monsterinfo.melee(self)
        self.monsterinfo.attack_state = local.AS_STRAIGHT


def ai_run_missile(self: Any) -> None:
    if not self:
        return
    self.ideal_yaw = last_check.yaw
    m_move.change_yaw(self)
    if facing_ideal(self) and self.monsterinfo.attack:
        self.monsterinfo.attack(self)
        self.monsterinfo.attack_state = local.AS_STRAIGHT


def ai_run_slide(self: Any, distance: float) -> None:
    """Strafes, at about the same range; the other way when blocked."""
    if not self:
        return
    offset = 90 if self.monsterinfo.lefty else -90
    self.ideal_yaw = last_check.yaw
    m_move.change_yaw(self)
    if m_move.walk_move(self, self.ideal_yaw + offset, distance):
        return
    self.monsterinfo.lefty = 1 - self.monsterinfo.lefty
    m_move.walk_move(self, self.ideal_yaw - offset, distance)


def enemy_is_dead(self: Any) -> bool:
    """Whether the enemy is gone: dead (a medic's alive, a brutal monster's
    gibbed), freed, or a player at the intermission."""
    enemy = self.enemy
    if not enemy or not enemy.inuse:
        return True
    if self.monsterinfo.aiflags & local.AI_MEDIC:
        return enemy.health > 0
    if enemy.client and g_main.level.intermissiontime:
        return True
    if self.monsterinfo.aiflags & local.AI_BRUTAL:
        return enemy.health <= -80
    return enemy.health <= 0


def ai_checkattack(self: Any) -> bool:
    """Decides whether to attack, or to do something else (for ai_run and
    ai_stand); True if it did."""
    if not self:
        last_check.visible = False
        return False
    info, level = self.monsterinfo, g_main.level
    temp = np.zeros((3,), dtype=np.float32)
    if self.goalentity:
        # to a combat point without firing
        if info.aiflags & local.AI_COMBAT_POINT:
            return False
        if info.aiflags & local.AI_SOUND_TARGET and not visible(self, self.goalentity):
            if level.time - self.enemy.last_sound_time > 5.0:
                # the sound is old: back to the beat
                if self.goalentity == self.enemy:
                    self.goalentity = self.movetarget if self.movetarget else None
                info.aiflags &= ~local.AI_SOUND_TARGET
                if info.aiflags & local.AI_TEMP_STAND_GROUND:
                    info.aiflags &= ~(local.AI_STAND_GROUND | local.AI_TEMP_STAND_GROUND)
            else:
                self.show_hostile = level.time + 1
                return False
    last_check.visible = False
    if enemy_is_dead(self):
        self.enemy = None
        info.aiflags &= ~local.AI_MEDIC
        if self.oldenemy and self.oldenemy.health > 0:
            self.enemy = self.oldenemy
            self.oldenemy = None
            hunt_target(self)
        else:
            if self.movetarget:
                self.goalentity = self.movetarget
                info.walk(self)
            else:
                # a long pause, or the stand would walk off hunting the world
                info.pausetime = level.time + 100000000
                info.stand(self)
            return True
    self.show_hostile = level.time + 1  # wakes up the other monsters
    last_check.visible = visible(self, self.enemy)
    if last_check.visible:
        info.search_time = level.time + 5
        shared.VectorCopy(self.enemy.s.origin, info.last_sighting)
    if g_main.coop.value and info.search_time < level.time and find_target(self):
        return True  # another coop player
    if self.enemy:
        last_check.in_front = infront(self, self.enemy)
        last_check.range = ai_range(self, self.enemy)
        shared.VectorSubtract(self.enemy.s.origin, self.s.origin, temp)
        last_check.yaw = g_utils.vectoyaw(temp)
    if info.attack_state == local.AS_MISSILE:
        ai_run_missile(self)
        return True
    if info.attack_state == local.AS_MELEE:
        ai_run_melee(self)
        return True
    if not last_check.visible:
        return False  # no attacking what it can't see
    return info.checkattack(self)


def _pursue(self: Any, dist: float) -> float:
    """Lost sight of the enemy: where to go, the spot last seen, or along the
    player's trail; the distance, shortened to reach the spot."""
    info, level = self.monsterinfo, g_main.level
    v = np.zeros((3,), dtype=np.float32)
    new = False
    if not (info.aiflags & local.AI_LOST_SIGHT):
        # just lost sight: first to where it was last seen
        info.aiflags |= local.AI_LOST_SIGHT | local.AI_PURSUIT_LAST_SEEN
        info.aiflags &= ~(local.AI_PURSUE_NEXT | local.AI_PURSUE_TEMP)
        new = True
    if info.aiflags & local.AI_PURSUE_NEXT:
        info.aiflags &= ~local.AI_PURSUE_NEXT
        info.search_time = level.time + 5  # it got this far: more time
        if info.aiflags & local.AI_PURSUE_TEMP:
            info.aiflags &= ~local.AI_PURSUE_TEMP
            marker = None
            shared.VectorCopy(info.saved_goal, info.last_sighting)
            new = True
        elif info.aiflags & local.AI_PURSUIT_LAST_SEEN:
            info.aiflags &= ~local.AI_PURSUIT_LAST_SEEN
            marker = p_trail.trail.pick_first(self)
        else:
            marker = p_trail.trail.pick_next(self)
        if marker:
            shared.VectorCopy(marker.s.origin, info.last_sighting)
            info.trail_time = marker.timestamp
            self.s.angles[YAW] = self.ideal_yaw = marker.s.angles[YAW]
            new = True
    shared.VectorSubtract(self.s.origin, info.last_sighting, v)
    d1 = shared_c.VectorLength(v)
    if d1 <= dist:
        info.aiflags |= local.AI_PURSUE_NEXT
        dist = d1
    shared.VectorCopy(info.last_sighting, self.goalentity.s.origin)
    if new:
        _around_obstacle(self)
    return dist


def _around_obstacle(self: Any) -> None:
    """Something in the way of the spot: a detour to whichever side is
    clearer."""
    info = self.monsterinfo
    gi = g_main.gi
    v = np.zeros((3,), dtype=np.float32)
    v_forward = np.zeros((3,), dtype=np.float32)
    v_right = np.zeros((3,), dtype=np.float32)
    left_target = np.zeros((3,), dtype=np.float32)
    right_target = np.zeros((3,), dtype=np.float32)
    trace = gi.trace(self.s.origin, self.mins, self.maxs, info.last_sighting, self,
                     shared.MASK_PLAYERSOLID)
    if trace.fraction >= 1:
        return
    shared.VectorSubtract(self.goalentity.s.origin, self.s.origin, v)
    d1 = shared_c.VectorLength(v)
    center = trace.fraction
    d2 = d1 * ((center + 1) / 2)
    self.s.angles[YAW] = self.ideal_yaw = g_utils.vectoyaw(v)
    shared_c.AngleVectors(self.s.angles, v_forward, v_right, None)
    shared.VectorSet(v, d2, -16, 0)
    g_utils.G_ProjectSource(self.s.origin, v, v_forward, v_right, left_target)
    trace = gi.trace(self.s.origin, self.mins, self.maxs, left_target, self,
                     shared.MASK_PLAYERSOLID)
    left = trace.fraction
    shared.VectorSet(v, d2, 16, 0)
    g_utils.G_ProjectSource(self.s.origin, v, v_forward, v_right, right_target)
    trace = gi.trace(self.s.origin, self.mins, self.maxs, right_target, self,
                     shared.MASK_PLAYERSOLID)
    right = trace.fraction
    center = (d1 * center) / d2
    for side, target, fraction, other in ((-16, left_target, left, right),
                                          (16, right_target, right, left)):
        if fraction >= center and fraction > other:
            if fraction < 1:
                shared.VectorSet(v, d2 * fraction * 0.5, side, 0)
                g_utils.G_ProjectSource(self.s.origin, v, v_forward, v_right, target)
            shared.VectorCopy(info.last_sighting, info.saved_goal)
            info.aiflags |= local.AI_PURSUE_TEMP
            shared.VectorCopy(target, self.goalentity.s.origin)
            shared.VectorCopy(target, info.last_sighting)
            shared.VectorSubtract(self.goalentity.s.origin, self.s.origin, v)
            self.s.angles[YAW] = self.ideal_yaw = g_utils.vectoyaw(v)
            break


def ai_run(self: Any, dist: float) -> None:
    """Goes after the enemy: attacks, chases it, or hunts it down where it
    was last seen."""
    if not self:
        return
    info, level = self.monsterinfo, g_main.level
    v = np.zeros((3,), dtype=np.float32)
    if info.aiflags & local.AI_COMBAT_POINT:
        m_move.move_to_goal(self, dist)
        return
    if info.aiflags & local.AI_SOUND_TARGET:
        # Yamagi: a sound from a projectile that exploded has no enemy left;
        # the monster goes to it anyway
        if self.enemy:
            shared.VectorSubtract(self.s.origin, self.enemy.s.origin, v)
            if shared_c.VectorLength(v) < 64:
                info.aiflags |= local.AI_STAND_GROUND | local.AI_TEMP_STAND_GROUND
                info.stand(self)
                return
        m_move.move_to_goal(self, dist)
        if not find_target(self):
            return
    if ai_checkattack(self):
        return
    if info.attack_state == local.AS_SLIDING:
        ai_run_slide(self, dist)
        return
    if last_check.visible:
        m_move.move_to_goal(self, dist)
        info.aiflags &= ~local.AI_LOST_SIGHT
        shared.VectorCopy(self.enemy.s.origin, info.last_sighting)
        info.trail_time = level.time
        return
    if info.search_time and level.time > info.search_time + 20:
        m_move.move_to_goal(self, dist)
        info.search_time = 0
        return
    tempgoal = g_utils.G_SpawnOptional()
    if not tempgoal:
        m_move.move_to_goal(self, dist)
        return
    save = self.goalentity
    self.goalentity = tempgoal
    dist = _pursue(self, dist)
    m_move.move_to_goal(self, dist)
    g_utils.G_FreeEdict(tempgoal)
    self.goalentity = save
