"""The enforcer (Yamagi's monster/infantry/infantry.c): a machinegun and a
punch.

The functions keep their C names: the save games name the callbacks and the
moves, and the spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game.damage import DEFAULT_BULLET_HSPREAD, DEFAULT_BULLET_VSPREAD, GIB_ORGANIC
from quake2.game.edict import (
    DAMAGE_AIM,
    DAMAGE_YES,
    DEAD_DEAD,
    MOVETYPE_STEP,
    MOVETYPE_TOSS,
    SOLID_BBOX,
    SVF_DEADMONSTER,
    Edict,
)
from quake2.game.gibs import throw_gib, throw_head
from quake2.game.monsters import ai, common, infantry_frames
from quake2.game.monsters.ai import ai_charge, ai_move, ai_run, ai_stand, ai_walk
from quake2.game.monsters.animation import Move, frames
from quake2.game.monsters.common import monster_fire_bullet, walkmonster_start
from quake2.game.monsters.info import (
    AI_DUCKED,
    AI_HOLD_FRAME,
    AI_STAND_GROUND,
    MELEE_DISTANCE,
    RANGE_MELEE,
)
from quake2.game.monsters.sounds import Footsteps, Sounds
from quake2.game.random_numbers import random
from quake2.game.shots import fire_hit
from quake2.game.state import FRAMETIME, SKILL_HARDPLUS
from quake2.game.utils import free_edict, project_source
from quake2.shared import vectors
from quake2.shared.game_api import ATTN_IDLE, ATTN_NORM, CHAN_BODY, CHAN_VOICE, CHAN_WEAPON
from quake2.shared.monster_flashes import (
    MONSTER_FLASH_OFFSET,
    MZ2_INFANTRY_MACHINEGUN_1,
    MZ2_INFANTRY_MACHINEGUN_2,
)

if TYPE_CHECKING:
    from quake2.game.main import Game

sounds = Sounds(pain1="infantry/infpain1.wav", pain2="infantry/infpain2.wav",
                die1="infantry/infdeth1.wav", die2="infantry/infdeth2.wav",
                gunshot="infantry/infatck1.wav", weapon_cock="infantry/infatck3.wav",
                punch_swing="infantry/infatck2.wav", punch_hit="infantry/melee2.wav",
                sight="infantry/infsght1.wav", search="infantry/infsrch1.wav",
                idle="infantry/infidle1.wav")
footsteps = Footsteps("infantry/step1.wav", "infantry/step2.wav")

aimangles = [
    [0.0, 5.0, 0.0],
    [10.0, 15.0, 0.0],
    [20.0, 25.0, 0.0],
    [25.0, 35.0, 0.0],
    [30.0, 40.0, 0.0],
    [30.0, 45.0, 0.0],
    [25.0, 50.0, 0.0],
    [20.0, 40.0, 0.0],
    [15.0, 35.0, 0.0],
    [40.0, 35.0, 0.0],
    [70.0, 35.0, 0.0],
    [90.0, 35.0, 0.0],
]


def infantry_footstep(game: "Game", self: Edict) -> None:
    footsteps.play(game, self)


def infantry_stand(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = infantry_move_stand


def infantry_fidget(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = infantry_move_fidget
    game.gi.sound(self, CHAN_VOICE, sounds.idle, 1, ATTN_IDLE, 0)


def infantry_search(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.search, 1, ATTN_NORM, 0)


def infantry_walk(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = infantry_move_walk


def infantry_run(game: "Game", self: Edict) -> None:
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = infantry_move_stand
    else:
        self.monsterinfo.currentmove = infantry_move_run


def infantry_pain(game: "Game", self: Edict, other: Edict, kick: float, damage: int) -> None:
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
    if game.random.randk() % 2 == 0:
        self.monsterinfo.currentmove = infantry_move_pain1
        game.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NORM, 0)
    else:
        self.monsterinfo.currentmove = infantry_move_pain2
        game.gi.sound(self, CHAN_VOICE, sounds.pain2, 1, ATTN_NORM, 0)


def infantry_machine_gun(game: "Game", self: Edict) -> None:
    if not self:
        return
    target = [0.0, 0.0, 0.0]
    forward = [0.0, 0.0, 0.0]
    right = [0.0, 0.0, 0.0]
    vec = [0.0, 0.0, 0.0]
    flash_number = 0
    if self.s.frame == infantry_frames.FRAME_attak111:
        flash_number = MZ2_INFANTRY_MACHINEGUN_1
        vectors.angle_vectors(self.s.angles, forward, right, None)
        start = project_source(self.s.origin, MONSTER_FLASH_OFFSET[flash_number],
                               forward, right)
        if self.enemy:
            vectors.vector_ma(self.enemy.s.origin, -0.2, self.enemy.velocity, target)
            target[2] += self.enemy.viewheight
            vectors.vector_subtract(target, start, forward)
            vectors.vector_normalize(forward)
        else:
            vectors.angle_vectors(self.s.angles, forward, right, None)
    else:
        flash_number = MZ2_INFANTRY_MACHINEGUN_2 + (self.s.frame - infantry_frames.FRAME_death211)
        vectors.angle_vectors(self.s.angles, forward, right, None)
        start = project_source(self.s.origin, MONSTER_FLASH_OFFSET[flash_number],
                               forward, right)
        vectors.vector_subtract(self.s.angles, aimangles[flash_number - MZ2_INFANTRY_MACHINEGUN_2],
                              vec)
        vectors.angle_vectors(vec, forward, None, None)
    monster_fire_bullet(game, self, start, forward, 3, 4, DEFAULT_BULLET_HSPREAD,
                        DEFAULT_BULLET_VSPREAD,
                        flash_number)


def infantry_sight(game: "Game", self: Edict, other: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_BODY, sounds.sight, 1, ATTN_NORM, 0)


def infantry_dead(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, -8)
    self.movetype = MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    game.gi.linkentity(self)
    common.fly_check(game, self)


def infantry_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
                 point: Any) -> None:
    if not self:
        return
    # check for gib
    if self.health <= self.gib_health:
        game.gi.sound(self, CHAN_VOICE, game.gi.soundindex("misc/udeath.wav"), 1,
                      ATTN_NORM, 0)
        for _ in range(2):
            throw_gib(game, self, "models/objects/gibs/bone/tris.md2", damage, GIB_ORGANIC)
        for _ in range(4):
            throw_gib(game, self, "models/objects/gibs/sm_meat/tris.md2", damage, GIB_ORGANIC)
        throw_head(game, self, "models/objects/gibs/head2/tris.md2", damage, GIB_ORGANIC)
        self.deadflag = DEAD_DEAD
        return
    if self.deadflag == DEAD_DEAD:
        return
    # regular death
    self.deadflag = DEAD_DEAD
    self.takedamage = DAMAGE_YES
    self.s.skinnum = 1
    # switch to bloody skin
    n = game.random.randk() % 3
    if n == 0:
        self.monsterinfo.currentmove = infantry_move_death1
        game.gi.sound(self, CHAN_VOICE, sounds.die2, 1, ATTN_NORM, 0)
    elif n == 1:
        self.monsterinfo.currentmove = infantry_move_death2
        game.gi.sound(self, CHAN_VOICE, sounds.die1, 1, ATTN_NORM, 0)
    else:
        self.monsterinfo.currentmove = infantry_move_death3
        game.gi.sound(self, CHAN_VOICE, sounds.die2, 1, ATTN_NORM, 0)


def infantry_duck_down(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_DUCKED:
        return
    self.monsterinfo.aiflags |= AI_DUCKED
    self.maxs[2] -= 32
    self.takedamage = DAMAGE_YES
    self.monsterinfo.pausetime = game.level.time + 1
    game.gi.linkentity(self)


def infantry_duck_hold(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.level.time >= self.monsterinfo.pausetime:
        self.monsterinfo.aiflags &= ~AI_HOLD_FRAME
    else:
        self.monsterinfo.aiflags |= AI_HOLD_FRAME


def infantry_duck_up(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.aiflags &= ~AI_DUCKED
    self.maxs[2] += 32
    self.takedamage = DAMAGE_AIM
    game.gi.linkentity(self)


def infantry_dodge(game: "Game", self: Edict, attacker: Edict, eta: float) -> None:
    if not self or not attacker:
        return
    if random(game) > 0.25:
        return
    if not self.enemy:
        self.enemy = attacker
        ai.found_target(game, self)
    self.monsterinfo.currentmove = infantry_move_duck


def infantry_cock_gun(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_WEAPON, sounds.weapon_cock, 1, ATTN_NORM, 0)
    n = (game.random.randk() & 15) + 3 + 7
    self.monsterinfo.pausetime = game.level.time + n * FRAMETIME


def infantry_fire(game: "Game", self: Edict) -> None:
    if not self:
        return
    infantry_machine_gun(game, self)
    if game.level.time >= self.monsterinfo.pausetime:
        self.monsterinfo.aiflags &= ~AI_HOLD_FRAME
    else:
        self.monsterinfo.aiflags |= AI_HOLD_FRAME


def infantry_swing(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_WEAPON, sounds.punch_swing, 1, ATTN_NORM, 0)


def infantry_smack(game: "Game", self: Edict) -> None:
    aim = np.zeros((3,), dtype=np.float32)
    if not self:
        return
    aim[:] = (MELEE_DISTANCE, 0, 0)
    if fire_hit(game, self, aim, (5 + (game.random.randk() % 5)), 50):
        game.gi.sound(self, CHAN_WEAPON, sounds.punch_hit, 1, ATTN_NORM, 0)


def infantry_attack(game: "Game", self: Edict) -> None:
    if not self:
        return
    if ai.ai_range(self, self.enemy) == RANGE_MELEE:
        self.monsterinfo.currentmove = infantry_move_attack2
    else:
        self.monsterinfo.currentmove = infantry_move_attack1


def spawn_monster_infantry(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.deathmatch.value:
        free_edict(game, self)
        return
    # Force recaching at next footstep to ensure
    # that the sound indices are correct.
    footsteps.reset()
    sounds.load(game)
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.s.modelindex = game.gi.modelindex("models/monsters/infantry/tris.md2")
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, 32)
    self.health = 100
    self.gib_health = -40
    self.mass = 200
    self.pain = infantry_pain
    self.die = infantry_die
    self.monsterinfo.stand = infantry_stand
    self.monsterinfo.walk = infantry_walk
    self.monsterinfo.run = infantry_run
    self.monsterinfo.dodge = infantry_dodge
    self.monsterinfo.attack = infantry_attack
    self.monsterinfo.melee = None
    self.monsterinfo.sight = infantry_sight
    self.monsterinfo.idle = infantry_fidget
    self.monsterinfo.search = infantry_search
    game.gi.linkentity(self)
    self.monsterinfo.currentmove = infantry_move_stand
    self.monsterinfo.scale = infantry_frames.MODEL_SCALE
    walkmonster_start(game, self)


# the moves

_frame = infantry_frames
infantry_move_stand = Move(_frame.FRAME_stand50, _frame.FRAME_stand71, frames(ai_stand, count=22))
infantry_move_fidget = Move(_frame.FRAME_stand01, _frame.FRAME_stand49,
                            frames(ai_stand, 1, 0, 1, 3, 6, 3, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, -1,
                                   0, 0, 1, 0, -2, 1, 1, 1, -1, 0, 0, -1, 0, 0, 0, 0, 0, -1, 0, 0,
                                   1, 0, 0, -1, -1, 0, -3, -2, -3, -3, -2,
                                   think={5: infantry_footstep, 47: infantry_footstep}),
                            infantry_stand)
infantry_move_walk = Move(_frame.FRAME_walk03, _frame.FRAME_walk14,
                          frames(ai_walk, 5, 4, 4, 5, 4, 5, 6, 4, 4, 4, 4, 5,
                                 think={0: infantry_footstep, 6: infantry_footstep}))
infantry_move_run = Move(_frame.FRAME_run01, _frame.FRAME_run08,
                         frames(ai_run, 10, 20, 5, 7, 30, 35, 2, 6, think={1: infantry_footstep,
                                5: infantry_footstep}))
infantry_move_pain1 = Move(_frame.FRAME_pain101, _frame.FRAME_pain110,
                           frames(ai_move, -3, -2, -1, -2, -1, 1, -1, 1, 6, 2,
                                  think={4: infantry_footstep, 9: infantry_footstep}),
                           infantry_run)
infantry_move_pain2 = Move(_frame.FRAME_pain201, _frame.FRAME_pain210,
                           frames(ai_move, -3, -3, 0, -1, -2, 0, 0, 2, 5, 2,
                                  think={4: infantry_footstep, 9: infantry_footstep}),
                           infantry_run)
infantry_move_death1 = Move(_frame.FRAME_death101, _frame.FRAME_death120,
                            frames(ai_move, -4, 0, 0, -1, -4, 0, 0, 0, -1, 3, 1, 1, -2, 2, 2, 9, 9,
                                   5, -3, -3, think={4: infantry_footstep, 8: infantry_footstep}),
                            infantry_dead)
infantry_move_death2 = Move(_frame.FRAME_death201, _frame.FRAME_death225,
                            frames(ai_move, 0, 1, 5, -1, 0, 1, 1, 4, 3, 0, -2, -2, -3, -1, -2, 0,
                                   2, 2, 3, -10, -7, -8, -6, 4, 0, think={5: infantry_footstep,
                                   6: infantry_footstep, 10: infantry_machine_gun,
                                   11: infantry_machine_gun, 12: infantry_machine_gun,
                                   13: infantry_machine_gun, 14: infantry_machine_gun,
                                   15: infantry_machine_gun, 16: infantry_machine_gun,
                                   17: infantry_machine_gun, 18: infantry_machine_gun,
                                   19: infantry_machine_gun, 20: infantry_machine_gun,
                                   21: infantry_machine_gun}), infantry_dead)
infantry_move_death3 = Move(_frame.FRAME_death301, _frame.FRAME_death309,
                            frames(ai_move, 0, 0, 0, -6, -11, -3, -11, 0, 0), infantry_dead)
infantry_move_duck = Move(_frame.FRAME_duck01, _frame.FRAME_duck05,
                          frames(ai_move, -2, -5, 3, 4, 0,
                                 think={0: infantry_duck_down, 1: infantry_duck_hold,
                                        3: infantry_duck_up, 4: infantry_footstep}),
                          infantry_run)
infantry_move_attack1 = Move(_frame.FRAME_attak101, _frame.FRAME_attak115,
                             frames(ai_charge, 4, -1, -1, 0, -1, 1, 1, 2, -2, -3, 1, 5, -1, -2, -3,
                                    think={3: infantry_cock_gun, 10: infantry_fire}), infantry_run)
infantry_move_attack2 = Move(_frame.FRAME_attak201, _frame.FRAME_attak208,
                             frames(ai_charge, 3, 6, 0, 8, 5, 8, 6, 3, think={2: infantry_swing,
                                    3: infantry_footstep, 5: infantry_smack}), infantry_run)
