"""Jorg (Yamagi's monster/boss3/boss31.c): the final boss's walker, with its
chainguns and BFG; Makron comes out of it when it dies.

The functions keep their C names: the save games name the callbacks and the
moves, and the spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import Any

import numpy as np

from common.header import shared
from common.header.shared import (
    ATTN_NORM,
    CHAN_BODY,
    CHAN_VOICE,
    CONTENTS_LAVA,
    CONTENTS_MONSTER,
    CONTENTS_SLIME,
    CONTENTS_SOLID,
    MZ2_JORG_BFG_1,
    MZ2_JORG_MACHINEGUN_L1,
    MZ2_JORG_MACHINEGUN_R1,
)
from common.shared import flash
from common.shared import shared as shared_c
from game import g_main
from game.g_ai import ai_charge, ai_move, ai_range, ai_run, ai_stand, ai_walk, visible
from game.g_monster import monster_fire_bfg, monster_fire_bullet, walkmonster_start
from game.g_utils import G_FreeEdict, G_ProjectSource, vectoyaw
from game.header import local
from game.header.game import solid_t
from game.header.local import (
    AI_STAND_GROUND,
    AS_MELEE,
    AS_MISSILE,
    AS_SLIDING,
    AS_STRAIGHT,
    DEAD_DEAD,
    DEFAULT_BULLET_HSPREAD,
    DEFAULT_BULLET_VSPREAD,
    FL_FLY,
    MOVETYPE_STEP,
    RANGE_FAR,
    RANGE_MELEE,
    RANGE_MID,
    RANGE_NEAR,
    damage_t,
)
from game.monster.boss3 import boss31_h
from game.monster.boss3 import boss32 as m_boss32
from game.monster.frames import Move, frames
from game.monster.sounds import Sounds
from game.monster.supertank import supertank as m_supertank

sounds = Sounds(pain1="boss3/bs3pain1.wav", pain2="boss3/bs3pain2.wav", pain3="boss3/bs3pain3.wav",
                death="boss3/bs3deth1.wav", attack1="boss3/bs3atck1.wav",
                attack2="boss3/bs3atck2.wav", search1="boss3/bs3srch1.wav",
                search2="boss3/bs3srch2.wav", search3="boss3/bs3srch3.wav",
                idle="boss3/bs3idle1.wav", step_left="boss3/step1.wav",
                step_right="boss3/step2.wav", firegun="boss3/xfire.wav",
                death_hit="boss3/d_hit.wav")

DAMAGE_NO = damage_t.DAMAGE_NO.value
SOLID_BBOX = solid_t.SOLID_BBOX.value


def jorg_search(self: Any) -> None:
    if not self:
        return
    r = local.random()
    if r <= 0.3:
        g_main.gi.sound(self, CHAN_VOICE, sounds.search1, 1, ATTN_NORM, 0)
    elif r <= 0.6:
        g_main.gi.sound(self, CHAN_VOICE, sounds.search2, 1, ATTN_NORM, 0)
    else:
        g_main.gi.sound(self, CHAN_VOICE, sounds.search3, 1, ATTN_NORM, 0)


def jorg_idle(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_VOICE, sounds.idle, 1, ATTN_NORM, 0)


def jorg_death_hit(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_BODY, sounds.death_hit, 1, ATTN_NORM, 0)


def jorg_step_left(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_BODY, sounds.step_left, 1, ATTN_NORM, 0)


def jorg_step_right(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_BODY, sounds.step_right, 1, ATTN_NORM, 0)


def jorg_stand(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = jorg_move_stand


def jorg_walk(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = jorg_move_walk


def jorg_run(self: Any) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = jorg_move_stand
    else:
        self.monsterinfo.currentmove = jorg_move_run


def jorg_reattack1(self: Any) -> None:
    if not self:
        return
    if visible(self, self.enemy):
        if local.random() < 0.9:
            self.monsterinfo.currentmove = jorg_move_attack1
        else:
            self.s.sound = 0
            self.monsterinfo.currentmove = jorg_move_end_attack1
    else:
        self.s.sound = 0
        self.monsterinfo.currentmove = jorg_move_end_attack1


def jorg_attack1(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = jorg_move_attack1


def jorg_pain(self: Any, other: Any, kick: float, damage: int) -> None:
    if not self:
        return
    if self.health < (self.max_health / 2):
        self.s.skinnum = 1
    self.s.sound = 0
    if g_main.level.time < self.pain_debounce_time:
        return
    # Lessen the chance of him going into his
    # pain frames if he takes little damage
    if damage <= 40:
        if local.random() <= 0.6:
            return
    # If he's entering his attack1 or using attack1,
    # lessen the chance of him going into pain
    if (self.s.frame >= boss31_h.FRAME_attak101) and (self.s.frame <= boss31_h.FRAME_attak108):
        if local.random() <= 0.005:
            return
    if (self.s.frame >= boss31_h.FRAME_attak109) and (self.s.frame <= boss31_h.FRAME_attak114):
        if local.random() <= 0.00005:
            return
    if (self.s.frame >= boss31_h.FRAME_attak201) and (self.s.frame <= boss31_h.FRAME_attak208):
        if local.random() <= 0.005:
            return
    self.pain_debounce_time = g_main.level.time + 3
    if g_main.skill.value == local.SKILL_HARDPLUS:
        return
        # no pain anims in nightmare
    if damage <= 50:
        g_main.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = jorg_move_pain1
    elif damage <= 100:
        g_main.gi.sound(self, CHAN_VOICE, sounds.pain2, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = jorg_move_pain2
    else:
        if local.random() <= 0.3:
            g_main.gi.sound(self, CHAN_VOICE, sounds.pain3, 1, ATTN_NORM, 0)
            self.monsterinfo.currentmove = jorg_move_pain3


def jorgBFG(self: Any) -> None:  # noqa: N802
    if not self:
        return
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    up = np.zeros((3,), dtype=np.float32)
    start = np.zeros((3,), dtype=np.float32)
    dir = np.zeros((3,), dtype=np.float32)
    vec = np.zeros((3,), dtype=np.float32)
    shared_c.AngleVectors(self.s.angles, forward, right, up)
    G_ProjectSource(self.s.origin, flash.monster_flash_offset[MZ2_JORG_BFG_1], forward, right,
                    start)
    vec[:] = self.enemy.s.origin
    vec[2] += self.enemy.viewheight
    shared.VectorSubtract(vec, start, dir)
    shared_c.VectorNormalize(dir)
    g_main.gi.sound(self, CHAN_VOICE, sounds.attack2, 1, ATTN_NORM, 0)
    monster_fire_bfg(self, start, dir, 50, 300, 100, 200, MZ2_JORG_BFG_1)


def jorg_firebullet_right(self: Any) -> None:
    if not self:
        return
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    up = np.zeros((3,), dtype=np.float32)
    target = np.zeros((3,), dtype=np.float32)
    start = np.zeros((3,), dtype=np.float32)
    shared_c.AngleVectors(self.s.angles, forward, right, up)
    G_ProjectSource(self.s.origin, flash.monster_flash_offset[MZ2_JORG_MACHINEGUN_R1], forward,
                    right, start)
    shared_c.VectorMA(self.enemy.s.origin, -0.2, self.enemy.velocity, target)
    target[2] += self.enemy.viewheight
    shared.VectorSubtract(target, start, forward)
    shared_c.VectorNormalize(forward)
    monster_fire_bullet(self, start, forward, 6, 4, DEFAULT_BULLET_HSPREAD, DEFAULT_BULLET_VSPREAD,
                        MZ2_JORG_MACHINEGUN_R1)


def jorg_firebullet_left(self: Any) -> None:
    if not self:
        return
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    up = np.zeros((3,), dtype=np.float32)
    target = np.zeros((3,), dtype=np.float32)
    start = np.zeros((3,), dtype=np.float32)
    shared_c.AngleVectors(self.s.angles, forward, right, up)
    G_ProjectSource(self.s.origin, flash.monster_flash_offset[MZ2_JORG_MACHINEGUN_L1], forward,
                    right, start)
    shared_c.VectorMA(self.enemy.s.origin, -0.2, self.enemy.velocity, target)
    target[2] += self.enemy.viewheight
    shared.VectorSubtract(target, start, forward)
    shared_c.VectorNormalize(forward)
    monster_fire_bullet(self, start, forward, 6, 4, DEFAULT_BULLET_HSPREAD, DEFAULT_BULLET_VSPREAD,
                        MZ2_JORG_MACHINEGUN_L1)


def jorg_firebullet(self: Any) -> None:
    if not self:
        return
    jorg_firebullet_left(self)
    jorg_firebullet_right(self)


def jorg_attack(self: Any) -> None:
    if not self:
        return
    if local.random() <= 0.75:
        g_main.gi.sound(self, CHAN_VOICE, sounds.attack1, 1, ATTN_NORM, 0)
        self.s.sound = g_main.gi.soundindex("boss3/w_loop.wav")
        self.monsterinfo.currentmove = jorg_move_start_attack1
    else:
        g_main.gi.sound(self, CHAN_VOICE, sounds.attack2, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = jorg_move_attack2


def jorg_dead(self: Any) -> None:
    # unused, but removal is PITA
    pass


def jorg_die(self: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_VOICE, sounds.death, 1, ATTN_NORM, 0)
    self.deadflag = DEAD_DEAD
    self.takedamage = DAMAGE_NO
    self.s.sound = 0
    self.count = 0
    self.monsterinfo.currentmove = jorg_move_death


def Jorg_CheckAttack(self: Any) -> bool:  # noqa: N802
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
        tr = g_main.gi.trace(spot1, None, None, spot2, self,
                             CONTENTS_SOLID | CONTENTS_MONSTER | CONTENTS_SLIME | CONTENTS_LAVA)
        # do we have a clear shot?
        if tr.ent != self.enemy:
            return False
    enemy_range = ai_range(self, self.enemy)
    shared.VectorSubtract(self.enemy.s.origin, self.s.origin, temp)
    enemy_yaw = vectoyaw(temp)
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
    if g_main.level.time < self.monsterinfo.attack_finished:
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
    if local.random() < chance:
        self.monsterinfo.attack_state = AS_MISSILE
        self.monsterinfo.attack_finished = g_main.level.time + 2 * local.random()
        return True
    if self.flags & FL_FLY:
        if local.random() < 0.3:
            self.monsterinfo.attack_state = AS_SLIDING
        else:
            self.monsterinfo.attack_state = AS_STRAIGHT
    return False


def SP_monster_jorg(self: Any) -> None:  # noqa: N802
    if not self:
        return
    if g_main.deathmatch.value:
        G_FreeEdict(self)
        return
    sounds.load()
    m_boss32.MakronPrecache()
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.s.modelindex = g_main.gi.modelindex("models/monsters/boss3/jorg/tris.md2")
    self.s.modelindex2 = g_main.gi.modelindex("models/monsters/boss3/rider/tris.md2")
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
    self.monsterinfo.checkattack = Jorg_CheckAttack
    g_main.gi.linkentity(self)
    self.monsterinfo.currentmove = jorg_move_stand
    self.monsterinfo.scale = boss31_h.MODEL_SCALE
    walkmonster_start(self)


# the moves

_frame = boss31_h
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
                       frames(ai_move, count=50, think={48: m_boss32.MakronToss,
                              49: m_supertank.BossExplode}), jorg_dead)
jorg_move_attack2 = Move(_frame.FRAME_attak201, _frame.FRAME_attak213,
                         frames(ai_charge, count=7, think={6: jorgBFG}) +
                         frames(ai_move, count=6), jorg_run)
jorg_move_start_attack1 = Move(_frame.FRAME_attak101, _frame.FRAME_attak108,
                               frames(ai_charge, count=8), jorg_attack1)
jorg_move_attack1 = Move(_frame.FRAME_attak109, _frame.FRAME_attak114,
                         frames(ai_charge, count=6, think={0: jorg_firebullet, 1: jorg_firebullet,
                                2: jorg_firebullet, 3: jorg_firebullet, 4: jorg_firebullet,
                                5: jorg_firebullet}), jorg_reattack1)
jorg_move_end_attack1 = Move(_frame.FRAME_attak115, _frame.FRAME_attak118,
                             frames(ai_move, count=4), jorg_run)
