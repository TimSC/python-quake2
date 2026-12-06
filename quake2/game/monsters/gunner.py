"""The gunner (Yamagi's monster/gunner/gunner.c): a chaingun and grenades.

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
from quake2.game.monsters import ai, gunner_frames
from quake2.game.monsters.ai import ai_charge, ai_move, ai_run, ai_stand, ai_walk
from quake2.game.monsters.animation import Move, frames
from quake2.game.monsters.common import (
    monster_fire_bullet,
    monster_fire_grenade,
    walkmonster_start,
)
from quake2.game.monsters.info import AI_DUCKED, AI_HOLD_FRAME, AI_STAND_GROUND, RANGE_MELEE
from quake2.game.monsters.sounds import Footsteps, Sounds
from quake2.game.random_numbers import random
from quake2.game.state import SKILL_HARD, SKILL_HARDPLUS
from quake2.game.utils import free_edict, project_source
from quake2.shared import vectors
from quake2.shared.game_api import ATTN_IDLE, ATTN_NORM, CHAN_VOICE
from quake2.shared.monster_flashes import (
    MONSTER_FLASH_OFFSET,
    MZ2_GUNNER_GRENADE_1,
    MZ2_GUNNER_GRENADE_2,
    MZ2_GUNNER_GRENADE_3,
    MZ2_GUNNER_GRENADE_4,
    MZ2_GUNNER_MACHINEGUN_1,
)

if TYPE_CHECKING:
    from quake2.game.main import Game

sounds = Sounds(death="gunner/death1.wav", pain="gunner/gunpain2.wav", pain2="gunner/gunpain1.wav",
                idle="gunner/gunidle1.wav", open="gunner/gunatck1.wav",
                search="gunner/gunsrch1.wav", sight="gunner/sight1.wav")
footsteps = Footsteps("gunner/step1.wav", "gunner/step2.wav")


def gunner_footstep(game: "Game", self: Edict) -> None:
    footsteps.play(game, self)


def gunner_idlesound(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.idle, 1, ATTN_IDLE, 0)


def gunner_sight(game: "Game", self: Edict, other: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.sight, 1, ATTN_NORM, 0)


def gunner_search(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.search, 1, ATTN_NORM, 0)


def gunner_fidget(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.enemy:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        return
    if random(game) <= 0.05:
        self.monsterinfo.currentmove = gunner_move_fidget


def gunner_stand(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = gunner_move_stand


def gunner_walk(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = gunner_move_walk


def gunner_run(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = gunner_move_stand
    else:
        self.monsterinfo.currentmove = gunner_move_run


def gunner_runandshoot(self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = gunner_move_runandshoot


def gunner_pain(game: "Game", self: Edict, other: Edict, kick: float, damage: int) -> None:
    if not self:
        return
    if self.health < (self.max_health / 2):
        self.s.skinnum = 1
    if game.level.time < self.pain_debounce_time:
        return
    self.pain_debounce_time = game.level.time + 3
    if game.random.randk() & 1:
        game.gi.sound(self, CHAN_VOICE, sounds.pain, 1, ATTN_NORM, 0)
    else:
        game.gi.sound(self, CHAN_VOICE, sounds.pain2, 1, ATTN_NORM, 0)
    if game.skill.value == SKILL_HARDPLUS:
        return
        # no pain anims in nightmare
    if damage <= 10:
        self.monsterinfo.currentmove = gunner_move_pain3
    elif damage <= 25:
        self.monsterinfo.currentmove = gunner_move_pain2
    else:
        self.monsterinfo.currentmove = gunner_move_pain1


def gunner_dead(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, -8)
    self.movetype = MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    self.nextthink = 0
    game.gi.linkentity(self)


def gunner_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
               point: Any) -> None:
    if not self:
        return
    self.s.skinnum = 1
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
    game.gi.sound(self, CHAN_VOICE, sounds.death, 1, ATTN_NORM, 0)
    self.deadflag = DEAD_DEAD
    self.takedamage = DAMAGE_YES
    self.monsterinfo.currentmove = gunner_move_death


def gunner_duck_down(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_DUCKED:
        return
    self.monsterinfo.aiflags |= AI_DUCKED
    if game.skill.value >= SKILL_HARD:
        if random(game) > 0.5:
            gunner_grenade(game, self)
    self.maxs[2] -= 32
    self.takedamage = DAMAGE_YES
    self.monsterinfo.pausetime = game.level.time + 1
    game.gi.linkentity(self)


def gunner_duck_hold(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.level.time >= self.monsterinfo.pausetime:
        self.monsterinfo.aiflags &= ~AI_HOLD_FRAME
    else:
        self.monsterinfo.aiflags |= AI_HOLD_FRAME


def gunner_duck_up(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.aiflags &= ~AI_DUCKED
    self.maxs[2] += 32
    self.takedamage = DAMAGE_AIM
    game.gi.linkentity(self)


def gunner_dodge(game: "Game", self: Edict, attacker: Edict, eta: float) -> None:
    if not self or not attacker:
        return
    if random(game) > 0.25:
        return
    if not self.enemy:
        self.enemy = attacker
        ai.found_target(game, self)
    self.monsterinfo.currentmove = gunner_move_duck


def gunner_opengun(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.open, 1, ATTN_IDLE, 0)


def gunner_fire(game: "Game", self: Edict) -> None:
    if not self:
        return
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    target = np.zeros((3,), dtype=np.float32)
    aim = np.zeros((3,), dtype=np.float32)
    flash_number = MZ2_GUNNER_MACHINEGUN_1 + (self.s.frame - gunner_frames.FRAME_attak216)
    vectors.angle_vectors(self.s.angles, forward, right, None)
    start = project_source(self.s.origin, MONSTER_FLASH_OFFSET[flash_number], forward, right)
    # project enemy back a bit and target there
    target[:] = self.enemy.s.origin
    vectors.vector_ma(target, -0.2, self.enemy.velocity, target)
    target[2] += self.enemy.viewheight
    vectors.vector_subtract(target, start, aim)
    vectors.vector_normalize(aim)
    monster_fire_bullet(game, self, start, aim, 3, 4, DEFAULT_BULLET_HSPREAD,
                        DEFAULT_BULLET_VSPREAD,
                        flash_number)


def gunner_grenade(game: "Game", self: Edict) -> None:
    if not self:
        return
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    aim = np.zeros((3,), dtype=np.float32)
    if self.s.frame == gunner_frames.FRAME_attak105:
        flash_number = MZ2_GUNNER_GRENADE_1
    elif self.s.frame == gunner_frames.FRAME_attak108:
        flash_number = MZ2_GUNNER_GRENADE_2
    elif self.s.frame == gunner_frames.FRAME_attak111:
        flash_number = MZ2_GUNNER_GRENADE_3
    else:  # FRAME_attak114
        flash_number = MZ2_GUNNER_GRENADE_4
    vectors.angle_vectors(self.s.angles, forward, right, None)
    start = project_source(self.s.origin, MONSTER_FLASH_OFFSET[flash_number], forward, right)
    #FIXME : do a spread -225 -75 75 225 degrees around forward
    aim[:] = forward
    monster_fire_grenade(game, self, start, aim, 50, 600, flash_number)


def gunner_attack(game: "Game", self: Edict) -> None:
    if not self:
        return
    if ai.ai_range(self, self.enemy) == RANGE_MELEE:
        self.monsterinfo.currentmove = gunner_move_attack_chain
    else:
        if random(game) <= 0.5:
            self.monsterinfo.currentmove = gunner_move_attack_grenade
        else:
            self.monsterinfo.currentmove = gunner_move_attack_chain


def gunner_fire_chain(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = gunner_move_fire_chain


def gunner_refire_chain(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.enemy.health > 0:
        if ai.visible(game, self, self.enemy):
            if random(game) <= 0.5:
                self.monsterinfo.currentmove = gunner_move_fire_chain
                return
    self.monsterinfo.currentmove = gunner_move_endfire_chain


def spawn_monster_gunner(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.deathmatch.value:
        free_edict(game, self)
        return
    # Force recaching at next footstep to ensure
    # that the sound indices are correct.
    footsteps.reset()
    sounds.load(game)
    game.gi.soundindex("gunner/gunatck2.wav")
    game.gi.soundindex("gunner/gunatck3.wav")
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.s.modelindex = game.gi.modelindex("models/monsters/gunner/tris.md2")
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, 32)
    self.health = 175
    self.gib_health = -70
    self.mass = 200
    self.pain = gunner_pain
    self.die = gunner_die
    self.monsterinfo.stand = gunner_stand
    self.monsterinfo.walk = gunner_walk
    self.monsterinfo.run = gunner_run
    self.monsterinfo.dodge = gunner_dodge
    self.monsterinfo.attack = gunner_attack
    self.monsterinfo.melee = None
    self.monsterinfo.sight = gunner_sight
    self.monsterinfo.search = gunner_search
    game.gi.linkentity(self)
    self.monsterinfo.currentmove = gunner_move_stand
    self.monsterinfo.scale = gunner_frames.MODEL_SCALE
    walkmonster_start(game, self)


# the moves

_frame = gunner_frames
gunner_move_fidget = Move(_frame.FRAME_stand31, _frame.FRAME_stand70,
                          frames(ai_stand, count=49, think={7: gunner_idlesound}), gunner_stand)
gunner_move_stand = Move(_frame.FRAME_stand01, _frame.FRAME_stand30,
                         frames(ai_stand, count=30, think={9: gunner_fidget, 19: gunner_fidget,
                                29: gunner_fidget}))
gunner_move_walk = Move(_frame.FRAME_walk07, _frame.FRAME_walk19,
                        frames(ai_walk, 0, 3, 4, 5, 7, 2, 6, 4, 2, 7, 5, 7, 4,
                               think={0: gunner_footstep, 5: gunner_footstep,
                                      12: gunner_footstep}))
gunner_move_run = Move(_frame.FRAME_run01, _frame.FRAME_run08,
                       frames(ai_run, 26, 9, 9, 9, 15, 10, 13, 6, think={1: gunner_footstep,
                              5: gunner_footstep}))
gunner_move_runandshoot = Move(_frame.FRAME_runs01, _frame.FRAME_runs06,
                               frames(ai_run, 32, 15, 10, 18, 8, 20, think={1: gunner_footstep,
                                      4: gunner_footstep}))
gunner_move_pain3 = Move(_frame.FRAME_pain301, _frame.FRAME_pain305,
                         frames(ai_move, -3, 1, 1, 0, 1), gunner_run)
gunner_move_pain2 = Move(_frame.FRAME_pain201, _frame.FRAME_pain208,
                         frames(ai_move, -2, 11, 6, 2, -1, -7, -2, -7, think={2: gunner_footstep,
                                7: gunner_footstep}), gunner_run)
gunner_move_pain1 = Move(_frame.FRAME_pain101, _frame.FRAME_pain118,
                         frames(ai_move, 2, 0, -5, 3, -1, 0, 0, 0, 0, 1, 1, 2, 1, 0, -2, -2, 0, 0,
                                think={2: gunner_footstep, 12: gunner_footstep,
                                16: gunner_footstep}), gunner_run)
gunner_move_death = Move(_frame.FRAME_death01, _frame.FRAME_death11,
                         frames(ai_move, 0, 0, 0, -7, -3, -5, 8, 6, count=11), gunner_dead)
gunner_move_duck = Move(_frame.FRAME_duck01, _frame.FRAME_duck08,
                        frames(ai_move, 1, 1, 1, 0, -1, -1, 0, -1, think={0: gunner_duck_down,
                               2: gunner_duck_hold, 6: gunner_duck_up}), gunner_run)
gunner_move_attack_chain = Move(_frame.FRAME_attak209, _frame.FRAME_attak215,
                                frames(ai_charge, count=7, think={0: gunner_opengun,
                                       1: gunner_footstep}), gunner_fire_chain)
gunner_move_fire_chain = Move(_frame.FRAME_attak216, _frame.FRAME_attak223,
                              frames(ai_charge, count=8,
                                     think=dict.fromkeys(range(8), gunner_fire)),
                              gunner_refire_chain)
gunner_move_endfire_chain = Move(_frame.FRAME_attak224, _frame.FRAME_attak230,
                                 frames(ai_charge, count=7, think={6: gunner_footstep}),
                                 gunner_run)
gunner_move_attack_grenade = Move(_frame.FRAME_attak101, _frame.FRAME_attak121,
                                  frames(ai_charge, count=21,
                                         think=dict.fromkeys((4, 7, 10, 13), gunner_grenade)),
                                  gunner_run)
