"""The gladiator (Yamagi's monster/gladiator/gladiator.c): a railgun and a
cleaver.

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
from quake2.game.monsters import gladiator_frames
from quake2.game.monsters.ai import ai_charge, ai_move, ai_run, ai_stand, ai_walk
from quake2.game.monsters.animation import Move, frames
from quake2.game.monsters.common import monster_fire_railgun, walkmonster_start
from quake2.game.monsters.info import AI_STAND_GROUND, MELEE_DISTANCE
from quake2.game.monsters.sounds import Footsteps, Sounds
from quake2.game.random_numbers import random
from quake2.game.shots import fire_hit
from quake2.game.state import SKILL_HARDPLUS
from quake2.game.utils import free_edict, project_source
from quake2.shared import vectors
from quake2.shared.game_api import ATTN_IDLE, ATTN_NORM, CHAN_AUTO, CHAN_VOICE, CHAN_WEAPON
from quake2.shared.monster_flashes import MONSTER_FLASH_OFFSET, MZ2_GLADIATOR_RAILGUN_1

if TYPE_CHECKING:
    from quake2.game.main import Game

sounds = Sounds(pain1="gladiator/pain.wav", pain2="gladiator/gldpain2.wav",
                die="gladiator/glddeth2.wav", gun="gladiator/railgun.wav",
                cleaver_swing="gladiator/melee1.wav", cleaver_hit="gladiator/melee2.wav",
                cleaver_miss="gladiator/melee3.wav", idle="gladiator/gldidle1.wav",
                search="gladiator/gldsrch1.wav", sight="gladiator/sight.wav")
footsteps = Footsteps("gladiator/step1.wav", "gladiator/step2.wav")


def gladiator_footstep(game: "Game", self: Edict) -> None:
    footsteps.play(game, self)


def gladiator_idle(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.idle, 1, ATTN_IDLE, 0)


def gladiator_sight(game: "Game", self: Edict, other: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.sight, 1, ATTN_NORM, 0)


def gladiator_search(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.search, 1, ATTN_NORM, 0)


def gladiator_cleaver_swing(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_WEAPON, sounds.cleaver_swing, 1, ATTN_NORM, 0)


def gladiator_stand(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = gladiator_move_stand


def gladiator_walk(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = gladiator_move_walk


def gladiator_run(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = gladiator_move_stand
    else:
        self.monsterinfo.currentmove = gladiator_move_run


def gladiator_melee_hit(game: "Game", self: Edict) -> None:
    aim = np.zeros((3,), dtype=np.float32)
    if not self:
        return
    aim[:] = (MELEE_DISTANCE, self.mins[0], -4)
    if fire_hit(game, self, aim, (20 + (game.random.randk() % 5)), 300):
        game.gi.sound(self, CHAN_AUTO, sounds.cleaver_hit, 1, ATTN_NORM, 0)
    else:
        game.gi.sound(self, CHAN_AUTO, sounds.cleaver_miss, 1, ATTN_NORM, 0)


def gladiator_melee(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = gladiator_move_attack_melee


def gladiator_gun(game: "Game", self: Edict) -> None:
    if not self:
        return
    dir = np.zeros((3,), dtype=np.float32)
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    vectors.angle_vectors(self.s.angles, forward, right, None)
    start = project_source(self.s.origin, MONSTER_FLASH_OFFSET[MZ2_GLADIATOR_RAILGUN_1],
                           forward, right)
    # calc direction to where we targted
    vectors.vector_subtract(self.pos1, start, dir)
    vectors.vector_normalize(dir)
    monster_fire_railgun(game, self, start, dir, 50, 100, MZ2_GLADIATOR_RAILGUN_1)


def gladiator_attack(game: "Game", self: Edict) -> None:
    v = np.zeros((3,), dtype=np.float32)
    if not self:
        return
    # a small safe zone
    # but not for stand-ground ones since players can
    # abuse it by standing still inside this range
    if not (self.monsterinfo.aiflags & AI_STAND_GROUND):
        vectors.vector_subtract(self.s.origin, self.enemy.s.origin, v)
        range_ = vectors.vector_length(v)
        if range_ <= (MELEE_DISTANCE + 32):
            return
    # charge up the railgun
    game.gi.sound(self, CHAN_WEAPON, sounds.gun, 1, ATTN_NORM, 0)
    self.pos1[:] = self.enemy.s.origin
    # save for aiming the shot
    self.pos1[2] += self.enemy.viewheight
    self.monsterinfo.currentmove = gladiator_move_attack_gun


def gladiator_pain(game: "Game", self: Edict, other: Edict, kick: float, damage: int) -> None:
    if not self:
        return
    if self.health < (self.max_health / 2):
        self.s.skinnum = 1
    if game.level.time < self.pain_debounce_time:
        if (self.velocity[2] > 100) and (self.monsterinfo.currentmove == gladiator_move_pain):
            self.monsterinfo.currentmove = gladiator_move_pain_air
        return
    self.pain_debounce_time = game.level.time + 3
    if random(game) < 0.5:
        game.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NORM, 0)
    else:
        game.gi.sound(self, CHAN_VOICE, sounds.pain2, 1, ATTN_NORM, 0)
    if game.skill.value == SKILL_HARDPLUS:
        return
        # no pain anims in nightmare
    if self.velocity[2] > 100:
        self.monsterinfo.currentmove = gladiator_move_pain_air
    else:
        self.monsterinfo.currentmove = gladiator_move_pain


def gladiator_dead(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, -8)
    self.movetype = MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    self.nextthink = 0
    game.gi.linkentity(self)


def gladiator_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
                  point: Any) -> None:
    # check for gib
    if not self:
        return
    if self.health <= self.gib_health:
        game.gi.sound(self, CHAN_VOICE, game.gi.soundindex("misc/udeath.wav"), 1,
                      ATTN_NORM, 0)
        for _ in range(0, 2):
            throw_gib(game, self, "models/objects/gibs/bone/tris.md2", damage, GIB_ORGANIC)
        for _ in range(0, 4):
            throw_gib(game, self, "models/objects/gibs/sm_meat/tris.md2", damage, GIB_ORGANIC)
        throw_head(game, self, "models/objects/gibs/head2/tris.md2", damage, GIB_ORGANIC)
        self.deadflag = DEAD_DEAD
        return
    if self.deadflag == DEAD_DEAD:
        return
    # regular death
    game.gi.sound(self, CHAN_VOICE, sounds.die, 1, ATTN_NORM, 0)
    self.deadflag = DEAD_DEAD
    self.takedamage = DAMAGE_YES
    self.monsterinfo.currentmove = gladiator_move_death


def spawn_monster_gladiator(game: "Game", self: Edict) -> None:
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
    self.s.modelindex = game.gi.modelindex("models/monsters/gladiatr/tris.md2")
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
    game.gi.linkentity(self)
    self.monsterinfo.currentmove = gladiator_move_stand
    self.monsterinfo.scale = gladiator_frames.MODEL_SCALE
    walkmonster_start(game, self)


# the moves

_frame = gladiator_frames
gladiator_move_stand = Move(_frame.FRAME_stand1, _frame.FRAME_stand7, frames(ai_stand, count=7))
gladiator_move_walk = Move(_frame.FRAME_walk1, _frame.FRAME_walk16,
                           frames(ai_walk, 15, 7, 6, 5, 2, 0, 2, 8, 12, 8, 5, 5, 2, 2, 1, 8,
                                  think={4: gladiator_footstep, 12: gladiator_footstep}))
gladiator_move_run = Move(_frame.FRAME_run1, _frame.FRAME_run6,
                          frames(ai_run, 23, 14, 14, 21, 12, 13, think={2: gladiator_footstep,
                                 5: gladiator_footstep}))
gladiator_move_attack_melee = Move(_frame.FRAME_melee1, _frame.FRAME_melee17,
                                   frames(ai_charge, count=17, think={4: gladiator_cleaver_swing,
                                          6: gladiator_melee_hit, 10: gladiator_cleaver_swing,
                                          13: gladiator_melee_hit}), gladiator_run)
gladiator_move_attack_gun = Move(_frame.FRAME_attack1, _frame.FRAME_attack9,
                                 frames(ai_charge, count=9, think={3: gladiator_gun}),
                                 gladiator_run)
gladiator_move_pain = Move(_frame.FRAME_pain1, _frame.FRAME_pain6,
                           frames(ai_move, count=6), gladiator_run)
gladiator_move_pain_air = Move(_frame.FRAME_painup1, _frame.FRAME_painup7,
                               frames(ai_move, count=7), gladiator_run)
gladiator_move_death = Move(_frame.FRAME_death1, _frame.FRAME_death22,
                            frames(ai_move, count=22), gladiator_dead)
