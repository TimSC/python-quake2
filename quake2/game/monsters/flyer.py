"""The flyer (Yamagi's monster/flyer/flyer.c): a small flying monster with
blasters and blades.

The functions keep their C names: the save games name the callbacks and the
moves, and the spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game.edict import MOVETYPE_STEP, SOLID_BBOX, Edict
from quake2.game.gibs import become_explosion1
from quake2.game.monsters import ai, flyer_frames
from quake2.game.monsters.ai import ai_charge, ai_move, ai_run, ai_stand, ai_walk
from quake2.game.monsters.animation import Move, frames
from quake2.game.monsters.common import flymonster_start, monster_fire_blaster
from quake2.game.monsters.info import AI_STAND_GROUND, MELEE_DISTANCE, RANGE_MELEE
from quake2.game.monsters.sounds import Sounds
from quake2.game.random_numbers import random
from quake2.game.shots import fire_hit
from quake2.game.state import SKILL_HARDPLUS
from quake2.game.utils import free_edict, project_source
from quake2.shared import text, vectors
from quake2.shared.effects import EF_HYPERBLASTER
from quake2.shared.game_api import ATTN_IDLE, ATTN_NORM, CHAN_VOICE, CHAN_WEAPON
from quake2.shared.monster_flashes import (
    MONSTER_FLASH_OFFSET,
    MZ2_FLYER_BLASTER_1,
    MZ2_FLYER_BLASTER_2,
)

if TYPE_CHECKING:
    from quake2.game.main import Game

sounds = Sounds(sight="flyer/flysght1.wav", idle="flyer/flysrch1.wav", pain1="flyer/flypain1.wav",
                pain2="flyer/flypain2.wav", slash="flyer/flyatck2.wav",
                sproing="flyer/flyatck1.wav", die="flyer/flydeth1.wav")

# the move after the pop-up (the C's static, shared by every flyer: only run is set)
ACTION_NOTHING = 0
ACTION_ATTACK1 = 1
ACTION_ATTACK2 = 2
ACTION_RUN = 3
ACTION_WALK = 4


@dataclass(slots=True)
class Flyers:
    next_move: int = ACTION_NOTHING


flyers = Flyers()


def flyer_sight(game: "Game", self: Edict, other: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.sight, 1, ATTN_NORM, 0)


def flyer_idle(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.idle, 1, ATTN_IDLE, 0)


def flyer_pop_blades(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.sproing, 1, ATTN_NORM, 0)


def flyer_run(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = flyer_move_stand
    else:
        self.monsterinfo.currentmove = flyer_move_run


def flyer_walk(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = flyer_move_walk


def flyer_stand(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = flyer_move_stand


def flyer_stop(self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = flyer_move_stop


def flyer_start(self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = flyer_move_start


def flyer_fire(game: "Game", self: Edict, flash_number: Any) -> None:
    if not self or not self.enemy:
        return
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    end = np.zeros((3,), dtype=np.float32)
    dir = np.zeros((3,), dtype=np.float32)
    if self.s.frame in (flyer_frames.FRAME_attak204, flyer_frames.FRAME_attak207,
                        flyer_frames.FRAME_attak210):
        effect = EF_HYPERBLASTER
    else:
        effect = 0
    vectors.angle_vectors(self.s.angles, forward, right, None)
    start = project_source(self.s.origin, MONSTER_FLASH_OFFSET[flash_number], forward, right)
    end[:] = self.enemy.s.origin
    end[2] += self.enemy.viewheight
    vectors.vector_subtract(end, start, dir)
    monster_fire_blaster(game, self, start, dir, 1, 1000, flash_number, effect)


def flyer_fireleft(game: "Game", self: Edict) -> None:
    if not self:
        return
    flyer_fire(game, self, MZ2_FLYER_BLASTER_1)


def flyer_fireright(game: "Game", self: Edict) -> None:
    if not self:
        return
    flyer_fire(game, self, MZ2_FLYER_BLASTER_2)


def flyer_slash_left(game: "Game", self: Edict) -> None:
    if not self:
        return
    aim = np.zeros((3,), dtype=np.float32)
    aim[:] = (MELEE_DISTANCE, self.mins[0], 0)
    fire_hit(game, self, aim, 5, 0)
    game.gi.sound(self, CHAN_WEAPON, sounds.slash, 1, ATTN_NORM, 0)


def flyer_slash_right(game: "Game", self: Edict) -> None:
    if not self:
        return
    aim = np.zeros((3,), dtype=np.float32)
    aim[:] = (MELEE_DISTANCE, self.maxs[0], 0)
    fire_hit(game, self, aim, 5, 0)
    game.gi.sound(self, CHAN_WEAPON, sounds.slash, 1, ATTN_NORM, 0)


def flyer_loop_melee(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = flyer_move_loop_melee


def flyer_attack(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = flyer_move_attack2


def flyer_setstart(self: Edict) -> None:
    if not self:
        return
    flyers.next_move = ACTION_RUN
    self.monsterinfo.currentmove = flyer_move_start


def flyer_nextmove(game: "Game", self: Edict) -> None:
    if not self:
        return
    if flyers.next_move == ACTION_ATTACK1:
        self.monsterinfo.currentmove = flyer_move_start_melee
    elif flyers.next_move == ACTION_ATTACK2:
        self.monsterinfo.currentmove = flyer_move_attack2
    elif flyers.next_move == ACTION_RUN:
        self.monsterinfo.currentmove = flyer_move_run


def flyer_melee(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = flyer_move_start_melee


def flyer_check_melee(game: "Game", self: Edict) -> None:
    if not self:
        return
    if ai.ai_range(self, self.enemy) == RANGE_MELEE:
        if random(game) <= 0.8:
            self.monsterinfo.currentmove = flyer_move_loop_melee
        else:
            self.monsterinfo.currentmove = flyer_move_end_melee
    else:
        self.monsterinfo.currentmove = flyer_move_end_melee


def flyer_pain(game: "Game", self: Edict, other: Edict, kick: float, damage: int) -> None:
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
    n = game.random.randk() % 3
    if n == 0:
        game.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = flyer_move_pain1
    elif n == 1:
        game.gi.sound(self, CHAN_VOICE, sounds.pain2, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = flyer_move_pain2
    else:
        game.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = flyer_move_pain3


def flyer_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
              point: Any) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.die, 1, ATTN_NORM, 0)
    become_explosion1(game, self)


def spawn_monster_flyer(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.deathmatch.value:
        free_edict(game, self)
        return
    # fix a map bug in jail5.bsp
    if text.caseless_equal(game.level.mapname, "jail5") and (self.s.origin[2] == -104):
        self.targetname = self.target
        self.target = None
    sounds.load(game)
    game.gi.soundindex("flyer/flyatck3.wav")
    self.s.modelindex = game.gi.modelindex("models/monsters/flyer/tris.md2")
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, 32)
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.s.sound = game.gi.soundindex("flyer/flyidle1.wav")
    self.health = 50
    self.mass = 50
    self.pain = flyer_pain
    self.die = flyer_die
    self.monsterinfo.stand = flyer_stand
    self.monsterinfo.walk = flyer_walk
    self.monsterinfo.run = flyer_run
    self.monsterinfo.attack = flyer_attack
    self.monsterinfo.melee = flyer_melee
    self.monsterinfo.sight = flyer_sight
    self.monsterinfo.idle = flyer_idle
    game.gi.linkentity(self)
    self.monsterinfo.currentmove = flyer_move_stand
    self.monsterinfo.scale = flyer_frames.MODEL_SCALE
    flymonster_start(game, self)


# the moves

_frame = flyer_frames
flyer_move_stand = Move(_frame.FRAME_stand01, _frame.FRAME_stand45, frames(ai_stand, count=45))
flyer_move_walk = Move(_frame.FRAME_stand01, _frame.FRAME_stand45, frames(ai_walk, *[5] * 45))
flyer_move_run = Move(_frame.FRAME_stand01, _frame.FRAME_stand45, frames(ai_run, *[10] * 45))
flyer_move_start = Move(_frame.FRAME_start01, _frame.FRAME_start06,
                        frames(ai_move, count=6, think={5: flyer_nextmove}))
flyer_move_stop = Move(_frame.FRAME_stop01, _frame.FRAME_stop07,
                       frames(ai_move, count=7, think={6: flyer_nextmove}))
flyer_move_rollright = Move(_frame.FRAME_rollr01, _frame.FRAME_rollr09, frames(ai_move, count=9))
flyer_move_rollleft = Move(_frame.FRAME_rollf01, _frame.FRAME_rollf09, frames(ai_move, count=9))
flyer_move_pain3 = Move(_frame.FRAME_pain301, _frame.FRAME_pain304,
                        frames(ai_move, count=4), flyer_run)
flyer_move_pain2 = Move(_frame.FRAME_pain201, _frame.FRAME_pain204,
                        frames(ai_move, count=4), flyer_run)
flyer_move_pain1 = Move(_frame.FRAME_pain101, _frame.FRAME_pain109,
                        frames(ai_move, count=9), flyer_run)
flyer_move_defense = Move(_frame.FRAME_defens01, _frame.FRAME_defens06, frames(ai_move, count=6))
flyer_move_bankright = Move(_frame.FRAME_bankr01, _frame.FRAME_bankr07, frames(ai_move, count=7))
flyer_move_bankleft = Move(_frame.FRAME_bankl01, _frame.FRAME_bankl07, frames(ai_move, count=7))
flyer_move_attack2 = Move(_frame.FRAME_attak201, _frame.FRAME_attak217,
                          frames(ai_charge, 0, 0, 0, -10, -10, -10, -10, -10, -10, -10, -10,
                                 count=17, think={3: flyer_fireleft, 4: flyer_fireright,
                                 5: flyer_fireleft, 6: flyer_fireright, 7: flyer_fireleft,
                                 8: flyer_fireright, 9: flyer_fireleft, 10: flyer_fireright}),
                          flyer_run)
flyer_move_start_melee = Move(_frame.FRAME_attak101, _frame.FRAME_attak106,
                              frames(ai_charge, count=6, think={0: flyer_pop_blades}),
                              flyer_loop_melee)
flyer_move_end_melee = Move(_frame.FRAME_attak119, _frame.FRAME_attak121,
                            frames(ai_charge, count=3), flyer_run)
flyer_move_loop_melee = Move(_frame.FRAME_attak107, _frame.FRAME_attak118,
                             frames(ai_charge, count=12, think={2: flyer_slash_left,
                                    7: flyer_slash_right}), flyer_check_melee)
