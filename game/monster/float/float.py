"""The technician (Yamagi's monster/float/float.c): a floating monster with
a blaster and a zap.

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
    CHAN_WEAPON,
    EF_HYPERBLASTER,
    MZ2_FLOAT_BLASTER_1,
    multicast_t,
    temp_event_t,
)
from common.shared import flash, rand
from common.shared import shared as shared_c
from common.shared.shared import vec3_origin
from game import g_ai, g_main
from game.g_ai import ai_charge, ai_move, ai_run, ai_stand, ai_walk
from game.g_combat import T_Damage
from game.g_misc import BecomeExplosion1
from game.g_monster import flymonster_start, monster_fire_blaster
from game.g_utils import G_FreeEdict, G_ProjectSource
from game.g_weapon import fire_hit
from game.header import local
from game.header.game import SOLID_BBOX, SVF_DEADMONSTER
from game.header.local import (
    AI_STAND_GROUND,
    DAMAGE_ENERGY,
    MELEE_DISTANCE,
    MOD_UNKNOWN,
    MOVETYPE_STEP,
    MOVETYPE_TOSS,
    svc_temp_entity,
)
from game.monster.float import float_h
from game.monster.frames import Move, frames
from game.monster.sounds import Sounds

sounds = Sounds(attack2="floater/fltatck2.wav", attack3="floater/fltatck3.wav",
                death1="floater/fltdeth1.wav", idle="floater/fltidle1.wav",
                pain1="floater/fltpain1.wav", pain2="floater/fltpain2.wav",
                sight="floater/fltsght1.wav")

MULTICAST_PVS = multicast_t.MULTICAST_PVS.value
TE_SPLASH = temp_event_t.TE_SPLASH.value


def floater_sight(self: Any, other: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_VOICE, sounds.sight, 1, ATTN_NORM, 0)


def floater_idle(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_VOICE, sounds.idle, 1, ATTN_IDLE, 0)


def floater_fire_blaster(self: Any) -> None:
    if not self:
        return
    start = np.zeros((3,), dtype=np.float32)
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    end = np.zeros((3,), dtype=np.float32)
    dir = np.zeros((3,), dtype=np.float32)
    if (self.s.frame == float_h.FRAME_attak104) or (self.s.frame == float_h.FRAME_attak107):
        effect = EF_HYPERBLASTER
    else:
        effect = 0
    shared_c.AngleVectors(self.s.angles, forward, right, None)
    G_ProjectSource(self.s.origin, flash.monster_flash_offset[MZ2_FLOAT_BLASTER_1], forward, right,
                    start)
    end[:] = self.enemy.s.origin
    end[2] += self.enemy.viewheight
    shared.VectorSubtract(end, start, dir)
    monster_fire_blaster(self, start, dir, 1, 1000, MZ2_FLOAT_BLASTER_1, effect)


def floater_stand(self: Any) -> None:
    if not self:
        return
    if local.random() <= 0.5:
        self.monsterinfo.currentmove = floater_move_stand1
    else:
        self.monsterinfo.currentmove = floater_move_stand2


def floater_run(self: Any) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = floater_move_stand1
    else:
        self.monsterinfo.currentmove = floater_move_run


def floater_walk(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = floater_move_walk


def floater_wham(self: Any) -> None:
    aim = np.array([MELEE_DISTANCE, 0, 0], dtype=np.float32)
    g_main.gi.sound(self, CHAN_WEAPON, sounds.attack3, 1, ATTN_NORM, 0)
    fire_hit(self, aim, 5 + rand.randk() % 6, -50)


def floater_zap(self: Any) -> None:
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    origin = np.zeros((3,), dtype=np.float32)
    dir = np.zeros((3,), dtype=np.float32)
    offset = np.zeros((3,), dtype=np.float32)
    if not self:
        return
    shared.VectorSubtract(self.enemy.s.origin, self.s.origin, dir)
    shared_c.AngleVectors(self.s.angles, forward, right, None)
    offset[:] = (18.5, -0.9, 10)
    G_ProjectSource(self.s.origin, offset, forward, right, origin)
    g_main.gi.sound(self, CHAN_WEAPON, sounds.attack2, 1, ATTN_NORM, 0)
    g_main.gi.WriteByte(svc_temp_entity)
    g_main.gi.WriteByte(TE_SPLASH)
    g_main.gi.WriteByte(32)
    g_main.gi.WritePosition(origin)
    g_main.gi.WriteDir(dir)
    g_main.gi.WriteByte(1)
    # sparks
    g_main.gi.multicast(origin, MULTICAST_PVS)
    if (g_ai.ai_range(self, self.enemy) == local.RANGE_MELEE and g_ai.infront(self, self.enemy)
            and g_ai.visible(self, self.enemy)):
        T_Damage(self.enemy, self, self, dir, self.enemy.s.origin, vec3_origin,
                 5 + rand.randk() % 6, -10, DAMAGE_ENERGY, MOD_UNKNOWN)


def floater_attack(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = floater_move_attack1


def floater_melee(self: Any) -> None:
    if not self:
        return
    if local.random() < 0.5:
        self.monsterinfo.currentmove = floater_move_attack3
    else:
        self.monsterinfo.currentmove = floater_move_attack2


def floater_pain(self: Any, other: Any, kick: float, damage: int) -> None:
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
    n = (rand.randk() + 1) % 3
    if n == 0:
        g_main.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = floater_move_pain1
    else:
        g_main.gi.sound(self, CHAN_VOICE, sounds.pain2, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = floater_move_pain2


def floater_dead(self: Any) -> None:
    if not self:
        return
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, -8)
    self.movetype = MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    self.nextthink = 0
    g_main.gi.linkentity(self)


def floater_die(self: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_VOICE, sounds.death1, 1, ATTN_NORM, 0)
    BecomeExplosion1(self)


def SP_monster_floater(self: Any) -> None:  # noqa: N802
    if not self:
        return
    if g_main.deathmatch.value:
        G_FreeEdict(self)
        return
    sounds.load()
    g_main.gi.soundindex("floater/fltatck1.wav")
    self.s.sound = g_main.gi.soundindex("floater/fltsrch1.wav")
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.s.modelindex = g_main.gi.modelindex("models/monsters/float/tris.md2")
    self.mins[:] = (-24, -24, -24)
    self.maxs[:] = (24, 24, 32)
    self.health = 200
    self.gib_health = -80
    self.mass = 300
    self.pain = floater_pain
    self.die = floater_die
    self.monsterinfo.stand = floater_stand
    self.monsterinfo.walk = floater_walk
    self.monsterinfo.run = floater_run
    self.monsterinfo.attack = floater_attack
    self.monsterinfo.melee = floater_melee
    self.monsterinfo.sight = floater_sight
    self.monsterinfo.idle = floater_idle
    g_main.gi.linkentity(self)
    if local.random() <= 0.5:
        self.monsterinfo.currentmove = floater_move_stand1
    else:
        self.monsterinfo.currentmove = floater_move_stand2
    self.monsterinfo.scale = float_h.MODEL_SCALE
    flymonster_start(self)


# the moves

_frame = float_h
floater_move_stand1 = Move(_frame.FRAME_stand101, _frame.FRAME_stand152,
                           frames(ai_stand, count=52))
floater_move_stand2 = Move(_frame.FRAME_stand201, _frame.FRAME_stand252,
                           frames(ai_stand, count=52))
floater_move_activate = Move(_frame.FRAME_actvat01, _frame.FRAME_actvat31,
                             frames(ai_move, count=31))
floater_move_attack1 = Move(_frame.FRAME_attak101, _frame.FRAME_attak114,
                            frames(ai_charge, count=14, think={3: floater_fire_blaster,
                                   4: floater_fire_blaster, 5: floater_fire_blaster,
                                   6: floater_fire_blaster, 7: floater_fire_blaster,
                                   8: floater_fire_blaster, 9: floater_fire_blaster}), floater_run)
floater_move_attack2 = Move(_frame.FRAME_attak201, _frame.FRAME_attak225,
                            frames(ai_charge, count=25, think={11: floater_wham}), floater_run)
floater_move_attack3 = Move(_frame.FRAME_attak301, _frame.FRAME_attak334,
                            frames(ai_charge, count=34, think={8: floater_zap}), floater_run)
floater_move_death = Move(_frame.FRAME_death01, _frame.FRAME_death13,
                          frames(ai_move, count=13), floater_dead)
floater_move_pain1 = Move(_frame.FRAME_pain101, _frame.FRAME_pain107,
                          frames(ai_move, count=7), floater_run)
floater_move_pain2 = Move(_frame.FRAME_pain201, _frame.FRAME_pain208,
                          frames(ai_move, count=8), floater_run)
floater_move_pain3 = Move(_frame.FRAME_pain301, _frame.FRAME_pain312,
                          frames(ai_move, count=12), floater_run)
floater_move_walk = Move(_frame.FRAME_stand101, _frame.FRAME_stand152, frames(ai_walk, *[5] * 52))
floater_move_run = Move(_frame.FRAME_stand101, _frame.FRAME_stand152, frames(ai_run, *[13] * 52))
