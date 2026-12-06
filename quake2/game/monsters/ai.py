"""The monsters' AI (Yamagi's g_ai.c): standing, walking, charging and running
at an enemy, finding one by sight or sound, and deciding when to attack.

The ai_* functions are the moves' AI functions, called each frame with the
frame's distance; they and check_attack keep their C names (the save games
and the moves name them).

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game import utils
from quake2.game.edict import FL_FLY, FL_NOTARGET, SVF_MONSTER, Edict
from quake2.game.monsters import common
from quake2.game.monsters import movement as m_move
from quake2.game.monsters.info import (
    AI_BRUTAL,
    AI_COMBAT_POINT,
    AI_GOOD_GUY,
    AI_LOST_SIGHT,
    AI_MEDIC,
    AI_PURSUE_NEXT,
    AI_PURSUE_TEMP,
    AI_PURSUIT_LAST_SEEN,
    AI_SOUND_TARGET,
    AI_STAND_GROUND,
    AI_TEMP_STAND_GROUND,
    AS_MELEE,
    AS_MISSILE,
    AS_SLIDING,
    AS_STRAIGHT,
    MELEE_DISTANCE,
    RANGE_FAR,
    RANGE_MELEE,
    RANGE_MID,
    RANGE_NEAR,
)
from quake2.game.player import trail as p_trail
from quake2.game.random_numbers import random
from quake2.game.state import SKILL_EASY, SKILL_HARD
from quake2.shared import vectors
from quake2.shared.contents import (
    CONTENTS_LAVA,
    CONTENTS_MONSTER,
    CONTENTS_SLIME,
    CONTENTS_SOLID,
    CONTENTS_WINDOW,
    MASK_OPAQUE,
    MASK_PLAYERSOLID,
)
from quake2.shared.vectors import ORIGIN, YAW

if TYPE_CHECKING:
    from quake2.game.main import Game

NEAR_RANGE = 500
MID_RANGE = 1000
HEARING_RANGE = 1000
CLEAR_SHOT = (CONTENTS_SOLID | CONTENTS_MONSTER | CONTENTS_SLIME
              | CONTENTS_LAVA | CONTENTS_WINDOW)


def set_sight_client(game: "Game") -> None:
    """Picks the next living player for the monsters to look for this frame."""
    level, edicts = game.level, game.edicts
    start = 1 if level.sight_client is None else edicts.index(level.sight_client)
    check = start
    while True:
        check += 1
        if check > int(game.maxclients.value):
            check = 1
        ent = edicts[check]
        if ent.inuse and ent.health > 0 and not (ent.flags & FL_NOTARGET):
            level.sight_client = ent
            return
        if check == start:
            level.sight_client = None  # nobody to see
            return


def ai_move(game: "Game", self: Edict, dist: float) -> None:
    """Moves dist along the facing."""
    if not self:
        return
    m_move.walk_move(game, self, self.s.angles[YAW], dist)


def ai_stand(game: "Game", self: Edict, dist: float) -> None:
    """Stands around looking for players."""
    if not self:
        return
    info, level = self.monsterinfo, game.level
    v = np.zeros((3,), dtype=np.float32)
    if dist:
        m_move.walk_move(game, self, self.s.angles[YAW], dist)
    if info.aiflags & AI_STAND_GROUND:
        if self.enemy:
            vectors.vector_subtract(self.enemy.s.origin, self.s.origin, v)
            self.ideal_yaw = utils.vector_to_yaw(v)
            if self.s.angles[YAW] != self.ideal_yaw and info.aiflags & AI_TEMP_STAND_GROUND:
                info.aiflags &= ~(AI_STAND_GROUND | AI_TEMP_STAND_GROUND)
                info.run(game, self)
            m_move.change_yaw(self)
            ai_checkattack(game, self)
        else:
            find_target(game, self)
        return
    if find_target(game, self):
        return
    if level.time > info.pausetime:
        info.walk(game, self)
        return
    if not (self.spawnflags & 1) and info.idle and level.time > info.idle_time:
        if info.idle_time:
            info.idle(game, self)
            info.idle_time = level.time + 15 + random(game) * 15
        else:
            info.idle_time = level.time + random(game) * 15


def ai_walk(game: "Game", self: Edict, dist: float) -> None:
    """Walks the monster's beat, looking for players."""
    if not self:
        return
    info, level = self.monsterinfo, game.level
    m_move.move_to_goal(game, self, dist)
    if find_target(game, self):
        return
    if info.search and level.time > info.idle_time:
        if info.idle_time:
            info.search(game, self)
            info.idle_time = level.time + 15 + random(game) * 15
        else:
            info.idle_time = level.time + random(game) * 15


