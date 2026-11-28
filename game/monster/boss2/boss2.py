"""The boss2 hornet (Yamagi's monster/boss2/boss2.c): a flying boss with
rockets and two machineguns.

The functions keep their C names: the save games name the callbacks and the
moves, and the spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import Any

import numpy as np

from common.header import shared
from common.header.shared import (
    ATTN_NONE,
    CHAN_VOICE,
    CONTENTS_LAVA,
    CONTENTS_MONSTER,
    CONTENTS_SLIME,
    CONTENTS_SOLID,
    MZ2_BOSS2_MACHINEGUN_L1,
    MZ2_BOSS2_MACHINEGUN_R1,
    MZ2_BOSS2_ROCKET_1,
    MZ2_BOSS2_ROCKET_2,
    MZ2_BOSS2_ROCKET_3,
    MZ2_BOSS2_ROCKET_4,
)
from common.shared import flash
from common.shared import shared as shared_c
from game import g_main
from game.g_ai import ai_charge, ai_move, ai_range, ai_run, ai_stand, ai_walk, infront
from game.g_monster import flymonster_start, monster_fire_bullet, monster_fire_rocket
from game.g_utils import G_FreeEdict, G_ProjectSource, vectoyaw
from game.header import local
from game.header.game import SVF_DEADMONSTER, solid_t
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
    FL_IMMUNE_LASER,
    MOVETYPE_STEP,
    MOVETYPE_TOSS,
    RANGE_FAR,
    RANGE_MELEE,
    RANGE_MID,
    RANGE_NEAR,
    damage_t,
)
from game.monster.boss2 import boss2_h
from game.monster.frames import Move, frames
from game.monster.sounds import Sounds
from game.monster.supertank import supertank as m_supertank

sounds = Sounds(pain1="bosshovr/bhvpain1.wav", pain2="bosshovr/bhvpain2.wav",
                pain3="bosshovr/bhvpain3.wav", death="bosshovr/bhvdeth1.wav",
                search1="bosshovr/bhvunqv1.wav")

DAMAGE_NO = damage_t.DAMAGE_NO.value
SOLID_BBOX = solid_t.SOLID_BBOX.value


def boss2_search(self: Any) -> None:
    if not self:
        return
    if local.random() < 0.5:
        g_main.gi.sound(self, CHAN_VOICE, sounds.search1, 1, ATTN_NONE, 0)


def Boss2Rocket(self: Any) -> None:  # noqa: N802
    """A rocket from each of the four launchers at the enemy's eyes."""
    if not self:
        return
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    up = np.zeros((3,), dtype=np.float32)
    start = np.zeros((3,), dtype=np.float32)
    dir = np.zeros((3,), dtype=np.float32)
    vec = np.zeros((3,), dtype=np.float32)
    shared_c.AngleVectors(self.s.angles, forward, right, up)
    for flash_number in (MZ2_BOSS2_ROCKET_1, MZ2_BOSS2_ROCKET_2, MZ2_BOSS2_ROCKET_3,
                         MZ2_BOSS2_ROCKET_4):
        G_ProjectSource(self.s.origin, flash.monster_flash_offset[flash_number], forward, right,
                        start)
        vec[:] = self.enemy.s.origin
        vec[2] += self.enemy.viewheight
        shared.VectorSubtract(vec, start, dir)
        shared_c.VectorNormalize(dir)
        monster_fire_rocket(self, start, dir, 50, 500, flash_number)


def _fire_bullet(self: Any, flash_number: int) -> None:
    """A machinegun's bullet, aimed where the enemy was a fifth of a second ago
    (back along its velocity, as the C)."""
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    up = np.zeros((3,), dtype=np.float32)
    target = np.zeros((3,), dtype=np.float32)
    start = np.zeros((3,), dtype=np.float32)
    shared_c.AngleVectors(self.s.angles, forward, right, up)
    G_ProjectSource(self.s.origin, flash.monster_flash_offset[flash_number], forward, right,
                    start)
    shared_c.VectorMA(self.enemy.s.origin, -0.2, self.enemy.velocity, target)
    target[2] += self.enemy.viewheight
    shared.VectorSubtract(target, start, forward)
    shared_c.VectorNormalize(forward)
    monster_fire_bullet(self, start, forward, 6, 4, DEFAULT_BULLET_HSPREAD, DEFAULT_BULLET_VSPREAD,
                        flash_number)


def boss2_firebullet_right(self: Any) -> None:
    if not self:
        return
    _fire_bullet(self, MZ2_BOSS2_MACHINEGUN_R1)


def boss2_firebullet_left(self: Any) -> None:
    if not self:
        return
    _fire_bullet(self, MZ2_BOSS2_MACHINEGUN_L1)


def Boss2MachineGun(self: Any) -> None:  # noqa: N802
    if not self:
        return
    boss2_firebullet_left(self)
    boss2_firebullet_right(self)


