"""The icarus (Yamagi's monster/hover/hover.c): a flying monster with a
blaster.

The functions keep their C names: the save games name the callbacks and the
moves, and the spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import Any

import numpy as np

from common.header import shared
from common.header.shared import ATTN_NORM, CHAN_VOICE, EF_HYPERBLASTER, MZ2_HOVER_BLASTER_1
from common.shared import flash
from common.shared import shared as shared_c
from game import g_ai, g_main
from game.g_ai import ai_charge, ai_move, ai_run, ai_stand, ai_walk
from game.g_misc import BecomeExplosion1, ThrowGib, ThrowHead
from game.g_monster import flymonster_start, monster_fire_blaster
from game.g_utils import G_FreeEdict, G_ProjectSource
from game.header import local
from game.header.game import SOLID_BBOX
from game.header.local import (
    AI_STAND_GROUND,
    DEAD_DEAD,
    FRAMETIME,
    GIB_ORGANIC,
    MOVETYPE_STEP,
    MOVETYPE_TOSS,
    damage_t,
)
from game.monster.frames import Move, frames
from game.monster.hover import hover_h
from game.monster.sounds import Sounds

sounds = Sounds(pain1="hover/hovpain1.wav", pain2="hover/hovpain2.wav",
                death1="hover/hovdeth1.wav", death2="hover/hovdeth2.wav",
                sight="hover/hovsght1.wav", search1="hover/hovsrch1.wav",
                search2="hover/hovsrch2.wav")

DAMAGE_YES = damage_t.DAMAGE_YES.value


def hover_sight(self: Any, other: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_VOICE, sounds.sight, 1, ATTN_NORM, 0)


def hover_search(self: Any) -> None:
    if local.random() < 0.5:
        g_main.gi.sound(self, CHAN_VOICE, sounds.search1, 1, ATTN_NORM, 0)
    else:
        g_main.gi.sound(self, CHAN_VOICE, sounds.search2, 1, ATTN_NORM, 0)


def hover_reattack(self: Any) -> None:
    if not self:
        return
    if self.enemy.health > 0:
        if g_ai.visible(self, self.enemy):
            if local.random() <= 0.6:
                self.monsterinfo.currentmove = hover_move_attack1
                return
    self.monsterinfo.currentmove = hover_move_end_attack


def hover_fire_blaster(self: Any) -> None:
    if not self:
        return
    start = np.zeros((3,), dtype=np.float32)
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    end = np.zeros((3,), dtype=np.float32)
    dir = np.zeros((3,), dtype=np.float32)
    if self.s.frame == hover_h.FRAME_attak104:
        effect = EF_HYPERBLASTER
    else:
        effect = 0
    shared_c.AngleVectors(self.s.angles, forward, right, None)
    G_ProjectSource(self.s.origin, flash.monster_flash_offset[MZ2_HOVER_BLASTER_1], forward, right,
                    start)
    end[:] = self.enemy.s.origin
    end[2] += self.enemy.viewheight
    shared.VectorSubtract(end, start, dir)
    monster_fire_blaster(self, start, dir, 1, 1000, MZ2_HOVER_BLASTER_1, effect)


def hover_stand(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = hover_move_stand


def hover_run(self: Any) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = hover_move_stand
    else:
        self.monsterinfo.currentmove = hover_move_run


def hover_walk(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = hover_move_walk


def hover_start_attack(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = hover_move_start_attack


def hover_attack(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = hover_move_attack1


def hover_pain(self: Any, other: Any, kick: float, damage: int) -> None:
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
    if damage <= 25:
        if local.random() < 0.5:
            g_main.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NORM, 0)
            self.monsterinfo.currentmove = hover_move_pain3
        else:
            g_main.gi.sound(self, CHAN_VOICE, sounds.pain2, 1, ATTN_NORM, 0)
            self.monsterinfo.currentmove = hover_move_pain2
    else:
        g_main.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = hover_move_pain1


def hover_deadthink(self: Any) -> None:
    if not self:
        return
    if not self.groundentity and g_main.level.time < self.timestamp:
        self.nextthink = g_main.level.time + FRAMETIME
        return
    BecomeExplosion1(self)


def hover_dead(self: Any) -> None:
    if not self:
        return
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, -8)
    self.movetype = MOVETYPE_TOSS
    self.think = hover_deadthink
    self.nextthink = g_main.level.time + FRAMETIME
    self.timestamp = g_main.level.time + 15
    g_main.gi.linkentity(self)


def hover_die(self: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    # check for gib
    if not self:
        return
    if self.health <= self.gib_health:
        g_main.gi.sound(self, CHAN_VOICE, g_main.gi.soundindex("misc/udeath.wav"), 1, ATTN_NORM, 0)
        for _ in range(0, 2):
            ThrowGib(self, "models/objects/gibs/bone/tris.md2", damage, GIB_ORGANIC)
        for _ in range(0, 2):
            ThrowGib(self, "models/objects/gibs/sm_meat/tris.md2", damage, GIB_ORGANIC)
        ThrowHead(self, "models/objects/gibs/sm_meat/tris.md2", damage, GIB_ORGANIC)
        self.deadflag = DEAD_DEAD
        return
    if self.deadflag == DEAD_DEAD:
        return
    # regular death
    if local.random() < 0.5:
        g_main.gi.sound(self, CHAN_VOICE, sounds.death1, 1, ATTN_NORM, 0)
    else:
        g_main.gi.sound(self, CHAN_VOICE, sounds.death2, 1, ATTN_NORM, 0)
    self.deadflag = DEAD_DEAD
    self.takedamage = DAMAGE_YES
    self.monsterinfo.currentmove = hover_move_death1


def SP_monster_hover(self: Any) -> None:  # noqa: N802
    if not self:
        return
    if g_main.deathmatch.value:
        G_FreeEdict(self)
        return
    sounds.load()
    g_main.gi.soundindex("hover/hovatck1.wav")
    self.s.sound = g_main.gi.soundindex("hover/hovidle1.wav")
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.s.modelindex = g_main.gi.modelindex("models/monsters/hover/tris.md2")
    self.mins[:] = (-24, -24, -24)
    self.maxs[:] = (24, 24, 32)
    self.health = 240
    self.gib_health = -100
    self.mass = 150
    self.pain = hover_pain
    self.die = hover_die
    self.monsterinfo.stand = hover_stand
    self.monsterinfo.walk = hover_walk
    self.monsterinfo.run = hover_run
    self.monsterinfo.attack = hover_start_attack
    self.monsterinfo.sight = hover_sight
    self.monsterinfo.search = hover_search
    g_main.gi.linkentity(self)
    self.monsterinfo.currentmove = hover_move_stand
    self.monsterinfo.scale = hover_h.MODEL_SCALE
    flymonster_start(self)


# the moves

_frame = hover_h
hover_move_stand = Move(_frame.FRAME_stand01, _frame.FRAME_stand30, frames(ai_stand, count=30))
hover_move_stop1 = Move(_frame.FRAME_stop101, _frame.FRAME_stop109, frames(ai_move, count=9))
hover_move_stop2 = Move(_frame.FRAME_stop201, _frame.FRAME_stop208, frames(ai_move, count=8))
hover_move_takeoff = Move(_frame.FRAME_takeof01, _frame.FRAME_takeof30,
                          frames(ai_move, 0, -2, 5, -1, 1, 0, 0, -1, -1, -1, 0, 2, 2, 1, 1, -6, -9,
                                 1, 0, 2, 2, 1, 1, 1, 2, 0, 2, 3, 2, 0))
hover_move_pain3 = Move(_frame.FRAME_pain301, _frame.FRAME_pain309,
                        frames(ai_move, count=9), hover_run)
hover_move_pain2 = Move(_frame.FRAME_pain201, _frame.FRAME_pain212,
                        frames(ai_move, count=12), hover_run)
hover_move_pain1 = Move(_frame.FRAME_pain101, _frame.FRAME_pain128,
                        frames(ai_move, 0, 0, 2, -8, -4, -6, -4, -3, 1, 0, 0, 0, 3, 1, 0, 2, 3, 2,
                               7, 1, 0, 0, 2, 0, 0, 5, 3, 4), hover_run)
hover_move_land = Move(_frame.FRAME_land01, _frame.FRAME_land01, frames(ai_move, 0))
hover_move_forward = Move(_frame.FRAME_forwrd01, _frame.FRAME_forwrd35, frames(ai_move, count=35))
hover_move_walk = Move(_frame.FRAME_forwrd01, _frame.FRAME_forwrd35, frames(ai_walk, *[4] * 35))
hover_move_run = Move(_frame.FRAME_forwrd01, _frame.FRAME_forwrd35, frames(ai_run, *[10] * 35))
hover_move_death1 = Move(_frame.FRAME_death101, _frame.FRAME_death111,
                         frames(ai_move, 0, 0, 0, 0, 0, 0, -10, 3, 5, 4, 7), hover_dead)
hover_move_backward = Move(_frame.FRAME_backwd01, _frame.FRAME_backwd24, frames(ai_move, count=24))
hover_move_start_attack = Move(_frame.FRAME_attak101, _frame.FRAME_attak103,
                               frames(ai_charge, 1, 1, 1), hover_attack)
hover_move_attack1 = Move(_frame.FRAME_attak104, _frame.FRAME_attak106,
                          frames(ai_charge, -10, -10, 0, think={0: hover_fire_blaster,
                                 1: hover_fire_blaster, 2: hover_reattack}))
hover_move_end_attack = Move(_frame.FRAME_attak107, _frame.FRAME_attak108,
                             frames(ai_charge, 1, 1), hover_run)