def ai_charge(game: "Game", self: Edict, dist: float) -> None:
    """Turns towards the enemy and moves on."""
    if not self:
        return
    v = np.zeros((3,), dtype=np.float32)
    if self.enemy:
        vectors.vector_subtract(self.enemy.s.origin, self.s.origin, v)
    self.ideal_yaw = utils.vector_to_yaw(v)
    m_move.change_yaw(self)
    if dist:
        m_move.walk_move(game, self, self.s.angles[YAW], dist)


def ai_turn(game: "Game", self: Edict, dist: float) -> None:
    """Turns towards the ideal yaw without moving (but for dist)."""
    if not self:
        return
    if dist:
        m_move.walk_move(game, self, self.s.angles[YAW], dist)
    if find_target(game, self):
        return
    m_move.change_yaw(self)


def ai_range(self: Edict, other: Edict) -> int:
    """How far other is: RANGE_MELEE, RANGE_NEAR, RANGE_MID or RANGE_FAR."""
    if not self or not other:
        return 0
    v = np.zeros((3,), dtype=np.float32)
    vectors.vector_subtract(self.s.origin, other.s.origin, v)
    distance = vectors.vector_length(v)
    if distance < MELEE_DISTANCE:
        return RANGE_MELEE
    if distance < NEAR_RANGE:
        return RANGE_NEAR
    if distance < MID_RANGE:
        return RANGE_MID
    return RANGE_FAR


def visible(game: "Game", self: Edict, other: Edict) -> bool:
    """Whether self's eyes see other's, in front or not."""
    if not self or not other:
        return False
    spot1 = [0, 0, 0]
    spot2 = [0, 0, 0]
    vectors.vector_copy(self.s.origin, spot1)
    spot1[2] += self.viewheight
    vectors.vector_copy(other.s.origin, spot2)
    spot2[2] += other.viewheight
    trace = game.gi.trace(spot1, ORIGIN, ORIGIN, spot2, self, MASK_OPAQUE)
    return trace.fraction == 1.0


def infront(self: Edict, other: Edict) -> bool:
    """Whether other is in self's field of view."""
    if not self or not other:
        return False
    vec = [0, 0, 0]
    forward = [0, 0, 0]
    vectors.angle_vectors(self.s.angles, forward, None, None)
    vectors.vector_subtract(other.s.origin, self.s.origin, vec)
    vectors.vector_normalize(vec)
    return vectors.dot_product(vec, forward) > 0.3


def hunt_target(game: "Game", self: Edict) -> None:
    """Goes after the enemy."""
    if not self:
        return
    vec = np.zeros((3,), dtype=np.float32)
    self.goalentity = self.enemy
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.stand(game, self)
    else:
        self.monsterinfo.run(game, self)
    if visible(game, self, self.enemy):
        vectors.vector_subtract(self.enemy.s.origin, self.s.origin, vec)
    else:
        vectors.vector_clear(vec)
    self.ideal_yaw = utils.vector_to_yaw(vec)
    if not (self.monsterinfo.aiflags & AI_STAND_GROUND):
        common.attack_finished(game, self, 1)  # a while before the first attack


