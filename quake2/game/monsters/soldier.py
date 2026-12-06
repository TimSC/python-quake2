"""The soldiers (Yamagi's monster/soldier/soldier.c): the light soldier's
blaster, the soldier's shotgun and the machinegun soldier (ss).

The functions keep their C names: the save games name the callbacks and the
moves, and the spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game.damage import (
    DEFAULT_BULLET_HSPREAD,
    DEFAULT_BULLET_VSPREAD,
    DEFAULT_SHOTGUN_COUNT,
    DEFAULT_SHOTGUN_HSPREAD,
    DEFAULT_SHOTGUN_VSPREAD,
    GIB_ORGANIC,
)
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
from quake2.game.monsters import ai, soldier_frames
from quake2.game.monsters.ai import ai_charge, ai_move, ai_run, ai_stand, ai_walk
from quake2.game.monsters.animation import Move, frames
from quake2.game.monsters.common import (
    monster_fire_blaster,
    monster_fire_bullet,
    monster_fire_shotgun,
    walkmonster_start,
)
from quake2.game.monsters.info import (
    AI_DUCKED,
    AI_HOLD_FRAME,
    AI_STAND_GROUND,
    RANGE_MELEE,
    RANGE_MID,
)
from quake2.game.monsters.sounds import Footsteps, Sounds
from quake2.game.random_numbers import crandom, random
from quake2.game.state import FRAMETIME, SKILL_EASY, SKILL_HARD, SKILL_HARDPLUS, SKILL_MEDIUM
from quake2.game.utils import free_edict, project_source, vector_to_angles
from quake2.shared import monster_flashes, vectors
from quake2.shared.effects import EF_BLASTER
from quake2.shared.game_api import ATTN_IDLE, ATTN_NORM, CHAN_VOICE, CHAN_WEAPON
from quake2.shared.monster_flashes import MONSTER_FLASH_OFFSET

if TYPE_CHECKING:
    from quake2.game.main import Game

sounds = Sounds(idle="soldier/solidle1.wav", sight1="soldier/solsght1.wav",
                sight2="soldier/solsrch1.wav", cock="infantry/infatck3.wav",
                pain_light="soldier/solpain2.wav", death_light="soldier/soldeth2.wav",
                pain="soldier/solpain1.wav", death="soldier/soldeth1.wav",
                pain_ss="soldier/solpain3.wav", death_ss="soldier/soldeth3.wav")
footsteps = Footsteps("player/step1.wav", "player/step2.wav", "player/step3.wav",
                      "player/step4.wav")


def _flashes(weapon: str) -> tuple[int, ...]:
    """The eight soldiers' flash numbers for the weapon, by skin."""
    return tuple(getattr(monster_flashes, f"MZ2_SOLDIER_{weapon}_{i}") for i in range(1, 9))


blaster_flash = _flashes("BLASTER")
shotgun_flash = _flashes("SHOTGUN")
machinegun_flash = _flashes("MACHINEGUN")


def soldier_footstep(game: "Game", self: Edict) -> None:
    footsteps.play(game, self)


def soldier_idle(game: "Game", self: Edict) -> None:
    if not self:
        return
    if random(game) > 0.8:
        game.gi.sound(self, CHAN_VOICE, sounds.idle, 1, ATTN_IDLE, 0)


