"""The tank and tank commander (Yamagi's monster/tank/tank.c): a blaster, a
machinegun and rockets.

The functions keep their C names: the save games name the callbacks and the
moves, and the spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game.damage import (
    DEFAULT_BULLET_HSPREAD,
    DEFAULT_BULLET_VSPREAD,
    GIB_METALLIC,
    GIB_ORGANIC,
)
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
from quake2.game.monsters import ai, tank_frames
from quake2.game.monsters.ai import ai_charge, ai_move, ai_run, ai_stand, ai_walk
from quake2.game.monsters.animation import Move, frames
from quake2.game.monsters.common import (
    monster_fire_blaster,
    monster_fire_bullet,
    monster_fire_rocket,
    walkmonster_start,
)
from quake2.game.monsters.info import AI_BRUTAL, AI_STAND_GROUND
from quake2.game.monsters.sounds import Sounds
from quake2.game.random_numbers import random
from quake2.game.state import SKILL_HARD, SKILL_HARDPLUS
from quake2.game.utils import free_edict, project_source, vector_to_angles
from quake2.shared import vectors
from quake2.shared.effects import EF_BLASTER
from quake2.shared.game_api import ATTN_IDLE, ATTN_NORM, CHAN_BODY, CHAN_VOICE, CHAN_WEAPON
from quake2.shared.monster_flashes import (
    MONSTER_FLASH_OFFSET,
    MZ2_TANK_BLASTER_1,
    MZ2_TANK_BLASTER_2,
    MZ2_TANK_BLASTER_3,
    MZ2_TANK_MACHINEGUN_1,
    MZ2_TANK_ROCKET_1,
    MZ2_TANK_ROCKET_2,
    MZ2_TANK_ROCKET_3,
)

if TYPE_CHECKING:
    from quake2.game.main import Game

sounds = Sounds(pain="tank/tnkpain2.wav", thud="tank/tnkdeth2.wav", idle="tank/tnkidle1.wav",
                die="tank/death.wav", step="tank/step.wav", windup="tank/tnkatck4.wav",
                strike="tank/tnkatck5.wav",
                sight="tank/sight1.wav")


def tank_sight(game: "Game", self: Edict, other: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.sight, 1, ATTN_NORM, 0)


def tank_footstep(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_BODY, sounds.step, 1, ATTN_NORM, 0)


def tank_thud(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_BODY, sounds.thud, 1, ATTN_NORM, 0)


def tank_windup(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_WEAPON, sounds.windup, 1, ATTN_NORM, 0)


def tank_idle(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.idle, 1, ATTN_IDLE, 0)


def tank_stand(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = tank_move_stand


def tank_walk(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = tank_move_walk


def tank_run(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.enemy and self.enemy.client:
        self.monsterinfo.aiflags |= AI_BRUTAL
    else:
        self.monsterinfo.aiflags &= ~AI_BRUTAL
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = tank_move_stand
        return
    if self.monsterinfo.currentmove in (tank_move_walk, tank_move_start_run):
        self.monsterinfo.currentmove = tank_move_run
    else:
        self.monsterinfo.currentmove = tank_move_start_run


def tank_pain(game: "Game", self: Edict, other: Edict, kick: float, damage: int) -> None:
    if not self:
        return
    if self.health < (self.max_health / 2):
        self.s.skinnum |= 1
    if damage <= 10:
        return
    if game.level.time < self.pain_debounce_time:
        return
    if damage <= 30:
        if random(game) > 0.2:
            return
    # If hard or nightmare, don't go into pain while attacking
    if game.skill.value >= SKILL_HARD:
        if tank_frames.FRAME_attak301 <= self.s.frame <= tank_frames.FRAME_attak330:
            return
        if tank_frames.FRAME_attak101 <= self.s.frame <= tank_frames.FRAME_attak116:
            return
    self.pain_debounce_time = game.level.time + 3
    game.gi.sound(self, CHAN_VOICE, sounds.pain, 1, ATTN_NORM, 0)
    if game.skill.value == SKILL_HARDPLUS:
        return
        # no pain anims in nightmare
    if damage <= 30:
        self.monsterinfo.currentmove = tank_move_pain1
    elif damage <= 60:
        self.monsterinfo.currentmove = tank_move_pain2
    else:
        self.monsterinfo.currentmove = tank_move_pain3


def tank_blaster(game: "Game", self: Edict) -> None:
    if not self:
        return
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    end = np.zeros((3,), dtype=np.float32)
    dir = np.zeros((3,), dtype=np.float32)
    if self.s.frame == tank_frames.FRAME_attak110:
        flash_number = MZ2_TANK_BLASTER_1
    elif self.s.frame == tank_frames.FRAME_attak113:
        flash_number = MZ2_TANK_BLASTER_2
    else:
        # FRAME_attak116
        flash_number = MZ2_TANK_BLASTER_3
    vectors.angle_vectors(self.s.angles, forward, right, None)
    start = project_source(self.s.origin, MONSTER_FLASH_OFFSET[flash_number], forward, right)
    end[:] = self.enemy.s.origin
    end[2] += self.enemy.viewheight
    vectors.vector_subtract(end, start, dir)
    monster_fire_blaster(game, self, start, dir, 30, 800, flash_number, EF_BLASTER)


def tank_strike(game: "Game", self: Edict) -> None:
    game.gi.sound(self, CHAN_WEAPON, sounds.strike, 1, ATTN_NORM, 0)


def tank_rocket(game: "Game", self: Edict) -> None:
    if not self:
        return
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    dir = np.zeros((3,), dtype=np.float32)
    vec = np.zeros((3,), dtype=np.float32)
    if self.s.frame == tank_frames.FRAME_attak324:
        flash_number = MZ2_TANK_ROCKET_1
    elif self.s.frame == tank_frames.FRAME_attak327:
        flash_number = MZ2_TANK_ROCKET_2
    else:
        # FRAME_attak330
        flash_number = MZ2_TANK_ROCKET_3
    vectors.angle_vectors(self.s.angles, forward, right, None)
    start = project_source(self.s.origin, MONSTER_FLASH_OFFSET[flash_number], forward, right)
    vec[:] = self.enemy.s.origin
    vec[2] += self.enemy.viewheight
    vectors.vector_subtract(vec, start, dir)
    vectors.vector_normalize(dir)
    monster_fire_rocket(game, self, start, dir, 50, 550, flash_number)


def tank_machine_gun(game: "Game", self: Edict) -> None:
    if not self:
        return
    dir = np.zeros((3,), dtype=np.float32)
    vec = np.zeros((3,), dtype=np.float32)
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    flash_number = MZ2_TANK_MACHINEGUN_1 + (self.s.frame - tank_frames.FRAME_attak406)
    vectors.angle_vectors(self.s.angles, forward, right, None)
    start = project_source(self.s.origin, MONSTER_FLASH_OFFSET[flash_number], forward, right)
    if self.enemy:
        vec[:] = self.enemy.s.origin
        vec[2] += self.enemy.viewheight
        vectors.vector_subtract(vec, start, vec)
        vec = vector_to_angles(vec)
        dir[0] = vec[0]
    else:
        dir[0] = 0
    if self.s.frame <= tank_frames.FRAME_attak415:
        dir[1] = self.s.angles[1] - 8 * (self.s.frame - tank_frames.FRAME_attak411)
    else:
        dir[1] = self.s.angles[1] + 8 * (self.s.frame - tank_frames.FRAME_attak419)
    dir[2] = 0
    vectors.angle_vectors(dir, forward, None, None)
    monster_fire_bullet(game, self, start, forward, 20, 4, DEFAULT_BULLET_HSPREAD,
                        DEFAULT_BULLET_VSPREAD, flash_number)


def tank_reattack_blaster(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.skill.value >= SKILL_HARD:
        if ai.visible(game, self, self.enemy):
            if self.enemy.health > 0:
                if random(game) <= 0.6:
                    self.monsterinfo.currentmove = tank_move_reattack_blast
                    return
    self.monsterinfo.currentmove = tank_move_attack_post_blast


def tank_poststrike(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.enemy = None
    tank_run(game, self)


def tank_refire_rocket(game: "Game", self: Edict) -> None:
    if not self:
        return
    # Only on hard or nightmare
    if game.skill.value >= SKILL_HARD:
        if self.enemy.health > 0:
            if ai.visible(game, self, self.enemy):
                if random(game) <= 0.4:
                    self.monsterinfo.currentmove = tank_move_attack_fire_rocket
                    return
    self.monsterinfo.currentmove = tank_move_attack_post_rocket


def tank_doattack_rocket(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = tank_move_attack_fire_rocket


def tank_attack(game: "Game", self: Edict) -> None:
    if not self:
        return
    vec = np.zeros((3,), dtype=np.float32)
    if self.enemy.health < 0:
        self.monsterinfo.currentmove = tank_move_attack_strike
        self.monsterinfo.aiflags &= ~AI_BRUTAL
        return
    vectors.vector_subtract(self.enemy.s.origin, self.s.origin, vec)
    range = vectors.vector_length(vec)
    r = random(game)
    if range <= 125:
        if r < 0.4:
            self.monsterinfo.currentmove = tank_move_attack_chain
        else:
            self.monsterinfo.currentmove = tank_move_attack_blast
    elif range <= 250:
        if r < 0.5:
            self.monsterinfo.currentmove = tank_move_attack_chain
        else:
            self.monsterinfo.currentmove = tank_move_attack_blast
    else:
        if r < 0.33:
            self.monsterinfo.currentmove = tank_move_attack_chain
        elif r < 0.66:
            self.monsterinfo.currentmove = tank_move_attack_pre_rocket
            self.pain_debounce_time = game.level.time + 5.0  # no pain for a while
        else:
            self.monsterinfo.currentmove = tank_move_attack_blast


def tank_dead(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.mins[:] = (-16, -16, -16)
    self.maxs[:] = (16, 16, -0)
    self.movetype = MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    self.nextthink = 0
    game.gi.linkentity(self)


def tank_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
             point: Any) -> None:
    if not self:
        return
    # check for gib
    if self.health <= self.gib_health:
        game.gi.sound(self, CHAN_VOICE, game.gi.soundindex("misc/udeath.wav"), 1,
                      ATTN_NORM, 0)
        throw_gib(game, self, "models/objects/gibs/sm_meat/tris.md2", damage, GIB_ORGANIC)
        for _ in range(4):
            throw_gib(game, self, "models/objects/gibs/sm_metal/tris.md2", damage, GIB_METALLIC)
        throw_gib(game, self, "models/objects/gibs/chest/tris.md2", damage, GIB_ORGANIC)
        throw_head(game, self, "models/objects/gibs/gear/tris.md2", damage, GIB_METALLIC)
        self.deadflag = DEAD_DEAD
        return
    if self.deadflag == DEAD_DEAD:
        return
    # regular death
    game.gi.sound(self, CHAN_VOICE, sounds.die, 1, ATTN_NORM, 0)
    self.deadflag = DEAD_DEAD
    self.takedamage = DAMAGE_YES
    self.monsterinfo.currentmove = tank_move_death


def spawn_monster_tank(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.deathmatch.value:
        free_edict(game, self)
        return
    self.s.modelindex = game.gi.modelindex("models/monsters/tank/tris.md2")
    self.mins[:] = (-32, -32, -16)
    self.maxs[:] = (32, 32, 72)
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    sounds.load(game)
    game.gi.soundindex("tank/tnkatck1.wav")
    game.gi.soundindex("tank/tnkatk2a.wav")
    game.gi.soundindex("tank/tnkatk2b.wav")
    game.gi.soundindex("tank/tnkatk2c.wav")
    game.gi.soundindex("tank/tnkatk2d.wav")
    game.gi.soundindex("tank/tnkatk2e.wav")
    game.gi.soundindex("tank/tnkatck3.wav")
    if (self.classname == "monster_tank_commander"):
        self.health = 1000
        self.gib_health = -225
    else:
        self.health = 750
        self.gib_health = -200
    self.mass = 500
    self.pain = tank_pain
    self.die = tank_die
    self.monsterinfo.stand = tank_stand
    self.monsterinfo.walk = tank_walk
    self.monsterinfo.run = tank_run
    self.monsterinfo.dodge = None
    self.monsterinfo.attack = tank_attack
    self.monsterinfo.melee = None
    self.monsterinfo.sight = tank_sight
    self.monsterinfo.idle = tank_idle
    game.gi.linkentity(self)
    self.monsterinfo.currentmove = tank_move_stand
    self.monsterinfo.scale = tank_frames.MODEL_SCALE
    walkmonster_start(game, self)
    if (self.classname == "monster_tank_commander"):
        self.s.skinnum = 2


# the moves

_frame = tank_frames
tank_move_stand = Move(_frame.FRAME_stand01, _frame.FRAME_stand30, frames(ai_stand, count=30))
tank_move_start_walk = Move(_frame.FRAME_walk01, _frame.FRAME_walk04,
                            frames(ai_walk, 0, 6, 6, 11, think={3: tank_footstep}), tank_walk)
tank_move_walk = Move(_frame.FRAME_walk05, _frame.FRAME_walk20,
                      frames(ai_walk, 4, 5, 3, 2, 5, 5, 4, 4, 3, 5, 4, 5, 7, 7, 6, 6,
                             think={7: tank_footstep, 15: tank_footstep}))
tank_move_stop_walk = Move(_frame.FRAME_walk21, _frame.FRAME_walk25,
                           frames(ai_walk, 3, 3, 2, 2, 4, think={4: tank_footstep}), tank_stand)
tank_move_start_run = Move(_frame.FRAME_walk01, _frame.FRAME_walk04,
                           frames(ai_run, 0, 6, 6, 11, think={3: tank_footstep}), tank_run)
tank_move_run = Move(_frame.FRAME_walk05, _frame.FRAME_walk20,
                     frames(ai_run, 4, 5, 3, 2, 5, 5, 4, 4, 3, 5, 4, 5, 7, 7, 6, 6,
                            think={7: tank_footstep, 15: tank_footstep}))
tank_move_stop_run = Move(_frame.FRAME_walk21, _frame.FRAME_walk25,
                          frames(ai_run, 3, 3, 2, 2, 4, think={4: tank_footstep}), tank_walk)
tank_move_pain1 = Move(_frame.FRAME_pain101, _frame.FRAME_pain104,
                       frames(ai_move, count=4), tank_run)
tank_move_pain2 = Move(_frame.FRAME_pain201, _frame.FRAME_pain205,
                       frames(ai_move, count=5), tank_run)
tank_move_pain3 = Move(_frame.FRAME_pain301, _frame.FRAME_pain316,
                       frames(ai_move, -7, 0, 0, 0, 2, 0, 0, 3, 0, 2, count=16,
                              think={15: tank_footstep}), tank_run)
tank_move_attack_blast = Move(_frame.FRAME_attak101, _frame.FRAME_attak116,
                              frames(ai_charge, 0, 0, 0, 0, -1, -2, -1, -1, count=16,
                                     think={9: tank_blaster, 12: tank_blaster, 15: tank_blaster}),
                              tank_reattack_blaster)
tank_move_reattack_blast = Move(_frame.FRAME_attak111, _frame.FRAME_attak116,
                                frames(ai_charge, count=6,
                                       think={2: tank_blaster, 5: tank_blaster}),
                                tank_reattack_blaster)
tank_move_attack_post_blast = Move(_frame.FRAME_attak117, _frame.FRAME_attak122,
                                   frames(ai_move, 0, 0, 2, 3, 2, -2, think={5: tank_footstep}),
                                   tank_run)
tank_move_attack_strike = Move(_frame.FRAME_attak201, _frame.FRAME_attak238,
                               frames(ai_move, 3, 2, 2, 1, 6, 7, 9, 2, 1, 2, 2, 2, 0, 0, 0, 0, -2,
                                      -2, 0, 0, 0, 0, 0, 0, 0, 0, 0, -1, -1, -1, -1, -1, -3, -10,
                                      -10, -2, -3, -2, think={6: tank_footstep, 10: tank_footstep,
                                      18: tank_windup, 25: tank_strike, 37: tank_footstep}),
                               tank_poststrike)
tank_move_attack_pre_rocket = Move(_frame.FRAME_attak301, _frame.FRAME_attak321,
                                   frames(ai_charge, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 2, 7, 7,
                                          7, 0, 0, 0, 0, -3, think={15: tank_footstep}),
                                   tank_doattack_rocket)
tank_move_attack_fire_rocket = Move(_frame.FRAME_attak322, _frame.FRAME_attak330,
                                    frames(ai_charge, -3, 0, 0, 0, 0, 0, 0, 0, -1,
                                           think={2: tank_rocket, 5: tank_rocket, 8: tank_rocket}),
                                    tank_refire_rocket)
tank_move_attack_post_rocket = Move(_frame.FRAME_attak331, _frame.FRAME_attak353,
                                    frames(ai_charge, 0, -1, -1, 0, 2, 3, 4, 2, 0, 0, 0, -9, -8,
                                           -7, -1, -1, count=23, think={15: tank_footstep}),
                                    tank_run)
tank_move_attack_chain = Move(_frame.FRAME_attak401, _frame.FRAME_attak429,
                              frames(ai_charge, count=5) +
                              frames(None, count=19,
                                     think=dict.fromkeys(range(19), tank_machine_gun)) +
                              frames(ai_charge, count=5), tank_run)
tank_move_death = Move(_frame.FRAME_death101, _frame.FRAME_death132,
                       frames(ai_move, -7, -2, -2, 1, 3, 6, 1, 1, 2, 0, 0, 0, -2, 0, 0, -3, 0, 0,
                              0, 0, 0, 0, -4, -6, -4, -5, -7, -15, -5, count=32,
                              think={27: tank_thud}), tank_dead)