def found_target(game: "Game", self: Edict) -> None:
    """The monster has a new enemy: to a combat point if it has one, else
    after the enemy."""
    if not self or not self.enemy or not self.enemy.inuse:
        return
    level = game.level
    v = np.zeros((3,), dtype=np.float32)
    if self.enemy.client:
        # the other monsters see this one for a while
        level.sight_entity = self
        level.sight_entity_framenum = level.framenum
        level.sight_entity.light_level = 128
    self.show_hostile = level.time + 1
    vectors.vector_copy(self.enemy.s.origin, self.monsterinfo.last_sighting)
    self.monsterinfo.trail_time = level.time
    if not self.combattarget:
        hunt_target(game, self)
        return
    combatpoint = utils.pick_target(game, self.combattarget)
    if not combatpoint:
        game.gi.dprintf("%s at %s, combattarget %s not found\n", self.classname,
                        utils.vtos(self.s.origin), self.combattarget)
        hunt_target(game, self)
        return
    vectors.vector_subtract(combatpoint.s.origin, self.s.origin, v)
    self.ideal_yaw = utils.vector_to_yaw(v)
    # the combat target is used once, and the point is the monster's
    self.combattarget = None
    self.monsterinfo.aiflags |= AI_COMBAT_POINT
    self.monsterinfo.pausetime = 0
    combatpoint.targetname = None
    self.goalentity = self.movetarget = combatpoint
    self.monsterinfo.run(game, self)


def _noticed(self: Edict, level: Any) -> tuple[Edict | None, bool, bool]:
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


def find_target(game: "Game", self: Edict) -> bool:
    """Looks for an enemy, by sight or by sound; True if it found one."""
    if not self:
        return False
    info, level = self.monsterinfo, game.level
    if info.aiflags & (AI_GOOD_GUY | AI_COMBAT_POINT):
        return False  # a good guy, or on its way to a combat point
    client, heardit, monster = _noticed(self, level)
    if monster and client.enemy == self.enemy:
        return False  # the monster that saw a player is after the same one
    if not client or not client.inuse or (client.client and level.intermissiontime):
        return False
    if client == self.enemy:
        return True
    if client.client:
        if client.flags & FL_NOTARGET:
            return False
    elif client.svflags & SVF_MONSTER:
        if not client.enemy or client.enemy.flags & FL_NOTARGET:
            return False
    elif heardit:
        if client.owner.flags & FL_NOTARGET:
            return False
    else:
        return False
    if not heardit:
        distance = ai_range(self, client)
        if distance == RANGE_FAR:
            return False
        if client.light_level <= 5:
            return False  # too dark to see
        if not visible(game, self, client):
            return False
        if distance == RANGE_NEAR:
            if client.show_hostile < level.time and not infront(self, client):
                return False
        elif distance == RANGE_MID:
            if not infront(self, client):
                return False
        self.enemy = client
        if self.enemy.classname != "player_noise":
            info.aiflags &= ~AI_SOUND_TARGET
            if not self.enemy.client:
                # a monster that saw a player: after that player
                self.enemy = self.enemy.enemy
                if not self.enemy.client:
                    self.enemy = None
                    return False
    else:
        temp = np.zeros((3,), dtype=np.float32)
        if self.spawnflags & 1:
            if not visible(game, self, client):
                return False
        elif not game.gi.in_phs(self.s.origin, client.s.origin):
            return False
        vectors.vector_subtract(client.s.origin, self.s.origin, temp)
        if vectors.vector_length(temp) > HEARING_RANGE:
            return False
        # not through closed area portals
        if client.areanum != self.areanum and not game.gi.areas_connected(self.areanum,
                                                                          client.areanum):
            return False
        self.ideal_yaw = utils.vector_to_yaw(temp)
        m_move.change_yaw(self)
        # after the sound for a while, to find the player
        info.aiflags |= AI_SOUND_TARGET
        self.enemy = client
    found_target(game, self)
    if not (info.aiflags & AI_SOUND_TARGET) and info.sight:
        info.sight(game, self, self.enemy)
    return True


def facing_ideal(self: Edict) -> bool:
    if not self:
        return False
    delta = vectors.angle_mod(self.s.angles[YAW] - self.ideal_yaw)
    return not 45 < delta < 315


