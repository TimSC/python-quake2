"""The mutant (Yamagi's monster/mutant/mutant.c): it jumps at its enemy and
slashes.

The functions keep their C names: the save games name the callbacks and the
moves, and the spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game.combat import deal_damage
from quake2.game.damage import GIB_ORGANIC, MOD_UNKNOWN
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
from quake2.game.monsters import ai, mutant_frames
from quake2.game.monsters.ai import ai_charge, ai_move, ai_run, ai_stand, ai_walk
from quake2.game.monsters.animation import Move, frames
from quake2.game.monsters.common import fly_check, walkmonster_start
from quake2.game.monsters.info import (
    AI_DUCKED,
    AI_STAND_GROUND,
    AS_MELEE,
    AS_MISSILE,
    MELEE_DISTANCE,
    RANGE_MELEE,
)
from quake2.game.monsters.movement import check_bottom
from quake2.game.monsters.sounds import Sounds
from quake2.game.random_numbers import random
from quake2.game.shots import fire_hit
from quake2.game.state import SKILL_HARDPLUS
from quake2.game.utils import free_edict
from quake2.shared import vectors
from quake2.shared.collision import CollisionSurface, Plane
from quake2.shared.game_api import ATTN_IDLE, ATTN_NORM, CHAN_VOICE, CHAN_WEAPON

if TYPE_CHECKING:
    from quake2.game.main import Game

sounds = Sounds(swing="mutant/mutatck1.wav", hit="mutant/mutatck2.wav", hit2="mutant/mutatck3.wav",
                death="mutant/mutdeth1.wav", idle="mutant/mutidle1.wav",
                pain1="mutant/mutpain1.wav", pain2="mutant/mutpain2.wav",
                sight="mutant/mutsght1.wav", search="mutant/mutsrch1.wav",
                step1="mutant/step1.wav", step2="mutant/step2.wav", step3="mutant/step3.wav",
                thud="mutant/thud1.wav")


def mutant_step(game: "Game", self: Edict) -> None:
    if not self:
        return
    n = (game.random.randk() + 1) % 3
    if n == 0:
        game.gi.sound(self, CHAN_VOICE, sounds.step1, 1, ATTN_NORM, 0)
    elif n == 1:
        game.gi.sound(self, CHAN_VOICE, sounds.step2, 1, ATTN_NORM, 0)
    else:
        game.gi.sound(self, CHAN_VOICE, sounds.step3, 1, ATTN_NORM, 0)


def mutant_sight(game: "Game", self: Edict, other: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.sight, 1, ATTN_NORM, 0)


def mutant_search(game: "Game", self: Edict) -> None:
    game.gi.sound(self, CHAN_VOICE, sounds.search, 1, ATTN_NORM, 0)


def mutant_swing(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.swing, 1, ATTN_NORM, 0)


def mutant_stand(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = mutant_move_stand


def mutant_idle_loop(game: "Game", self: Edict) -> None:
    if not self:
        return
    if random(game) < 0.75:
        self.monsterinfo.nextframe = mutant_frames.FRAME_stand155


def mutant_idle(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = mutant_move_idle
    game.gi.sound(self, CHAN_VOICE, sounds.idle, 1, ATTN_IDLE, 0)


def mutant_walk_loop(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = mutant_move_walk


def mutant_walk(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = mutant_move_start_walk


def mutant_run(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = mutant_move_stand
    else:
        self.monsterinfo.currentmove = mutant_move_run


def mutant_hit_left(game: "Game", self: Edict) -> None:
    aim = np.zeros((3,), dtype=np.float32)
    if not self:
        return
    aim[:] = (MELEE_DISTANCE, self.mins[0], 8)
    if fire_hit(game, self, aim, (10 + (game.random.randk() % 5)), 100):
        game.gi.sound(self, CHAN_WEAPON, sounds.hit, 1, ATTN_NORM, 0)
    else:
        game.gi.sound(self, CHAN_WEAPON, sounds.swing, 1, ATTN_NORM, 0)


def mutant_hit_right(game: "Game", self: Edict) -> None:
    aim = np.zeros((3,), dtype=np.float32)
    if not self:
        return
    aim[:] = (MELEE_DISTANCE, self.maxs[0], 8)
    if fire_hit(game, self, aim, (10 + (game.random.randk() % 5)), 100):
        game.gi.sound(self, CHAN_WEAPON, sounds.hit2, 1, ATTN_NORM, 0)
    else:
        game.gi.sound(self, CHAN_WEAPON, sounds.swing, 1, ATTN_NORM, 0)


def mutant_check_refire(game: "Game", self: Edict) -> None:
    if not self:
        return
    if not self.enemy or not self.enemy.inuse or (self.enemy.health <= 0):
        return
    if (game.skill.value == SKILL_HARDPLUS and random(game) < 0.5) or (
            ai.ai_range(self, self.enemy) == RANGE_MELEE):
        self.monsterinfo.nextframe = mutant_frames.FRAME_attack09


def mutant_melee(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = mutant_move_attack


def mutant_jump_touch(game: "Game", self: Edict, other: Edict, plane: Plane | None,
                      surf: CollisionSurface | None) -> None:
    if not self:
        return
    if self.health <= 0:
        self.touch = None
        return
    if other.takedamage:
        if vectors.vector_length(self.velocity) > 400:
            point = np.zeros((3,), dtype=np.float32)
            normal = np.zeros((3,), dtype=np.float32)
            normal[:] = self.velocity
            vectors.vector_normalize(normal)
            vectors.vector_ma(self.s.origin, self.maxs[0], normal, point)
            damage = 40 + 10 * random(game)
            deal_damage(game, other, self, self, self.velocity, point, normal, damage, damage, 0,
                     MOD_UNKNOWN)
    if not check_bottom(game, self):
        if self.groundentity:
            self.monsterinfo.nextframe = mutant_frames.FRAME_attack02
            self.touch = None
        return
    self.touch = None


def mutant_jump_takeoff(game: "Game", self: Edict) -> None:
    if not self:
        return
    forward = np.zeros((3,), dtype=np.float32)
    game.gi.sound(self, CHAN_VOICE, sounds.sight, 1, ATTN_NORM, 0)
    vectors.angle_vectors(self.s.angles, forward, None, None)
    self.s.origin[2] += 1
    vectors.vector_scale(forward, 600, self.velocity)
    self.velocity[2] = 250
    self.groundentity = None
    self.monsterinfo.aiflags |= AI_DUCKED
    self.monsterinfo.attack_finished = game.level.time + 3
    self.touch = mutant_jump_touch


def mutant_check_landing(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.groundentity:
        game.gi.sound(self, CHAN_WEAPON, sounds.thud, 1, ATTN_NORM, 0)
        self.monsterinfo.attack_finished = 0
        self.monsterinfo.aiflags &= ~AI_DUCKED
        return
    if game.level.time > self.monsterinfo.attack_finished:
        self.monsterinfo.nextframe = mutant_frames.FRAME_attack02
    else:
        self.monsterinfo.nextframe = mutant_frames.FRAME_attack05


def mutant_jump(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = mutant_move_jump


def mutant_check_melee(self: Edict) -> bool:
    if not self:
        return False
    if ai.ai_range(self, self.enemy) == RANGE_MELEE:
        return True
    return False


def mutant_check_jump(game: "Game", self: Edict) -> bool:
    if not self:
        return False
    v = np.zeros((3,), dtype=np.float32)
    if self.absmin[2] > (self.enemy.absmin[2] + 0.75 * self.enemy.size[2]):
        return False
    if self.absmax[2] < (self.enemy.absmin[2] + 0.25 * self.enemy.size[2]):
        return False
    v[0] = self.s.origin[0] - self.enemy.s.origin[0]
    v[1] = self.s.origin[1] - self.enemy.s.origin[1]
    v[2] = 0
    distance = vectors.vector_length(v)
    if distance < 100:
        return False
    if distance > 100:
        if random(game) < 0.9:
            return False
    return True


def mutant_checkattack(game: "Game", self: Edict) -> bool:
    if not self:
        return False
    if not self.enemy or self.enemy.health <= 0:
        return False
    if mutant_check_melee(self):
        self.monsterinfo.attack_state = AS_MELEE
        return True
    if mutant_check_jump(game, self):
        self.monsterinfo.attack_state = AS_MISSILE
        # FIXME play a jump sound here
        return True
    return False


def mutant_pain(game: "Game", self: Edict, other: Edict, kick: float, damage: int) -> None:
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
        self.monsterinfo.currentmove = mutant_move_pain1
    elif r < 0.66:
        game.gi.sound(self, CHAN_VOICE, sounds.pain2, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = mutant_move_pain2
    else:
        game.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NORM, 0)
        self.monsterinfo.currentmove = mutant_move_pain3


def mutant_dead(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, -8)
    self.movetype = MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    game.gi.linkentity(self)
    fly_check(game, self)


def mutant_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
               point: Any) -> None:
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
    game.gi.sound(self, CHAN_VOICE, sounds.death, 1, ATTN_NORM, 0)
    self.deadflag = DEAD_DEAD
    self.takedamage = DAMAGE_YES
    self.s.skinnum = 1
    if random(game) < 0.5:
        self.monsterinfo.currentmove = mutant_move_death1
    else:
        self.monsterinfo.currentmove = mutant_move_death2


def spawn_monster_mutant(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.deathmatch.value:
        free_edict(game, self)
        return
    sounds.load(game)
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.s.modelindex = game.gi.modelindex("models/monsters/mutant/tris.md2")
    self.mins[:] = (-32, -32, -24)
    self.maxs[:] = (32, 32, 48)
    self.health = 300
    self.gib_health = -120
    self.mass = 300
    self.pain = mutant_pain
    self.die = mutant_die
    self.monsterinfo.stand = mutant_stand
    self.monsterinfo.walk = mutant_walk
    self.monsterinfo.run = mutant_run
    self.monsterinfo.dodge = None
    self.monsterinfo.attack = mutant_jump
    self.monsterinfo.melee = mutant_melee
    self.monsterinfo.sight = mutant_sight
    self.monsterinfo.search = mutant_search
    self.monsterinfo.idle = mutant_idle
    self.monsterinfo.checkattack = mutant_checkattack
    game.gi.linkentity(self)
    self.monsterinfo.currentmove = mutant_move_stand
    self.monsterinfo.scale = mutant_frames.MODEL_SCALE
    walkmonster_start(game, self)


# the moves

_frame = mutant_frames
mutant_move_stand = Move(_frame.FRAME_stand101, _frame.FRAME_stand151, frames(ai_stand, count=51))
mutant_move_idle = Move(_frame.FRAME_stand152, _frame.FRAME_stand164,
                        frames(ai_stand, count=13, think={6: mutant_idle_loop}), mutant_stand)
mutant_move_walk = Move(_frame.FRAME_walk05, _frame.FRAME_walk16,
                        frames(ai_walk, 3, 1, 5, 10, 13, 10, 0, 5, 6, 16, 15, 6,
                               think={0: mutant_step, 2: mutant_step, 6: mutant_step}))
mutant_move_start_walk = Move(_frame.FRAME_walk01, _frame.FRAME_walk04,
                              frames(ai_walk, 5, 5, -2, 1, think={2: mutant_step}),
                              mutant_walk_loop)
mutant_move_run = Move(_frame.FRAME_run03, _frame.FRAME_run08,
                       frames(ai_run, 40, 40, 24, 5, 17, 10, think={1: mutant_step,
                              3: mutant_step}))
mutant_move_attack = Move(_frame.FRAME_attack09, _frame.FRAME_attack15,
                          frames(ai_charge, count=7, think={2: mutant_hit_left,
                                 5: mutant_hit_right, 6: mutant_check_refire}), mutant_run)
mutant_move_jump = Move(_frame.FRAME_attack01, _frame.FRAME_attack08,
                        frames(ai_charge, 0, 17, 15, 15, 15, 0, 3, 0,
                               think={2: mutant_jump_takeoff, 4: mutant_check_landing}),
                        mutant_run)
mutant_move_pain1 = Move(_frame.FRAME_pain101, _frame.FRAME_pain105,
                         frames(ai_move, 4, -3, -8, 2, 5), mutant_run)
mutant_move_pain2 = Move(_frame.FRAME_pain201, _frame.FRAME_pain206,
                         frames(ai_move, -24, 11, 5, -2, 6, 4), mutant_run)
mutant_move_pain3 = Move(_frame.FRAME_pain301, _frame.FRAME_pain311,
                         frames(ai_move, -22, 3, 3, 2, 1, 1, 6, 3, 2, 0, 1), mutant_run)
mutant_move_death1 = Move(_frame.FRAME_death101, _frame.FRAME_death109,
                          frames(ai_move, count=9), mutant_dead)
mutant_move_death2 = Move(_frame.FRAME_death201, _frame.FRAME_death210,
                          frames(ai_move, count=10), mutant_dead)
