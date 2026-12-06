"""The supertank (Yamagi's monster/supertank/supertank.c): a boss with a
chaingun and rockets.

The functions keep their C names: the save games name the callbacks and the
moves, and the spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game.api import SVC_TEMP_ENTITY
from quake2.game.damage import (
    DEFAULT_BULLET_HSPREAD,
    DEFAULT_BULLET_VSPREAD,
    GIB_METALLIC,
    GIB_ORGANIC,
)
from quake2.game.edict import (
    DAMAGE_NO,
    DEAD_DEAD,
    MOVETYPE_STEP,
    MOVETYPE_TOSS,
    SOLID_BBOX,
    SVF_DEADMONSTER,
    Edict,
)
from quake2.game.gibs import throw_gib, throw_head
from quake2.game.monsters import ai, supertank_frames
from quake2.game.monsters.ai import ai_charge, ai_move, ai_run, ai_stand, ai_walk
from quake2.game.monsters.animation import Move, frames
from quake2.game.monsters.common import monster_fire_bullet, monster_fire_rocket, walkmonster_start
from quake2.game.monsters.info import AI_STAND_GROUND
from quake2.game.monsters.sounds import Sounds
from quake2.game.random_numbers import random
from quake2.game.state import SKILL_HARD, SKILL_HARDPLUS
from quake2.game.utils import free_edict, project_source
from quake2.shared import vectors
from quake2.shared.effects import TempEvent
from quake2.shared.game_api import ATTN_NORM, CHAN_VOICE, Multicast
from quake2.shared.monster_flashes import (
    MONSTER_FLASH_OFFSET,
    MZ2_SUPERTANK_MACHINEGUN_1,
    MZ2_SUPERTANK_ROCKET_1,
    MZ2_SUPERTANK_ROCKET_2,
    MZ2_SUPERTANK_ROCKET_3,
)

if TYPE_CHECKING:
    from quake2.game.main import Game

sounds = Sounds(pain1="bosstank/btkpain1.wav", pain2="bosstank/btkpain2.wav",
                pain3="bosstank/btkpain3.wav", death="bosstank/btkdeth1.wav",
                search1="bosstank/btkunqv1.wav", search2="bosstank/btkunqv2.wav",
                tread="bosstank/btkengn1.wav")


def tread_sound(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.tread, 1, ATTN_NORM, 0)


def supertank_search(game: "Game", self: Edict) -> None:
    if not self:
        return
    if random(game) < 0.5:
        game.gi.sound(self, CHAN_VOICE, sounds.search1, 1, ATTN_NORM, 0)
    else:
        game.gi.sound(self, CHAN_VOICE, sounds.search2, 1, ATTN_NORM, 0)


def supertank_stand(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = supertank_move_stand


def supertank_forward(self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = supertank_move_forward


def supertank_walk(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = supertank_move_forward


def supertank_run(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = supertank_move_stand
    else:
        self.monsterinfo.currentmove = supertank_move_run


def supertank_reattack1(game: "Game", self: Edict) -> None:
    if not self:
        return
    if ai.visible(game, self, self.enemy):
        if random(game) < 0.9:
            self.monsterinfo.currentmove = supertank_move_attack1
        else:
            self.monsterinfo.currentmove = supertank_move_end_attack1
    else:
        self.monsterinfo.currentmove = supertank_move_end_attack1


def supertank_pain(game: "Game", self: Edict, other: Edict, kick: float, damage: int) -> None:
    if not self:
        return
    if self.health < (self.max_health / 2):
        self.s.skinnum = 1
    if game.level.time < self.pain_debounce_time:
        return
    # Lessen the chance of him going into his pain frames
    if damage <= 25:
        if random(game) < 0.2:
            return
    # Don't go into pain if he's firing his rockets
    if game.skill.value >= SKILL_HARD:
        if supertank_frames.FRAME_attak2_1 <= self.s.frame <= supertank_frames.FRAME_attak2_14:
            return
    self.pain_debounce_time = game.level.time + 3
    if game.skill.value == SKILL_HARDPLUS:
        return
        # no pain anims in nightmare
    if damage <= 10:
        game.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = supertank_move_pain1
    elif damage <= 25:
        game.gi.sound(self, CHAN_VOICE, sounds.pain3, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = supertank_move_pain2
    else:
        game.gi.sound(self, CHAN_VOICE, sounds.pain2, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = supertank_move_pain3


def supertank_rocket(game: "Game", self: Edict) -> None:
    if not self:
        return
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    dir = np.zeros((3,), dtype=np.float32)
    vec = np.zeros((3,), dtype=np.float32)
    if self.s.frame == supertank_frames.FRAME_attak2_8:
        flash_number = MZ2_SUPERTANK_ROCKET_1
    elif self.s.frame == supertank_frames.FRAME_attak2_11:
        flash_number = MZ2_SUPERTANK_ROCKET_2
    else:
        # FRAME_attak2_14
        flash_number = MZ2_SUPERTANK_ROCKET_3
    vectors.angle_vectors(self.s.angles, forward, right, None)
    start = project_source(self.s.origin, MONSTER_FLASH_OFFSET[flash_number], forward, right)
    vec[:] = self.enemy.s.origin
    vec[2] += self.enemy.viewheight
    vectors.vector_subtract(vec, start, dir)
    vectors.vector_normalize(dir)
    monster_fire_rocket(game, self, start, dir, 50, 500, flash_number)


def supertank_machine_gun(game: "Game", self: Edict) -> None:
    if not self:
        return
    dir = np.zeros((3,), dtype=np.float32)
    vec = np.zeros((3,), dtype=np.float32)
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    flash_number = MZ2_SUPERTANK_MACHINEGUN_1 + (self.s.frame - supertank_frames.FRAME_attak1_1)
    # FIXME!!!
    dir[0] = 0
    dir[1] = self.s.angles[1]
    dir[2] = 0
    vectors.angle_vectors(dir, forward, right, None)
    start = project_source(self.s.origin, MONSTER_FLASH_OFFSET[flash_number], forward, right)
    if self.enemy:
        vec[:] = self.enemy.s.origin
        vectors.vector_ma(vec, 0, self.enemy.velocity, vec)
        vec[2] += self.enemy.viewheight
        vectors.vector_subtract(vec, start, forward)
        vectors.vector_normalize(forward)
    monster_fire_bullet(game, self, start, forward, 6, 4, DEFAULT_BULLET_HSPREAD,
                        DEFAULT_BULLET_VSPREAD,
                        flash_number)


def supertank_attack(game: "Game", self: Edict) -> None:
    if not self:
        return
    vec = np.zeros((3,), dtype=np.float32)
    vectors.vector_subtract(self.enemy.s.origin, self.s.origin, vec)
    range = vectors.vector_length(vec)
    # Attack 1 == Chaingun
    # Attack 2 == Rocket Launcher
    if range <= 160:
        self.monsterinfo.currentmove = supertank_move_attack1
    else:
        # fire rockets more often at distance
        if random(game) < 0.3:
            self.monsterinfo.currentmove = supertank_move_attack1
        else:
            self.monsterinfo.currentmove = supertank_move_attack2


def supertank_dead(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.mins[:] = (-60, -60, 0)
    self.maxs[:] = (60, 60, 72)
    self.movetype = MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    self.nextthink = 0
    game.gi.linkentity(self)


def boss_explode(game: "Game", self: Edict) -> None:
    org = np.zeros((3,), dtype=np.float32)
    if not self:
        return
    self.think = boss_explode
    org[:] = self.s.origin
    org[2] += 24 + (game.random.randk() & 15)
    _switch = self.count
    self.count += 1
    if _switch == 0:
        org[0] -= 24
        org[1] -= 24
    elif _switch == 1:
        org[0] += 24
        org[1] += 24
    elif _switch == 2:
        org[0] += 24
        org[1] -= 24
    elif _switch == 3:
        org[0] -= 24
        org[1] += 24
    elif _switch == 4:
        org[0] -= 48
        org[1] -= 48
    elif _switch == 5:
        org[0] += 48
        org[1] += 48
    elif _switch == 6:
        org[0] -= 48
        org[1] += 48
    elif _switch == 7:
        org[0] += 48
        org[1] -= 48
    elif _switch == 8:
        self.s.sound = 0
        for _ in range(4):
            throw_gib(game, self, "models/objects/gibs/sm_meat/tris.md2", 500, GIB_ORGANIC)
        for _ in range(8):
            throw_gib(game, self, "models/objects/gibs/sm_metal/tris.md2", 500, GIB_METALLIC)
        throw_gib(game, self, "models/objects/gibs/chest/tris.md2", 500, GIB_ORGANIC)
        throw_head(game, self, "models/objects/gibs/gear/tris.md2", 500, GIB_METALLIC)
        self.deadflag = DEAD_DEAD
        return
    game.gi.write_byte(SVC_TEMP_ENTITY)
    game.gi.write_byte(TempEvent.EXPLOSION1)
    game.gi.write_position(org)
    game.gi.multicast(self.s.origin, Multicast.PVS)
    self.nextthink = game.level.time + 0.1


def supertank_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
                  point: Any) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.death, 1, ATTN_NORM, 0)
    self.deadflag = DEAD_DEAD
    self.takedamage = DAMAGE_NO
    self.count = 0
    self.monsterinfo.currentmove = supertank_move_death


def spawn_monster_supertank(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.deathmatch.value:
        free_edict(game, self)
        return
    sounds.load(game)
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.s.modelindex = game.gi.modelindex("models/monsters/boss1/tris.md2")
    self.mins[:] = (-64, -64, 0)
    self.maxs[:] = (64, 64, 112)
    self.health = 1500
    self.gib_health = -500
    self.mass = 800
    self.pain = supertank_pain
    self.die = supertank_die
    self.monsterinfo.stand = supertank_stand
    self.monsterinfo.walk = supertank_walk
    self.monsterinfo.run = supertank_run
    self.monsterinfo.dodge = None
    self.monsterinfo.attack = supertank_attack
    self.monsterinfo.search = supertank_search
    self.monsterinfo.melee = None
    self.monsterinfo.sight = None
    game.gi.linkentity(self)
    self.monsterinfo.currentmove = supertank_move_stand
    self.monsterinfo.scale = supertank_frames.MODEL_SCALE
    walkmonster_start(game, self)


# the moves

_frame = supertank_frames
supertank_move_stand = Move(_frame.FRAME_stand_1, _frame.FRAME_stand_60,
                            frames(ai_stand, count=60))
supertank_move_run = Move(_frame.FRAME_forwrd_1, _frame.FRAME_forwrd_18,
                          frames(ai_run, *[12] * 18, think={0: tread_sound}))
supertank_move_forward = Move(_frame.FRAME_forwrd_1, _frame.FRAME_forwrd_18,
                              frames(ai_walk, *[4] * 18, think={0: tread_sound}))
supertank_move_turn_right = Move(_frame.FRAME_right_1, _frame.FRAME_right_18,
                                 frames(ai_move, count=18, think={0: tread_sound}), supertank_run)
supertank_move_turn_left = Move(_frame.FRAME_left_1, _frame.FRAME_left_18,
                                frames(ai_move, count=18, think={0: tread_sound}), supertank_run)
supertank_move_pain3 = Move(_frame.FRAME_pain3_9, _frame.FRAME_pain3_12,
                            frames(ai_move, count=4), supertank_run)
supertank_move_pain2 = Move(_frame.FRAME_pain2_5, _frame.FRAME_pain2_8,
                            frames(ai_move, count=4), supertank_run)
supertank_move_pain1 = Move(_frame.FRAME_pain1_1, _frame.FRAME_pain1_4,
                            frames(ai_move, count=4), supertank_run)
supertank_move_death = Move(_frame.FRAME_death_1, _frame.FRAME_death_24,
                            frames(ai_move, count=24, think={23: boss_explode}), supertank_dead)
supertank_move_backward = Move(_frame.FRAME_backwd_1, _frame.FRAME_backwd_18,
                               frames(ai_walk, count=18, think={0: tread_sound}))
supertank_move_attack4 = Move(_frame.FRAME_attak4_1, _frame.FRAME_attak4_6,
                              frames(ai_move, count=6), supertank_run)
supertank_move_attack3 = Move(_frame.FRAME_attak3_1, _frame.FRAME_attak3_27,
                              frames(ai_move, count=27), supertank_run)
supertank_move_attack2 = Move(_frame.FRAME_attak2_1, _frame.FRAME_attak2_27,
                              frames(ai_charge, count=8, think={7: supertank_rocket}) +
                              frames(ai_move, count=19, think={2: supertank_rocket,
                                     5: supertank_rocket}), supertank_run)
supertank_move_attack1 = Move(_frame.FRAME_attak1_1, _frame.FRAME_attak1_6,
                              frames(ai_charge, count=6, think={0: supertank_machine_gun,
                                     1: supertank_machine_gun, 2: supertank_machine_gun,
                                     3: supertank_machine_gun, 4: supertank_machine_gun,
                                     5: supertank_machine_gun}), supertank_reattack1)
supertank_move_end_attack1 = Move(_frame.FRAME_attak1_7, _frame.FRAME_attak1_20,
                                  frames(ai_move, count=14), supertank_run)