def check_attack(game: "Game", self: Edict) -> bool:
    """The default checkattack: a melee attack in range, else a missile
    attack by chance (more likely nearer and on harder skills)."""
    last_check = game.last_check
    if not self or not self.enemy or not self.enemy.inuse:
        return False
    info, level, skill = self.monsterinfo, game.level, game.skill.value
    spot1 = np.zeros((3,), dtype=np.float32)
    spot2 = np.zeros((3,), dtype=np.float32)
    if self.enemy.health > 0:
        # nothing in the way of the shot
        vectors.vector_copy(self.s.origin, spot1)
        spot1[2] += self.viewheight
        vectors.vector_copy(self.enemy.s.origin, spot2)
        spot2[2] += self.enemy.viewheight
        trace = game.gi.trace(spot1, None, None, spot2, self, CLEAR_SHOT)
        if trace.ent != self.enemy:
            return False
    if last_check.range == RANGE_MELEE:
        if skill == SKILL_EASY and game.random.randk() & 3:
            return False  # not always in easy
        info.attack_state = AS_MELEE if info.melee else AS_MISSILE
        return True
    if not info.attack or level.time < info.attack_finished:
        return False
    if last_check.range == RANGE_FAR:
        return False
    if info.aiflags & AI_STAND_GROUND:
        chance = 0.4
    elif last_check.range == RANGE_NEAR:
        chance = 0.1
    elif last_check.range == RANGE_MID:
        chance = 0.02
    else:
        return False
    if skill == SKILL_EASY:
        chance *= 0.5
    elif skill >= SKILL_HARD:
        chance *= 2
    if random(game) < chance:
        info.attack_state = AS_MISSILE
        info.attack_finished = level.time + 2 * random(game)
        return True
    if self.flags & FL_FLY:
        info.attack_state = AS_SLIDING if random(game) < 0.3 else AS_STRAIGHT
    return False


def ai_run_melee(game: "Game", self: Edict) -> None:
    last_check = game.last_check
    if not self:
        return
    self.ideal_yaw = last_check.yaw
    m_move.change_yaw(self)
    if facing_ideal(self) and self.monsterinfo.melee:
        self.monsterinfo.melee(game, self)
        self.monsterinfo.attack_state = AS_STRAIGHT


def ai_run_missile(game: "Game", self: Edict) -> None:
    last_check = game.last_check
    if not self:
        return
    self.ideal_yaw = last_check.yaw
    m_move.change_yaw(self)
    if facing_ideal(self) and self.monsterinfo.attack:
        self.monsterinfo.attack(game, self)
        self.monsterinfo.attack_state = AS_STRAIGHT


def ai_run_slide(game: "Game", self: Edict, distance: float) -> None:
    """Strafes, at about the same range; the other way when blocked."""
    last_check = game.last_check
    if not self:
        return
    offset = 90 if self.monsterinfo.lefty else -90
    self.ideal_yaw = last_check.yaw
    m_move.change_yaw(self)
    if m_move.walk_move(game, self, self.ideal_yaw + offset, distance):
        return
    self.monsterinfo.lefty = 1 - self.monsterinfo.lefty
    m_move.walk_move(game, self, self.ideal_yaw - offset, distance)


def enemy_is_dead(game: "Game", self: Edict) -> bool:
    """Whether the enemy is gone: dead (a medic's alive, a brutal monster's
    gibbed), freed, or a player at the intermission."""
    enemy = self.enemy
    if not enemy or not enemy.inuse:
        return True
    if self.monsterinfo.aiflags & AI_MEDIC:
        return enemy.health > 0
    if enemy.client and game.level.intermissiontime:
        return True
    if self.monsterinfo.aiflags & AI_BRUTAL:
        return enemy.health <= -80
    return enemy.health <= 0


