"""The insane marines (Yamagi's monster/insane/insane.c): harmless, standing,
crawling, or crucified.

The functions keep their C names: the save games name the callbacks and the
moves, and the spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

from quake2.game.damage import GIB_ORGANIC
from quake2.game.edict import (
    DAMAGE_YES,
    DEAD_DEAD,
    FL_FLY,
    FL_NO_KNOCKBACK,
    MOVETYPE_STEP,
    MOVETYPE_TOSS,
    SOLID_BBOX,
    SVF_DEADMONSTER,
    Edict,
)
from quake2.game.gibs import throw_gib, throw_head
from quake2.game.monsters import insane_frames
from quake2.game.monsters.ai import ai_move, ai_stand, ai_walk
from quake2.game.monsters.animation import Move, frames
from quake2.game.monsters.common import flymonster_start, walkmonster_start
from quake2.game.monsters.info import AI_GOOD_GUY, AI_STAND_GROUND
from quake2.game.monsters.sounds import Footsteps, Sounds
from quake2.game.random_numbers import random
from quake2.game.state import SKILL_HARDPLUS
from quake2.game.utils import free_edict
from quake2.shared.game_api import ATTN_IDLE, CHAN_VOICE

if TYPE_CHECKING:
    from quake2.game.main import Game

sounds = Sounds(fist="insane/insane11.wav", shake="insane/insane5.wav", moan="insane/insane7.wav")
footsteps = Footsteps("player/step1.wav", "player/step2.wav", "player/step3.wav",
                      "player/step4.wav", volume=0.7)

SPAWNFLAG_CRUSIFIED = 8
sound_scream = [0] * 8


def insane_footstep(game: "Game", self: Edict) -> None:
    footsteps.play(game, self)


def insane_fist(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.fist, 1, ATTN_IDLE, 0)


def insane_shake(game: "Game", self: Edict) -> None:
    if not self:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.shake, 1, ATTN_IDLE, 0)


def insane_moan(game: "Game", self: Edict) -> None:
    if not self:
        return
    # suppress screaming so pain sound can play
    if self.fly_sound_debounce_time > game.level.time:
        return
    game.gi.sound(self, CHAN_VOICE, sounds.moan, 1, ATTN_IDLE, 0)


def insane_scream(game: "Game", self: Edict) -> None:
    if not self:
        return
    # suppress screaming so pain sound can play
    if self.fly_sound_debounce_time > game.level.time:
        return
    game.gi.sound(self, CHAN_VOICE, sound_scream[game.random.randk() % 8], 1, ATTN_IDLE, 0)


def insane_cross(game: "Game", self: Edict) -> None:
    if not self:
        return
    if random(game) < 0.8:
        self.monsterinfo.currentmove = insane_move_cross
    else:
        self.monsterinfo.currentmove = insane_move_struggle_cross


def insane_walk(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.spawnflags & 16:
        # Hold Ground?
        if self.s.frame == insane_frames.FRAME_cr_pain10:
            self.monsterinfo.currentmove = insane_move_down
            return
    if self.spawnflags & 4:
        self.monsterinfo.currentmove = insane_move_crawl
    elif random(game) <= 0.5:
        self.monsterinfo.currentmove = insane_move_walk_normal
    else:
        self.monsterinfo.currentmove = insane_move_walk_insane


def insane_run(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.spawnflags & 16:
        if self.s.frame == insane_frames.FRAME_cr_pain10:
            self.monsterinfo.currentmove = insane_move_down
            return
    if self.spawnflags & 4:
        self.monsterinfo.currentmove = insane_move_runcrawl
    elif game.random.frandk() <= 0.5:
        # Else, mix it up
        self.monsterinfo.currentmove = insane_move_run_normal
    else:
        self.monsterinfo.currentmove = insane_move_run_insane


def _crawling_or_on_the_ground(self: Edict) -> bool:
    frame = self.s.frame
    return (insane_frames.FRAME_crawl1 <= frame <= insane_frames.FRAME_crawl9
            or insane_frames.FRAME_stand99 <= frame <= insane_frames.FRAME_stand160)


def insane_pain(game: "Game", self: Edict, other: Edict, kick: float, damage: int) -> None:
    if not self:
        return
    if game.level.time < self.pain_debounce_time:
        return
    self.pain_debounce_time = game.level.time + 3
    r = 1 + (game.random.randk() & 1)
    bracket = next(b for b in (25, 50, 75, 100) if self.health < b or b == 100)
    game.gi.sound(self, CHAN_VOICE,
                  game.gi.soundindex(f"player/male/pain{bracket}_{r}.wav"),
                  1, ATTN_IDLE, 0)
    # suppress screaming and moaning for 1 second so pain sound plays
    self.fly_sound_debounce_time = game.level.time + 1
    if game.skill.value == SKILL_HARDPLUS:
        return
        # no pain anims in nightmare
    # Don't go into pain frames if crucified.
    if self.spawnflags & SPAWNFLAG_CRUSIFIED:
        self.monsterinfo.currentmove = insane_move_struggle_cross
        return
    if _crawling_or_on_the_ground(self):
        self.monsterinfo.currentmove = insane_move_crawl_pain
    else:
        self.monsterinfo.currentmove = insane_move_stand_pain


def insane_onground(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = insane_move_down


def insane_checkdown(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.spawnflags & 32:
        # Always stand
        return
    if random(game) < 0.3:
        if random(game) < 0.5:
            self.monsterinfo.currentmove = insane_move_uptodown
        else:
            self.monsterinfo.currentmove = insane_move_jumpdown


def insane_checkup(game: "Game", self: Edict) -> None:
    # If Hold_Ground and Crawl are set
    if not self:
        return
    if (self.spawnflags & 4) and (self.spawnflags & 16):
        return
    if random(game) < 0.5:
        self.monsterinfo.currentmove = insane_move_downtoup


def insane_stand(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.spawnflags & SPAWNFLAG_CRUSIFIED:
        # If crucified
        self.monsterinfo.currentmove = insane_move_cross
        self.monsterinfo.aiflags |= AI_STAND_GROUND
    elif (self.spawnflags & 4) and (self.spawnflags & 16):
        self.monsterinfo.currentmove = insane_move_down
    elif random(game) < 0.5:
        self.monsterinfo.currentmove = insane_move_stand_normal
    else:
        self.monsterinfo.currentmove = insane_move_stand_insane


def insane_dead(game: "Game", self: Edict) -> None:
    if not self:
        return
    if self.spawnflags & SPAWNFLAG_CRUSIFIED:
        self.flags |= FL_FLY
    else:
        self.mins[:] = (-16, -16, -24)
        self.maxs[:] = (16, 16, -8)
        self.movetype = MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    self.nextthink = 0
    game.gi.linkentity(self)


def insane_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
               point: Any) -> None:
    if not self:
        return
    if self.health <= self.gib_health:
        game.gi.sound(self, CHAN_VOICE, game.gi.soundindex("misc/udeath.wav"), 1,
                      ATTN_IDLE, 0)
        for _ in range(2):
            throw_gib(game, self, "models/objects/gibs/bone/tris.md2", damage, GIB_ORGANIC)
        for _ in range(4):
            throw_gib(game, self, "models/objects/gibs/sm_meat/tris.md2", damage, GIB_ORGANIC)
        throw_head(game, self, "models/objects/gibs/head2/tris.md2", damage, GIB_ORGANIC)
        self.deadflag = DEAD_DEAD
        return
    if self.deadflag == DEAD_DEAD:
        return
    game.gi.sound(self, CHAN_VOICE,
                  game.gi.soundindex(f"player/male/death{game.random.randk() % 4 + 1}.wav"),
                  1, ATTN_IDLE, 0)
    self.deadflag = DEAD_DEAD
    self.takedamage = DAMAGE_YES
    if self.spawnflags & SPAWNFLAG_CRUSIFIED:
        insane_dead(game, self)
    else:
        if _crawling_or_on_the_ground(self):
            self.monsterinfo.currentmove = insane_move_crawl_death
        else:
            self.monsterinfo.currentmove = insane_move_stand_death


def spawn_misc_insane(game: "Game", self: Edict) -> None:
    if not self:
        return
    if game.deathmatch.value:
        free_edict(game, self)
        return
    # Force recaching at next footstep to ensure
    # that the sound indices are correct.
    footsteps.reset()
    sounds.load(game)
    sound_scream[0] = game.gi.soundindex("insane/insane1.wav")
    sound_scream[1] = game.gi.soundindex("insane/insane2.wav")
    sound_scream[2] = game.gi.soundindex("insane/insane3.wav")
    sound_scream[3] = game.gi.soundindex("insane/insane4.wav")
    sound_scream[4] = game.gi.soundindex("insane/insane6.wav")
    sound_scream[5] = game.gi.soundindex("insane/insane8.wav")
    sound_scream[6] = game.gi.soundindex("insane/insane9.wav")
    sound_scream[7] = game.gi.soundindex("insane/insane10.wav")
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.s.modelindex = game.gi.modelindex("models/monsters/insane/tris.md2")
    self.mins[:] = (-16, -16, -24)
    self.maxs[:] = (16, 16, 32)
    self.health = 100
    self.gib_health = -50
    self.mass = 300
    self.pain = insane_pain
    self.die = insane_die
    self.monsterinfo.stand = insane_stand
    self.monsterinfo.walk = insane_walk
    self.monsterinfo.run = insane_run
    self.monsterinfo.dodge = None
    self.monsterinfo.attack = None
    self.monsterinfo.melee = None
    self.monsterinfo.sight = None
    self.monsterinfo.aiflags |= AI_GOOD_GUY
    game.gi.linkentity(self)
    if self.spawnflags & 16:
        # Stand Ground
        self.monsterinfo.aiflags |= AI_STAND_GROUND
    self.monsterinfo.currentmove = insane_move_stand_normal
    self.monsterinfo.scale = insane_frames.MODEL_SCALE
    if self.spawnflags & SPAWNFLAG_CRUSIFIED:
        # Crucified ?
        self.mins[:] = (-16, 0, 0)
        self.maxs[:] = (16, 8, 32)
        self.flags |= FL_NO_KNOCKBACK
        flymonster_start(game, self)
    else:
        walkmonster_start(game, self)
        self.s.skinnum = game.random.randk() % 3


# the moves

_frame = insane_frames
insane_move_stand_normal = Move(_frame.FRAME_stand60, _frame.FRAME_stand65,
                                frames(ai_stand, count=6, think={5: insane_checkdown}),
                                insane_stand)
insane_move_stand_insane = Move(_frame.FRAME_stand65, _frame.FRAME_stand94,
                                frames(ai_stand, count=30, think={0: insane_shake,
                                       29: insane_checkdown}), insane_stand)
insane_move_uptodown = Move(_frame.FRAME_stand1, _frame.FRAME_stand40,
                            frames(ai_move, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                                   0, 0, 2.7, 4.1, 6, 7.6, 3.6, count=40, think={7: insane_moan,
                                   27: insane_fist, 33: insane_fist}), insane_onground)
insane_move_downtoup = Move(_frame.FRAME_stand41, _frame.FRAME_stand59,
                            frames(ai_move, -0.7, -1.2, -1.5, -4.5, -3.5, -0.2, 0, -1.3, -3, -2, 0,
                                   0, 0, -3.3, -1.6, -0.3, count=19), insane_stand)
insane_move_jumpdown = Move(_frame.FRAME_stand96, _frame.FRAME_stand100,
                            frames(ai_move, 0.2, 11.5, 5.1, 7.1, 0), insane_onground)
insane_move_down = Move(_frame.FRAME_stand100, _frame.FRAME_stand160,
                        frames(ai_move, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, -1.7, -1.6, 0, 0, 0, 0, 0,
                               0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                               0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0.5, 0, -0.2, 0, 0.2, 0.4, 0.6, 0.8,
                               0.7, 0, think={16: insane_fist, 33: insane_moan, 53: insane_scream,
                               60: insane_checkup}), insane_onground)
insane_move_walk_normal = Move(_frame.FRAME_walk27, _frame.FRAME_walk39,
                               frames(ai_walk, 0, 2.5, 3.5, 1.7, 2.3, 2.4, 2.2, 4.2, 5.6, 3.3, 2.4,
                                      0.9, 0, think={0: insane_scream, 6: insane_footstep,
                                      12: insane_footstep}), insane_walk)
insane_move_run_normal = Move(_frame.FRAME_walk27, _frame.FRAME_walk39,
                              frames(ai_walk, 0, 2.5, 3.5, 1.7, 2.3, 2.4, 2.2, 4.2, 5.6, 3.3, 2.4,
                                     0.9, 0, think={0: insane_scream, 6: insane_footstep,
                                     12: insane_footstep}), insane_run)
insane_move_walk_insane = Move(_frame.FRAME_walk1, _frame.FRAME_walk26,
                               frames(ai_walk, 0, 3.4, 3.6, 2.9, 2.2, 2.6, 0, 0.7, 4.8, 5.3, 1.1,
                                      2, 0.5, 0, 0, 4.9, 6.7, 3.8, 2, 0.2, 0, 3.4, 6.4, 5, 1.8, 0,
                                      think={0: insane_scream, 6: insane_footstep,
                                      11: insane_footstep, 18: insane_footstep,
                                      24: insane_footstep}), insane_walk)
insane_move_run_insane = Move(_frame.FRAME_walk1, _frame.FRAME_walk26,
                              frames(ai_walk, 0, 3.4, 3.6, 2.9, 2.2, 2.6, 0, 0.7, 4.8, 5.3, 1.1, 2,
                                     0.5, 0, 0, 4.9, 6.7, 3.8, 2, 0.2, 0, 3.4, 6.4, 5, 1.8, 0,
                                     think={0: insane_scream, 6: insane_footstep,
                                     11: insane_footstep, 18: insane_footstep,
                                     24: insane_footstep}), insane_run)
insane_move_stand_pain = Move(_frame.FRAME_st_pain2, _frame.FRAME_st_pain12,
                              frames(ai_move, count=11, think={4: insane_footstep}), insane_run)
insane_move_stand_death = Move(_frame.FRAME_st_death2, _frame.FRAME_st_death18,
                               frames(ai_move, count=17), insane_dead)
insane_move_crawl = Move(_frame.FRAME_crawl1, _frame.FRAME_crawl9,
                         frames(ai_walk, 0, 1.5, 2.1, 3.6, 2, 0.9, 3, 3.4, 2.4,
                                think={0: insane_scream}))
insane_move_runcrawl = Move(_frame.FRAME_crawl1, _frame.FRAME_crawl9,
                            frames(ai_walk, 0, 1.5, 2.1, 3.6, 2, 0.9, 3, 3.4, 2.4,
                                   think={0: insane_scream}))
insane_move_crawl_pain = Move(_frame.FRAME_cr_pain2, _frame.FRAME_cr_pain10,
                              frames(ai_move, count=9), insane_run)
insane_move_crawl_death = Move(_frame.FRAME_cr_death10, _frame.FRAME_cr_death16,
                               frames(ai_move, count=7), insane_dead)
insane_move_cross = Move(_frame.FRAME_cross1, _frame.FRAME_cross15,
                         frames(ai_move, count=15, think={0: insane_moan}), insane_cross)
insane_move_struggle_cross = Move(_frame.FRAME_cross16, _frame.FRAME_cross30,
                                  frames(ai_move, count=15, think={0: insane_scream}),
                                  insane_cross)
