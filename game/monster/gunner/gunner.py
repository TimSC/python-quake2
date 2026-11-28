"""The gunner (Yamagi's monster/gunner/gunner.c): a chaingun and grenades.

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
    CHAN_VOICE,
    MZ2_GUNNER_GRENADE_1,
    MZ2_GUNNER_GRENADE_2,
    MZ2_GUNNER_GRENADE_3,
    MZ2_GUNNER_GRENADE_4,
    MZ2_GUNNER_MACHINEGUN_1,
)
from common.shared import flash, rand
from common.shared import shared as shared_c
from game import g_ai, g_main
from game.g_ai import ai_charge, ai_move, ai_run, ai_stand, ai_walk
from game.g_misc import ThrowGib, ThrowHead
from game.g_monster import monster_fire_bullet, monster_fire_grenade, walkmonster_start
from game.g_utils import G_FreeEdict, G_ProjectSource
from game.header import local
from game.header.game import SOLID_BBOX, SVF_DEADMONSTER
from game.header.local import (
    AI_DUCKED,
    AI_HOLD_FRAME,
    AI_STAND_GROUND,
    DEAD_DEAD,
    DEFAULT_BULLET_HSPREAD,
    DEFAULT_BULLET_VSPREAD,
    GIB_ORGANIC,
    MOVETYPE_STEP,
    MOVETYPE_TOSS,
    RANGE_MELEE,
    damage_t,
)
from game.monster.frames import Move, frames
from game.monster.gunner import gunner_h
from game.monster.sounds import Footsteps, Sounds

sounds = Sounds(death="gunner/death1.wav", pain="gunner/gunpain2.wav", pain2="gunner/gunpain1.wav",
                idle="gunner/gunidle1.wav", open="gunner/gunatck1.wav",
                search="gunner/gunsrch1.wav", sight="gunner/sight1.wav")
footsteps = Footsteps("gunner/step1.wav", "gunner/step2.wav")

DAMAGE_YES = damage_t.DAMAGE_YES.value
DAMAGE_AIM = damage_t.DAMAGE_AIM.value


def gunner_footstep(self: Any) -> None:
    footsteps.play(self)


def gunner_idlesound(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_VOICE, sounds.idle, 1, ATTN_IDLE, 0)


def gunner_sight(self: Any, other: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_VOICE, sounds.sight, 1, ATTN_NORM, 0)


def gunner_search(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_VOICE, sounds.search, 1, ATTN_NORM, 0)


def gunner_fidget(self: Any) -> None:
    if not self:
        return
    if self.enemy:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        return
    if local.random() <= 0.05:
        self.monsterinfo.currentmove = gunner_move_fidget


def gunner_stand(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = gunner_move_stand


def gunner_walk(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = gunner_move_walk


def gunner_run(self: Any) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = gunner_move_stand
    else:
        self.monsterinfo.currentmove = gunner_move_run


def gunner_runandshoot(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = gunner_move_runandshoot


def gunner_pain(self: Any, other: Any, kick: float, damage: int) -> None:
    if not self:
        return
    if self.health < (self.max_health / 2):
        self.s.skinnum = 1
    if g_main.level.time < self.pain_debounce_time:
        return
    self.pain_debounce_time = g_main.level.time + 3
    if rand.randk() & 1:
        g_main.gi.sound(self, CHAN_VOICE, sounds.pain, 1, ATTN_NORM, 0)
    else:
        g_main.gi.sound(self, CHAN_VOICE, sounds.pain2, 1, ATTN_NORM, 0)
    if g_main.skill.value == local.SKILL_HARDPLUS:
        return
        # no pain anims in nightmare
    if damage <= 10:
        self.monsterinfo.currentmove = gunner_move_pain3
    elif damage <= 25:
        self.monsterinfo.currentmove = gunner_move_pain2
    else:
        self.monsterinfo.currentmove = gunner_move_pain1


def gunner_dead(self: Any) -> None:
    if not self:
        return
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, -8)
    self.movetype = MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    self.nextthink = 0
    g_main.gi.linkentity(self)


def gunner_die(self: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    if not self:
        return
    self.s.skinnum = 1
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
    g_main.gi.sound(self, CHAN_VOICE, sounds.death, 1, ATTN_NORM, 0)
    self.deadflag = DEAD_DEAD
    self.takedamage = DAMAGE_YES
    self.monsterinfo.currentmove = gunner_move_death


def gunner_duck_down(self: Any) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_DUCKED:
        return
    self.monsterinfo.aiflags |= AI_DUCKED
    if g_main.skill.value >= local.SKILL_HARD:
        if local.random() > 0.5:
            GunnerGrenade(self)
    self.maxs[2] -= 32
    self.takedamage = DAMAGE_YES
    self.monsterinfo.pausetime = g_main.level.time + 1
    g_main.gi.linkentity(self)


def gunner_duck_hold(self: Any) -> None:
    if not self:
        return
    if g_main.level.time >= self.monsterinfo.pausetime:
        self.monsterinfo.aiflags &= ~AI_HOLD_FRAME
    else:
        self.monsterinfo.aiflags |= AI_HOLD_FRAME


def gunner_duck_up(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.aiflags &= ~AI_DUCKED
    self.maxs[2] += 32
    self.takedamage = DAMAGE_AIM
    g_main.gi.linkentity(self)


def gunner_dodge(self: Any, attacker: Any, eta: float) -> None:
    if not self or not attacker:
        return
    if local.random() > 0.25:
        return
    if not self.enemy:
        self.enemy = attacker
        g_ai.found_target(self)
    self.monsterinfo.currentmove = gunner_move_duck


def gunner_opengun(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_VOICE, sounds.open, 1, ATTN_IDLE, 0)


def GunnerFire(self: Any) -> None:  # noqa: N802
    if not self:
        return
    start = np.zeros((3,), dtype=np.float32)
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    target = np.zeros((3,), dtype=np.float32)
    aim = np.zeros((3,), dtype=np.float32)
    flash_number = MZ2_GUNNER_MACHINEGUN_1 + (self.s.frame - gunner_h.FRAME_attak216)
    shared_c.AngleVectors(self.s.angles, forward, right, None)
    G_ProjectSource(self.s.origin, flash.monster_flash_offset[flash_number], forward, right, start)
    # project enemy back a bit and target there
    target[:] = self.enemy.s.origin
    shared_c.VectorMA(target, -0.2, self.enemy.velocity, target)
    target[2] += self.enemy.viewheight
    shared.VectorSubtract(target, start, aim)
    shared_c.VectorNormalize(aim)
    monster_fire_bullet(self, start, aim, 3, 4, DEFAULT_BULLET_HSPREAD, DEFAULT_BULLET_VSPREAD,
                        flash_number)


def GunnerGrenade(self: Any) -> None:  # noqa: N802
    if not self:
        return
    start = np.zeros((3,), dtype=np.float32)
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    aim = np.zeros((3,), dtype=np.float32)
    if self.s.frame == gunner_h.FRAME_attak105:
        flash_number = MZ2_GUNNER_GRENADE_1
    elif self.s.frame == gunner_h.FRAME_attak108:
        flash_number = MZ2_GUNNER_GRENADE_2
    elif self.s.frame == gunner_h.FRAME_attak111:
        flash_number = MZ2_GUNNER_GRENADE_3
    else:  # FRAME_attak114
        flash_number = MZ2_GUNNER_GRENADE_4
    shared_c.AngleVectors(self.s.angles, forward, right, None)
    G_ProjectSource(self.s.origin, flash.monster_flash_offset[flash_number], forward, right, start)
    #FIXME : do a spread -225 -75 75 225 degrees around forward
    aim[:] = forward
    monster_fire_grenade(self, start, aim, 50, 600, flash_number)


def gunner_attack(self: Any) -> None:
    if not self:
        return
    if g_ai.ai_range(self, self.enemy) == RANGE_MELEE:
        self.monsterinfo.currentmove = gunner_move_attack_chain
    else:
        if local.random() <= 0.5:
            self.monsterinfo.currentmove = gunner_move_attack_grenade
        else:
            self.monsterinfo.currentmove = gunner_move_attack_chain


def gunner_fire_chain(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = gunner_move_fire_chain


def gunner_refire_chain(self: Any) -> None:
    if not self:
        return
    if self.enemy.health > 0:
        if g_ai.visible(self, self.enemy):
            if local.random() <= 0.5:
                self.monsterinfo.currentmove = gunner_move_fire_chain
                return
    self.monsterinfo.currentmove = gunner_move_endfire_chain


def SP_monster_gunner(self: Any) -> None:  # noqa: N802
    if not self:
        return
    if g_main.deathmatch.value:
        G_FreeEdict(self)
        return
    # Force recaching at next footstep to ensure
    # that the sound indices are correct.
    footsteps.reset()
    sounds.load()
    g_main.gi.soundindex("gunner/gunatck2.wav")
    g_main.gi.soundindex("gunner/gunatck3.wav")
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.s.modelindex = g_main.gi.modelindex("models/monsters/gunner/tris.md2")
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, 32)
    self.health = 175
    self.gib_health = -70
    self.mass = 200
    self.pain = gunner_pain
    self.die = gunner_die
    self.monsterinfo.stand = gunner_stand
    self.monsterinfo.walk = gunner_walk
    self.monsterinfo.run = gunner_run
    self.monsterinfo.dodge = gunner_dodge
    self.monsterinfo.attack = gunner_attack
    self.monsterinfo.melee = None
    self.monsterinfo.sight = gunner_sight
    self.monsterinfo.search = gunner_search
    g_main.gi.linkentity(self)
    self.monsterinfo.currentmove = gunner_move_stand
    self.monsterinfo.scale = gunner_h.MODEL_SCALE
    walkmonster_start(self)


# the moves

_frame = gunner_h
gunner_move_fidget = Move(_frame.FRAME_stand31, _frame.FRAME_stand70,
                          frames(ai_stand, count=49, think={7: gunner_idlesound}), gunner_stand)
gunner_move_stand = Move(_frame.FRAME_stand01, _frame.FRAME_stand30,
                         frames(ai_stand, count=30, think={9: gunner_fidget, 19: gunner_fidget,
                                29: gunner_fidget}))
gunner_move_walk = Move(_frame.FRAME_walk07, _frame.FRAME_walk19,
                        frames(ai_walk, 0, 3, 4, 5, 7, 2, 6, 4, 2, 7, 5, 7, 4,
                               think={0: gunner_footstep, 5: gunner_footstep,
                                      12: gunner_footstep}))
gunner_move_run = Move(_frame.FRAME_run01, _frame.FRAME_run08,
                       frames(ai_run, 26, 9, 9, 9, 15, 10, 13, 6, think={1: gunner_footstep,
                              5: gunner_footstep}))
gunner_move_runandshoot = Move(_frame.FRAME_runs01, _frame.FRAME_runs06,
                               frames(ai_run, 32, 15, 10, 18, 8, 20, think={1: gunner_footstep,
                                      4: gunner_footstep}))
gunner_move_pain3 = Move(_frame.FRAME_pain301, _frame.FRAME_pain305,
                         frames(ai_move, -3, 1, 1, 0, 1), gunner_run)
gunner_move_pain2 = Move(_frame.FRAME_pain201, _frame.FRAME_pain208,
                         frames(ai_move, -2, 11, 6, 2, -1, -7, -2, -7, think={2: gunner_footstep,
                                7: gunner_footstep}), gunner_run)
gunner_move_pain1 = Move(_frame.FRAME_pain101, _frame.FRAME_pain118,
                         frames(ai_move, 2, 0, -5, 3, -1, 0, 0, 0, 0, 1, 1, 2, 1, 0, -2, -2, 0, 0,
                                think={2: gunner_footstep, 12: gunner_footstep,
                                16: gunner_footstep}), gunner_run)
gunner_move_death = Move(_frame.FRAME_death01, _frame.FRAME_death11,
                         frames(ai_move, 0, 0, 0, -7, -3, -5, 8, 6, count=11), gunner_dead)
gunner_move_duck = Move(_frame.FRAME_duck01, _frame.FRAME_duck08,
                        frames(ai_move, 1, 1, 1, 0, -1, -1, 0, -1, think={0: gunner_duck_down,
                               2: gunner_duck_hold, 6: gunner_duck_up}), gunner_run)
gunner_move_attack_chain = Move(_frame.FRAME_attak209, _frame.FRAME_attak215,
                                frames(ai_charge, count=7, think={0: gunner_opengun,
                                       1: gunner_footstep}), gunner_fire_chain)
gunner_move_fire_chain = Move(_frame.FRAME_attak216, _frame.FRAME_attak223,
                              frames(ai_charge, count=8, think={0: GunnerFire, 1: GunnerFire,
                                     2: GunnerFire, 3: GunnerFire, 4: GunnerFire, 5: GunnerFire,
                                     6: GunnerFire, 7: GunnerFire}), gunner_refire_chain)
gunner_move_endfire_chain = Move(_frame.FRAME_attak224, _frame.FRAME_attak230,
                                 frames(ai_charge, count=7, think={6: gunner_footstep}),
                                 gunner_run)
gunner_move_attack_grenade = Move(_frame.FRAME_attak101, _frame.FRAME_attak121,
                                  frames(ai_charge, count=21, think={4: GunnerGrenade,
                                         7: GunnerGrenade, 10: GunnerGrenade, 13: GunnerGrenade}),
                                  gunner_run)