def ai_checkattack(game: "Game", self: Edict) -> bool:
    """Decides whether to attack, or to do something else (for ai_run and
    ai_stand); True if it did."""
    last_check = game.last_check
    if not self:
        last_check.visible = False
        return False
    info, level = self.monsterinfo, game.level
    temp = np.zeros((3,), dtype=np.float32)
    if self.goalentity:
        # to a combat point without firing
        if info.aiflags & AI_COMBAT_POINT:
            return False
        if info.aiflags & AI_SOUND_TARGET and not visible(game, self, self.goalentity):
            if level.time - self.enemy.last_sound_time > 5.0:
                # the sound is old: back to the beat
                if self.goalentity == self.enemy:
                    self.goalentity = self.movetarget if self.movetarget else None
                info.aiflags &= ~AI_SOUND_TARGET
                if info.aiflags & AI_TEMP_STAND_GROUND:
                    info.aiflags &= ~(AI_STAND_GROUND | AI_TEMP_STAND_GROUND)
            else:
                self.show_hostile = level.time + 1
                return False
    last_check.visible = False
    if enemy_is_dead(game, self):
        self.enemy = None
        info.aiflags &= ~AI_MEDIC
        if self.oldenemy and self.oldenemy.health > 0:
            self.enemy = self.oldenemy
            self.oldenemy = None
            hunt_target(game, self)
        else:
            if self.movetarget:
                self.goalentity = self.movetarget
                info.walk(game, self)
            else:
                # a long pause, or the stand would walk off hunting the world
                info.pausetime = level.time + 100000000
                info.stand(game, self)
            return True
    self.show_hostile = level.time + 1  # wakes up the other monsters
    last_check.visible = visible(game, self, self.enemy)
    if last_check.visible:
        info.search_time = level.time + 5
        vectors.vector_copy(self.enemy.s.origin, info.last_sighting)
    if game.coop.value and info.search_time < level.time and find_target(game, self):
        return True  # another coop player
    if self.enemy:
        last_check.in_front = infront(self, self.enemy)
        last_check.range = ai_range(self, self.enemy)
        vectors.vector_subtract(self.enemy.s.origin, self.s.origin, temp)
        last_check.yaw = utils.vector_to_yaw(temp)
    if info.attack_state == AS_MISSILE:
        ai_run_missile(game, self)
        return True
    if info.attack_state == AS_MELEE:
        ai_run_melee(game, self)
        return True
    if not last_check.visible:
        return False  # no attacking what it can't see
    return info.checkattack(game, self)


def _pursue(game: "Game", self: Edict, dist: float) -> float:
    """Lost sight of the enemy: where to go, the spot last seen, or along the
    player's trail; the distance, shortened to reach the spot."""
    info, level = self.monsterinfo, game.level
    v = np.zeros((3,), dtype=np.float32)
    new = False
    if not (info.aiflags & AI_LOST_SIGHT):
        # just lost sight: first to where it was last seen
        info.aiflags |= AI_LOST_SIGHT | AI_PURSUIT_LAST_SEEN
        info.aiflags &= ~(AI_PURSUE_NEXT | AI_PURSUE_TEMP)
        new = True
    if info.aiflags & AI_PURSUE_NEXT:
        info.aiflags &= ~AI_PURSUE_NEXT
        info.search_time = level.time + 5  # it got this far: more time
        if info.aiflags & AI_PURSUE_TEMP:
            info.aiflags &= ~AI_PURSUE_TEMP
            marker = None
            vectors.vector_copy(info.saved_goal, info.last_sighting)
            new = True
        elif info.aiflags & AI_PURSUIT_LAST_SEEN:
            info.aiflags &= ~AI_PURSUIT_LAST_SEEN
            marker = p_trail.trail.pick_first(game, self)
        else:
            marker = p_trail.trail.pick_next(self)
        if marker:
            vectors.vector_copy(marker.s.origin, info.last_sighting)
            info.trail_time = marker.timestamp
            self.s.angles[YAW] = self.ideal_yaw = marker.s.angles[YAW]
            new = True
    vectors.vector_subtract(self.s.origin, info.last_sighting, v)
    d1 = vectors.vector_length(v)
    if d1 <= dist:
        info.aiflags |= AI_PURSUE_NEXT
        dist = d1
    vectors.vector_copy(info.last_sighting, self.goalentity.s.origin)
    if new:
        _around_obstacle(game, self)
    return dist


