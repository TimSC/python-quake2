"""The enforcer (Yamagi's monster/infantry/infantry.c): a machinegun and a
punch.

The functions keep their C names: the save games name the callbacks and the
moves, and the spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import Any

import numpy as np

from common.header import shared
from common.header.shared import (
    ATTN_IDLE,
    ATTN_NORM,
    CHAN_BODY,
    CHAN_VOICE,
    CHAN_WEAPON,
    MZ2_INFANTRY_MACHINEGUN_1,
    MZ2_INFANTRY_MACHINEGUN_2,
)
from common.shared import flash, rand
from common.shared import shared as shared_c
from game import g_ai, g_main, g_monster
from game.g_ai import ai_charge, ai_move, ai_run, ai_stand, ai_walk
from game.g_misc import ThrowGib, ThrowHead
from game.g_monster import monster_fire_bullet, walkmonster_start
from game.g_utils import G_FreeEdict, G_ProjectSource
from game.g_weapon import fire_hit
from game.header import local
from game.header.game import SVF_DEADMONSTER, solid_t
from game.header.local import (
    AI_DUCKED,
    AI_HOLD_FRAME,
    AI_STAND_GROUND,
    DEAD_DEAD,
    DEFAULT_BULLET_HSPREAD,
    DEFAULT_BULLET_VSPREAD,
    FRAMETIME,
    GIB_ORGANIC,
    MELEE_DISTANCE,
    MOVETYPE_STEP,
    MOVETYPE_TOSS,
    RANGE_MELEE,
    damage_t,
)
from game.monster.frames import Move, frames
from game.monster.infantry import infantry_h
from game.monster.sounds import Footsteps, Sounds

sounds = Sounds(pain1="infantry/infpain1.wav", pain2="infantry/infpain2.wav",
                die1="infantry/infdeth1.wav", die2="infantry/infdeth2.wav",
                gunshot="infantry/infatck1.wav", weapon_cock="infantry/infatck3.wav",
                punch_swing="infantry/infatck2.wav", punch_hit="infantry/melee2.wav",
                sight="infantry/infsght1.wav", search="infantry/infsrch1.wav",
                idle="infantry/infidle1.wav")
footsteps = Footsteps("infantry/step1.wav", "infantry/step2.wav")

DAMAGE_YES = damage_t.DAMAGE_YES.value
DAMAGE_AIM = damage_t.DAMAGE_AIM.value
SOLID_BBOX = solid_t.SOLID_BBOX.value
aimangles = [
    [0.0, 5.0, 0.0],
    [10.0, 15.0, 0.0],
    [20.0, 25.0, 0.0],
    [25.0, 35.0, 0.0],
    [30.0, 40.0, 0.0],
    [30.0, 45.0, 0.0],
    [25.0, 50.0, 0.0],
    [20.0, 40.0, 0.0],
    [15.0, 35.0, 0.0],
    [40.0, 35.0, 0.0],
    [70.0, 35.0, 0.0],
    [90.0, 35.0, 0.0],
]


def infantry_footstep(self: Any) -> None:
    footsteps.play(self)


def infantry_stand(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = infantry_move_stand


def infantry_fidget(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = infantry_move_fidget
    g_main.gi.sound(self, CHAN_VOICE, sounds.idle, 1, ATTN_IDLE, 0)


def infantry_search(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_VOICE, sounds.search, 1, ATTN_NORM, 0)


def infantry_walk(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = infantry_move_walk


def infantry_run(self: Any) -> None:
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = infantry_move_stand
    else:
        self.monsterinfo.currentmove = infantry_move_run


def infantry_pain(self: Any, other: Any, kick: float, damage: int) -> None:
    if not self:
        return
    if self.health < (self.max_health / 2):
        self.s.skinnum = 1
    if g_main.level.time < self.pain_debounce_time:
        return
    self.pain_debounce_time = g_main.level.time + 3
    if g_main.skill.value == local.SKILL_HARDPLUS:
        return
        # no pain anims in nightmare
    if rand.randk() % 2 == 0:
        self.monsterinfo.currentmove = infantry_move_pain1
        g_main.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NORM, 0)
    else:
        self.monsterinfo.currentmove = infantry_move_pain2
        g_main.gi.sound(self, CHAN_VOICE, sounds.pain2, 1, ATTN_NORM, 0)


def InfantryMachineGun(self: Any) -> None:  # noqa: N802
    if not self:
        return
    start = [0.0, 0.0, 0.0]
    target = [0.0, 0.0, 0.0]
    forward = [0.0, 0.0, 0.0]
    right = [0.0, 0.0, 0.0]
    vec = [0.0, 0.0, 0.0]
    flash_number = 0
    if self.s.frame == infantry_h.FRAME_attak111:
        flash_number = MZ2_INFANTRY_MACHINEGUN_1
        shared_c.AngleVectors(self.s.angles, forward, right, None)
        G_ProjectSource(self.s.origin, flash.monster_flash_offset[flash_number], forward, right,
                        start)
        if self.enemy:
            shared_c.VectorMA(self.enemy.s.origin, -0.2, self.enemy.velocity, target)
            target[2] += self.enemy.viewheight
            shared.VectorSubtract(target, start, forward)
            shared_c.VectorNormalize(forward)
        else:
            shared_c.AngleVectors(self.s.angles, forward, right, None)
    else:
        flash_number = MZ2_INFANTRY_MACHINEGUN_2 + (self.s.frame - infantry_h.FRAME_death211)
        shared_c.AngleVectors(self.s.angles, forward, right, None)
        G_ProjectSource(self.s.origin, flash.monster_flash_offset[flash_number], forward, right,
                        start)
        shared.VectorSubtract(self.s.angles, aimangles[flash_number - MZ2_INFANTRY_MACHINEGUN_2],
                              vec)
        shared_c.AngleVectors(vec, forward, None, None)
    monster_fire_bullet(self, start, forward, 3, 4, DEFAULT_BULLET_HSPREAD, DEFAULT_BULLET_VSPREAD,
                        flash_number)


def infantry_sight(self: Any, other: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_BODY, sounds.sight, 1, ATTN_NORM, 0)


def infantry_dead(self: Any) -> None:
    if not self:
        return
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, -8)
    self.movetype = MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    g_main.gi.linkentity(self)
    g_monster.fly_check(self)


def infantry_die(self: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    if not self:
        return
    # check for gib
    if self.health <= self.gib_health:
        g_main.gi.sound(self, CHAN_VOICE, g_main.gi.soundindex("misc/udeath.wav"), 1, ATTN_NORM, 0)
        for _ in range(2):
            ThrowGib(self, "models/objects/gibs/bone/tris.md2", damage, GIB_ORGANIC)
        for _ in range(4):
            ThrowGib(self, "models/objects/gibs/sm_meat/tris.md2", damage, GIB_ORGANIC)
        ThrowHead(self, "models/objects/gibs/head2/tris.md2", damage, GIB_ORGANIC)
        self.deadflag = DEAD_DEAD
        return
    if self.deadflag == DEAD_DEAD:
        return
    # regular death
    self.deadflag = DEAD_DEAD
    self.takedamage = DAMAGE_YES
    self.s.skinnum = 1
    # switch to bloody skin
    n = rand.randk() % 3
    if n == 0:
        self.monsterinfo.currentmove = infantry_move_death1
        g_main.gi.sound(self, CHAN_VOICE, sounds.die2, 1, ATTN_NORM, 0)
    elif n == 1:
        self.monsterinfo.currentmove = infantry_move_death2
        g_main.gi.sound(self, CHAN_VOICE, sounds.die1, 1, ATTN_NORM, 0)
    else:
        self.monsterinfo.currentmove = infantry_move_death3
        g_main.gi.sound(self, CHAN_VOICE, sounds.die2, 1, ATTN_NORM, 0)


def infantry_duck_down(self: Any) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_DUCKED:
        return
    self.monsterinfo.aiflags |= AI_DUCKED
    self.maxs[2] -= 32
    self.takedamage = DAMAGE_YES
    self.monsterinfo.pausetime = g_main.level.time + 1
    g_main.gi.linkentity(self)


def infantry_duck_hold(self: Any) -> None:
    if not self:
        return
    if g_main.level.time >= self.monsterinfo.pausetime:
        self.monsterinfo.aiflags &= ~AI_HOLD_FRAME
    else:
        self.monsterinfo.aiflags |= AI_HOLD_FRAME


def infantry_duck_up(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.aiflags &= ~AI_DUCKED
    self.maxs[2] += 32
    self.takedamage = DAMAGE_AIM
    g_main.gi.linkentity(self)


def infantry_dodge(self: Any, attacker: Any, eta: float) -> None:
    if not self or not attacker:
        return
    if local.random() > 0.25:
        return
    if not self.enemy:
        self.enemy = attacker
        g_ai.found_target(self)
    self.monsterinfo.currentmove = infantry_move_duck


def infantry_cock_gun(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_WEAPON, sounds.weapon_cock, 1, ATTN_NORM, 0)
    n = (rand.randk() & 15) + 3 + 7
    self.monsterinfo.pausetime = g_main.level.time + n * FRAMETIME


def infantry_fire(self: Any) -> None:
    if not self:
        return
    InfantryMachineGun(self)
    if g_main.level.time >= self.monsterinfo.pausetime:
        self.monsterinfo.aiflags &= ~AI_HOLD_FRAME
    else:
        self.monsterinfo.aiflags |= AI_HOLD_FRAME


def infantry_swing(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_WEAPON, sounds.punch_swing, 1, ATTN_NORM, 0)


def infantry_smack(self: Any) -> None:
    aim = np.zeros((3,), dtype=np.float32)
    if not self:
        return
    aim[:] = (MELEE_DISTANCE, 0, 0)
    if fire_hit(self, aim, (5 + (rand.randk() % 5)), 50):
        g_main.gi.sound(self, CHAN_WEAPON, sounds.punch_hit, 1, ATTN_NORM, 0)


def infantry_attack(self: Any) -> None:
    if not self:
        return
    if g_ai.ai_range(self, self.enemy) == RANGE_MELEE:
        self.monsterinfo.currentmove = infantry_move_attack2
    else:
        self.monsterinfo.currentmove = infantry_move_attack1


def SP_monster_infantry(self: Any) -> None:  # noqa: N802
    if not self:
        return
    if g_main.deathmatch.value:
        G_FreeEdict(self)
        return
    # Force recaching at next footstep to ensure
    # that the sound indices are correct.
    footsteps.reset()
    sounds.load()
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.s.modelindex = g_main.gi.modelindex("models/monsters/infantry/tris.md2")
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, 32)
    self.health = 100
    self.gib_health = -40
    self.mass = 200
    self.pain = infantry_pain
    self.die = infantry_die
    self.monsterinfo.stand = infantry_stand
    self.monsterinfo.walk = infantry_walk
    self.monsterinfo.run = infantry_run
    self.monsterinfo.dodge = infantry_dodge
    self.monsterinfo.attack = infantry_attack
    self.monsterinfo.melee = None
    self.monsterinfo.sight = infantry_sight
    self.monsterinfo.idle = infantry_fidget
    self.monsterinfo.search = infantry_search
    g_main.gi.linkentity(self)
    self.monsterinfo.currentmove = infantry_move_stand
    self.monsterinfo.scale = infantry_h.MODEL_SCALE
    walkmonster_start(self)


# the moves

_frame = infantry_h
infantry_move_stand = Move(_frame.FRAME_stand50, _frame.FRAME_stand71, frames(ai_stand, count=22))
infantry_move_fidget = Move(_frame.FRAME_stand01, _frame.FRAME_stand49,
                            frames(ai_stand, 1, 0, 1, 3, 6, 3, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, -1,
                                   0, 0, 1, 0, -2, 1, 1, 1, -1, 0, 0, -1, 0, 0, 0, 0, 0, -1, 0, 0,
                                   1, 0, 0, -1, -1, 0, -3, -2, -3, -3, -2,
                                   think={5: infantry_footstep, 47: infantry_footstep}),
                            infantry_stand)
infantry_move_walk = Move(_frame.FRAME_walk03, _frame.FRAME_walk14,
                          frames(ai_walk, 5, 4, 4, 5, 4, 5, 6, 4, 4, 4, 4, 5,
                                 think={0: infantry_footstep, 6: infantry_footstep}))
infantry_move_run = Move(_frame.FRAME_run01, _frame.FRAME_run08,
                         frames(ai_run, 10, 20, 5, 7, 30, 35, 2, 6, think={1: infantry_footstep,
                                5: infantry_footstep}))
infantry_move_pain1 = Move(_frame.FRAME_pain101, _frame.FRAME_pain110,
                           frames(ai_move, -3, -2, -1, -2, -1, 1, -1, 1, 6, 2,
                                  think={4: infantry_footstep, 9: infantry_footstep}),
                           infantry_run)
infantry_move_pain2 = Move(_frame.FRAME_pain201, _frame.FRAME_pain210,
                           frames(ai_move, -3, -3, 0, -1, -2, 0, 0, 2, 5, 2,
                                  think={4: infantry_footstep, 9: infantry_footstep}),
                           infantry_run)
infantry_move_death1 = Move(_frame.FRAME_death101, _frame.FRAME_death120,
                            frames(ai_move, -4, 0, 0, -1, -4, 0, 0, 0, -1, 3, 1, 1, -2, 2, 2, 9, 9,
                                   5, -3, -3, think={4: infantry_footstep, 8: infantry_footstep}),
                            infantry_dead)
infantry_move_death2 = Move(_frame.FRAME_death201, _frame.FRAME_death225,
                            frames(ai_move, 0, 1, 5, -1, 0, 1, 1, 4, 3, 0, -2, -2, -3, -1, -2, 0,
                                   2, 2, 3, -10, -7, -8, -6, 4, 0, think={5: infantry_footstep,
                                   6: infantry_footstep, 10: InfantryMachineGun,
                                   11: InfantryMachineGun, 12: InfantryMachineGun,
                                   13: InfantryMachineGun, 14: InfantryMachineGun,
                                   15: InfantryMachineGun, 16: InfantryMachineGun,
                                   17: InfantryMachineGun, 18: InfantryMachineGun,
                                   19: InfantryMachineGun, 20: InfantryMachineGun,
                                   21: InfantryMachineGun}), infantry_dead)
infantry_move_death3 = Move(_frame.FRAME_death301, _frame.FRAME_death309,
                            frames(ai_move, 0, 0, 0, -6, -11, -3, -11, 0, 0), infantry_dead)
infantry_move_duck = Move(_frame.FRAME_duck01, _frame.FRAME_duck05,
                          frames(ai_move, -2, -5, 3, 4, 0,
                                 think={0: infantry_duck_down, 1: infantry_duck_hold,
                                        3: infantry_duck_up, 4: infantry_footstep}),
                          infantry_run)
infantry_move_attack1 = Move(_frame.FRAME_attak101, _frame.FRAME_attak115,
                             frames(ai_charge, 4, -1, -1, 0, -1, 1, 1, 2, -2, -3, 1, 5, -1, -2, -3,
                                    think={3: infantry_cock_gun, 10: infantry_fire}), infantry_run)
infantry_move_attack2 = Move(_frame.FRAME_attak201, _frame.FRAME_attak208,
                             frames(ai_charge, 3, 6, 0, 8, 5, 8, 6, 3, think={2: infantry_swing,
                                    3: infantry_footstep, 5: infantry_smack}), infantry_run)