def boss2_stand(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = boss2_move_stand


def boss2_run(self: Any) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = boss2_move_stand
    else:
        self.monsterinfo.currentmove = boss2_move_run


def boss2_walk(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = boss2_move_walk


def boss2_attack(self: Any) -> None:
    if not self:
        return
    vec = np.zeros((3,), dtype=np.float32)
    shared.VectorSubtract(self.enemy.s.origin, self.s.origin, vec)
    range_ = shared_c.VectorLength(vec)
    if range_ <= 125:
        self.monsterinfo.currentmove = boss2_move_attack_pre_mg
    else:
        if local.random() <= 0.6:
            self.monsterinfo.currentmove = boss2_move_attack_pre_mg
        else:
            self.monsterinfo.currentmove = boss2_move_attack_rocket


def boss2_attack_mg(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = boss2_move_attack_mg


def boss2_reattack_mg(self: Any) -> None:
    if not self:
        return
    if infront(self, self.enemy):
        if local.random() <= 0.7:
            self.monsterinfo.currentmove = boss2_move_attack_mg
        else:
            self.monsterinfo.currentmove = boss2_move_attack_post_mg
    else:
        self.monsterinfo.currentmove = boss2_move_attack_post_mg


def boss2_pain(self: Any, other: Any, kick: float, damage: int) -> None:
    if not self:
        return
    if self.health < (self.max_health // 2):
        self.s.skinnum = 1
    if g_main.level.time < self.pain_debounce_time:
        return
    self.pain_debounce_time = g_main.level.time + 3
    # American wanted these at no attenuation
    if damage < 10:
        g_main.gi.sound(self, CHAN_VOICE, sounds.pain3, 1, ATTN_NONE, 0)
        self.monsterinfo.currentmove = boss2_move_pain_light
    elif damage < 30:
        g_main.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NONE, 0)
        self.monsterinfo.currentmove = boss2_move_pain_light
    else:
        g_main.gi.sound(self, CHAN_VOICE, sounds.pain2, 1, ATTN_NONE, 0)
        self.monsterinfo.currentmove = boss2_move_pain_heavy


def boss2_dead(self: Any) -> None:
    if not self:
        return
    self.mins[:] = (-56, -56, 0)
    self.maxs[:] = (56, 56, 80)
    self.movetype = MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    self.nextthink = 0
    g_main.gi.linkentity(self)


def boss2_die(self: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_VOICE, sounds.death, 1, ATTN_NONE, 0)
    self.deadflag = DEAD_DEAD
    self.takedamage = DAMAGE_NO
    self.count = 0
    self.monsterinfo.currentmove = boss2_move_death


def Boss2_CheckAttack(self: Any) -> bool:  # noqa: N802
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
        chance = 0.8
    elif enemy_range == RANGE_MID:
        chance = 0.8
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


def SP_monster_boss2(self: Any) -> None:  # noqa: N802
    if not self:
        return
    if g_main.deathmatch.value:
        G_FreeEdict(self)
        return
    sounds.load()
    self.s.sound = g_main.gi.soundindex("bosshovr/bhvengn1.wav")
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.s.modelindex = g_main.gi.modelindex("models/monsters/boss2/tris.md2")
    self.mins[:] = (-56, -56, 0)
    self.maxs[:] = (56, 56, 80)
    self.health = 2000
    self.gib_health = -200
    self.mass = 1000
    self.flags |= FL_IMMUNE_LASER
    self.pain = boss2_pain
    self.die = boss2_die
    self.monsterinfo.stand = boss2_stand
    self.monsterinfo.walk = boss2_walk
    self.monsterinfo.run = boss2_run
    self.monsterinfo.attack = boss2_attack
    self.monsterinfo.search = boss2_search
    self.monsterinfo.checkattack = Boss2_CheckAttack
    g_main.gi.linkentity(self)
    self.monsterinfo.currentmove = boss2_move_stand
    self.monsterinfo.scale = boss2_h.MODEL_SCALE
    flymonster_start(self)


# the moves

_frame = boss2_h
boss2_move_stand = Move(_frame.FRAME_stand30, _frame.FRAME_stand50, frames(ai_stand, count=21))
boss2_move_fidget = Move(_frame.FRAME_stand1, _frame.FRAME_stand30, frames(ai_stand, count=30))
boss2_move_walk = Move(_frame.FRAME_walk1, _frame.FRAME_walk20, frames(ai_walk, *[8] * 20))
boss2_move_run = Move(_frame.FRAME_walk1, _frame.FRAME_walk20, frames(ai_run, *[8] * 20))
boss2_move_attack_pre_mg = Move(_frame.FRAME_attack1, _frame.FRAME_attack9,
                                frames(ai_charge, *[1] * 9, think={8: boss2_attack_mg}))
boss2_move_attack_mg = Move(_frame.FRAME_attack10, _frame.FRAME_attack15,
                            frames(ai_charge, *[1] * 6, think={0: Boss2MachineGun,
                                   1: Boss2MachineGun, 2: Boss2MachineGun, 3: Boss2MachineGun,
                                   4: Boss2MachineGun, 5: boss2_reattack_mg}))
boss2_move_attack_post_mg = Move(_frame.FRAME_attack16, _frame.FRAME_attack19,
                                 frames(ai_charge, *[1] * 4), boss2_run)
boss2_move_attack_rocket = Move(_frame.FRAME_attack20, _frame.FRAME_attack40,
                                frames(ai_charge, *[1] * 12) +
                                frames(ai_move, -20, think={0: Boss2Rocket}) +
                                frames(ai_charge, *[1] * 8), boss2_run)
boss2_move_pain_heavy = Move(_frame.FRAME_pain2, _frame.FRAME_pain19,
                             frames(ai_move, count=18), boss2_run)
boss2_move_pain_light = Move(_frame.FRAME_pain20, _frame.FRAME_pain23,
                             frames(ai_move, count=4), boss2_run)
boss2_move_death = Move(_frame.FRAME_death2, _frame.FRAME_death50,
                        frames(ai_move, count=49, think={48: m_supertank.BossExplode}), boss2_dead)