def _around_obstacle(game: "Game", self: Edict) -> None:
    """Something in the way of the spot: a detour to whichever side is
    clearer."""
    info = self.monsterinfo
    gi = game.gi
    v = np.zeros((3,), dtype=np.float32)
    v_forward = np.zeros((3,), dtype=np.float32)
    v_right = np.zeros((3,), dtype=np.float32)
    trace = gi.trace(self.s.origin, self.mins, self.maxs, info.last_sighting, self,
                     MASK_PLAYERSOLID)
    if trace.fraction >= 1:
        return
    vectors.vector_subtract(self.goalentity.s.origin, self.s.origin, v)
    d1 = vectors.vector_length(v)
    center = trace.fraction
    d2 = d1 * ((center + 1) / 2)
    self.s.angles[YAW] = self.ideal_yaw = utils.vector_to_yaw(v)
    vectors.angle_vectors(self.s.angles, v_forward, v_right, None)
    vectors.vector_set(v, d2, -16, 0)
    left_target = utils.project_source(self.s.origin, v, v_forward, v_right)
    trace = gi.trace(self.s.origin, self.mins, self.maxs, left_target, self,
                     MASK_PLAYERSOLID)
    left = trace.fraction
    vectors.vector_set(v, d2, 16, 0)
    right_target = utils.project_source(self.s.origin, v, v_forward, v_right)
    trace = gi.trace(self.s.origin, self.mins, self.maxs, right_target, self,
                     MASK_PLAYERSOLID)
    right = trace.fraction
    center = (d1 * center) / d2
    for side, target, fraction, other in ((-16, left_target, left, right),
                                          (16, right_target, right, left)):
        if fraction >= center and fraction > other:
            if fraction < 1:
                vectors.vector_set(v, d2 * fraction * 0.5, side, 0)
                target = utils.project_source(self.s.origin, v, v_forward, v_right)
            vectors.vector_copy(info.last_sighting, info.saved_goal)
            info.aiflags |= AI_PURSUE_TEMP
            vectors.vector_copy(target, self.goalentity.s.origin)
            vectors.vector_copy(target, info.last_sighting)
            vectors.vector_subtract(self.goalentity.s.origin, self.s.origin, v)
            self.s.angles[YAW] = self.ideal_yaw = utils.vector_to_yaw(v)
            break


def ai_run(game: "Game", self: Edict, dist: float) -> None:
    """Goes after the enemy: attacks, chases it, or hunts it down where it
    was last seen."""
    last_check = game.last_check
    if not self:
        return
    info, level = self.monsterinfo, game.level
    v = np.zeros((3,), dtype=np.float32)
    if info.aiflags & AI_COMBAT_POINT:
        m_move.move_to_goal(game, self, dist)
        return
    if info.aiflags & AI_SOUND_TARGET:
        # Yamagi: a sound from a projectile that exploded has no enemy left;
        # the monster goes to it anyway
        if self.enemy:
            vectors.vector_subtract(self.s.origin, self.enemy.s.origin, v)
            if vectors.vector_length(v) < 64:
                info.aiflags |= AI_STAND_GROUND | AI_TEMP_STAND_GROUND
                info.stand(game, self)
                return
        m_move.move_to_goal(game, self, dist)
        if not find_target(game, self):
            return
    if ai_checkattack(game, self):
        return
    if info.attack_state == AS_SLIDING:
        ai_run_slide(game, self, dist)
        return
    if last_check.visible:
        m_move.move_to_goal(game, self, dist)
        info.aiflags &= ~AI_LOST_SIGHT
        vectors.vector_copy(self.enemy.s.origin, info.last_sighting)
        info.trail_time = level.time
        return
    if info.search_time and level.time > info.search_time + 20:
        m_move.move_to_goal(game, self, dist)
        info.search_time = 0
        return
    tempgoal = utils.spawn_optional(game)
    if not tempgoal:
        m_move.move_to_goal(game, self, dist)
        return
    save = self.goalentity
    self.goalentity = tempgoal
    dist = _pursue(game, self, dist)
    m_move.move_to_goal(game, self, dist)
    utils.free_edict(game, tempgoal)
    self.goalentity = save
