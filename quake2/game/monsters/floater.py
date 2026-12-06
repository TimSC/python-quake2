"""The technician (Yamagi's monster/float/float.c): a floating monster with
a blaster and a zap.

The functions keep their C names: the save games name the callbacks and the
moves, and the spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game.api import SVC_TEMP_ENTITY
from quake2.game.combat import deal_damage
from quake2.game.damage import DAMAGE_ENERGY, MOD_UNKNOWN
from quake2.game.edict import MOVETYPE_STEP, MOVETYPE_TOSS, SOLID_BBOX, SVF_DEADMONSTER, Edict
from quake2.game.gibs import become_explosion1
from quake2.game.monsters import ai, floater_frames
from quake2.game.monsters.ai import ai_charge, ai_move, ai_run, ai_stand, ai_walk
from quake2.game.monsters.animation import Move, frames
from quake2.game.monsters.common import flymonster_start, monster_fire_blaster
from quake2.game.monsters.info import AI_STAND_GROUND, MELEE_DISTANCE, RANGE_MELEE
from quake2.game.monsters.sounds import Sounds
from quake2.game.random_numbers import random
from quake2.game.shots import fire_hit
from quake2.game.state import SKILL_HARDPLUS
from quake2.game.utils import free_edict, project_source
from quake2.shared import vectors
from quake2.shared.effects import EF_HYPERBLASTER, TempEvent
from quake2.shared.game_api import ATTN_IDLE, ATTN_NORM, CHAN_VOICE, CHAN_WEAPON, Multicast
from quake2.shared.monster_flashes import MONSTER_FLASH_OFFSET, MZ2_FLOAT_BLASTER_1
from quake2.shared.vectors import ORIGIN

if TYPE_CHECKING:
    from quake2.game.main import Game

sounds = Sounds(attack2="floater/fltatck2.wav", attack3="floater/fltatck3.wav",
                death1="floater/fltdeth1.wav", idle="floater/fltidle1.wav",
                pain1="floater/fltpain1.wav", pain2="floater/fltpain2.wav",
                sight="floater/fltsght1.wav")


def floater_sight(game: "Game", self: Edict, other: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.sight, 1, ATTN_NORM, 0)


def floater_idle(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.idle, 1, ATTN_IDLE, 0)


def floater_fire_blaster(game: "Game", self: Edict) -> None:
    if not self:
        return
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    end = np.zeros((3,), dtype=np.float32)
    dir = np.zeros((3,), dtype=np.float32)
    if self.s.frame in (floater_frames.FRAME_attak104, floater_frames.FRAME_attak107):
        effect = EF_HYPERBLASTER
    else:
        effect = 0
    vectors.angle_vectors(self.s.angles, forward, right, None)
    start = project_source(self.s.origin, MONSTER_FLASH_OFFSET[MZ2_FLOAT_BLASTER_1],
                           forward, right)
    end[:] = self.enemy.s.origin
    end[2] += self.enemy.viewheight
    vectors.vector_subtract(end, start, dir)
    monster_fire_blaster(game, self, start, dir, 1, 1000, MZ2_FLOAT_BLASTER_1, effect)


def floater_stand(game: "Game", self: Edict) -> None:
    if not self:
        return
    if random(game) <= 0.5:
        self.monsterinfo.currentmove = floater_move_stand1
    else:
        self.monsterinfo.currentmove = floater_move_stand2


def floater_run(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = floater_move_stand1
    else:
        self.monsterinfo.currentmove = floater_move_run


def floater_walk(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = floater_move_walk


def floater_wham(game: "Game", self: Edict) -> None:
    aim = np.array([MELEE_DISTANCE, 0, 0], dtype=np.float32)
    game.gi.sound(self, CHAN_WEAPON, sounds.attack3, 1, ATTN_NORM, 0)
    fire_hit(game, self, aim, 5 + game.random.randk() % 6, -50)


def floater_zap(game: "Game", self: Edict) -> None:
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    dir = np.zeros((3,), dtype=np.float32)
    offset = np.zeros((3,), dtype=np.float32)
    if not self:
        return
    vectors.vector_subtract(self.enemy.s.origin, self.s.origin, dir)
    vectors.angle_vectors(self.s.angles, forward, right, None)
    offset[:] = (18.5, -0.9, 10)
    origin = project_source(self.s.origin, offset, forward, right)
    game.gi.sound(self, CHAN_WEAPON, sounds.attack2, 1, ATTN_NORM, 0)
    game.gi.write_byte(SVC_TEMP_ENTITY)
    game.gi.write_byte(TempEvent.SPLASH)
    game.gi.write_byte(32)
    game.gi.write_position(origin)
    game.gi.write_dir(dir)
    game.gi.write_byte(1)
    # sparks
    game.gi.multicast(origin, Multicast.PVS)
    if (ai.ai_range(self, self.enemy) == RANGE_MELEE and ai.infront(self, self.enemy)
        and ai.visible(game, self, self.enemy)):
        deal_damage(game, self.enemy, self, self, dir, self.enemy.s.origin, ORIGIN,
                    5 + game.random.randk() % 6, -10, DAMAGE_ENERGY, MOD_UNKNOWN)


def floater_attack(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = floater_move_attack1


def floater_melee(game: "Game", self: Edict) -> None:
    if not self:
        return
    if random(game) < 0.5:
        self.monsterinfo.currentmove = floater_move_attack3
    else:
        self.monsterinfo.currentmove = floater_move_attack2


def floater_pain(game: "Game", self: Edict, other: Edict, kick: float, damage: int) -> None:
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
    n = (game.random.randk() + 1) % 3
    if n == 0:
        game.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = floater_move_pain1
    else:
        game.gi.sound(self, CHAN_VOICE, sounds.pain2, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = floater_move_pain2


def floater_dead(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, -8)
    self.movetype = MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    self.nextthink = 0
    game.gi.linkentity(self)


def floater_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
                point: Any) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.death1, 1, ATTN_NORM, 0)
    become_explosion1(game, self)


def spawn_monster_floater(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.deathmatch.value:
        free_edict(game, self)
        return
    sounds.load(game)
    game.gi.soundindex("floater/fltatck1.wav")
    self.s.sound = game.gi.soundindex("floater/fltsrch1.wav")
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.s.modelindex = game.gi.modelindex("models/monsters/float/tris.md2")
    self.mins[:] = (-24, -24, -24)
    self.maxs[:] = (24, 24, 32)
    self.health = 200
    self.gib_health = -80
    self.mass = 300
    self.pain = floater_pain
    self.die = floater_die
    self.monsterinfo.stand = floater_stand
    self.monsterinfo.walk = floater_walk
    self.monsterinfo.run = floater_run
    self.monsterinfo.attack = floater_attack
    self.monsterinfo.melee = floater_melee
    self.monsterinfo.sight = floater_sight
    self.monsterinfo.idle = floater_idle
    game.gi.linkentity(self)
    if random(game) <= 0.5:
        self.monsterinfo.currentmove = floater_move_stand1
    else:
        self.monsterinfo.currentmove = floater_move_stand2
    self.monsterinfo.scale = floater_frames.MODEL_SCALE
    flymonster_start(game, self)


# the moves

_frame = floater_frames
floater_move_stand1 = Move(_frame.FRAME_stand101, _frame.FRAME_stand152,
                           frames(ai_stand, count=52))
floater_move_stand2 = Move(_frame.FRAME_stand201, _frame.FRAME_stand252,
                           frames(ai_stand, count=52))
floater_move_activate = Move(_frame.FRAME_actvat01, _frame.FRAME_actvat31,
                             frames(ai_move, count=31))
floater_move_attack1 = Move(_frame.FRAME_attak101, _frame.FRAME_attak114,
                            frames(ai_charge, count=14, think={3: floater_fire_blaster,
                                   4: floater_fire_blaster, 5: floater_fire_blaster,
                                   6: floater_fire_blaster, 7: floater_fire_blaster,
                                   8: floater_fire_blaster, 9: floater_fire_blaster}), floater_run)
floater_move_attack2 = Move(_frame.FRAME_attak201, _frame.FRAME_attak225,
                            frames(ai_charge, count=25, think={11: floater_wham}), floater_run)
floater_move_attack3 = Move(_frame.FRAME_attak301, _frame.FRAME_attak334,
                            frames(ai_charge, count=34, think={8: floater_zap}), floater_run)
floater_move_death = Move(_frame.FRAME_death01, _frame.FRAME_death13,
                          frames(ai_move, count=13), floater_dead)
floater_move_pain1 = Move(_frame.FRAME_pain101, _frame.FRAME_pain107,
                          frames(ai_move, count=7), floater_run)
floater_move_pain2 = Move(_frame.FRAME_pain201, _frame.FRAME_pain208,
                          frames(ai_move, count=8), floater_run)
floater_move_pain3 = Move(_frame.FRAME_pain301, _frame.FRAME_pain312,
                          frames(ai_move, count=12), floater_run)
floater_move_walk = Move(_frame.FRAME_stand101, _frame.FRAME_stand152, frames(ai_walk, *[5] * 52))
floater_move_run = Move(_frame.FRAME_stand101, _frame.FRAME_stand152, frames(ai_run, *[13] * 52))
