"""The medic (Yamagi's monster/medic/medic.c): a hyperblaster, and its cable
that brings dead monsters back.

The functions keep their C names: the save games name the callbacks and the
moves, and the spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game import spawn
from quake2.game.api import SVC_TEMP_ENTITY
from quake2.game.damage import GIB_ORGANIC
from quake2.game.edict import (
    DAMAGE_AIM,
    DAMAGE_YES,
    DEAD_DEAD,
    MOVETYPE_STEP,
    MOVETYPE_TOSS,
    SOLID_BBOX,
    SVF_DEADMONSTER,
    SVF_MONSTER,
    Edict,
)
from quake2.game.gibs import throw_gib, throw_head
from quake2.game.monsters import ai, medic_frames
from quake2.game.monsters.ai import (
    ai_charge,
    ai_move,
    ai_run,
    ai_stand,
    ai_walk,
    check_attack,
    found_target,
)
from quake2.game.monsters.animation import Move, frames
from quake2.game.monsters.common import monster_fire_blaster, walkmonster_start
from quake2.game.monsters.info import (
    AI_DUCKED,
    AI_GOOD_GUY,
    AI_HOLD_FRAME,
    AI_MEDIC,
    AI_RESURRECTING,
    AI_STAND_GROUND,
)
from quake2.game.monsters.sounds import Footsteps, Sounds
from quake2.game.random_numbers import random
from quake2.game.state import SKILL_HARDPLUS
from quake2.game.utils import find_radius, free_edict, project_source, vector_to_angles
from quake2.shared import vectors
from quake2.shared.contents import MASK_SHOT
from quake2.shared.effects import EF_BLASTER, EF_HYPERBLASTER, TempEvent
from quake2.shared.game_api import (
    ATTN_IDLE,
    ATTN_NORM,
    CHAN_AUTO,
    CHAN_VOICE,
    CHAN_WEAPON,
    Multicast,
)
from quake2.shared.monster_flashes import MONSTER_FLASH_OFFSET, MZ2_MEDIC_BLASTER_1

if TYPE_CHECKING:
    from quake2.game.main import Game

sounds = Sounds(idle1="medic/idle.wav", pain1="medic/medpain1.wav", pain2="medic/medpain2.wav",
                die="medic/meddeth1.wav", sight="medic/medsght1.wav", search="medic/medsrch1.wav",
                hook_launch="medic/medatck2.wav", hook_hit="medic/medatck3.wav",
                hook_heal="medic/medatck4.wav", hook_retract="medic/medatck5.wav")
footsteps = Footsteps("medic/step1.wav", "medic/step2.wav")

medic_cable_offsets = [
    np.array([45.0,  -9.2, 15.5], dtype=np.float32),
    np.array([48.4,  -9.7, 15.2], dtype=np.float32),
    np.array([47.8,  -9.8, 15.8], dtype=np.float32),
    np.array([47.3,  -9.3, 14.3], dtype=np.float32),
    np.array([45.4, -10.1, 13.1], dtype=np.float32),
    np.array([41.9, -12.7, 12.0], dtype=np.float32),
    np.array([37.8, -15.8, 11.2], dtype=np.float32),
    np.array([34.3, -18.4, 10.7], dtype=np.float32),
    np.array([32.7, -19.7, 10.4], dtype=np.float32),
    np.array([32.7, -19.7, 10.4], dtype=np.float32)
]


def medic_footstep(game: "Game", self: Edict) -> None:
    footsteps.play(game, self)


def medic_find_dead_monster(game: "Game", self: Edict) -> bool:
    if not self:
        return None
    ent = None
    best = None
    while True:
        ent = find_radius(game, ent, self.s.origin, 1024)
        if ent is None:
            break
        if ent == self:
            continue
        if not (ent.svflags & SVF_MONSTER):
            continue
        if ent.monsterinfo.aiflags & AI_GOOD_GUY:
            continue
        if ent.owner:
            continue
        if ent.health > 0:
            continue
        if ent.nextthink:
            continue
        if not ai.visible(game, self, ent):
            continue
        if not best:
            best = ent
            continue
        if ent.max_health <= best.max_health:
            continue
        best = ent
    return best


def medic_idle(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.idle1, 1, ATTN_IDLE, 0)
    ent = medic_find_dead_monster(game, self)
    if ent:
        self.enemy = ent
        self.enemy.owner = self
        self.monsterinfo.aiflags |= AI_MEDIC
        found_target(game, self)


def medic_search(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.search, 1, ATTN_IDLE, 0)
    if not self.oldenemy:
        ent = medic_find_dead_monster(game, self)
        if ent:
            self.oldenemy = self.enemy
            self.enemy = ent
            self.enemy.owner = self
            self.monsterinfo.aiflags |= AI_MEDIC
            found_target(game, self)


def medic_sight(game: "Game", self: Edict, other: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.sight, 1, ATTN_NORM, 0)


def medic_stand(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = medic_move_stand


def medic_walk(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = medic_move_walk


def medic_run(game: "Game", self: Edict) -> None:
    if not self:
        return
    if not (self.monsterinfo.aiflags & AI_MEDIC):
        ent = medic_find_dead_monster(game, self)
        if ent:
            self.oldenemy = self.enemy
            self.enemy = ent
            self.enemy.owner = self
            self.monsterinfo.aiflags |= AI_MEDIC
            found_target(game, self)
            return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = medic_move_stand
    else:
        self.monsterinfo.currentmove = medic_move_run


def medic_pain(game: "Game", self: Edict, other: Edict, kick: float, damage: int) -> None:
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
        self.monsterinfo.currentmove = medic_move_pain1
        game.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NORM, 0)
    else:
        self.monsterinfo.currentmove = medic_move_pain2
        game.gi.sound(self, CHAN_VOICE, sounds.pain2, 1, ATTN_NORM, 0)


def medic_fire_blaster(game: "Game", self: Edict) -> None:
    if not self:
        return
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    end = np.zeros((3,), dtype=np.float32)
    dir = np.zeros((3,), dtype=np.float32)
    if self.s.frame in (medic_frames.FRAME_attack9, medic_frames.FRAME_attack12):
        effect = EF_BLASTER
    elif self.s.frame in (medic_frames.FRAME_attack19, medic_frames.FRAME_attack22,
                          medic_frames.FRAME_attack25, medic_frames.FRAME_attack28):
        effect = EF_HYPERBLASTER
    else:
        effect = 0
    vectors.angle_vectors(self.s.angles, forward, right, None)
    start = project_source(self.s.origin, MONSTER_FLASH_OFFSET[MZ2_MEDIC_BLASTER_1],
                           forward, right)
    end[:] = self.enemy.s.origin
    end[2] += self.enemy.viewheight
    vectors.vector_subtract(end, start, dir)
    monster_fire_blaster(game, self, start, dir, 2, 1000, MZ2_MEDIC_BLASTER_1, effect)


def medic_dead(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, -8)
    self.movetype = MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    self.nextthink = 0
    game.gi.linkentity(self)


def medic_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
              point: Any) -> None:
    # if we had a pending patient, free him up for another medic
    if not self:
        return
    if (self.enemy) and (self.enemy.owner == self):
        self.enemy.owner = None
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
    self.monsterinfo.currentmove = medic_move_death


def medic_duck_down(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_DUCKED:
        return
    self.monsterinfo.aiflags |= AI_DUCKED
    self.maxs[2] -= 32
    self.takedamage = DAMAGE_YES
    self.monsterinfo.pausetime = game.level.time + 1
    game.gi.linkentity(self)


def medic_duck_hold(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.level.time >= self.monsterinfo.pausetime:
        self.monsterinfo.aiflags &= ~AI_HOLD_FRAME
    else:
        self.monsterinfo.aiflags |= AI_HOLD_FRAME


def medic_duck_up(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.aiflags &= ~AI_DUCKED
    self.maxs[2] += 32
    self.takedamage = DAMAGE_AIM
    game.gi.linkentity(self)


def medic_dodge(game: "Game", self: Edict, attacker: Edict, eta: float) -> None:
    if not self or not attacker:
        return
    if random(game) > 0.25:
        return
    if not self.enemy:
        self.enemy = attacker
        found_target(game, self)
    self.monsterinfo.currentmove = medic_move_duck


def medic_continue(game: "Game", self: Edict) -> None:
    if not self:
        return
    if ai.visible(game, self, self.enemy):
        if random(game) <= 0.95:
            self.monsterinfo.currentmove = medic_move_attack_hyper_blaster


def medic_hook_launch(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_WEAPON, sounds.hook_launch, 1, ATTN_NORM, 0)


def medic_cable_attack(game: "Game", self: Edict) -> None:
    if not self:
        return
    if not self.enemy.inuse:
        return
    offset = np.zeros((3,), dtype=np.float32)
    end = np.zeros((3,), dtype=np.float32)
    f = np.zeros((3,), dtype=np.float32)
    r = np.zeros((3,), dtype=np.float32)
    dir = np.zeros((3,), dtype=np.float32)
    vectors.angle_vectors(self.s.angles, f, r, None)
    vectors.vector_copy(medic_cable_offsets[self.s.frame - medic_frames.FRAME_attack42], offset)
    start = project_source(self.s.origin, offset, f, r)
    # check for max distance
    vectors.vector_subtract(start, self.enemy.s.origin, dir)
    distance = vectors.vector_length(dir)
    if distance > 256:
        return
    # check for min/max pitch
    angles = vector_to_angles(dir)
    if angles[0] < -180:
        angles[0] += 360
    if abs(angles[0]) > 45:
        return
    tr = game.gi.trace(start, None, None, self.enemy.s.origin, self, MASK_SHOT)
    if tr.fraction != 1.0 and tr.ent != self.enemy:
        return
    if self.s.frame == medic_frames.FRAME_attack43:
        game.gi.sound(self.enemy, CHAN_AUTO, sounds.hook_hit, 1, ATTN_NORM, 0)
        self.enemy.monsterinfo.aiflags |= AI_RESURRECTING
    elif self.s.frame == medic_frames.FRAME_attack50:
        self.enemy.spawnflags = 0
        self.enemy.monsterinfo.aiflags = 0
        self.enemy.target = None
        self.enemy.targetname = None
        self.enemy.combattarget = None
        self.enemy.deathtarget = None
        self.enemy.owner = self
        spawn.call_spawn(game, self.enemy)
        self.enemy.owner = None
        if self.enemy.think:
            self.enemy.nextthink = game.level.time
            self.enemy.think(game, self.enemy)
        self.enemy.monsterinfo.aiflags |= AI_RESURRECTING
        if self.oldenemy and self.oldenemy.client:
            self.enemy.enemy = self.oldenemy
            found_target(game, self.enemy)
    else:
        if self.s.frame == medic_frames.FRAME_attack44:
            game.gi.sound(self, CHAN_WEAPON, sounds.hook_heal, 1, ATTN_NORM, 0)
    # adjust start for beam origin being in middle of a segment
    vectors.vector_ma(start, 8, f, start)
    # adjust end z for end spot since the monster is currently dead
    end[:] = self.enemy.s.origin
    end[2] = self.enemy.absmin[2] + self.enemy.size[2] / 2
    game.gi.write_byte(SVC_TEMP_ENTITY)
    game.gi.write_byte(TempEvent.MEDIC_CABLE_ATTACK)
    game.gi.write_short(game.edicts.index(self))
    game.gi.write_position(start)
    game.gi.write_position(end)
    game.gi.multicast(self.s.origin, Multicast.PVS)


def medic_hook_retract(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_WEAPON, sounds.hook_retract, 1, ATTN_NORM, 0)
    self.enemy.monsterinfo.aiflags &= ~AI_RESURRECTING


def medic_attack(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_MEDIC:
        self.monsterinfo.currentmove = medic_move_attack_cable
    else:
        self.monsterinfo.currentmove = medic_move_attack_blaster


def medic_checkattack(game: "Game", self: Edict) -> bool:
    if not self:
        return False
    if self.monsterinfo.aiflags & AI_MEDIC:
        medic_attack(game, self)
        return True
    return check_attack(game, self)


def spawn_monster_medic(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.deathmatch.value:
        free_edict(game, self)
        return
    # Force recaching at next footstep to ensure
    # that the sound indices are correct.
    footsteps.reset()
    sounds.load(game)
    game.gi.soundindex("medic/medatck1.wav")
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.s.modelindex = game.gi.modelindex("models/monsters/medic/tris.md2")
    self.mins[:] = (-24, -24, -24)
    self.maxs[:] = (24, 24, 32)
    self.health = 300
    self.gib_health = -130
    self.mass = 400
    self.pain = medic_pain
    self.die = medic_die
    self.monsterinfo.stand = medic_stand
    self.monsterinfo.walk = medic_walk
    self.monsterinfo.run = medic_run
    self.monsterinfo.dodge = medic_dodge
    self.monsterinfo.attack = medic_attack
    self.monsterinfo.melee = None
    self.monsterinfo.sight = medic_sight
    self.monsterinfo.idle = medic_idle
    self.monsterinfo.search = medic_search
    self.monsterinfo.checkattack = medic_checkattack
    game.gi.linkentity(self)
    self.monsterinfo.currentmove = medic_move_stand
    self.monsterinfo.scale = medic_frames.MODEL_SCALE
    walkmonster_start(game, self)


# the moves

_frame = medic_frames
medic_move_stand = Move(_frame.FRAME_wait1, _frame.FRAME_wait90,
                        frames(ai_stand, count=90, think={0: medic_idle}))
medic_move_walk = Move(_frame.FRAME_walk1, _frame.FRAME_walk12,
                       frames(ai_walk, 6.2, 18.1, 1, 9, 10, 9, 11, 11.6, 2, 9.9, 14, 9.3,
                              think={1: medic_footstep, 7: medic_footstep}))
medic_move_run = Move(_frame.FRAME_run1, _frame.FRAME_run6,
                      frames(ai_run, 18, 22.5, 25.4, 23.4, 24, 35.6, think={0: medic_footstep,
                             4: medic_footstep}))
medic_move_pain1 = Move(_frame.FRAME_paina1, _frame.FRAME_paina8,
                        frames(ai_move, count=8), medic_run)
medic_move_pain2 = Move(_frame.FRAME_painb1, _frame.FRAME_painb15,
                        frames(ai_move, count=15, think={3: medic_footstep, 14: medic_footstep}),
                        medic_run)
medic_move_death = Move(_frame.FRAME_death1, _frame.FRAME_death30,
                        frames(ai_move, count=30), medic_dead)
medic_move_duck = Move(_frame.FRAME_duck1, _frame.FRAME_duck16,
                       frames(ai_move, *[-1] * 16, think={2: medic_duck_down, 3: medic_duck_hold,
                              6: medic_duck_up}), medic_run)
medic_move_attack_hyper_blaster = Move(_frame.FRAME_attack15, _frame.FRAME_attack30,
                                     frames(ai_charge, count=16, think={4: medic_fire_blaster,
                                            5: medic_fire_blaster, 6: medic_fire_blaster,
                                            7: medic_fire_blaster, 8: medic_fire_blaster,
                                            9: medic_fire_blaster, 10: medic_fire_blaster,
                                            11: medic_fire_blaster, 12: medic_fire_blaster,
                                            13: medic_fire_blaster, 14: medic_fire_blaster,
                                            15: medic_fire_blaster}), medic_run)
medic_move_attack_blaster = Move(_frame.FRAME_attack1, _frame.FRAME_attack14,
                                frames(ai_charge, 0, 5, 5, 3, 2, count=14,
                                       think={8: medic_fire_blaster, 11: medic_fire_blaster,
                                       13: medic_continue}), medic_run)
medic_move_attack_cable = Move(_frame.FRAME_attack33, _frame.FRAME_attack60,
                              frames(ai_move, 2, 3, 5, 4.4) +
                              frames(ai_charge, 4.7, 5, 6, 4, 0, think={3: medic_footstep}) +
                              frames(ai_move, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, -15, -1.5, -1.2, -3,
                                     -2, 0.3, 0.7, 1.2, 1.3, think={0: medic_hook_launch,
                                     1: medic_cable_attack, 2: medic_cable_attack,
                                     3: medic_cable_attack, 4: medic_cable_attack,
                                     5: medic_cable_attack, 6: medic_cable_attack,
                                     7: medic_cable_attack, 8: medic_cable_attack,
                                     9: medic_cable_attack, 10: medic_hook_retract,
                                     12: medic_footstep}), medic_run)