def soldier_cock(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.s.frame == soldier_frames.FRAME_stand322:
        game.gi.sound(self, CHAN_WEAPON, sounds.cock, 1, ATTN_IDLE, 0)
    else:
        game.gi.sound(self, CHAN_WEAPON, sounds.cock, 1, ATTN_NORM, 0)


def soldier_stand(game: "Game", self: Edict) -> None:
    if not self:
        return
    if (self.monsterinfo.currentmove == soldier_move_stand3) or (random(game) < 0.8):
        self.monsterinfo.currentmove = soldier_move_stand1
    else:
        self.monsterinfo.currentmove = soldier_move_stand3


def soldier_walk1_random(game: "Game", self: Edict) -> None:
    if not self:
        return
    if random(game) > 0.1:
        self.monsterinfo.nextframe = soldier_frames.FRAME_walk101


def soldier_walk(game: "Game", self: Edict) -> None:
    if not self:
        return
    if random(game) < 0.5:
        self.monsterinfo.currentmove = soldier_move_walk1
    else:
        self.monsterinfo.currentmove = soldier_move_walk2


def soldier_run(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = soldier_move_stand1
        return
    if self.monsterinfo.currentmove == soldier_move_walk1 or \
        self.monsterinfo.currentmove == soldier_move_walk2 or \
        self.monsterinfo.currentmove == soldier_move_start_run:
        self.monsterinfo.currentmove = soldier_move_run
    else:
        self.monsterinfo.currentmove = soldier_move_start_run


def soldier_pain(game: "Game", self: Edict, other: Edict, kick: float, damage: int) -> None:
    if not self:
        return
    if self.health < (self.max_health / 2):
        self.s.skinnum |= 1
    if game.level.time < self.pain_debounce_time:
        if self.velocity[2] > 100 and self.monsterinfo.currentmove in (
                soldier_move_pain1, soldier_move_pain2, soldier_move_pain3):
            self.monsterinfo.currentmove = soldier_move_pain4
        return
    self.pain_debounce_time = game.level.time + 3
    n = self.s.skinnum | 1
    if n == 1:
        game.gi.sound(self, CHAN_VOICE, sounds.pain_light, 1, ATTN_NORM, 0)
    elif n == 3:
        game.gi.sound(self, CHAN_VOICE, sounds.pain, 1, ATTN_NORM, 0)
    else:
        game.gi.sound(self, CHAN_VOICE, sounds.pain_ss, 1, ATTN_NORM, 0)
    if self.velocity[2] > 100:
        self.monsterinfo.currentmove = soldier_move_pain4
        return
    if game.skill.value == SKILL_HARDPLUS:
        return
        # no pain anims in nightmare
    r = random(game)
    if r < 0.33:
        self.monsterinfo.currentmove = soldier_move_pain1
    elif r < 0.66:
        self.monsterinfo.currentmove = soldier_move_pain2
    else:
        self.monsterinfo.currentmove = soldier_move_pain3


def soldier_fire(game: "Game", self: Edict, flash_number: Any) -> None:
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    up = np.zeros((3,), dtype=np.float32)
    aim = np.zeros((3,), dtype=np.float32)
    end = np.zeros((3,), dtype=np.float32)
    if not self:
        return
    if self.s.skinnum < 2:
        flash_index = blaster_flash[flash_number]
    elif self.s.skinnum < 4:
        flash_index = shotgun_flash[flash_number]
    else:
        flash_index = machinegun_flash[flash_number]
    vectors.angle_vectors(self.s.angles, forward, right, None)
    start = project_source(self.s.origin, MONSTER_FLASH_OFFSET[flash_index], forward, right)
    if (flash_number == 5) or (flash_number == 6):
        aim[:] = forward
    else:
        end[:] = self.enemy.s.origin
        end[2] += self.enemy.viewheight
        vectors.vector_subtract(end, start, aim)
        dir = vector_to_angles(aim)
        vectors.angle_vectors(dir, forward, right, up)
        r = crandom(game) * 1000
        u = crandom(game) * 500
        vectors.vector_ma(start, 8192, forward, end)
        vectors.vector_ma(end, r, right, end)
        vectors.vector_ma(end, u, up, end)
        vectors.vector_subtract(end, start, aim)
        vectors.vector_normalize(aim)
    if self.s.skinnum <= 1:
        monster_fire_blaster(game, self, start, aim, 5, 600, flash_index, EF_BLASTER)
    elif self.s.skinnum <= 3:
        monster_fire_shotgun(game, self, start, aim, 2, 1, DEFAULT_SHOTGUN_HSPREAD,
                             DEFAULT_SHOTGUN_VSPREAD, DEFAULT_SHOTGUN_COUNT,
                             flash_index)
    else:
        if not (self.monsterinfo.aiflags & AI_HOLD_FRAME):
            pause = (3 + game.random.randk() % 8) * FRAMETIME
            self.monsterinfo.pausetime = game.level.time + pause
        monster_fire_bullet(game, self, start, aim, 2, 4, DEFAULT_BULLET_HSPREAD,
                            DEFAULT_BULLET_VSPREAD,
                            flash_index)
        if game.level.time >= self.monsterinfo.pausetime:
            self.monsterinfo.aiflags &= ~AI_HOLD_FRAME
        else:
            self.monsterinfo.aiflags |= AI_HOLD_FRAME


def soldier_fire1(game: "Game", self: Edict) -> None:
    if not self:
        return
    soldier_fire(game, self, 0)


def soldier_attack1_refire1(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.s.skinnum > 1:
        return
    if self.enemy.health <= 0:
        return
    if (game.skill.value == SKILL_HARDPLUS and random(game) < 0.5) or (
            ai.ai_range(self, self.enemy) == RANGE_MELEE):
        self.monsterinfo.nextframe = soldier_frames.FRAME_attak102
    else:
        self.monsterinfo.nextframe = soldier_frames.FRAME_attak110


def soldier_attack1_refire2(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.s.skinnum < 2:
        return
    if self.enemy.health <= 0:
        return
    if (game.skill.value == SKILL_HARDPLUS and random(game) < 0.5) or (
            ai.ai_range(self, self.enemy) == RANGE_MELEE):
        self.monsterinfo.nextframe = soldier_frames.FRAME_attak102


def soldier_fire2(game: "Game", self: Edict) -> None:
    if not self:
        return
    soldier_fire(game, self, 1)


def soldier_attack2_refire1(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.s.skinnum > 1:
        return
    if self.enemy.health <= 0:
        return
    if (game.skill.value == SKILL_HARDPLUS and random(game) < 0.5) or (
            ai.ai_range(self, self.enemy) == RANGE_MELEE):
        self.monsterinfo.nextframe = soldier_frames.FRAME_attak204
    else:
        self.monsterinfo.nextframe = soldier_frames.FRAME_attak216


def soldier_attack2_refire2(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.s.skinnum < 2:
        return
    if self.enemy.health <= 0:
        return
    if (game.skill.value == SKILL_HARDPLUS and random(game) < 0.5) or (
            ai.ai_range(self, self.enemy) == RANGE_MELEE):
        self.monsterinfo.nextframe = soldier_frames.FRAME_attak204


def soldier_duck_down(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_DUCKED:
        return
    self.monsterinfo.aiflags |= AI_DUCKED
    self.maxs[2] -= 32
    self.takedamage = DAMAGE_YES
    self.monsterinfo.pausetime = game.level.time + 1
    game.gi.linkentity(self)


def soldier_duck_up(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.aiflags &= ~AI_DUCKED
    self.maxs[2] += 32
    self.takedamage = DAMAGE_AIM
    game.gi.linkentity(self)


def soldier_fire3(game: "Game", self: Edict) -> None:
    if not self:
        return
    soldier_duck_down(game, self)
    soldier_fire(game, self, 2)


def soldier_attack3_refire(game: "Game", self: Edict) -> None:
    if not self:
        return
    if (game.level.time + 0.4) < self.monsterinfo.pausetime:
        self.monsterinfo.nextframe = soldier_frames.FRAME_attak303


def soldier_fire4(game: "Game", self: Edict) -> None:
    if not self:
        return
    soldier_fire(game, self, 3)


def soldier_fire8(game: "Game", self: Edict) -> None:
    if not self:
        return
    soldier_fire(game, self, 7)


def soldier_attack6_refire(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.enemy.health <= 0:
        return
    if ai.ai_range(self, self.enemy) < RANGE_MID:
        return
    if game.skill.value == SKILL_HARDPLUS:
        self.monsterinfo.nextframe = soldier_frames.FRAME_runs03


def soldier_attack(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.s.skinnum < 4:
        if random(game) < 0.5:
            self.monsterinfo.currentmove = soldier_move_attack1
        else:
            self.monsterinfo.currentmove = soldier_move_attack2
    else:
        self.monsterinfo.currentmove = soldier_move_attack4


def soldier_sight(game: "Game", self: Edict, other: Edict) -> None:
    if not self:
        return
    if random(game) < 0.5:
        game.gi.sound(self, CHAN_VOICE, sounds.sight1, 1, ATTN_NORM, 0)
    else:
        game.gi.sound(self, CHAN_VOICE, sounds.sight2, 1, ATTN_NORM, 0)
    if (game.skill.value > SKILL_EASY) and (ai.ai_range(self, self.enemy) >= RANGE_MID):
        if random(game) > 0.5:
            self.monsterinfo.currentmove = soldier_move_attack6


def soldier_duck_hold(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.level.time >= self.monsterinfo.pausetime:
        self.monsterinfo.aiflags &= ~AI_HOLD_FRAME
    else:
        self.monsterinfo.aiflags |= AI_HOLD_FRAME


def soldier_dodge(game: "Game", self: Edict, attacker: Edict, eta: float) -> None:
    if not self or not attacker:
        return
    r = random(game)
    if r > 0.25:
        return
    if not self.enemy:
        self.enemy = attacker
        ai.found_target(game, self)
    if game.skill.value == SKILL_EASY:
        self.monsterinfo.currentmove = soldier_move_duck
        return
    self.monsterinfo.pausetime = game.level.time + eta + 0.3
    r = random(game)
    if game.skill.value == SKILL_MEDIUM:
        if r > 0.33:
            self.monsterinfo.currentmove = soldier_move_duck
        else:
            self.monsterinfo.currentmove = soldier_move_attack3
        return
    if game.skill.value >= SKILL_HARD:
        if r > 0.66:
            self.monsterinfo.currentmove = soldier_move_duck
        else:
            self.monsterinfo.currentmove = soldier_move_attack3
        return
    self.monsterinfo.currentmove = soldier_move_attack3


def soldier_fire6(game: "Game", self: Edict) -> None:
    if not self:
        return
    soldier_fire(game, self, 5)


def soldier_fire7(game: "Game", self: Edict) -> None:
    if not self:
        return
    soldier_fire(game, self, 6)


def soldier_dead(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, -8)
    self.movetype = MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    self.nextthink = 0
    game.gi.linkentity(self)


def soldier_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
                point: Any) -> None:
    # check for gib
    if self.health <= self.gib_health:
        game.gi.sound(self, CHAN_VOICE, game.gi.soundindex("misc/udeath.wav"), 1,
                      ATTN_NORM, 0)
        for _ in range(3):
            throw_gib(game, self, "models/objects/gibs/sm_meat/tris.md2", damage, GIB_ORGANIC)
        throw_gib(game, self, "models/objects/gibs/chest/tris.md2", damage, GIB_ORGANIC)
        throw_head(game, self, "models/objects/gibs/head2/tris.md2", damage, GIB_ORGANIC)
        self.deadflag = DEAD_DEAD
        return
    if self.deadflag == DEAD_DEAD:
        return
    # regular death
    self.deadflag = DEAD_DEAD
    self.takedamage = DAMAGE_YES
    self.s.skinnum |= 1
    if self.s.skinnum == 1:
        game.gi.sound(self, CHAN_VOICE, sounds.death_light, 1, ATTN_NORM, 0)
    elif self.s.skinnum == 3:
        game.gi.sound(self, CHAN_VOICE, sounds.death, 1, ATTN_NORM, 0)
    else:
        game.gi.sound(self, CHAN_VOICE, sounds.death_ss, 1, ATTN_NORM, 0)
    if abs((self.s.origin[2] + self.viewheight) - point[2]) <= 4:
        # head shot
        self.monsterinfo.currentmove = soldier_move_death3
        return
    n = game.random.randk() % 5
    if n == 0:
        self.monsterinfo.currentmove = soldier_move_death1
    elif n == 1:
        self.monsterinfo.currentmove = soldier_move_death2
    elif n == 2:
        self.monsterinfo.currentmove = soldier_move_death4
    elif n == 3:
        self.monsterinfo.currentmove = soldier_move_death5
    else:
        self.monsterinfo.currentmove = soldier_move_death6


def spawn_monster_soldier_x(game: "Game", self: Edict) -> None:
    if not self:
        return
    # Force recaching at next footstep to ensure
    # that the sound indices are correct.
    footsteps.reset()
    self.s.modelindex = game.gi.modelindex("models/monsters/soldier/tris.md2")
    self.monsterinfo.scale = soldier_frames.MODEL_SCALE
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, 32)
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    sounds.load(game, "idle", "sight1", "sight2", "cock")
    self.mass = 100
    self.pain = soldier_pain
    self.die = soldier_die
    self.monsterinfo.stand = soldier_stand
    self.monsterinfo.walk = soldier_walk
    self.monsterinfo.run = soldier_run
    self.monsterinfo.dodge = soldier_dodge
    self.monsterinfo.attack = soldier_attack
    self.monsterinfo.melee = None
    self.monsterinfo.sight = soldier_sight
    game.gi.linkentity(self)
    self.monsterinfo.stand(game, self)
    walkmonster_start(game, self)


def spawn_monster_soldier_light(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.deathmatch.value:
        free_edict(game, self)
        return
    self.health = 20
    self.gib_health = -30
    spawn_monster_soldier_x(game, self)
    sounds.load(game, "pain_light", "death_light")
    footsteps.load(game)
    game.gi.modelindex("models/objects/laser/tris.md2")
    game.gi.soundindex("misc/lasfly.wav")
    game.gi.soundindex("soldier/solatck2.wav")
    self.s.skinnum = 0


def spawn_monster_soldier(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.deathmatch.value:
        free_edict(game, self)
        return
    self.health = 30
    self.gib_health = -30
    spawn_monster_soldier_x(game, self)
    sounds.load(game, "pain", "death")
    footsteps.load(game)
    game.gi.soundindex("soldier/solatck1.wav")
    self.s.skinnum = 2


def spawn_monster_soldier_ss(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.deathmatch.value:
        free_edict(game, self)
        return
    self.health = 40
    self.gib_health = -30
    spawn_monster_soldier_x(game, self)
    sounds.load(game, "pain_ss", "death_ss")
    footsteps.load(game)
    game.gi.soundindex("soldier/solatck3.wav")
    self.s.skinnum = 4


# the moves

_frame = soldier_frames
soldier_move_stand1 = Move(_frame.FRAME_stand101, _frame.FRAME_stand130,
                           frames(ai_stand, count=30, think={0: soldier_idle}), soldier_stand)
soldier_move_stand3 = Move(_frame.FRAME_stand301, _frame.FRAME_stand339,
                           frames(ai_stand, count=39, think={21: soldier_cock}), soldier_stand)
soldier_move_walk1 = Move(_frame.FRAME_walk101, _frame.FRAME_walk133,
                          frames(ai_walk, 3, 6, 2, 2, 2, 1, 6, 5, 3, -1, count=33,
                                 think={3: soldier_footstep, 8: soldier_footstep,
                                 9: soldier_walk1_random}))
soldier_move_walk2 = Move(_frame.FRAME_walk209, _frame.FRAME_walk218,
                          frames(ai_walk, 4, 4, 9, 8, 5, 1, 3, 7, 6, 7, think={0: soldier_footstep,
                                 4: soldier_footstep}))
soldier_move_start_run = Move(_frame.FRAME_run01, _frame.FRAME_run02,
                              frames(ai_run, 7, 5), soldier_run)
soldier_move_run = Move(_frame.FRAME_run03, _frame.FRAME_run08,
                        frames(ai_run, 10, 11, 11, 16, 10, 15, think={1: soldier_footstep,
                               4: soldier_footstep}))
soldier_move_pain1 = Move(_frame.FRAME_pain101, _frame.FRAME_pain105,
                          frames(ai_move, -3, 4, 1, 1, 0), soldier_run)
soldier_move_pain2 = Move(_frame.FRAME_pain201, _frame.FRAME_pain207,
                          frames(ai_move, -13, -1, 2, 4, 2, 3, 2), soldier_run)
soldier_move_pain3 = Move(_frame.FRAME_pain301, _frame.FRAME_pain318,
                          frames(ai_move, -8, 10, -4, -1, -3, 0, 3, 0, 0, 0, 0, 1, 0, 1, 2, 4, 3,
                                 2, think={2: soldier_footstep, 17: soldier_footstep}),
                          soldier_run)
soldier_move_pain4 = Move(_frame.FRAME_pain401, _frame.FRAME_pain417,
                          frames(ai_move, 0, 0, 0, -10, -6, 8, 4, 1, 0, 2, 5, 2, -1, -1, 3, 2, 0),
                          soldier_run)
soldier_move_attack1 = Move(_frame.FRAME_attak101, _frame.FRAME_attak112,
                            frames(ai_charge, count=12, think={2: soldier_fire1,
                                   5: soldier_attack1_refire1, 7: soldier_cock,
                                   8: soldier_attack1_refire2}), soldier_run)
soldier_move_attack2 = Move(_frame.FRAME_attak201, _frame.FRAME_attak218,
                            frames(ai_charge, count=18, think={4: soldier_fire2,
                                   7: soldier_attack2_refire1, 12: soldier_cock,
                                   14: soldier_attack2_refire2}), soldier_run)
soldier_move_attack3 = Move(_frame.FRAME_attak301, _frame.FRAME_attak309,
                            frames(ai_charge, count=9, think={2: soldier_fire3,
                                   5: soldier_attack3_refire, 6: soldier_duck_up}), soldier_run)
soldier_move_attack4 = Move(_frame.FRAME_attak401, _frame.FRAME_attak406,
                            frames(ai_charge, count=6, think={1: soldier_footstep,
                                   2: soldier_fire4, 5: soldier_footstep}), soldier_run)
soldier_move_attack6 = Move(_frame.FRAME_runs01, _frame.FRAME_runs14,
                            frames(ai_charge, 10, 4, 12, 11, 13, 18, 15, 14, 11, 8, 11, 12, 12, 17,
                                   think={2: soldier_footstep, 3: soldier_fire8,
                                   6: soldier_footstep, 9: soldier_footstep, 12: soldier_footstep,
                                   13: soldier_attack6_refire}), soldier_run)
soldier_move_duck = Move(_frame.FRAME_duck01, _frame.FRAME_duck05,
                         frames(ai_move, 5, -1, 1, 0, 5, think={0: soldier_duck_down,
                                1: soldier_duck_hold, 3: soldier_duck_up}), soldier_run)
soldier_move_death1 = Move(_frame.FRAME_death101, _frame.FRAME_death136,
                           frames(ai_move, 0, -10, -10, -10, -5, count=36,
                                  think={21: soldier_fire6, 24: soldier_fire7}), soldier_dead)
soldier_move_death2 = Move(_frame.FRAME_death201, _frame.FRAME_death235,
                           frames(ai_move, -5, -5, -5, count=35), soldier_dead)
soldier_move_death3 = Move(_frame.FRAME_death301, _frame.FRAME_death345,
                           frames(ai_move, -5, -5, -5, count=45), soldier_dead)
soldier_move_death4 = Move(_frame.FRAME_death401, _frame.FRAME_death453,
                           frames(ai_move, count=53), soldier_dead)
soldier_move_death5 = Move(_frame.FRAME_death501, _frame.FRAME_death524,
                           frames(ai_move, -5, -5, -5, count=24), soldier_dead)
soldier_move_death6 = Move(_frame.FRAME_death601, _frame.FRAME_death610,
                           frames(ai_move, count=10), soldier_dead)
