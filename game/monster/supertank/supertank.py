"""The supertank (Yamagi's monster/supertank/supertank.c): a boss with a
chaingun and rockets.

The functions keep their C names: the save games name the callbacks and the
moves, and the spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import Any

import numpy as np

from common.header import shared
from common.header.shared import (
    ATTN_NORM,
    CHAN_VOICE,
    MZ2_SUPERTANK_MACHINEGUN_1,
    MZ2_SUPERTANK_ROCKET_1,
    MZ2_SUPERTANK_ROCKET_2,
    MZ2_SUPERTANK_ROCKET_3,
    multicast_t,
    temp_event_t,
)
from common.shared import flash, rand
from common.shared import shared as shared_c
from game import g_ai, g_main
from game.g_ai import ai_charge, ai_move, ai_run, ai_stand, ai_walk
from game.g_misc import ThrowGib, ThrowHead
from game.g_monster import monster_fire_bullet, monster_fire_rocket, walkmonster_start
from game.g_utils import G_FreeEdict, G_ProjectSource
from game.header import local
from game.header.game import SOLID_BBOX, SVF_DEADMONSTER
from game.header.local import (
    AI_STAND_GROUND,
    DEAD_DEAD,
    DEFAULT_BULLET_HSPREAD,
    DEFAULT_BULLET_VSPREAD,
    GIB_METALLIC,
    GIB_ORGANIC,
    MOVETYPE_STEP,
    MOVETYPE_TOSS,
    damage_t,
    svc_temp_entity,
)
from game.monster.frames import Move, frames
from game.monster.sounds import Sounds
from game.monster.supertank import supertank_h

sounds = Sounds(pain1="bosstank/btkpain1.wav", pain2="bosstank/btkpain2.wav",
                pain3="bosstank/btkpain3.wav", death="bosstank/btkdeth1.wav",
                search1="bosstank/btkunqv1.wav", search2="bosstank/btkunqv2.wav",
                tread="bosstank/btkengn1.wav")

DAMAGE_NO = damage_t.DAMAGE_NO.value
MULTICAST_PVS = multicast_t.MULTICAST_PVS.value
TE_EXPLOSION1 = temp_event_t.TE_EXPLOSION1.value
def TreadSound(self: Any) -> None:  # noqa: N802
    if not self:
        return
    g_main.gi.sound(self, CHAN_VOICE, sounds.tread, 1, ATTN_NORM, 0)


def supertank_search(self: Any) -> None:
    if not self:
        return
    if local.random() < 0.5:
        g_main.gi.sound(self, CHAN_VOICE, sounds.search1, 1, ATTN_NORM, 0)
    else:
        g_main.gi.sound(self, CHAN_VOICE, sounds.search2, 1, ATTN_NORM, 0)


def supertank_stand(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = supertank_move_stand


def supertank_forward(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = supertank_move_forward


def supertank_walk(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = supertank_move_forward


def supertank_run(self: Any) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = supertank_move_stand
    else:
        self.monsterinfo.currentmove = supertank_move_run


def supertank_reattack1(self: Any) -> None:
    if not self:
        return
    if g_ai.visible(self, self.enemy):
        if local.random() < 0.9:
            self.monsterinfo.currentmove = supertank_move_attack1
        else:
            self.monsterinfo.currentmove = supertank_move_end_attack1
    else:
        self.monsterinfo.currentmove = supertank_move_end_attack1


def supertank_pain(self: Any, other: Any, kick: float, damage: int) -> None:
    if not self:
        return
    if self.health < (self.max_health / 2):
        self.s.skinnum = 1
    if g_main.level.time < self.pain_debounce_time:
        return
    # Lessen the chance of him going into his pain frames
    if damage <= 25:
        if local.random() < 0.2:
            return
    # Don't go into pain if he's firing his rockets
    if g_main.skill.value >= local.SKILL_HARD:
        if supertank_h.FRAME_attak2_1 <= self.s.frame <= supertank_h.FRAME_attak2_14:
            return
    self.pain_debounce_time = g_main.level.time + 3
    if g_main.skill.value == local.SKILL_HARDPLUS:
        return
        # no pain anims in nightmare
    if damage <= 10:
        g_main.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = supertank_move_pain1
    elif damage <= 25:
        g_main.gi.sound(self, CHAN_VOICE, sounds.pain3, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = supertank_move_pain2
    else:
        g_main.gi.sound(self, CHAN_VOICE, sounds.pain2, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = supertank_move_pain3


def supertankRocket(self: Any) -> None:  # noqa: N802
    if not self:
        return
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    start = np.zeros((3,), dtype=np.float32)
    dir = np.zeros((3,), dtype=np.float32)
    vec = np.zeros((3,), dtype=np.float32)
    if self.s.frame == supertank_h.FRAME_attak2_8:
        flash_number = MZ2_SUPERTANK_ROCKET_1
    elif self.s.frame == supertank_h.FRAME_attak2_11:
        flash_number = MZ2_SUPERTANK_ROCKET_2
    else:
        # FRAME_attak2_14
        flash_number = MZ2_SUPERTANK_ROCKET_3
    shared_c.AngleVectors(self.s.angles, forward, right, None)
    G_ProjectSource(self.s.origin, flash.monster_flash_offset[flash_number], forward, right, start)
    vec[:] = self.enemy.s.origin
    vec[2] += self.enemy.viewheight
    shared.VectorSubtract(vec, start, dir)
    shared_c.VectorNormalize(dir)
    monster_fire_rocket(self, start, dir, 50, 500, flash_number)


def supertankMachineGun(self: Any) -> None:  # noqa: N802
    if not self:
        return
    dir = np.zeros((3,), dtype=np.float32)
    vec = np.zeros((3,), dtype=np.float32)
    start = np.zeros((3,), dtype=np.float32)
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    flash_number = MZ2_SUPERTANK_MACHINEGUN_1 + (self.s.frame - supertank_h.FRAME_attak1_1)
    # FIXME!!!
    dir[0] = 0
    dir[1] = self.s.angles[1]
    dir[2] = 0
    shared_c.AngleVectors(dir, forward, right, None)
    G_ProjectSource(self.s.origin, flash.monster_flash_offset[flash_number], forward, right, start)
    if self.enemy:
        vec[:] = self.enemy.s.origin
        shared_c.VectorMA(vec, 0, self.enemy.velocity, vec)
        vec[2] += self.enemy.viewheight
        shared.VectorSubtract(vec, start, forward)
        shared_c.VectorNormalize(forward)
    monster_fire_bullet(self, start, forward, 6, 4, DEFAULT_BULLET_HSPREAD, DEFAULT_BULLET_VSPREAD,
                        flash_number)


def supertank_attack(self: Any) -> None:
    if not self:
        return
    vec = np.zeros((3,), dtype=np.float32)
    shared.VectorSubtract(self.enemy.s.origin, self.s.origin, vec)
    range = shared_c.VectorLength(vec)
    # Attack 1 == Chaingun
    # Attack 2 == Rocket Launcher
    if range <= 160:
        self.monsterinfo.currentmove = supertank_move_attack1
    else:
        # fire rockets more often at distance
        if local.random() < 0.3:
            self.monsterinfo.currentmove = supertank_move_attack1
        else:
            self.monsterinfo.currentmove = supertank_move_attack2


def supertank_dead(self: Any) -> None:
    if not self:
        return
    self.mins[:] = (-60, -60, 0)
    self.maxs[:] = (60, 60, 72)
    self.movetype = MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    self.nextthink = 0
    g_main.gi.linkentity(self)


def BossExplode(self: Any) -> None:  # noqa: N802
    org = np.zeros((3,), dtype=np.float32)
    if not self:
        return
    self.think = BossExplode
    org[:] = self.s.origin
    org[2] += 24 + (rand.randk() & 15)
    _switch = self.count
    self.count += 1
    if _switch == 0:
        org[0] -= 24
        org[1] -= 24
    elif _switch == 1:
        org[0] += 24
        org[1] += 24
    elif _switch == 2:
        org[0] += 24
        org[1] -= 24
    elif _switch == 3:
        org[0] -= 24
        org[1] += 24
    elif _switch == 4:
        org[0] -= 48
        org[1] -= 48
    elif _switch == 5:
        org[0] += 48
        org[1] += 48
    elif _switch == 6:
        org[0] -= 48
        org[1] += 48
    elif _switch == 7:
        org[0] += 48
        org[1] -= 48
    elif _switch == 8:
        self.s.sound = 0
        for _ in range(4):
            ThrowGib(self, "models/objects/gibs/sm_meat/tris.md2", 500, GIB_ORGANIC)
        for _ in range(8):
            ThrowGib(self, "models/objects/gibs/sm_metal/tris.md2", 500, GIB_METALLIC)
        ThrowGib(self, "models/objects/gibs/chest/tris.md2", 500, GIB_ORGANIC)
        ThrowHead(self, "models/objects/gibs/gear/tris.md2", 500, GIB_METALLIC)
        self.deadflag = DEAD_DEAD
        return
    g_main.gi.WriteByte(svc_temp_entity)
    g_main.gi.WriteByte(TE_EXPLOSION1)
    g_main.gi.WritePosition(org)
    g_main.gi.multicast(self.s.origin, MULTICAST_PVS)
    self.nextthink = g_main.level.time + 0.1


def supertank_die(self: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_VOICE, sounds.death, 1, ATTN_NORM, 0)
    self.deadflag = DEAD_DEAD
    self.takedamage = DAMAGE_NO
    self.count = 0
    self.monsterinfo.currentmove = supertank_move_death


def SP_monster_supertank(self: Any) -> None:  # noqa: N802
    if not self:
        return
    if g_main.deathmatch.value:
        G_FreeEdict(self)
        return
    sounds.load()
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.s.modelindex = g_main.gi.modelindex("models/monsters/boss1/tris.md2")
    self.mins[:] = (-64, -64, 0)
    self.maxs[:] = (64, 64, 112)
    self.health = 1500
    self.gib_health = -500
    self.mass = 800
    self.pain = supertank_pain
    self.die = supertank_die
    self.monsterinfo.stand = supertank_stand
    self.monsterinfo.walk = supertank_walk
    self.monsterinfo.run = supertank_run
    self.monsterinfo.dodge = None
    self.monsterinfo.attack = supertank_attack
    self.monsterinfo.search = supertank_search
    self.monsterinfo.melee = None
    self.monsterinfo.sight = None
    g_main.gi.linkentity(self)
    self.monsterinfo.currentmove = supertank_move_stand
    self.monsterinfo.scale = supertank_h.MODEL_SCALE
    walkmonster_start(self)


# the moves

_frame = supertank_h
supertank_move_stand = Move(_frame.FRAME_stand_1, _frame.FRAME_stand_60,
                            frames(ai_stand, count=60))
supertank_move_run = Move(_frame.FRAME_forwrd_1, _frame.FRAME_forwrd_18,
                          frames(ai_run, *[12] * 18, think={0: TreadSound}))
supertank_move_forward = Move(_frame.FRAME_forwrd_1, _frame.FRAME_forwrd_18,
                              frames(ai_walk, *[4] * 18, think={0: TreadSound}))
supertank_move_turn_right = Move(_frame.FRAME_right_1, _frame.FRAME_right_18,
                                 frames(ai_move, count=18, think={0: TreadSound}), supertank_run)
supertank_move_turn_left = Move(_frame.FRAME_left_1, _frame.FRAME_left_18,
                                frames(ai_move, count=18, think={0: TreadSound}), supertank_run)
supertank_move_pain3 = Move(_frame.FRAME_pain3_9, _frame.FRAME_pain3_12,
                            frames(ai_move, count=4), supertank_run)
supertank_move_pain2 = Move(_frame.FRAME_pain2_5, _frame.FRAME_pain2_8,
                            frames(ai_move, count=4), supertank_run)
supertank_move_pain1 = Move(_frame.FRAME_pain1_1, _frame.FRAME_pain1_4,
                            frames(ai_move, count=4), supertank_run)
supertank_move_death = Move(_frame.FRAME_death_1, _frame.FRAME_death_24,
                            frames(ai_move, count=24, think={23: BossExplode}), supertank_dead)
supertank_move_backward = Move(_frame.FRAME_backwd_1, _frame.FRAME_backwd_18,
                               frames(ai_walk, count=18, think={0: TreadSound}))
supertank_move_attack4 = Move(_frame.FRAME_attak4_1, _frame.FRAME_attak4_6,
                              frames(ai_move, count=6), supertank_run)
supertank_move_attack3 = Move(_frame.FRAME_attak3_1, _frame.FRAME_attak3_27,
                              frames(ai_move, count=27), supertank_run)
supertank_move_attack2 = Move(_frame.FRAME_attak2_1, _frame.FRAME_attak2_27,
                              frames(ai_charge, count=8, think={7: supertankRocket}) +
                              frames(ai_move, count=19, think={2: supertankRocket,
                                     5: supertankRocket}), supertank_run)
supertank_move_attack1 = Move(_frame.FRAME_attak1_1, _frame.FRAME_attak1_6,
                              frames(ai_charge, count=6, think={0: supertankMachineGun,
                                     1: supertankMachineGun, 2: supertankMachineGun,
                                     3: supertankMachineGun, 4: supertankMachineGun,
                                     5: supertankMachineGun}), supertank_reattack1)
supertank_move_end_attack1 = Move(_frame.FRAME_attak1_7, _frame.FRAME_attak1_20,
                                  frames(ai_move, count=14), supertank_run)
