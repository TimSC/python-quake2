"""Jorg (Yamagi's monster/boss3/boss31.c): the final boss's walker, with its
chainguns and BFG; Makron comes out of it when it dies.

The functions keep their C names: the save games name the callbacks and the
moves, and the spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game.damage import DEFAULT_BULLET_HSPREAD, DEFAULT_BULLET_VSPREAD
from quake2.game.edict import DAMAGE_NO, DEAD_DEAD, FL_FLY, MOVETYPE_STEP, SOLID_BBOX, Edict
from quake2.game.monsters import boss31_frames
from quake2.game.monsters import boss32 as m_boss32
from quake2.game.monsters import supertank as m_supertank
from quake2.game.monsters.ai import (
    ai_charge,
    ai_move,
    ai_range,
    ai_run,
    ai_stand,
    ai_walk,
    visible,
)
from quake2.game.monsters.animation import Move, frames
from quake2.game.monsters.common import monster_fire_bfg, monster_fire_bullet, walkmonster_start
from quake2.game.monsters.info import (
    AI_STAND_GROUND,
    AS_MELEE,
    AS_MISSILE,
    AS_SLIDING,
    AS_STRAIGHT,
    RANGE_FAR,
    RANGE_MELEE,
    RANGE_MID,
    RANGE_NEAR,
)
from quake2.game.monsters.sounds import Sounds
from quake2.game.random_numbers import random
from quake2.game.state import SKILL_HARDPLUS
from quake2.game.utils import free_edict, project_source, vector_to_yaw
from quake2.shared import vectors
from quake2.shared.contents import CONTENTS_LAVA, CONTENTS_MONSTER, CONTENTS_SLIME, CONTENTS_SOLID
from quake2.shared.game_api import ATTN_NORM, CHAN_BODY, CHAN_VOICE
from quake2.shared.monster_flashes import (
    MONSTER_FLASH_OFFSET,
    MZ2_JORG_BFG_1,
    MZ2_JORG_MACHINEGUN_L1,
    MZ2_JORG_MACHINEGUN_R1,
)

if TYPE_CHECKING:
    from quake2.game.main import Game

sounds = Sounds(pain1="boss3/bs3pain1.wav", pain2="boss3/bs3pain2.wav", pain3="boss3/bs3pain3.wav",
                death="boss3/bs3deth1.wav", attack1="boss3/bs3atck1.wav",
                attack2="boss3/bs3atck2.wav", search1="boss3/bs3srch1.wav",
                search2="boss3/bs3srch2.wav", search3="boss3/bs3srch3.wav",
                idle="boss3/bs3idle1.wav", step_left="boss3/step1.wav",
                step_right="boss3/step2.wav", firegun="boss3/xfire.wav",
                death_hit="boss3/d_hit.wav")


def jorg_search(game: "Game", self: Edict) -> None:
    if not self:
        return
    r = random(game)
    if r <= 0.3:
        game.gi.sound(self, CHAN_VOICE, sounds.search1, 1, ATTN_NORM, 0)
    elif r <= 0.6:
        game.gi.sound(self, CHAN_VOICE, sounds.search2, 1, ATTN_NORM, 0)
    else:
        game.gi.sound(self, CHAN_VOICE, sounds.search3, 1, ATTN_NORM, 0)


def jorg_idle(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.idle, 1, ATTN_NORM, 0)


def jorg_death_hit(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_BODY, sounds.death_hit, 1, ATTN_NORM, 0)


def jorg_step_left(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_BODY, sounds.step_left, 1, ATTN_NORM, 0)


def jorg_step_right(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_BODY, sounds.step_right, 1, ATTN_NORM, 0)


def jorg_stand(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = jorg_move_stand


def jorg_walk(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = jorg_move_walk


def jorg_run(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = jorg_move_stand
    else:
        self.monsterinfo.currentmove = jorg_move_run


def jorg_reattack1(game: "Game", self: Edict) -> None:
    if not self:
        return
    if visible(game, self, self.enemy):
        if random(game) < 0.9:
            self.monsterinfo.currentmove = jorg_move_attack1
        else:
            self.s.sound = 0
            self.monsterinfo.currentmove = jorg_move_end_attack1
    else:
        self.s.sound = 0
        self.monsterinfo.currentmove = jorg_move_end_attack1


def jorg_attack1(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = jorg_move_attack1


def jorg_pain(game: "Game", self: Edict, other: Edict, kick: float, damage: int) -> None:
    if not self:
        return
    if self.health < (self.max_health / 2):
        self.s.skinnum = 1
    self.s.sound = 0
    if game.level.time < self.pain_debounce_time:
        return
    # Lessen the chance of him going into his
    # pain frames if he takes little damage
    if damage <= 40:
        if random(game) <= 0.6:
            return
    # If he's entering his attack1 or using attack1,
    # lessen the chance of him going into pain
    if boss31_frames.FRAME_attak101 <= self.s.frame <= boss31_frames.FRAME_attak108:
        if random(game) <= 0.005:
            return
    if boss31_frames.FRAME_attak109 <= self.s.frame <= boss31_frames.FRAME_attak114:
        if random(game) <= 0.00005:
            return
    if boss31_frames.FRAME_attak201 <= self.s.frame <= boss31_frames.FRAME_attak208:
        if random(game) <= 0.005:
            return
    self.pain_debounce_time = game.level.time + 3
    if game.skill.value == SKILL_HARDPLUS:
        return
        # no pain anims in nightmare
    if damage <= 50:
        game.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = jorg_move_pain1
    elif damage <= 100:
        game.gi.sound(self, CHAN_VOICE, sounds.pain2, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = jorg_move_pain2
    else:
        if random(game) <= 0.3:
            game.gi.sound(self, CHAN_VOICE, sounds.pain3, 1, ATTN_NORM, 0)
            self.monsterinfo.currentmove = jorg_move_pain3


def jorg_bfg(game: "Game", self: Edict) -> None:
    if not self:
        return
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    up = np.zeros((3,), dtype=np.float32)
    dir = np.zeros((3,), dtype=np.float32)
    vec = np.zeros((3,), dtype=np.float32)
    vectors.angle_vectors(self.s.angles, forward, right, up)
    start = project_source(self.s.origin, MONSTER_FLASH_OFFSET[MZ2_JORG_BFG_1],
                           forward, right)
    vec[:] = self.enemy.s.origin
    vec[2] += self.enemy.viewheight
    vectors.vector_subtract(vec, start, dir)
    vectors.vector_normalize(dir)
    game.gi.sound(self, CHAN_VOICE, sounds.attack2, 1, ATTN_NORM, 0)
    monster_fire_bfg(game, self, start, dir, 50, 300, 100, 200, MZ2_JORG_BFG_1)


def jorg_firebullet_right(game: "Game", self: Edict) -> None:
    if not self:
        return
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    up = np.zeros((3,), dtype=np.float32)
    target = np.zeros((3,), dtype=np.float32)
    vectors.angle_vectors(self.s.angles, forward, right, up)
    start = project_source(self.s.origin, MONSTER_FLASH_OFFSET[MZ2_JORG_MACHINEGUN_R1],
                           forward, right)
    vectors.vector_ma(self.enemy.s.origin, -0.2, self.enemy.velocity, target)
    target[2] += self.enemy.viewheight
    vectors.vector_subtract(target, start, forward)
    vectors.vector_normalize(forward)
    monster_fire_bullet(game, self, start, forward, 6, 4, DEFAULT_BULLET_HSPREAD,
                        DEFAULT_BULLET_VSPREAD,
                        MZ2_JORG_MACHINEGUN_R1)


def jorg_firebullet_left(game: "Game", self: Edict) -> None:
    if not self:
        return
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    up = np.zeros((3,), dtype=np.float32)
    target = np.zeros((3,), dtype=np.float32)
    vectors.angle_vectors(self.s.angles, forward, right, up)
    start = project_source(self.s.origin, MONSTER_FLASH_OFFSET[MZ2_JORG_MACHINEGUN_L1],
                           forward, right)
    vectors.vector_ma(self.enemy.s.origin, -0.2, self.enemy.velocity, target)
    target[2] += self.enemy.viewheight
    vectors.vector_subtract(target, start, forward)
    vectors.vector_normalize(forward)
    monster_fire_bullet(game, self, start, forward, 6, 4, DEFAULT_BULLET_HSPREAD,
                        DEFAULT_BULLET_VSPREAD,
                        MZ2_JORG_MACHINEGUN_L1)


def jorg_firebullet(game: "Game", self: Edict) -> None:
    if not self:
        return
    jorg_firebullet_left(game, self)
    jorg_firebullet_right(game, self)


def jorg_attack(game: "Game", self: Edict) -> None:
    if not self:
        return
    if random(game) <= 0.75:
        game.gi.sound(self, CHAN_VOICE, sounds.attack1, 1, ATTN_NORM, 0)
        self.s.sound = game.gi.soundindex("boss3/w_loop.wav")
        self.monsterinfo.currentmove = jorg_move_start_attack1
    else:
        game.gi.sound(self, CHAN_VOICE, sounds.attack2, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = jorg_move_attack2


def jorg_dead(game: "Game", self: Edict) -> None:
    # unused, but removal is PITA
    pass


def jorg_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
             point: Any) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.death, 1, ATTN_NORM, 0)
    self.deadflag = DEAD_DEAD
    self.takedamage = DAMAGE_NO
    self.s.sound = 0
    self.count = 0
    self.monsterinfo.currentmove = jorg_move_death


def jorg_checkattack(game: "Game", self: Edict) -> bool:
    spot1 = np.zeros((3,), dtype=np.float32)
    spot2 = np.zeros((3,), dtype=np.float32)
    temp = np.zeros((3,), dtype=np.float32)
    if not self:
        return False
    if self.enemy.health > 0:
        # see if any entities are in the way of the shot
        spot1[:] = self.s.origin
        spot1[2] += self.viewheight
        spot2[:] = self.enemy.s.origin
        spot2[2] += self.enemy.viewheight
        tr = game.gi.trace(spot1, None, None, spot2, self,
                           CONTENTS_SOLID | CONTENTS_MONSTER | CONTENTS_SLIME | CONTENTS_LAVA)
        # do we have a clear shot?
        if tr.ent != self.enemy:
            return False
    enemy_range = ai_range(self, self.enemy)
    vectors.vector_subtract(self.enemy.s.origin, self.s.origin, temp)
    enemy_yaw = vector_to_yaw(temp)
    self.ideal_yaw = enemy_yaw
    # melee attack
    if enemy_range == RANGE_MELEE:
        if self.monsterinfo.melee:
            self.monsterinfo.attack_state = AS_MELEE
        else:
            self.monsterinfo.attack_state = AS_MISSILE
        return True
    # missile attack
    if not self.monsterinfo.attack:
        return False
    if game.level.time < self.monsterinfo.attack_finished:
        return False
    if enemy_range == RANGE_FAR:
        return False
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        chance = 0.4
    elif enemy_range == RANGE_NEAR:
        chance = 0.4
    elif enemy_range == RANGE_MID:
        chance = 0.2
    else:
        return False
    if random(game) < chance:
        self.monsterinfo.attack_state = AS_MISSILE
        self.monsterinfo.attack_finished = game.level.time + 2 * random(game)
        return True
    if self.flags & FL_FLY:
        if random(game) < 0.3:
            self.monsterinfo.attack_state = AS_SLIDING
        else:
            self.monsterinfo.attack_state = AS_STRAIGHT
    return False


def spawn_monster_jorg(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.deathmatch.value:
        free_edict(game, self)
        return
    sounds.load(game)
    m_boss32.makron_precache(game)
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.s.modelindex = game.gi.modelindex("models/monsters/boss3/jorg/tris.md2")
    self.s.modelindex2 = game.gi.modelindex("models/monsters/boss3/rider/tris.md2")
    self.mins[:] = (-80, -80, 0)
    self.maxs[:] = (80, 80, 140)
    self.health = 3000
    self.gib_health = -2000
    self.mass = 1000
    self.pain = jorg_pain
    self.die = jorg_die
    self.monsterinfo.stand = jorg_stand
    self.monsterinfo.walk = jorg_walk
    self.monsterinfo.run = jorg_run
    self.monsterinfo.dodge = None
    self.monsterinfo.attack = jorg_attack
    self.monsterinfo.search = jorg_search
    self.monsterinfo.melee = None
    self.monsterinfo.sight = None
    self.monsterinfo.checkattack = jorg_checkattack
    game.gi.linkentity(self)
    self.monsterinfo.currentmove = jorg_move_stand
    self.monsterinfo.scale = boss31_frames.MODEL_SCALE
    walkmonster_start(game, self)


# the moves

_frame = boss31_frames
jorg_move_stand = Move(_frame.FRAME_stand01, _frame.FRAME_stand51,
                       frames(ai_stand, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                              0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 19, 11, 0, 0, 6, 9, 0, 0, 0,
                              0, 0, 0, 0, -2, -17, 0, -12, -14, think={0: jorg_idle,
                              34: jorg_step_left, 38: jorg_step_right, 47: jorg_step_left,
                              50: jorg_step_right}))
jorg_move_run = Move(_frame.FRAME_walk06, _frame.FRAME_walk19,
                     frames(ai_run, 17, 0, 0, 0, 12, 8, 10, 33, 0, 0, 0, 9, 9, 9,
                            think={0: jorg_step_left, 7: jorg_step_right}))
jorg_move_start_walk = Move(_frame.FRAME_walk01, _frame.FRAME_walk05,
                            frames(ai_walk, 5, 6, 7, 9, 15))
jorg_move_walk = Move(_frame.FRAME_walk06, _frame.FRAME_walk19,
                      frames(ai_walk, 17, 0, 0, 0, 12, 8, 10, 33, 0, 0, 0, 9, 9, 9))
jorg_move_end_walk = Move(_frame.FRAME_walk20, _frame.FRAME_walk25,
                          frames(ai_walk, 11, 0, 0, 0, 8, -8))
jorg_move_pain3 = Move(_frame.FRAME_pain301, _frame.FRAME_pain325,
                       frames(ai_move, -28, -6, -3, -9, 0, 0, 0, 0, -7, 1, -11, -4, 0, 0, 10, 11,
                              0, 10, 3, 10, 7, 17, count=25, think={2: jorg_step_left,
                              4: jorg_step_right, 20: jorg_step_left, 24: jorg_step_right}),
                       jorg_run)
jorg_move_pain2 = Move(_frame.FRAME_pain201, _frame.FRAME_pain203,
                       frames(ai_move, count=3), jorg_run)
jorg_move_pain1 = Move(_frame.FRAME_pain101, _frame.FRAME_pain103,
                       frames(ai_move, count=3), jorg_run)
jorg_move_death = Move(_frame.FRAME_death01, _frame.FRAME_death50,
                       frames(ai_move, count=50, think={48: m_boss32.makron_toss,
                              49: m_supertank.boss_explode}), jorg_dead)
jorg_move_attack2 = Move(_frame.FRAME_attak201, _frame.FRAME_attak213,
                         frames(ai_charge, count=7, think={6: jorg_bfg}) +
                         frames(ai_move, count=6), jorg_run)
jorg_move_start_attack1 = Move(_frame.FRAME_attak101, _frame.FRAME_attak108,
                               frames(ai_charge, count=8), jorg_attack1)
jorg_move_attack1 = Move(_frame.FRAME_attak109, _frame.FRAME_attak114,
                         frames(ai_charge, count=6, think={0: jorg_firebullet, 1: jorg_firebullet,
                                2: jorg_firebullet, 3: jorg_firebullet, 4: jorg_firebullet,
                                5: jorg_firebullet}), jorg_reattack1)
jorg_move_end_attack1 = Move(_frame.FRAME_attak115, _frame.FRAME_attak118,
                             frames(ai_move, count=4), jorg_run)
