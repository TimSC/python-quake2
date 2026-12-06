"""The iron maiden (Yamagi's monster/chick/chick.c): rockets and a slash.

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
from quake2.game.monsters import ai, chick_frames
from quake2.game.monsters.ai import ai_charge, ai_move, ai_run, ai_stand, ai_walk
from quake2.game.monsters.animation import Move, frames
from quake2.game.monsters.common import monster_fire_rocket, walkmonster_start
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
from quake2.game.state import SKILL_HARDPLUS
from quake2.game.utils import free_edict, project_source
from quake2.shared import vectors
from quake2.shared.game_api import ATTN_IDLE, ATTN_NORM, CHAN_VOICE, CHAN_WEAPON
from quake2.shared.monster_flashes import MONSTER_FLASH_OFFSET, MZ2_CHICK_ROCKET_1

if TYPE_CHECKING:
    from quake2.game.main import Game

sounds = Sounds(missile_prelaunch="chick/chkatck1.wav", missile_launch="chick/chkatck2.wav",
                melee_swing="chick/chkatck3.wav", melee_hit="chick/chkatck4.wav",
                missile_reload="chick/chkatck5.wav", death1="chick/chkdeth1.wav",
                death2="chick/chkdeth2.wav", fall_down="chick/chkfall1.wav",
                idle1="chick/chkidle1.wav", idle2="chick/chkidle2.wav", pain1="chick/chkpain1.wav",
                pain2="chick/chkpain2.wav", pain3="chick/chkpain3.wav", sight="chick/chksght1.wav",
                search="chick/chksrch1.wav")
footsteps = Footsteps("bitch/step1.wav", "bitch/step2.wav")


def chick_footstep(game: "Game", self: Edict) -> None:
    footsteps.play(game, self)


def chick_moan(game: "Game", self: Edict) -> None:
    if not self:
        return
    if random(game) < 0.5:
        game.gi.sound(self, CHAN_VOICE, sounds.idle1, 1, ATTN_IDLE, 0)
    else:
        game.gi.sound(self, CHAN_VOICE, sounds.idle2, 1, ATTN_IDLE, 0)


def chick_fidget(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        return
    if random(game) <= 0.3:
        self.monsterinfo.currentmove = chick_move_fidget


def chick_stand(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = chick_move_stand


def chick_search(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.search, 1, ATTN_NORM, 0)


def chick_walk(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = chick_move_walk


def chick_run(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = chick_move_stand
        return
    if self.monsterinfo.currentmove in (chick_move_walk, chick_move_start_run):
        self.monsterinfo.currentmove = chick_move_run
    else:
        self.monsterinfo.currentmove = chick_move_start_run


def chick_pain(game: "Game", self: Edict, other: Edict, kick: float, damage: int) -> None:
    if not self:
        return
    if self.health < (self.max_health / 2):
        self.s.skinnum = 1
    if game.level.time < self.pain_debounce_time:
        return
    self.pain_debounce_time = game.level.time + 3
    r = random(game)
    if r < 0.33:
        game.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NORM, 0)
    elif r < 0.66:
        game.gi.sound(self, CHAN_VOICE, sounds.pain2, 1, ATTN_NORM, 0)
    else:
        game.gi.sound(self, CHAN_VOICE, sounds.pain3, 1, ATTN_NORM, 0)
    if game.skill.value == SKILL_HARDPLUS:
        return
        # no pain anims in nightmare
    if damage <= 10:
        self.monsterinfo.currentmove = chick_move_pain1
    elif damage <= 25:
        self.monsterinfo.currentmove = chick_move_pain2
    else:
        self.monsterinfo.currentmove = chick_move_pain3


def chick_dead(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.mins[:] = (-16, -16, 0)
    self.maxs[:] = (16, 16, 16)
    self.movetype = MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    self.nextthink = 0
    game.gi.linkentity(self)


def chick_fall_down(game: "Game", self: Edict) -> None:
    if not self:
        return
    # CHAN_VOICE so gibbing the body cancels this sound
    game.gi.sound(self, CHAN_VOICE, sounds.fall_down, 1, ATTN_NORM, 0)


def chick_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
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
    if game.random.randk() % 2 == 0:
        self.monsterinfo.currentmove = chick_move_death1
        game.gi.sound(self, CHAN_VOICE, sounds.death1, 1, ATTN_NORM, 0)
    else:
        self.monsterinfo.currentmove = chick_move_death2
        game.gi.sound(self, CHAN_VOICE, sounds.death2, 1, ATTN_NORM, 0)


def chick_duck_down(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_DUCKED:
        return
    self.monsterinfo.aiflags |= AI_DUCKED
    self.maxs[2] -= 32
    self.takedamage = DAMAGE_YES
    self.monsterinfo.pausetime = game.level.time + 1
    game.gi.linkentity(self)


def chick_duck_hold(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.level.time >= self.monsterinfo.pausetime:
        self.monsterinfo.aiflags &= ~AI_HOLD_FRAME
    else:
        self.monsterinfo.aiflags |= AI_HOLD_FRAME


def chick_duck_up(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.aiflags &= ~AI_DUCKED
    self.maxs[2] += 32
    self.takedamage = DAMAGE_AIM
    game.gi.linkentity(self)


def chick_dodge(game: "Game", self: Edict, attacker: Edict, eta: float) -> None:
    if not self or not attacker:
        return
    if random(game) > 0.25:
        return
    if not self.enemy:
        self.enemy = attacker
        ai.found_target(game, self)
    self.monsterinfo.currentmove = chick_move_duck


def chick_slash_hit(game: "Game", self: Edict) -> None:
    aim = np.zeros((3,), dtype=np.float32)
    if not self:
        return
    aim[:] = (MELEE_DISTANCE, self.mins[0], 10)
    game.gi.sound(self, CHAN_WEAPON, sounds.melee_swing, 1, ATTN_NORM, 0)
    fire_hit(game, self, aim, (10 + (game.random.randk() % 6)), 100)


def chick_rocket(game: "Game", self: Edict) -> None:
    if not self:
        return
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    dir = np.zeros((3,), dtype=np.float32)
    vec = np.zeros((3,), dtype=np.float32)
    vectors.angle_vectors(self.s.angles, forward, right, None)
    start = project_source(self.s.origin, MONSTER_FLASH_OFFSET[MZ2_CHICK_ROCKET_1],
                           forward, right)
    vec[:] = self.enemy.s.origin
    vec[2] += self.enemy.viewheight
    vectors.vector_subtract(vec, start, dir)
    vectors.vector_normalize(dir)
    monster_fire_rocket(game, self, start, dir, 50, 500, MZ2_CHICK_ROCKET_1)


def chick_pre_attack1(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.missile_prelaunch, 1, ATTN_NORM, 0)


def chick_reload(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.missile_reload, 1, ATTN_NORM, 0)


def chick_rerocket(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.enemy.health > 0:
        if ai.ai_range(self, self.enemy) > RANGE_MELEE:
            if ai.visible(game, self, self.enemy):
                if random(game) <= 0.6:
                    self.monsterinfo.currentmove = chick_move_attack1
                    return
    self.monsterinfo.currentmove = chick_move_end_attack1


def chick_attack1(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = chick_move_attack1


def chick_reslash(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.enemy.health > 0:
        if ai.ai_range(self, self.enemy) == RANGE_MELEE:
            if random(game) <= 0.9:
                self.monsterinfo.currentmove = chick_move_slash
                return
            else:
                self.monsterinfo.currentmove = chick_move_end_slash
                return
    self.monsterinfo.currentmove = chick_move_end_slash


def chick_slash(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = chick_move_slash


def chick_melee(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = chick_move_start_slash


def chick_attack(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = chick_move_start_attack1


def chick_sight(game: "Game", self: Edict, other: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.sight, 1, ATTN_NORM, 0)


def spawn_monster_chick(game: "Game", self: Edict) -> None:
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
    self.s.modelindex = game.gi.modelindex("models/monsters/bitch/tris.md2")
    self.mins[:] = (-16, -16, 0)
    self.maxs[:] = (16, 16, 56)
    self.health = 175
    self.gib_health = -70
    self.mass = 200
    self.pain = chick_pain
    self.die = chick_die
    self.monsterinfo.stand = chick_stand
    self.monsterinfo.walk = chick_walk
    self.monsterinfo.run = chick_run
    self.monsterinfo.dodge = chick_dodge
    self.monsterinfo.attack = chick_attack
    self.monsterinfo.melee = chick_melee
    self.monsterinfo.sight = chick_sight
    self.monsterinfo.search = chick_search
    game.gi.linkentity(self)
    self.monsterinfo.currentmove = chick_move_stand
    self.monsterinfo.scale = chick_frames.MODEL_SCALE
    walkmonster_start(game, self)


# the moves

_frame = chick_frames
chick_move_fidget = Move(_frame.FRAME_stand201, _frame.FRAME_stand230,
                         frames(ai_stand, count=30, think={8: chick_moan}), chick_stand)
chick_move_stand = Move(_frame.FRAME_stand101, _frame.FRAME_stand130,
                        frames(ai_stand, count=30, think={29: chick_fidget}))
chick_move_start_run = Move(_frame.FRAME_walk01, _frame.FRAME_walk10,
                            frames(ai_run, 1, 0, 0, -1, -1, 0, 1, 3, 6, 3), chick_run)
chick_move_run = Move(_frame.FRAME_walk11, _frame.FRAME_walk20,
                      frames(ai_run, 6, 8, 13, 5, 7, 4, 11, 5, 9, 7, think={1: chick_footstep,
                             6: chick_footstep}))
chick_move_walk = Move(_frame.FRAME_walk11, _frame.FRAME_walk20,
                       frames(ai_walk, 6, 8, 13, 5, 7, 4, 11, 5, 9, 7, think={1: chick_footstep,
                              6: chick_footstep}))
chick_move_pain1 = Move(_frame.FRAME_pain101, _frame.FRAME_pain105,
                        frames(ai_move, count=5), chick_run)
chick_move_pain2 = Move(_frame.FRAME_pain201, _frame.FRAME_pain205,
                        frames(ai_move, count=5), chick_run)
chick_move_pain3 = Move(_frame.FRAME_pain301, _frame.FRAME_pain321,
                        frames(ai_move, 0, 0, -6, 3, 11, 3, 0, 0, 4, 1, 0, -3, -4, 5, 7, -2, 3, -5,
                               -2, -8, 2), chick_run)
chick_move_death2 = Move(_frame.FRAME_death201, _frame.FRAME_death223,
                         frames(ai_move, -6, 0, -1, -5, 0, -1, -2, 1, 10, 2, 3, 1, 2, 0, 3, 3, 1,
                                -3, -5, 4, 15, 14, 1, think={3: chick_footstep, 10: chick_footstep,
                                16: chick_footstep, 21: chick_fall_down}), chick_dead)
chick_move_death1 = Move(_frame.FRAME_death101, _frame.FRAME_death112,
                         frames(ai_move, 0, 0, -7, 4, 11, count=12), chick_dead)
chick_move_duck = Move(_frame.FRAME_duck01, _frame.FRAME_duck07,
                       frames(ai_move, 0, 1, 4, -4, -5, 3, 1, think={0: chick_duck_down,
                              2: chick_duck_hold, 4: chick_duck_up}), chick_run)
chick_move_start_attack1 = Move(_frame.FRAME_attak101, _frame.FRAME_attak113,
                                frames(ai_charge, 0, 0, 0, 4, 0, -3, 3, 5, 7, count=13,
                                       think={0: chick_pre_attack1, 8: chick_footstep,
                                       12: chick_attack1}))
chick_move_attack1 = Move(_frame.FRAME_attak114, _frame.FRAME_attak127,
                          frames(ai_charge, 19, -6, -5, -2, -7, 0, 1, 10, 4, 5, 6, 6, 4, 3,
                                 think={0: chick_rocket, 2: chick_footstep, 4: chick_footstep,
                                 7: chick_reload, 9: chick_footstep, 12: chick_footstep,
                                 13: chick_rerocket}))
chick_move_end_attack1 = Move(_frame.FRAME_attak128, _frame.FRAME_attak132,
                              frames(ai_charge, -3, 0, -6, -4, -2, think={4: chick_footstep}),
                              chick_run)
chick_move_slash = Move(_frame.FRAME_attak204, _frame.FRAME_attak212,
                        frames(ai_charge, 1, 7, -7, 1, -1, 1, 0, 1, -2, think={1: chick_slash_hit,
                               8: chick_reslash}))
chick_move_end_slash = Move(_frame.FRAME_attak213, _frame.FRAME_attak216,
                            frames(ai_charge, -6, -1, -6, 0, think={3: chick_footstep}), chick_run)
chick_move_start_slash = Move(_frame.FRAME_attak201, _frame.FRAME_attak203,
                              frames(ai_charge, 1, 8, 3, think={2: chick_footstep}), chick_slash)
