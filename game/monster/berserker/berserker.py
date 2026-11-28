"""The berserker (Yamagi's monster/berserker/berserker.c): a melee monster, its
spike and club attacks.

The functions keep their C names: the save games name the callbacks and the
moves, and the spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import Any

import numpy as np

from common.header import shared
from common.shared import rand
from game import g_main, g_misc, g_monster, g_utils, g_weapon
from game.g_ai import ai_charge, ai_move, ai_run, ai_stand, ai_walk
from game.header import local
from game.header.game import SOLID_BBOX, SVF_DEADMONSTER
from game.monster.berserker import berserker_h
from game.monster.frames import Move, frames
from game.monster.sounds import Footsteps, Sounds

sounds = Sounds(pain="berserk/berpain2.wav", die="berserk/berdeth2.wav",
                idle="berserk/beridle1.wav", punch="berserk/attack.wav",
                search="berserk/bersrch1.wav", sight="berserk/sight.wav")
footsteps = Footsteps("berserk/step1.wav", "berserk/step2.wav")


def _sound(self: Any, channel: int, sound: int, attenuation: float = shared.ATTN_NORM) -> None:
    g_main.gi.sound(self, channel, sound, 1, attenuation, 0)


def berserk_footstep(self: Any) -> None:
    footsteps.play(self)


def berserk_sight(self: Any, other: Any) -> None:
    if not self:
        return
    _sound(self, shared.CHAN_VOICE, sounds.sight)


def berserk_search(self: Any) -> None:
    if not self:
        return
    _sound(self, shared.CHAN_VOICE, sounds.search)


def berserk_stand(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = berserk_move_stand


def berserk_fidget(self: Any) -> None:
    if not self or self.enemy or self.monsterinfo.aiflags & local.AI_STAND_GROUND:
        return
    if local.random() > 0.15:
        return
    self.monsterinfo.currentmove = berserk_move_stand_fidget
    _sound(self, shared.CHAN_WEAPON, sounds.idle, shared.ATTN_IDLE)


def berserk_walk(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = berserk_move_walk


def berserk_run(self: Any) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & local.AI_STAND_GROUND:
        self.monsterinfo.currentmove = berserk_move_stand
    else:
        self.monsterinfo.currentmove = berserk_move_run1


def berserk_attack_spike(self: Any) -> None:
    """The faster attack, upwards and backwards."""
    if not self:
        return
    aim = np.array((local.MELEE_DISTANCE, 0, -24), dtype=np.float32)
    g_weapon.fire_hit(self, aim, 15 + rand.randk() % 6, 400)


def berserk_swing(self: Any) -> None:
    if not self:
        return
    _sound(self, shared.CHAN_WEAPON, sounds.punch)


def berserk_attack_club(self: Any) -> None:
    """The slower attack."""
    if not self:
        return
    aim = np.array((local.MELEE_DISTANCE, self.mins[0], -4), dtype=np.float32)
    g_weapon.fire_hit(self, aim, 5 + rand.randk() % 6, 400)


def berserk_strike(self: Any) -> None:
    pass  # the C's FIXME: an impact sound


def berserk_melee(self: Any) -> None:
    if not self:
        return
    if rand.randk() % 2 == 0:
        self.monsterinfo.currentmove = berserk_move_attack_spike
    else:
        self.monsterinfo.currentmove = berserk_move_attack_club


def berserk_pain(self: Any, other: Any, kick: float, damage: int) -> None:
    if not self:
        return
    if self.health < self.max_health / 2:
        self.s.skinnum = 1
    if g_main.level.time < self.pain_debounce_time:
        return
    self.pain_debounce_time = g_main.level.time + 3
    _sound(self, shared.CHAN_VOICE, sounds.pain)
    if g_main.skill.value == local.SKILL_HARDPLUS:
        return  # no pain animations in nightmare
    if damage < 20 or local.random() < 0.5:
        self.monsterinfo.currentmove = berserk_move_pain1
    else:
        self.monsterinfo.currentmove = berserk_move_pain2


def berserk_dead(self: Any) -> None:
    if not self:
        return
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, -8)
    self.movetype = local.MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    self.nextthink = 0
    g_main.gi.linkentity(self)


def berserk_die(self: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    if not self:
        return
    if self.health <= self.gib_health:
        _sound(self, shared.CHAN_VOICE, g_main.gi.soundindex("misc/udeath.wav"))
        for _ in range(2):
            g_misc.throw_gib(self, "models/objects/gibs/bone/tris.md2", damage, local.GIB_ORGANIC)
        for _ in range(4):
            g_misc.throw_gib(self, "models/objects/gibs/sm_meat/tris.md2", damage,
                            local.GIB_ORGANIC)
        g_misc.throw_head(self, "models/objects/gibs/head2/tris.md2", damage, local.GIB_ORGANIC)
        self.deadflag = local.DEAD_DEAD
        return
    if self.deadflag == local.DEAD_DEAD:
        return
    _sound(self, shared.CHAN_VOICE, sounds.die)
    self.deadflag = local.DEAD_DEAD
    self.takedamage = local.damage_t.DAMAGE_YES.value
    if damage >= 50:
        self.monsterinfo.currentmove = berserk_move_death1
    else:
        self.monsterinfo.currentmove = berserk_move_death2


def SP_monster_berserk(self: Any) -> None:  # noqa: N802
    if not self:
        return
    if g_main.deathmatch.value:
        g_utils.free_edict(self)
        return
    footsteps.reset()  # looked up again at the next step, for this level's indexes
    sounds.load()
    self.s.modelindex = g_main.gi.modelindex("models/monsters/berserk/tris.md2")
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, 32)
    self.movetype = local.MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.health = 240
    self.gib_health = -60
    self.mass = 250
    self.pain = berserk_pain
    self.die = berserk_die
    info = self.monsterinfo
    info.stand = berserk_stand
    info.walk = berserk_walk
    info.run = berserk_run
    info.dodge = None
    info.attack = None
    info.melee = berserk_melee
    info.sight = berserk_sight
    info.search = berserk_search
    info.currentmove = berserk_move_stand
    info.scale = berserker_h.MODEL_SCALE
    g_main.gi.linkentity(self)
    g_monster.walkmonster_start(self)


# the moves (berserk_move_walk has a frame more than its range, as the C)

_frame = berserker_h
berserk_move_stand = Move(_frame.FRAME_stand1, _frame.FRAME_stand5,
                          frames(ai_stand, count=5, think={0: berserk_fidget}))
berserk_move_stand_fidget = Move(_frame.FRAME_standb1, _frame.FRAME_standb20,
                                 frames(ai_stand, count=20), berserk_stand)
berserk_move_walk = Move(_frame.FRAME_walkc1, _frame.FRAME_walkc11,
                         frames(ai_walk, 9.1, 6.3, 4.9, 6.7, 6, 8.2, 7.2, 6.1, 4.9, 4.7, 4.7, 4.8,
                                think={3: berserk_footstep, 8: berserk_footstep}))
berserk_move_run1 = Move(_frame.FRAME_run1, _frame.FRAME_run6,
                         frames(ai_run, 21, 11, 21, 25, 18, 19,
                                think={1: berserk_footstep, 4: berserk_footstep}))
berserk_move_attack_spike = Move(_frame.FRAME_att_c1, _frame.FRAME_att_c8,
                                 frames(ai_charge, count=8,
                                        think={2: berserk_swing, 3: berserk_attack_spike}),
                                 berserk_run)
berserk_move_attack_club = Move(_frame.FRAME_att_c9, _frame.FRAME_att_c20,
                                frames(ai_charge, count=12,
                                       think={2: berserk_footstep, 4: berserk_swing,
                                              8: berserk_attack_club}),
                                berserk_run)
berserk_move_attack_strike = Move(_frame.FRAME_att_c21, _frame.FRAME_att_c34,
                                  frames(ai_move, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 9.7, 13.6,
                                         think={2: berserk_footstep, 3: berserk_swing,
                                                7: berserk_strike, 8: berserk_footstep,
                                                13: berserk_footstep}),
                                  berserk_run)
berserk_move_pain1 = Move(_frame.FRAME_painc1, _frame.FRAME_painc4, frames(ai_move, count=4),
                          berserk_run)
berserk_move_pain2 = Move(_frame.FRAME_painb1, _frame.FRAME_painb20, frames(ai_move, count=20),
                          berserk_run)
berserk_move_death1 = Move(_frame.FRAME_death1, _frame.FRAME_death13, frames(ai_move, count=13),
                           berserk_dead)
berserk_move_death2 = Move(_frame.FRAME_deathc1, _frame.FRAME_deathc8, frames(ai_move, count=8),
                           berserk_dead)
