"""The barracuda shark (Yamagi's monster/flipper/flipper.c): a swimming
monster with a bite.

The functions keep their C names: the save games name the callbacks and the
moves, and the spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np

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
from quake2.game.gibs import throw_gib, throw_head
from quake2.game.monsters import flipper_frames
from quake2.game.monsters.ai import ai_charge, ai_move, ai_run, ai_stand, ai_walk
from quake2.game.monsters.animation import Move, frames
from quake2.game.monsters.common import swimmonster_start
from quake2.game.monsters.info import MELEE_DISTANCE
from quake2.game.monsters.sounds import Sounds
from quake2.game.shots import fire_hit
from quake2.game.state import SKILL_HARDPLUS
from quake2.game.utils import free_edict
from quake2.shared.game_api import ATTN_IDLE, ATTN_NORM, CHAN_VOICE, CHAN_WEAPON

if TYPE_CHECKING:
    from quake2.game.main import Game

sounds = Sounds(pain1="flipper/flppain1.wav", pain2="flipper/flppain2.wav",
                death="flipper/flpdeth1.wav", chomp="flipper/flpatck1.wav",
                attack="flipper/flpatck2.wav", idle="flipper/flpidle1.wav",
                search="flipper/flpsrch1.wav", sight="flipper/flpsght1.wav")

FLIPPER_RUN_SPEED = 24


def flipper_idle(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.idle, 1, ATTN_IDLE, 0)


def flipper_stand(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = flipper_move_stand


def flipper_run_loop(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = flipper_move_run_loop


def flipper_run(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = flipper_move_run_start


def flipper_search(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.search, 1, ATTN_NORM, 0)


def flipper_walk(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = flipper_move_walk


def flipper_start_run(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = flipper_move_start_run


def flipper_bite(game: "Game", self: Edict) -> None:
    if not self:
        return
    aim = np.zeros((3,), dtype=np.float32)
    aim[:] = (MELEE_DISTANCE, 0, 0)
    fire_hit(game, self, aim, 5, 0)


def flipper_preattack(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_WEAPON, sounds.chomp, 1, ATTN_NORM, 0)


def flipper_melee(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = flipper_move_attack


def flipper_pain(game: "Game", self: Edict, other: Edict, kick: float, damage: int) -> None:
    if not self:
        return
    if self.health < (self.max_health / 2):
        self.s.skinnum = 1
    if game.level.time < self.pain_debounce_time:
        return
    self.pain_debounce_time = game.level.time + 3
    if game.skill.value == SKILL_HARDPLUS:
        return
        # no pain anims in nightmare
    n = (game.random.randk() + 1) % 2
    if n == 0:
        game.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = flipper_move_pain1
    else:
        game.gi.sound(self, CHAN_VOICE, sounds.pain2, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = flipper_move_pain2


def flipper_dead(game: "Game", self: Edict) -> None:
    p = np.zeros((3,), dtype=np.float32)
    if not self:
        return
    # original dead bbox was wrong - and make sure the bbox adjustment stays in solidity
    p[0] = self.s.origin[0]
    p[1] = self.s.origin[1]
    p[2] = self.s.origin[2] - 8
    tr = game.gi.trace(self.s.origin, self.mins, self.maxs, p, self, self.clipmask)
    self.mins[2] = tr.endpos[2] - self.s.origin[2]
    self.movetype = MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    self.nextthink = 0
    game.gi.linkentity(self)


def flipper_sight(game: "Game", self: Edict, other: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.sight, 1, ATTN_NORM, 0)


def flipper_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
                point: Any) -> None:
    # check for gib
    if not self:
        return
    if self.health <= self.gib_health:
        game.gi.sound(self, CHAN_VOICE, game.gi.soundindex("misc/udeath.wav"), 1,
                      ATTN_NORM, 0)
        for _ in range(0, 2):
            throw_gib(game, self, "models/objects/gibs/bone/tris.md2", damage, GIB_ORGANIC)
        for _ in range(0, 2):
            throw_gib(game, self, "models/objects/gibs/sm_meat/tris.md2", damage, GIB_ORGANIC)
        throw_head(game, self, "models/objects/gibs/sm_meat/tris.md2", damage, GIB_ORGANIC)
        self.deadflag = DEAD_DEAD
        return
    if self.deadflag == DEAD_DEAD:
        return
    # regular death
    game.gi.sound(self, CHAN_VOICE, sounds.death, 1, ATTN_NORM, 0)
    self.deadflag = DEAD_DEAD
    self.takedamage = DAMAGE_YES
    self.monsterinfo.currentmove = flipper_move_death


def spawn_monster_flipper(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.deathmatch.value:
        free_edict(game, self)
        return
    sounds.load(game)
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.s.modelindex = game.gi.modelindex("models/monsters/flipper/tris.md2")
    self.mins[:] = (-16, -16, 0)
    self.maxs[:] = (16, 16, 32)
    self.health = 50
    self.gib_health = -30
    self.mass = 100
    self.pain = flipper_pain
    self.die = flipper_die
    self.monsterinfo.stand = flipper_stand
    self.monsterinfo.walk = flipper_walk
    self.monsterinfo.run = flipper_start_run
    self.monsterinfo.melee = flipper_melee
    self.monsterinfo.sight = flipper_sight
    self.monsterinfo.idle = flipper_idle
    self.monsterinfo.search = flipper_search
    game.gi.linkentity(self)
    self.monsterinfo.currentmove = flipper_move_stand
    self.monsterinfo.scale = flipper_frames.MODEL_SCALE
    swimmonster_start(game, self)


# the moves

_frame = flipper_frames
flipper_move_stand = Move(_frame.FRAME_flphor01, _frame.FRAME_flphor01, frames(ai_stand, 0))
flipper_move_run_loop = Move(_frame.FRAME_flpver06, _frame.FRAME_flpver29,
                             frames(ai_run, *[FLIPPER_RUN_SPEED] * 24))
flipper_move_run_start = Move(_frame.FRAME_flpver01, _frame.FRAME_flpver06,
                              frames(ai_run, *[8] * 6), flipper_run_loop)
flipper_move_walk = Move(_frame.FRAME_flphor01, _frame.FRAME_flphor24, frames(ai_walk, *[4] * 24))
flipper_move_start_run = Move(_frame.FRAME_flphor01, _frame.FRAME_flphor05,
                              frames(ai_run, *[8] * 5, think={4: flipper_run}))
flipper_move_pain2 = Move(_frame.FRAME_flppn101, _frame.FRAME_flppn105,
                          frames(ai_move, count=5), flipper_run)
flipper_move_pain1 = Move(_frame.FRAME_flppn201, _frame.FRAME_flppn205,
                          frames(ai_move, count=5), flipper_run)
flipper_move_attack = Move(_frame.FRAME_flpbit01, _frame.FRAME_flpbit20,
                           frames(ai_charge, count=20, think={0: flipper_preattack,
                                  13: flipper_bite, 18: flipper_bite}), flipper_run)
flipper_move_death = Move(_frame.FRAME_flpdth01, _frame.FRAME_flpdth56,
                          frames(ai_move, count=56), flipper_dead)
