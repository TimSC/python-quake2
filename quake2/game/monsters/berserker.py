"""The berserker (Yamagi's monster/berserker/berserker.c): a melee monster, its
spike and club attacks.

The functions keep their C names: the save games name the callbacks and the
moves, and the spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game import gibs, shots, utils
from quake2.game.damage import GIB_ORGANIC
from quake2.game.edict import (
    DAMAGE_YES,
    DEAD_DEAD,
    MOVETYPE_STEP,
    MOVETYPE_TOSS,
    SOLID_BBOX,
    SVF_DEADMONSTER,
    Edict,
)
from quake2.game.monsters import berserker_frames, common
from quake2.game.monsters.ai import ai_charge, ai_move, ai_run, ai_stand, ai_walk
from quake2.game.monsters.animation import Move, frames
from quake2.game.monsters.info import AI_STAND_GROUND, MELEE_DISTANCE
from quake2.game.monsters.sounds import Footsteps, Sounds
from quake2.game.random_numbers import random
from quake2.game.state import SKILL_HARDPLUS
from quake2.shared.game_api import ATTN_IDLE, ATTN_NORM, CHAN_VOICE, CHAN_WEAPON

if TYPE_CHECKING:
    from quake2.game.main import Game

sounds = Sounds(pain="berserk/berpain2.wav", die="berserk/berdeth2.wav",
                idle="berserk/beridle1.wav", punch="berserk/attack.wav",
                search="berserk/bersrch1.wav", sight="berserk/sight.wav")
footsteps = Footsteps("berserk/step1.wav", "berserk/step2.wav")


def _sound(game: "Game", self: Edict, channel: int, sound: int,
           attenuation: float = ATTN_NORM) -> None:
    game.gi.sound(self, channel, sound, 1, attenuation, 0)


def berserk_footstep(game: "Game", self: Edict) -> None:
    footsteps.play(game, self)


def berserk_sight(game: "Game", self: Edict, other: Edict) -> None:
    if not self:
        return
    _sound(game, self, CHAN_VOICE, sounds.sight)


def berserk_search(game: "Game", self: Edict) -> None:
    if not self:
        return
    _sound(game, self, CHAN_VOICE, sounds.search)


def berserk_stand(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = berserk_move_stand


def berserk_fidget(game: "Game", self: Edict) -> None:
    if not self or self.enemy or self.monsterinfo.aiflags & AI_STAND_GROUND:
        return
    if random(game) > 0.15:
        return
    self.monsterinfo.currentmove = berserk_move_stand_fidget
    _sound(game, self, CHAN_WEAPON, sounds.idle, ATTN_IDLE)


def berserk_walk(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = berserk_move_walk


def berserk_run(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = berserk_move_stand
    else:
        self.monsterinfo.currentmove = berserk_move_run1


def berserk_attack_spike(game: "Game", self: Edict) -> None:
    """The faster attack, upwards and backwards."""
    if not self:
        return
    aim = np.array((MELEE_DISTANCE, 0, -24), dtype=np.float32)
    shots.fire_hit(game, self, aim, 15 + game.random.randk() % 6, 400)


def berserk_swing(game: "Game", self: Edict) -> None:
    if not self:
        return
    _sound(game, self, CHAN_WEAPON, sounds.punch)


def berserk_attack_club(game: "Game", self: Edict) -> None:
    """The slower attack."""
    if not self:
        return
    aim = np.array((MELEE_DISTANCE, self.mins[0], -4), dtype=np.float32)
    shots.fire_hit(game, self, aim, 5 + game.random.randk() % 6, 400)


def berserk_strike(game: "Game", self: Edict) -> None:
    pass  # the C's FIXME: an impact sound


def berserk_melee(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.random.randk() % 2 == 0:
        self.monsterinfo.currentmove = berserk_move_attack_spike
    else:
        self.monsterinfo.currentmove = berserk_move_attack_club


def berserk_pain(game: "Game", self: Edict, other: Edict, kick: float, damage: int) -> None:
    if not self:
        return
    if self.health < self.max_health / 2:
        self.s.skinnum = 1
    if game.level.time < self.pain_debounce_time:
        return
    self.pain_debounce_time = game.level.time + 3
    _sound(game, self, CHAN_VOICE, sounds.pain)
    if game.skill.value == SKILL_HARDPLUS:
        return  # no pain animations in nightmare
    if damage < 20 or random(game) < 0.5:
        self.monsterinfo.currentmove = berserk_move_pain1
    else:
        self.monsterinfo.currentmove = berserk_move_pain2


def berserk_dead(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, -8)
    self.movetype = MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    self.nextthink = 0
    game.gi.linkentity(self)


def berserk_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
                point: Any) -> None:
    if not self:
        return
    if self.health <= self.gib_health:
        _sound(game, self, CHAN_VOICE, game.gi.soundindex("misc/udeath.wav"))
        for _ in range(2):
            gibs.throw_gib(game, self, "models/objects/gibs/bone/tris.md2", damage,
                           GIB_ORGANIC)
        for _ in range(4):
            gibs.throw_gib(game, self, "models/objects/gibs/sm_meat/tris.md2", damage,
                            GIB_ORGANIC)
        gibs.throw_head(game, self, "models/objects/gibs/head2/tris.md2", damage,
                        GIB_ORGANIC)
        self.deadflag = DEAD_DEAD
        return
    if self.deadflag == DEAD_DEAD:
        return
    _sound(game, self, CHAN_VOICE, sounds.die)
    self.deadflag = DEAD_DEAD
    self.takedamage = DAMAGE_YES
    if damage >= 50:
        self.monsterinfo.currentmove = berserk_move_death1
    else:
        self.monsterinfo.currentmove = berserk_move_death2


def spawn_monster_berserk(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.deathmatch.value:
        utils.free_edict(game, self)
        return
    footsteps.reset()  # looked up again at the next step, for this level's indexes
    sounds.load(game)
    self.s.modelindex = game.gi.modelindex("models/monsters/berserk/tris.md2")
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, 32)
    self.movetype = MOVETYPE_STEP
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
    info.scale = berserker_frames.MODEL_SCALE
    game.gi.linkentity(self)
    common.walkmonster_start(game, self)


# the moves (berserk_move_walk has a frame more than its range, as the C)

_frame = berserker_frames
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
