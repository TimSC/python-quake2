"""The icarus (Yamagi's monster/hover/hover.c): a flying monster with a
blaster.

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
    Edict,
)
from quake2.game.gibs import become_explosion1, throw_gib, throw_head
from quake2.game.monsters import ai, hover_frames
from quake2.game.monsters.ai import ai_charge, ai_move, ai_run, ai_stand, ai_walk
from quake2.game.monsters.animation import Move, frames
from quake2.game.monsters.common import flymonster_start, monster_fire_blaster
from quake2.game.monsters.info import AI_STAND_GROUND
from quake2.game.monsters.sounds import Sounds
from quake2.game.random_numbers import random
from quake2.game.state import FRAMETIME, SKILL_HARDPLUS
from quake2.game.utils import free_edict, project_source
from quake2.shared import vectors
from quake2.shared.effects import EF_HYPERBLASTER
from quake2.shared.game_api import ATTN_NORM, CHAN_VOICE
from quake2.shared.monster_flashes import MONSTER_FLASH_OFFSET, MZ2_HOVER_BLASTER_1

if TYPE_CHECKING:
    from quake2.game.main import Game

sounds = Sounds(pain1="hover/hovpain1.wav", pain2="hover/hovpain2.wav",
                death1="hover/hovdeth1.wav", death2="hover/hovdeth2.wav",
                sight="hover/hovsght1.wav", search1="hover/hovsrch1.wav",
                search2="hover/hovsrch2.wav")


def hover_sight(game: "Game", self: Edict, other: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.sight, 1, ATTN_NORM, 0)


def hover_search(game: "Game", self: Edict) -> None:
    if random(game) < 0.5:
        game.gi.sound(self, CHAN_VOICE, sounds.search1, 1, ATTN_NORM, 0)
    else:
        game.gi.sound(self, CHAN_VOICE, sounds.search2, 1, ATTN_NORM, 0)


def hover_reattack(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.enemy.health > 0:
        if ai.visible(game, self, self.enemy):
            if random(game) <= 0.6:
                self.monsterinfo.currentmove = hover_move_attack1
                return
    self.monsterinfo.currentmove = hover_move_end_attack


def hover_fire_blaster(game: "Game", self: Edict) -> None:
    if not self:
        return
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    end = np.zeros((3,), dtype=np.float32)
    dir = np.zeros((3,), dtype=np.float32)
    if self.s.frame == hover_frames.FRAME_attak104:
        effect = EF_HYPERBLASTER
    else:
        effect = 0
    vectors.angle_vectors(self.s.angles, forward, right, None)
    start = project_source(self.s.origin, MONSTER_FLASH_OFFSET[MZ2_HOVER_BLASTER_1],
                           forward, right)
    end[:] = self.enemy.s.origin
    end[2] += self.enemy.viewheight
    vectors.vector_subtract(end, start, dir)
    monster_fire_blaster(game, self, start, dir, 1, 1000, MZ2_HOVER_BLASTER_1, effect)


def hover_stand(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = hover_move_stand


def hover_run(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = hover_move_stand
    else:
        self.monsterinfo.currentmove = hover_move_run


def hover_walk(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = hover_move_walk


def hover_start_attack(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = hover_move_start_attack


def hover_attack(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = hover_move_attack1


def hover_pain(game: "Game", self: Edict, other: Edict, kick: float, damage: int) -> None:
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
    if damage <= 25:
        if random(game) < 0.5:
            game.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NORM, 0)
            self.monsterinfo.currentmove = hover_move_pain3
        else:
            game.gi.sound(self, CHAN_VOICE, sounds.pain2, 1, ATTN_NORM, 0)
            self.monsterinfo.currentmove = hover_move_pain2
    else:
        game.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = hover_move_pain1


def hover_deadthink(game: "Game", self: Edict) -> None:
    if not self:
        return
    if not self.groundentity and game.level.time < self.timestamp:
        self.nextthink = game.level.time + FRAMETIME
        return
    become_explosion1(game, self)


def hover_dead(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, -8)
    self.movetype = MOVETYPE_TOSS
    self.think = hover_deadthink
    self.nextthink = game.level.time + FRAMETIME
    self.timestamp = game.level.time + 15
    game.gi.linkentity(self)


def hover_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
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
    if random(game) < 0.5:
        game.gi.sound(self, CHAN_VOICE, sounds.death1, 1, ATTN_NORM, 0)
    else:
        game.gi.sound(self, CHAN_VOICE, sounds.death2, 1, ATTN_NORM, 0)
    self.deadflag = DEAD_DEAD
    self.takedamage = DAMAGE_YES
    self.monsterinfo.currentmove = hover_move_death1


def spawn_monster_hover(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.deathmatch.value:
        free_edict(game, self)
        return
    sounds.load(game)
    game.gi.soundindex("hover/hovatck1.wav")
    self.s.sound = game.gi.soundindex("hover/hovidle1.wav")
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.s.modelindex = game.gi.modelindex("models/monsters/hover/tris.md2")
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
    game.gi.linkentity(self)
    self.monsterinfo.currentmove = hover_move_stand
    self.monsterinfo.scale = hover_frames.MODEL_SCALE
    flymonster_start(game, self)


# the moves

_frame = hover_frames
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
