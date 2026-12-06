"""The boss2 hornet (Yamagi's monster/boss2/boss2.c): a flying boss with
rockets and two machineguns.

The functions keep their C names: the save games name the callbacks and the
moves, and the spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game.damage import DEFAULT_BULLET_HSPREAD, DEFAULT_BULLET_VSPREAD
from quake2.game.edict import (
    DAMAGE_NO,
    DEAD_DEAD,
    FL_FLY,
    FL_IMMUNE_LASER,
    MOVETYPE_STEP,
    MOVETYPE_TOSS,
    SOLID_BBOX,
    SVF_DEADMONSTER,
    Edict,
)
from quake2.game.monsters import boss2_frames
from quake2.game.monsters import supertank as m_supertank
from quake2.game.monsters.ai import (
    ai_charge,
    ai_move,
    ai_range,
    ai_run,
    ai_stand,
    ai_walk,
    infront,
)
from quake2.game.monsters.animation import Move, frames
from quake2.game.monsters.common import flymonster_start, monster_fire_bullet, monster_fire_rocket
from quake2.game.monsters.info import (
    AI_STAND_GROUND,
    AS_MELEE,
    AS_MISSILE,
    AS_SLIDING,
    AS_STRAIGHT,
    RANGE_FAR,
    RANGE_MELEE,
    RANGE_MID,
    RANGE_NEAR,
)
from quake2.game.monsters.sounds import Sounds
from quake2.game.random_numbers import random
from quake2.game.utils import free_edict, project_source, vector_to_yaw
from quake2.shared import vectors
from quake2.shared.contents import CONTENTS_LAVA, CONTENTS_MONSTER, CONTENTS_SLIME, CONTENTS_SOLID
from quake2.shared.game_api import ATTN_NONE, CHAN_VOICE
from quake2.shared.monster_flashes import (
    MONSTER_FLASH_OFFSET,
    MZ2_BOSS2_MACHINEGUN_L1,
    MZ2_BOSS2_MACHINEGUN_R1,
    MZ2_BOSS2_ROCKET_1,
    MZ2_BOSS2_ROCKET_2,
    MZ2_BOSS2_ROCKET_3,
    MZ2_BOSS2_ROCKET_4,
)

if TYPE_CHECKING:
    from quake2.game.main import Game

sounds = Sounds(pain1="bosshovr/bhvpain1.wav", pain2="bosshovr/bhvpain2.wav",
                pain3="bosshovr/bhvpain3.wav", death="bosshovr/bhvdeth1.wav",
                search1="bosshovr/bhvunqv1.wav")


def boss2_search(game: "Game", self: Edict) -> None:
    if not self:
        return
    if random(game) < 0.5:
        game.gi.sound(self, CHAN_VOICE, sounds.search1, 1, ATTN_NONE, 0)


def boss2_rocket(game: "Game", self: Edict) -> None:
    """A rocket from each of the four launchers at the enemy's eyes."""
    if not self:
        return
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    up = np.zeros((3,), dtype=np.float32)
    dir = np.zeros((3,), dtype=np.float32)
    vec = np.zeros((3,), dtype=np.float32)
    vectors.angle_vectors(self.s.angles, forward, right, up)
    for flash_number in (MZ2_BOSS2_ROCKET_1, MZ2_BOSS2_ROCKET_2, MZ2_BOSS2_ROCKET_3,
                         MZ2_BOSS2_ROCKET_4):
        start = project_source(self.s.origin, MONSTER_FLASH_OFFSET[flash_number],
                               forward, right)
        vec[:] = self.enemy.s.origin
        vec[2] += self.enemy.viewheight
        vectors.vector_subtract(vec, start, dir)
        vectors.vector_normalize(dir)
        monster_fire_rocket(game, self, start, dir, 50, 500, flash_number)


def _fire_bullet(game: "Game", self: Edict, flash_number: int) -> None:
    """A machinegun's bullet, aimed where the enemy was a fifth of a second ago
    (back along its velocity, as the C)."""
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    up = np.zeros((3,), dtype=np.float32)
    target = np.zeros((3,), dtype=np.float32)
    vectors.angle_vectors(self.s.angles, forward, right, up)
    start = project_source(self.s.origin, MONSTER_FLASH_OFFSET[flash_number], forward, right)
    vectors.vector_ma(self.enemy.s.origin, -0.2, self.enemy.velocity, target)
    target[2] += self.enemy.viewheight
    vectors.vector_subtract(target, start, forward)
    vectors.vector_normalize(forward)
    monster_fire_bullet(game, self, start, forward, 6, 4, DEFAULT_BULLET_HSPREAD,
                        DEFAULT_BULLET_VSPREAD,
                        flash_number)


