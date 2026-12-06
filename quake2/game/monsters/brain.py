"""The brain (Yamagi's monster/brain/brain.c): its tentacle and chest attacks,
and its power screen.

The functions keep their C names: the save games name the callbacks and the
moves, and the spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game.damage import GIB_ORGANIC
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
from quake2.game.item_flags import POWER_ARMOR_NONE, POWER_ARMOR_SCREEN
from quake2.game.monsters import ai, brain_frames
from quake2.game.monsters.ai import ai_charge, ai_move, ai_run, ai_stand, ai_walk
from quake2.game.monsters.animation import Move, frames
from quake2.game.monsters.common import walkmonster_start
from quake2.game.monsters.info import AI_DUCKED, AI_HOLD_FRAME, AI_STAND_GROUND, MELEE_DISTANCE
from quake2.game.monsters.sounds import Footsteps, Sounds
from quake2.game.random_numbers import random
from quake2.game.shots import fire_hit
from quake2.game.state import SKILL_EASY, SKILL_HARDPLUS
from quake2.game.utils import free_edict
from quake2.shared.game_api import (
    ATTN_IDLE,
    ATTN_NORM,
    CHAN_AUTO,
    CHAN_BODY,
    CHAN_VOICE,
    CHAN_WEAPON,
)

if TYPE_CHECKING:
    from quake2.game.main import Game

sounds = Sounds(chest_open="brain/brnatck1.wav", tentacles_extend="brain/brnatck2.wav",
                tentacles_retract="brain/brnatck3.wav", death="brain/brndeth1.wav",
                idle1="brain/brnidle1.wav", idle2="brain/brnidle2.wav", idle3="brain/brnlens1.wav",
                pain1="brain/brnpain1.wav", pain2="brain/brnpain2.wav", sight="brain/brnsght1.wav",
                search="brain/brnsrch1.wav", melee1="brain/melee1.wav", melee2="brain/melee2.wav",
                melee3="brain/melee3.wav")
footsteps = Footsteps("brain/step1.wav", "brain/step2.wav")


def brain_footstep(game: "Game", self: Edict) -> None:
    footsteps.play(game, self)


def brain_sight(game: "Game", self: Edict, other: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.sight, 1, ATTN_NORM, 0)


def brain_search(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.search, 1, ATTN_NORM, 0)


def brain_stand(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = brain_move_stand


def brain_idle(game: "Game", self: Edict) -> None:
    if not self:
        return
    n = game.random.randk() & 3
    if n <= 1:
        self.monsterinfo.currentmove = brain_move_idle
        game.gi.sound(self, CHAN_AUTO, sounds.idle3, 1, ATTN_IDLE, 0)
    else:
        game.gi.sound(self, CHAN_VOICE, (sounds.idle1 if (n == 2) else sounds.idle2), 1,
                      ATTN_IDLE, 0)


def brain_walk(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = brain_move_walk1


def brain_duck_down(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_DUCKED:
        return
    self.monsterinfo.aiflags |= AI_DUCKED
    self.maxs[2] -= 32
    self.takedamage = DAMAGE_YES
    game.gi.linkentity(self)


def brain_duck_hold(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.level.time >= self.monsterinfo.pausetime:
        self.monsterinfo.aiflags &= ~AI_HOLD_FRAME
    else:
        self.monsterinfo.aiflags |= AI_HOLD_FRAME


def brain_duck_up(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.aiflags &= ~AI_DUCKED
    self.maxs[2] += 32
    self.takedamage = DAMAGE_AIM
    game.gi.linkentity(self)


def brain_dodge(game: "Game", self: Edict, attacker: Edict, eta: float) -> None:
    if not self or not attacker:
        return
    if random(game) > 0.25:
        return
    if not self.enemy:
        self.enemy = attacker
        ai.found_target(game, self)
    self.monsterinfo.pausetime = game.level.time + eta + 0.5
    self.monsterinfo.currentmove = brain_move_duck


def brain_swing_right(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_BODY, sounds.melee1, 1, ATTN_NORM, 0)


def brain_hit_right(game: "Game", self: Edict) -> None:
    aim = np.zeros((3,), dtype=np.float32)
    if not self:
        return
    aim[:] = (MELEE_DISTANCE, self.maxs[0], 8)
    if fire_hit(game, self, aim, (15 + (game.random.randk() % 5)), 40):
        game.gi.sound(self, CHAN_WEAPON, sounds.melee3, 1, ATTN_NORM, 0)


def brain_swing_left(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_BODY, sounds.melee2, 1, ATTN_NORM, 0)


def brain_hit_left(game: "Game", self: Edict) -> None:
    aim = np.zeros((3,), dtype=np.float32)
    if not self:
        return
    aim[:] = (MELEE_DISTANCE, self.mins[0], 8)
    if fire_hit(game, self, aim, (15 + (game.random.randk() % 5)), 40):
        game.gi.sound(self, CHAN_WEAPON, sounds.melee3, 1, ATTN_NORM, 0)


def brain_chest_open(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.spawnflags &= ~65536
    self.monsterinfo.power_armor_type = POWER_ARMOR_NONE
    game.gi.sound(self, CHAN_BODY, sounds.chest_open, 1, ATTN_NORM, 0)


def brain_tentacle_attack(game: "Game", self: Edict) -> None:
    aim = np.zeros((3,), dtype=np.float32)
    if not self:
        return
    aim[:] = (MELEE_DISTANCE, 0, 8)
    if fire_hit(game, self, aim, 10 + game.random.randk() % 5,
                -600) and game.skill.value > SKILL_EASY:
        self.spawnflags |= 65536
    game.gi.sound(self, CHAN_WEAPON, sounds.tentacles_retract, 1, ATTN_NORM, 0)


def brain_chest_closed(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.power_armor_type = POWER_ARMOR_SCREEN
    if self.spawnflags & 65536:
        self.spawnflags &= ~65536
        self.monsterinfo.currentmove = brain_move_attack1


def brain_melee(game: "Game", self: Edict) -> None:
    if not self:
        return
    if random(game) <= 0.5:
        self.monsterinfo.currentmove = brain_move_attack1
    else:
        self.monsterinfo.currentmove = brain_move_attack2


def brain_run(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.power_armor_type = POWER_ARMOR_SCREEN
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = brain_move_stand
    else:
        self.monsterinfo.currentmove = brain_move_run


def brain_pain(game: "Game", self: Edict, other: Edict, kick: float, damage: int) -> None:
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
    r = random(game)
    if r < 0.33:
        game.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = brain_move_pain1
    elif r < 0.66:
        game.gi.sound(self, CHAN_VOICE, sounds.pain2, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = brain_move_pain2
    else:
        game.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = brain_move_pain3


def brain_dead(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, -8)
    self.movetype = MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    self.nextthink = 0
    game.gi.linkentity(self)


def brain_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
              point: Any) -> None:
    if not self:
        return
    self.s.effects = 0
    self.monsterinfo.power_armor_type = POWER_ARMOR_NONE
    # check for gib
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
    game.gi.sound(self, CHAN_VOICE, sounds.death, 1, ATTN_NORM, 0)
    self.deadflag = DEAD_DEAD
    self.takedamage = DAMAGE_YES
    if random(game) <= 0.5:
        self.monsterinfo.currentmove = brain_move_death1
    else:
        self.monsterinfo.currentmove = brain_move_death2


def spawn_monster_brain(game: "Game", self: Edict) -> None:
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
    self.s.modelindex = game.gi.modelindex("models/monsters/brain/tris.md2")
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, 32)
    self.health = 300
    self.gib_health = -150
    self.mass = 400
    self.pain = brain_pain
    self.die = brain_die
    self.monsterinfo.stand = brain_stand
    self.monsterinfo.walk = brain_walk
    self.monsterinfo.run = brain_run
    self.monsterinfo.dodge = brain_dodge
    self.monsterinfo.melee = brain_melee
    self.monsterinfo.sight = brain_sight
    self.monsterinfo.search = brain_search
    self.monsterinfo.idle = brain_idle
    self.monsterinfo.power_armor_type = POWER_ARMOR_SCREEN
    self.monsterinfo.power_armor_power = 100
    game.gi.linkentity(self)
    self.monsterinfo.currentmove = brain_move_stand
    self.monsterinfo.scale = brain_frames.MODEL_SCALE
    walkmonster_start(game, self)


# the moves

_frame = brain_frames
brain_move_stand = Move(_frame.FRAME_stand01, _frame.FRAME_stand30, frames(ai_stand, count=30))
brain_move_idle = Move(_frame.FRAME_stand31, _frame.FRAME_stand60,
                       frames(ai_stand, count=30), brain_stand)
brain_move_walk1 = Move(_frame.FRAME_walk101, _frame.FRAME_walk111,
                        frames(ai_walk, 7, 2, 3, 3, 1, 0, 0, 9, -4, -1, 2,
                               think={3: brain_footstep, 9: brain_footstep}))
brain_move_defense = Move(_frame.FRAME_defens01, _frame.FRAME_defens08, frames(ai_move, count=9))
brain_move_pain3 = Move(_frame.FRAME_pain301, _frame.FRAME_pain306,
                        frames(ai_move, -2, 2, 1, 3, 0, -4), brain_run)
brain_move_pain2 = Move(_frame.FRAME_pain201, _frame.FRAME_pain208,
                        frames(ai_move, -2, 0, 0, 0, 0, 3, 1, -2), brain_run)
brain_move_pain1 = Move(_frame.FRAME_pain101, _frame.FRAME_pain121,
                        frames(ai_move, -6, -2, -6, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 2, 0, 2, 1, 7, 0,
                               3, -1, think={2: brain_footstep, 19: brain_footstep}), brain_run)
brain_move_duck = Move(_frame.FRAME_duck01, _frame.FRAME_duck08,
                       frames(ai_move, 0, -2, 17, -3, -1, -5, -6, -6, think={1: brain_duck_down,
                              2: brain_duck_hold, 3: brain_footstep, 4: brain_duck_up,
                              7: brain_footstep}), brain_run)
brain_move_death2 = Move(_frame.FRAME_death201, _frame.FRAME_death205,
                         frames(ai_move, 0, 0, 0, 9, 0), brain_dead)
brain_move_death1 = Move(_frame.FRAME_death101, _frame.FRAME_death118,
                         frames(ai_move, 0, 0, -2, 9, count=18), brain_dead)
brain_move_attack1 = Move(_frame.FRAME_attak101, _frame.FRAME_attak118,
                          frames(ai_charge, 8, 3, 5, 0, -3, 0, -5, -7, 0, 6, 1, 2, -3, 6, -1, -3,
                                 2, -11, think={3: brain_footstep, 4: brain_swing_right,
                                 7: brain_hit_right, 9: brain_swing_left, 11: brain_hit_left,
                                 17: brain_footstep}), brain_run)
brain_move_attack2 = Move(_frame.FRAME_attak201, _frame.FRAME_attak217,
                          frames(ai_charge, 5, -4, -4, -3, 0, 0, 13, 0, 2, 0, -9, 0, 4, 3, 2, -3,
                                 -6, think={4: brain_chest_open, 6: brain_tentacle_attack,
                                 10: brain_chest_closed}), brain_run)
brain_move_run = Move(_frame.FRAME_walk101, _frame.FRAME_walk111,
                      frames(ai_run, 9, 2, 3, 3, 1, 0, 0, 10, -4, -1, 2, think={3: brain_footstep,
                             9: brain_footstep}))
