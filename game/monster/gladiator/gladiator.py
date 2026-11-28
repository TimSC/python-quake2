"""The gladiator (Yamagi's monster/gladiator/gladiator.c): a railgun and a
cleaver.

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
    CHAN_AUTO,
    CHAN_VOICE,
    CHAN_WEAPON,
    MZ2_GLADIATOR_RAILGUN_1,
)
from common.shared import flash, rand
from common.shared import shared as shared_c
from game import g_main
from game.g_ai import ai_charge, ai_move, ai_run, ai_stand, ai_walk
from game.g_misc import ThrowGib, ThrowHead
from game.g_monster import monster_fire_railgun, walkmonster_start
from game.g_utils import G_FreeEdict, G_ProjectSource
from game.g_weapon import fire_hit
from game.header import local
from game.header.game import SOLID_BBOX, SVF_DEADMONSTER
from game.header.local import (
    AI_STAND_GROUND,
    DEAD_DEAD,
    GIB_ORGANIC,
    MELEE_DISTANCE,
    MOVETYPE_STEP,
    MOVETYPE_TOSS,
    damage_t,
)
from game.monster.frames import Move, frames
from game.monster.gladiator import gladiator_h
from game.monster.sounds import Footsteps, Sounds

sounds = Sounds(pain1="gladiator/pain.wav", pain2="gladiator/gldpain2.wav",
                die="gladiator/glddeth2.wav", gun="gladiator/railgun.wav",
                cleaver_swing="gladiator/melee1.wav", cleaver_hit="gladiator/melee2.wav",
                cleaver_miss="gladiator/melee3.wav", idle="gladiator/gldidle1.wav",
                search="gladiator/gldsrch1.wav", sight="gladiator/sight.wav")
footsteps = Footsteps("gladiator/step1.wav", "gladiator/step2.wav")

DAMAGE_YES = damage_t.DAMAGE_YES.value


def gladiator_footstep(self: Any) -> None:
    footsteps.play(self)


def gladiator_idle(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_VOICE, sounds.idle, 1, ATTN_IDLE, 0)


def gladiator_sight(self: Any, other: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_VOICE, sounds.sight, 1, ATTN_NORM, 0)


def gladiator_search(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_VOICE, sounds.search, 1, ATTN_NORM, 0)


def gladiator_cleaver_swing(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_WEAPON, sounds.cleaver_swing, 1, ATTN_NORM, 0)


def gladiator_stand(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = gladiator_move_stand


def gladiator_walk(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = gladiator_move_walk


def gladiator_run(self: Any) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = gladiator_move_stand
    else:
        self.monsterinfo.currentmove = gladiator_move_run


def GaldiatorMelee(self: Any) -> None:  # noqa: N802
    aim = np.zeros((3,), dtype=np.float32)
    if not self:
        return
    aim[:] = (MELEE_DISTANCE, self.mins[0], -4)
    if fire_hit(self, aim, (20 + (rand.randk() % 5)), 300):
        g_main.gi.sound(self, CHAN_AUTO, sounds.cleaver_hit, 1, ATTN_NORM, 0)
    else:
        g_main.gi.sound(self, CHAN_AUTO, sounds.cleaver_miss, 1, ATTN_NORM, 0)


def gladiator_melee(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = gladiator_move_attack_melee


def GladiatorGun(self: Any) -> None:  # noqa: N802
    if not self:
        return
    start = np.zeros((3,), dtype=np.float32)
    dir = np.zeros((3,), dtype=np.float32)
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    shared_c.AngleVectors(self.s.angles, forward, right, None)
    G_ProjectSource(self.s.origin, flash.monster_flash_offset[MZ2_GLADIATOR_RAILGUN_1], forward,
                    right, start)
    # calc direction to where we targted
    shared.VectorSubtract(self.pos1, start, dir)
    shared_c.VectorNormalize(dir)
    monster_fire_railgun(self, start, dir, 50, 100, MZ2_GLADIATOR_RAILGUN_1)


def gladiator_attack(self: Any) -> None:
    v = np.zeros((3,), dtype=np.float32)
    if not self:
        return
    # a small safe zone
    # but not for stand-ground ones since players can
    # abuse it by standing still inside this range
    if not (self.monsterinfo.aiflags & AI_STAND_GROUND):
        shared.VectorSubtract(self.s.origin, self.enemy.s.origin, v)
        range_ = shared_c.VectorLength(v)
        if range_ <= (MELEE_DISTANCE + 32):
            return
    # charge up the railgun
    g_main.gi.sound(self, CHAN_WEAPON, sounds.gun, 1, ATTN_NORM, 0)
    self.pos1[:] = self.enemy.s.origin
    # save for aiming the shot
    self.pos1[2] += self.enemy.viewheight
    self.monsterinfo.currentmove = gladiator_move_attack_gun


def gladiator_pain(self: Any, other: Any, kick: float, damage: int) -> None:
    if not self:
        return
    if self.health < (self.max_health / 2):
        self.s.skinnum = 1
    if g_main.level.time < self.pain_debounce_time:
        if (self.velocity[2] > 100) and (self.monsterinfo.currentmove == gladiator_move_pain):
            self.monsterinfo.currentmove = gladiator_move_pain_air
        return
    self.pain_debounce_time = g_main.level.time + 3
    if local.random() < 0.5:
        g_main.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NORM, 0)
    else:
        g_main.gi.sound(self, CHAN_VOICE, sounds.pain2, 1, ATTN_NORM, 0)
    if g_main.skill.value == local.SKILL_HARDPLUS:
        return
        # no pain anims in nightmare
    if self.velocity[2] > 100:
        self.monsterinfo.currentmove = gladiator_move_pain_air
    else:
        self.monsterinfo.currentmove = gladiator_move_pain


def gladiator_dead(self: Any) -> None:
    if not self:
        return
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, -8)
    self.movetype = MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    self.nextthink = 0
    g_main.gi.linkentity(self)


def gladiator_die(self: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    # check for gib
    if not self:
        return
    if self.health <= self.gib_health:
        g_main.gi.sound(self, CHAN_VOICE, g_main.gi.soundindex("misc/udeath.wav"), 1, ATTN_NORM, 0)
        for _ in range(0, 2):
            ThrowGib(self, "models/objects/gibs/bone/tris.md2", damage, GIB_ORGANIC)
        for _ in range(0, 4):
            ThrowGib(self, "models/objects/gibs/sm_meat/tris.md2", damage, GIB_ORGANIC)
        ThrowHead(self, "models/objects/gibs/head2/tris.md2", damage, GIB_ORGANIC)
        self.deadflag = DEAD_DEAD
        return
    if self.deadflag == DEAD_DEAD:
        return
    # regular death
    g_main.gi.sound(self, CHAN_VOICE, sounds.die, 1, ATTN_NORM, 0)
    self.deadflag = DEAD_DEAD
    self.takedamage = DAMAGE_YES
    self.monsterinfo.currentmove = gladiator_move_death


def SP_monster_gladiator(self: Any) -> None:  # noqa: N802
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
    self.s.modelindex = g_main.gi.modelindex("models/monsters/gladiatr/tris.md2")
    self.mins[:] = (-32, -32, -24)
    self.maxs[:] = (32, 32, 64)
    self.health = 400
    self.gib_health = -175
    self.mass = 400
    self.pain = gladiator_pain
    self.die = gladiator_die
    self.monsterinfo.stand = gladiator_stand
    self.monsterinfo.walk = gladiator_walk
    self.monsterinfo.run = gladiator_run
    self.monsterinfo.dodge = None
    self.monsterinfo.attack = gladiator_attack
    self.monsterinfo.melee = gladiator_melee
    self.monsterinfo.sight = gladiator_sight
    self.monsterinfo.idle = gladiator_idle
    self.monsterinfo.search = gladiator_search
    g_main.gi.linkentity(self)
    self.monsterinfo.currentmove = gladiator_move_stand
    self.monsterinfo.scale = gladiator_h.MODEL_SCALE
    walkmonster_start(self)


# the moves

_frame = gladiator_h
gladiator_move_stand = Move(_frame.FRAME_stand1, _frame.FRAME_stand7, frames(ai_stand, count=7))
gladiator_move_walk = Move(_frame.FRAME_walk1, _frame.FRAME_walk16,
                           frames(ai_walk, 15, 7, 6, 5, 2, 0, 2, 8, 12, 8, 5, 5, 2, 2, 1, 8,
                                  think={4: gladiator_footstep, 12: gladiator_footstep}))
gladiator_move_run = Move(_frame.FRAME_run1, _frame.FRAME_run6,
                          frames(ai_run, 23, 14, 14, 21, 12, 13, think={2: gladiator_footstep,
                                 5: gladiator_footstep}))
gladiator_move_attack_melee = Move(_frame.FRAME_melee1, _frame.FRAME_melee17,
                                   frames(ai_charge, count=17, think={4: gladiator_cleaver_swing,
                                          6: GaldiatorMelee, 10: gladiator_cleaver_swing,
                                          13: GaldiatorMelee}), gladiator_run)
gladiator_move_attack_gun = Move(_frame.FRAME_attack1, _frame.FRAME_attack9,
                                 frames(ai_charge, count=9, think={3: GladiatorGun}),
                                 gladiator_run)
gladiator_move_pain = Move(_frame.FRAME_pain1, _frame.FRAME_pain6,
                           frames(ai_move, count=6), gladiator_run)
gladiator_move_pain_air = Move(_frame.FRAME_painup1, _frame.FRAME_painup7,
                               frames(ai_move, count=7), gladiator_run)
gladiator_move_death = Move(_frame.FRAME_death1, _frame.FRAME_death22,
                            frames(ai_move, count=22), gladiator_dead)