def boss2_firebullet_right(game: "Game", self: Edict) -> None:
    if not self:
        return
    _fire_bullet(game, self, MZ2_BOSS2_MACHINEGUN_R1)


def boss2_firebullet_left(game: "Game", self: Edict) -> None:
    if not self:
        return
    _fire_bullet(game, self, MZ2_BOSS2_MACHINEGUN_L1)


def boss2_machine_gun(game: "Game", self: Edict) -> None:
    if not self:
        return
    boss2_firebullet_left(game, self)
    boss2_firebullet_right(game, self)


def boss2_stand(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = boss2_move_stand


def boss2_run(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = boss2_move_stand
    else:
        self.monsterinfo.currentmove = boss2_move_run


def boss2_walk(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = boss2_move_walk


def boss2_attack(game: "Game", self: Edict) -> None:
    if not self:
        return
    vec = np.zeros((3,), dtype=np.float32)
    vectors.vector_subtract(self.enemy.s.origin, self.s.origin, vec)
    range_ = vectors.vector_length(vec)
    if range_ <= 125:
        self.monsterinfo.currentmove = boss2_move_attack_pre_mg
    else:
        if random(game) <= 0.6:
            self.monsterinfo.currentmove = boss2_move_attack_pre_mg
        else:
            self.monsterinfo.currentmove = boss2_move_attack_rocket


def boss2_attack_mg(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = boss2_move_attack_mg


def boss2_reattack_mg(game: "Game", self: Edict) -> None:
    if not self:
        return
    if infront(self, self.enemy):
        if random(game) <= 0.7:
            self.monsterinfo.currentmove = boss2_move_attack_mg
        else:
            self.monsterinfo.currentmove = boss2_move_attack_post_mg
    else:
        self.monsterinfo.currentmove = boss2_move_attack_post_mg


def boss2_pain(game: "Game", self: Edict, other: Edict, kick: float, damage: int) -> None:
    if not self:
        return
    if self.health < (self.max_health // 2):
        self.s.skinnum = 1
    if game.level.time < self.pain_debounce_time:
        return
    self.pain_debounce_time = game.level.time + 3
    # American wanted these at no attenuation
    if damage < 10:
        game.gi.sound(self, CHAN_VOICE, sounds.pain3, 1, ATTN_NONE, 0)
        self.monsterinfo.currentmove = boss2_move_pain_light
    elif damage < 30:
        game.gi.sound(self, CHAN_VOICE, sounds.pain1, 1, ATTN_NONE, 0)
        self.monsterinfo.currentmove = boss2_move_pain_light
    else:
        game.gi.sound(self, CHAN_VOICE, sounds.pain2, 1, ATTN_NONE, 0)
        self.monsterinfo.currentmove = boss2_move_pain_heavy


def boss2_dead(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.mins[:] = (-56, -56, 0)
    self.maxs[:] = (56, 56, 80)
    self.movetype = MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    self.nextthink = 0
    game.gi.linkentity(self)


def boss2_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
              point: Any) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.death, 1, ATTN_NONE, 0)
    self.deadflag = DEAD_DEAD
    self.takedamage = DAMAGE_NO
    self.count = 0
    self.monsterinfo.currentmove = boss2_move_death


def boss2_checkattack(game: "Game", self: Edict) -> bool:
    spot1 = np.zeros((3,), dtype=np.float32)
    spot2 = np.zeros((3,), dtype=np.float32)
    temp = np.zeros((3,), dtype=np.float32)
    if not self:
        return False
    if self.enemy.health > 0:
        # see if any entities are in the way of the shot
        spot1[:] = self.s.origin
        spot1[2] += self.viewheight
        spot2[:] = self.enemy.s.origin
        spot2[2] += self.enemy.viewheight
        tr = game.gi.trace(spot1, None, None, spot2, self,
                           CONTENTS_SOLID | CONTENTS_MONSTER | CONTENTS_SLIME | CONTENTS_LAVA)
        # do we have a clear shot?
        if tr.ent != self.enemy:
            return False
    enemy_range = ai_range(self, self.enemy)
    vectors.vector_subtract(self.enemy.s.origin, self.s.origin, temp)
    enemy_yaw = vector_to_yaw(temp)
    self.ideal_yaw = enemy_yaw
    # melee attack
    if enemy_range == RANGE_MELEE:
        if self.monsterinfo.melee:
            self.monsterinfo.attack_state = AS_MELEE
        else:
            self.monsterinfo.attack_state = AS_MISSILE
        return True
    # missile attack
    if not self.monsterinfo.attack:
        return False
    if game.level.time < self.monsterinfo.attack_finished:
        return False
    if enemy_range == RANGE_FAR:
        return False
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        chance = 0.4
    elif enemy_range == RANGE_NEAR:
        chance = 0.8
    elif enemy_range == RANGE_MID:
        chance = 0.8
    else:
        return False
    if random(game) < chance:
        self.monsterinfo.attack_state = AS_MISSILE
        self.monsterinfo.attack_finished = game.level.time + 2 * random(game)
        return True
    if self.flags & FL_FLY:
        if random(game) < 0.3:
            self.monsterinfo.attack_state = AS_SLIDING
        else:
            self.monsterinfo.attack_state = AS_STRAIGHT
    return False


def spawn_monster_boss2(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.deathmatch.value:
        free_edict(game, self)
        return
    sounds.load(game)
    self.s.sound = game.gi.soundindex("bosshovr/bhvengn1.wav")
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.s.modelindex = game.gi.modelindex("models/monsters/boss2/tris.md2")
    self.mins[:] = (-56, -56, 0)
    self.maxs[:] = (56, 56, 80)
    self.health = 2000
    self.gib_health = -200
    self.mass = 1000
    self.flags |= FL_IMMUNE_LASER
    self.pain = boss2_pain
    self.die = boss2_die
    self.monsterinfo.stand = boss2_stand
    self.monsterinfo.walk = boss2_walk
    self.monsterinfo.run = boss2_run
    self.monsterinfo.attack = boss2_attack
    self.monsterinfo.search = boss2_search
    self.monsterinfo.checkattack = boss2_checkattack
    game.gi.linkentity(self)
    self.monsterinfo.currentmove = boss2_move_stand
    self.monsterinfo.scale = boss2_frames.MODEL_SCALE
    flymonster_start(game, self)


# the moves

_frame = boss2_frames
boss2_move_stand = Move(_frame.FRAME_stand30, _frame.FRAME_stand50, frames(ai_stand, count=21))
boss2_move_fidget = Move(_frame.FRAME_stand1, _frame.FRAME_stand30, frames(ai_stand, count=30))
boss2_move_walk = Move(_frame.FRAME_walk1, _frame.FRAME_walk20, frames(ai_walk, *[8] * 20))
boss2_move_run = Move(_frame.FRAME_walk1, _frame.FRAME_walk20, frames(ai_run, *[8] * 20))
boss2_move_attack_pre_mg = Move(_frame.FRAME_attack1, _frame.FRAME_attack9,
                                frames(ai_charge, *[1] * 9, think={8: boss2_attack_mg}))
boss2_move_attack_mg = Move(_frame.FRAME_attack10, _frame.FRAME_attack15,
                            frames(ai_charge, *[1] * 6,
                                   think={**dict.fromkeys(range(5), boss2_machine_gun),
                                          5: boss2_reattack_mg}))
boss2_move_attack_post_mg = Move(_frame.FRAME_attack16, _frame.FRAME_attack19,
                                 frames(ai_charge, *[1] * 4), boss2_run)
boss2_move_attack_rocket = Move(_frame.FRAME_attack20, _frame.FRAME_attack40,
                                frames(ai_charge, *[1] * 12) +
                                frames(ai_move, -20, think={0: boss2_rocket}) +
                                frames(ai_charge, *[1] * 8), boss2_run)
boss2_move_pain_heavy = Move(_frame.FRAME_pain2, _frame.FRAME_pain19,
                             frames(ai_move, count=18), boss2_run)
boss2_move_pain_light = Move(_frame.FRAME_pain20, _frame.FRAME_pain23,
                             frames(ai_move, count=4), boss2_run)
boss2_move_death = Move(_frame.FRAME_death2, _frame.FRAME_death50,
                        frames(ai_move, count=49, think={48: m_supertank.boss_explode}),
                        boss2_dead)
