"""The parasite (Yamagi's monster/parasite/parasite.c): it drains its enemy
through its proboscis.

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
    MASK_SHOT,
    multicast_t,
    temp_event_t,
)
from common.shared import shared as shared_c
from common.shared.shared import vec3_origin
from game import g_main
from game.g_ai import ai_charge, ai_move, ai_run, ai_stand, ai_walk
from game.g_combat import T_Damage
from game.g_misc import ThrowGib, ThrowHead
from game.g_monster import walkmonster_start
from game.g_utils import G_FreeEdict, G_ProjectSource, vectoangles
from game.header import local
from game.header.game import SOLID_BBOX, SVF_DEADMONSTER
from game.header.local import (
    AI_STAND_GROUND,
    DAMAGE_NO_KNOCKBACK,
    DEAD_DEAD,
    GIB_ORGANIC,
    MOD_UNKNOWN,
    MOVETYPE_STEP,
    MOVETYPE_TOSS,
    damage_t,
    svc_temp_entity,
)
from game.monster.frames import Move, frames
from game.monster.parasite import parasite_h
from game.monster.sounds import Sounds

sounds = Sounds(pain1="parasite/parpain1.wav", pain2="parasite/parpain2.wav",
                die="parasite/pardeth1.wav", launch="parasite/paratck1.wav",
                impact="parasite/paratck2.wav", suck="parasite/paratck3.wav",
                reelin="parasite/paratck4.wav", sight="parasite/parsght1.wav",
                tap="parasite/paridle1.wav", scratch="parasite/paridle2.wav",
                search="parasite/parsrch1.wav")

DAMAGE_YES = damage_t.DAMAGE_YES.value
MULTICAST_PVS = multicast_t.MULTICAST_PVS.value
TE_PARASITE_ATTACK = temp_event_t.TE_PARASITE_ATTACK.value


def parasite_launch(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_WEAPON, sounds.launch, 1, ATTN_NORM, 0)


def parasite_reel_in(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_WEAPON, sounds.reelin, 1, ATTN_NORM, 0)


def parasite_sight(self: Any, other: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_VOICE, sounds.sight, 1, ATTN_NORM, 0)


def parasite_tap(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, shared.CHAN_BODY, sounds.tap, 1, ATTN_IDLE, 0)


def parasite_footstep(self: Any) -> None:
    if g_main.g_monsterfootsteps.value:
        parasite_tap(self)


def parasite_scratch(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, shared.CHAN_BODY, sounds.scratch, 1, ATTN_IDLE, 0)


def parasite_search(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_VOICE, sounds.search, 1, ATTN_NORM, 0)


def parasite_end_fidget(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = parasite_move_end_fidget


def parasite_do_fidget(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = parasite_move_fidget


def parasite_refidget(self: Any) -> None:
    if not self:
        return
    if local.random() <= 0.8:
        self.monsterinfo.currentmove = parasite_move_fidget
    else:
        self.monsterinfo.currentmove = parasite_move_end_fidget


def parasite_idle(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = parasite_move_start_fidget


def parasite_stand(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = parasite_move_stand


def parasite_start_run(self: Any) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = parasite_move_stand
    else:
        self.monsterinfo.currentmove = parasite_move_start_run


def parasite_run(self: Any) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = parasite_move_stand
    else:
        self.monsterinfo.currentmove = parasite_move_run


def parasite_start_walk(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = parasite_move_start_walk


def parasite_walk(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = parasite_move_walk


def parasite_pain(self: Any, other: Any, kick: float, damage: int) -> None:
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
    if local.random() < 0.5:
        g_main.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NORM, 0)
    else:
        g_main.gi.sound(self, CHAN_VOICE, sounds.pain2, 1, ATTN_NORM, 0)
    self.monsterinfo.currentmove = parasite_move_pain1


def parasite_drain_attack_ok(start: Any, end: Any) -> bool:
    dir = np.zeros((3,), dtype=np.float32)
    angles = np.zeros((3,), dtype=np.float32)
    # check for max distance
    shared.VectorSubtract(start, end, dir)
    if shared_c.VectorLength(dir) > 256:
        return False
    # check for min/max pitch
    vectoangles(dir, angles)
    if angles[0] < -180:
        angles[0] += 360
    if abs(angles[0]) > 30:
        return False
    return True


def parasite_drain_attack(self: Any) -> None:
    if not self:
        return
    offset = np.zeros((3,), dtype=np.float32)
    start = np.zeros((3,), dtype=np.float32)
    f = np.zeros((3,), dtype=np.float32)
    r = np.zeros((3,), dtype=np.float32)
    end = np.zeros((3,), dtype=np.float32)
    dir = np.zeros((3,), dtype=np.float32)
    shared_c.AngleVectors(self.s.angles, f, r, None)
    offset[:] = (24, 0, 6)
    G_ProjectSource(self.s.origin, offset, f, r, start)
    end[:] = self.enemy.s.origin
    if not parasite_drain_attack_ok(start, end):
        end[2] = self.enemy.s.origin[2] + self.enemy.maxs[2] - 8
        if not parasite_drain_attack_ok(start, end):
            end[2] = self.enemy.s.origin[2] + self.enemy.mins[2] + 8
            if not parasite_drain_attack_ok(start, end):
                return
    end[:] = self.enemy.s.origin
    tr = g_main.gi.trace(start, None, None, end, self, MASK_SHOT)
    if tr.ent != self.enemy:
        return
    if self.s.frame == parasite_h.FRAME_drain03:
        damage = 5
        g_main.gi.sound(self.enemy, CHAN_AUTO, sounds.impact, 1, ATTN_NORM, 0)
    else:
        if self.s.frame == parasite_h.FRAME_drain04:
            g_main.gi.sound(self, CHAN_WEAPON, sounds.suck, 1, ATTN_NORM, 0)
        damage = 2
    g_main.gi.WriteByte(svc_temp_entity)
    g_main.gi.WriteByte(TE_PARASITE_ATTACK)
    g_main.gi.WriteShort(g_main.g_edicts.index(self))
    g_main.gi.WritePosition(start)
    g_main.gi.WritePosition(end)
    g_main.gi.multicast(self.s.origin, MULTICAST_PVS)
    shared.VectorSubtract(start, end, dir)
    T_Damage(self.enemy, self, self, dir, self.enemy.s.origin, vec3_origin, damage, 0,
             DAMAGE_NO_KNOCKBACK, MOD_UNKNOWN)


def parasite_attack(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = parasite_move_drain


def parasite_dead(self: Any) -> None:
    if not self:
        return
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, -8)
    self.movetype = MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    self.nextthink = 0
    g_main.gi.linkentity(self)


def parasite_die(self: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    # check for gib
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
    self.monsterinfo.currentmove = parasite_move_death


def SP_monster_parasite(self: Any) -> None:  # noqa: N802
    if not self:
        return
    if g_main.deathmatch.value:
        G_FreeEdict(self)
        return
    sounds.load()
    self.s.modelindex = g_main.gi.modelindex("models/monsters/parasite/tris.md2")
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, 24)
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.health = 175
    self.gib_health = -50
    self.mass = 250
    self.viewheight = 16
    self.pain = parasite_pain
    self.die = parasite_die
    self.monsterinfo.stand = parasite_stand
    self.monsterinfo.walk = parasite_start_walk
    self.monsterinfo.run = parasite_start_run
    self.monsterinfo.attack = parasite_attack
    self.monsterinfo.sight = parasite_sight
    self.monsterinfo.idle = parasite_idle
    self.monsterinfo.search = parasite_search
    g_main.gi.linkentity(self)
    self.monsterinfo.currentmove = parasite_move_stand
    self.monsterinfo.scale = parasite_h.MODEL_SCALE
    walkmonster_start(self)


# the moves

_frame = parasite_h
parasite_move_start_fidget = Move(_frame.FRAME_stand18, _frame.FRAME_stand21,
                                  frames(ai_stand, count=4), parasite_do_fidget)
parasite_move_fidget = Move(_frame.FRAME_stand22, _frame.FRAME_stand27,
                            frames(ai_stand, count=6, think={0: parasite_scratch,
                                   3: parasite_scratch}), parasite_refidget)
parasite_move_end_fidget = Move(_frame.FRAME_stand28, _frame.FRAME_stand35,
                                frames(ai_stand, count=8, think={0: parasite_scratch}),
                                parasite_stand)
parasite_move_stand = Move(_frame.FRAME_stand01, _frame.FRAME_stand17,
                           frames(ai_stand, count=17, think={2: parasite_tap, 4: parasite_tap,
                                  8: parasite_tap, 10: parasite_tap, 14: parasite_tap,
                                  16: parasite_tap}), parasite_stand)
parasite_move_run = Move(_frame.FRAME_run03, _frame.FRAME_run09,
                         frames(ai_run, 30, 30, 22, 19, 24, 28, 25, think={2: parasite_footstep,
                                3: parasite_footstep, 5: parasite_footstep}))
parasite_move_start_run = Move(_frame.FRAME_run01, _frame.FRAME_run02,
                               frames(ai_run, 0, 30), parasite_run)
parasite_move_stop_run = Move(_frame.FRAME_run10, _frame.FRAME_run15,
                              frames(ai_run, 20, 20, 12, 10, 0, 0, think={2: parasite_footstep}))
parasite_move_walk = Move(_frame.FRAME_run03, _frame.FRAME_run09,
                          frames(ai_walk, 30, 30, 22, 19, 24, 28, 25, think={2: parasite_footstep,
                                 4: parasite_footstep, 5: parasite_footstep}), parasite_walk)
parasite_move_start_walk = Move(_frame.FRAME_run01, _frame.FRAME_run02,
                                frames(ai_walk, 0, 30, think={1: parasite_walk}))
parasite_move_stop_walk = Move(_frame.FRAME_run10, _frame.FRAME_run15,
                               frames(ai_walk, 20, 20, 12, 10, 0, 0, think={2: parasite_footstep}))
parasite_move_pain1 = Move(_frame.FRAME_pain101, _frame.FRAME_pain111,
                           frames(ai_move, 0, 0, 0, 0, 0, 0, 6, 16, -6, -7, 0), parasite_start_run)
parasite_move_drain = Move(_frame.FRAME_drain01, _frame.FRAME_drain18,
                           frames(ai_charge, 0, 0, 15, 0, 0, 0, 0, -2, -2, -3, -2, 0, -1, 0, -2,
                                  -2, -3, 0, think={0: parasite_launch, 2: parasite_drain_attack,
                                  3: parasite_drain_attack, 4: parasite_drain_attack,
                                  5: parasite_drain_attack, 6: parasite_drain_attack,
                                  7: parasite_drain_attack, 8: parasite_drain_attack,
                                  9: parasite_drain_attack, 10: parasite_drain_attack,
                                  11: parasite_drain_attack, 12: parasite_drain_attack,
                                  13: parasite_reel_in}), parasite_start_run)
parasite_move_break = Move(_frame.FRAME_break01, _frame.FRAME_break32,
                           frames(ai_charge, 0, -3, 1, 2, -3, 1, 1, 3, 0, -18, 3, 9, 6, 0, -18, 0,
                                  8, 9, 0, -18, 0, 0, 0, 0, 0, 0, 0, 4, 11, -2, -5, 1),
                           parasite_start_run)
parasite_move_death = Move(_frame.FRAME_death101, _frame.FRAME_death107,
                           frames(ai_move, count=7), parasite_dead)
