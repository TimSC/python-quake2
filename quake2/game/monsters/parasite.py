"""The parasite (Yamagi's monster/parasite/parasite.c): it drains its enemy
through its proboscis.

The functions keep their C names: the save games name the callbacks and the
moves, and the spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game.api import SVC_TEMP_ENTITY
from quake2.game.combat import deal_damage
from quake2.game.damage import DAMAGE_NO_KNOCKBACK, GIB_ORGANIC, MOD_UNKNOWN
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
from quake2.game.monsters import parasite_frames
from quake2.game.monsters.ai import ai_charge, ai_move, ai_run, ai_stand, ai_walk
from quake2.game.monsters.animation import Move, frames
from quake2.game.monsters.common import walkmonster_start
from quake2.game.monsters.info import AI_STAND_GROUND
from quake2.game.monsters.sounds import Sounds
from quake2.game.random_numbers import random
from quake2.game.state import SKILL_HARDPLUS
from quake2.game.utils import free_edict, project_source, vector_to_angles
from quake2.shared import vectors
from quake2.shared.contents import MASK_SHOT
from quake2.shared.effects import TempEvent
from quake2.shared.game_api import (
    ATTN_IDLE,
    ATTN_NORM,
    CHAN_AUTO,
    CHAN_BODY,
    CHAN_VOICE,
    CHAN_WEAPON,
    Multicast,
)
from quake2.shared.vectors import ORIGIN

if TYPE_CHECKING:
    from quake2.game.main import Game

sounds = Sounds(pain1="parasite/parpain1.wav", pain2="parasite/parpain2.wav",
                die="parasite/pardeth1.wav", launch="parasite/paratck1.wav",
                impact="parasite/paratck2.wav", suck="parasite/paratck3.wav",
                reelin="parasite/paratck4.wav", sight="parasite/parsght1.wav",
                tap="parasite/paridle1.wav", scratch="parasite/paridle2.wav",
                search="parasite/parsrch1.wav")


def parasite_launch(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_WEAPON, sounds.launch, 1, ATTN_NORM, 0)


def parasite_reel_in(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_WEAPON, sounds.reelin, 1, ATTN_NORM, 0)


def parasite_sight(game: "Game", self: Edict, other: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.sight, 1, ATTN_NORM, 0)


def parasite_tap(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_BODY, sounds.tap, 1, ATTN_IDLE, 0)


def parasite_footstep(game: "Game", self: Edict) -> None:
    if game.g_monsterfootsteps.value:
        parasite_tap(game, self)


def parasite_scratch(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_BODY, sounds.scratch, 1, ATTN_IDLE, 0)


def parasite_search(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.search, 1, ATTN_NORM, 0)


def parasite_end_fidget(self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = parasite_move_end_fidget


def parasite_do_fidget(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = parasite_move_fidget


def parasite_refidget(game: "Game", self: Edict) -> None:
    if not self:
        return
    if random(game) <= 0.8:
        self.monsterinfo.currentmove = parasite_move_fidget
    else:
        self.monsterinfo.currentmove = parasite_move_end_fidget


def parasite_idle(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = parasite_move_start_fidget


def parasite_stand(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = parasite_move_stand


def parasite_start_run(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = parasite_move_stand
    else:
        self.monsterinfo.currentmove = parasite_move_start_run


def parasite_run(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = parasite_move_stand
    else:
        self.monsterinfo.currentmove = parasite_move_run


def parasite_start_walk(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = parasite_move_start_walk


def parasite_walk(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = parasite_move_walk


def parasite_pain(game: "Game", self: Edict, other: Edict, kick: float, damage: int) -> None:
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
    if random(game) < 0.5:
        game.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NORM, 0)
    else:
        game.gi.sound(self, CHAN_VOICE, sounds.pain2, 1, ATTN_NORM, 0)
    self.monsterinfo.currentmove = parasite_move_pain1


def parasite_drain_attack_ok(start: Any, end: Any) -> bool:
    dir = np.zeros((3,), dtype=np.float32)
    # check for max distance
    vectors.vector_subtract(start, end, dir)
    if vectors.vector_length(dir) > 256:
        return False
    # check for min/max pitch
    angles = vector_to_angles(dir)
    if angles[0] < -180:
        angles[0] += 360
    if abs(angles[0]) > 30:
        return False
    return True


def parasite_drain_attack(game: "Game", self: Edict) -> None:
    if not self:
        return
    offset = np.zeros((3,), dtype=np.float32)
    f = np.zeros((3,), dtype=np.float32)
    r = np.zeros((3,), dtype=np.float32)
    end = np.zeros((3,), dtype=np.float32)
    dir = np.zeros((3,), dtype=np.float32)
    vectors.angle_vectors(self.s.angles, f, r, None)
    offset[:] = (24, 0, 6)
    start = project_source(self.s.origin, offset, f, r)
    end[:] = self.enemy.s.origin
    if not parasite_drain_attack_ok(start, end):
        end[2] = self.enemy.s.origin[2] + self.enemy.maxs[2] - 8
        if not parasite_drain_attack_ok(start, end):
            end[2] = self.enemy.s.origin[2] + self.enemy.mins[2] + 8
            if not parasite_drain_attack_ok(start, end):
                return
    end[:] = self.enemy.s.origin
    tr = game.gi.trace(start, None, None, end, self, MASK_SHOT)
    if tr.ent != self.enemy:
        return
    if self.s.frame == parasite_frames.FRAME_drain03:
        damage = 5
        game.gi.sound(self.enemy, CHAN_AUTO, sounds.impact, 1, ATTN_NORM, 0)
    else:
        if self.s.frame == parasite_frames.FRAME_drain04:
            game.gi.sound(self, CHAN_WEAPON, sounds.suck, 1, ATTN_NORM, 0)
        damage = 2
    game.gi.write_byte(SVC_TEMP_ENTITY)
    game.gi.write_byte(TempEvent.PARASITE_ATTACK)
    game.gi.write_short(game.edicts.index(self))
    game.gi.write_position(start)
    game.gi.write_position(end)
    game.gi.multicast(self.s.origin, Multicast.PVS)
    vectors.vector_subtract(start, end, dir)
    deal_damage(game, self.enemy, self, self, dir, self.enemy.s.origin, ORIGIN, damage, 0,
                DAMAGE_NO_KNOCKBACK, MOD_UNKNOWN)


def parasite_attack(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = parasite_move_drain


def parasite_dead(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, -8)
    self.movetype = MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    self.nextthink = 0
    game.gi.linkentity(self)


def parasite_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
                 point: Any) -> None:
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
    game.gi.sound(self, CHAN_VOICE, sounds.die, 1, ATTN_NORM, 0)
    self.deadflag = DEAD_DEAD
    self.takedamage = DAMAGE_YES
    self.monsterinfo.currentmove = parasite_move_death


def spawn_monster_parasite(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.deathmatch.value:
        free_edict(game, self)
        return
    sounds.load(game)
    self.s.modelindex = game.gi.modelindex("models/monsters/parasite/tris.md2")
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, 24)
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.health = 175
    self.gib_health = -50
    self.mass = 250
    self.viewheight = 16
    self.pain = parasite_pain
    self.die = parasite_die
    self.monsterinfo.stand = parasite_stand
    self.monsterinfo.walk = parasite_start_walk
    self.monsterinfo.run = parasite_start_run
    self.monsterinfo.attack = parasite_attack
    self.monsterinfo.sight = parasite_sight
    self.monsterinfo.idle = parasite_idle
    self.monsterinfo.search = parasite_search
    game.gi.linkentity(self)
    self.monsterinfo.currentmove = parasite_move_stand
    self.monsterinfo.scale = parasite_frames.MODEL_SCALE
    walkmonster_start(game, self)


# the moves

_frame = parasite_frames
parasite_move_start_fidget = Move(_frame.FRAME_stand18, _frame.FRAME_stand21,
                                  frames(ai_stand, count=4), parasite_do_fidget)
parasite_move_fidget = Move(_frame.FRAME_stand22, _frame.FRAME_stand27,
                            frames(ai_stand, count=6, think={0: parasite_scratch,
                                   3: parasite_scratch}), parasite_refidget)
parasite_move_end_fidget = Move(_frame.FRAME_stand28, _frame.FRAME_stand35,
                                frames(ai_stand, count=8, think={0: parasite_scratch}),
                                parasite_stand)
parasite_move_stand = Move(_frame.FRAME_stand01, _frame.FRAME_stand17,
                           frames(ai_stand, count=17, think={2: parasite_tap, 4: parasite_tap,
                                  8: parasite_tap, 10: parasite_tap, 14: parasite_tap,
                                  16: parasite_tap}), parasite_stand)
parasite_move_run = Move(_frame.FRAME_run03, _frame.FRAME_run09,
                         frames(ai_run, 30, 30, 22, 19, 24, 28, 25, think={2: parasite_footstep,
                                3: parasite_footstep, 5: parasite_footstep}))
parasite_move_start_run = Move(_frame.FRAME_run01, _frame.FRAME_run02,
                               frames(ai_run, 0, 30), parasite_run)
parasite_move_stop_run = Move(_frame.FRAME_run10, _frame.FRAME_run15,
                              frames(ai_run, 20, 20, 12, 10, 0, 0, think={2: parasite_footstep}))
parasite_move_walk = Move(_frame.FRAME_run03, _frame.FRAME_run09,
                          frames(ai_walk, 30, 30, 22, 19, 24, 28, 25, think={2: parasite_footstep,
                                 4: parasite_footstep, 5: parasite_footstep}), parasite_walk)
parasite_move_start_walk = Move(_frame.FRAME_run01, _frame.FRAME_run02,
                                frames(ai_walk, 0, 30, think={1: parasite_walk}))
parasite_move_stop_walk = Move(_frame.FRAME_run10, _frame.FRAME_run15,
                               frames(ai_walk, 20, 20, 12, 10, 0, 0, think={2: parasite_footstep}))
parasite_move_pain1 = Move(_frame.FRAME_pain101, _frame.FRAME_pain111,
                           frames(ai_move, 0, 0, 0, 0, 0, 0, 6, 16, -6, -7, 0), parasite_start_run)
parasite_move_drain = Move(_frame.FRAME_drain01, _frame.FRAME_drain18,
                           frames(ai_charge, 0, 0, 15, 0, 0, 0, 0, -2, -2, -3, -2, 0, -1, 0, -2,
                                  -2, -3, 0, think={0: parasite_launch, 2: parasite_drain_attack,
                                  3: parasite_drain_attack, 4: parasite_drain_attack,
                                  5: parasite_drain_attack, 6: parasite_drain_attack,
                                  7: parasite_drain_attack, 8: parasite_drain_attack,
                                  9: parasite_drain_attack, 10: parasite_drain_attack,
                                  11: parasite_drain_attack, 12: parasite_drain_attack,
                                  13: parasite_reel_in}), parasite_start_run)
parasite_move_break = Move(_frame.FRAME_break01, _frame.FRAME_break32,
                           frames(ai_charge, 0, -3, 1, 2, -3, 1, 1, 3, 0, -18, 3, 9, 6, 0, -18, 0,
                                  8, 9, 0, -18, 0, 0, 0, 0, 0, 0, 0, 4, 11, -2, -5, 1),
                           parasite_start_run)
parasite_move_death = Move(_frame.FRAME_death101, _frame.FRAME_death107,
                           frames(ai_move, count=7), parasite_dead)
