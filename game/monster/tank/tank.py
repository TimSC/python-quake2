"""The tank and tank commander (Yamagi's monster/tank/tank.c): a blaster, a
machinegun and rockets.

The functions keep their C names: the save games name the callbacks and the
moves, and the spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import Any

import numpy as np

from common.header import shared
from common.header.shared import (
    ATTN_IDLE,
    ATTN_NORM,
    CHAN_BODY,
    CHAN_VOICE,
    CHAN_WEAPON,
    EF_BLASTER,
    MZ2_TANK_BLASTER_1,
    MZ2_TANK_BLASTER_2,
    MZ2_TANK_BLASTER_3,
    MZ2_TANK_MACHINEGUN_1,
    MZ2_TANK_ROCKET_1,
    MZ2_TANK_ROCKET_2,
    MZ2_TANK_ROCKET_3,
)
from common.shared import flash
from common.shared import shared as shared_c
from game import g_ai, g_main
from game.g_ai import ai_charge, ai_move, ai_run, ai_stand, ai_walk
from game.g_misc import ThrowGib, ThrowHead
from game.g_monster import (
    monster_fire_blaster,
    monster_fire_bullet,
    monster_fire_rocket,
    walkmonster_start,
)
from game.g_utils import G_FreeEdict, G_ProjectSource, vectoangles
from game.header import local
from game.header.game import SOLID_BBOX, SVF_DEADMONSTER
from game.header.local import (
    AI_BRUTAL,
    AI_STAND_GROUND,
    DEAD_DEAD,
    DEFAULT_BULLET_HSPREAD,
    DEFAULT_BULLET_VSPREAD,
    GIB_METALLIC,
    GIB_ORGANIC,
    MOVETYPE_STEP,
    MOVETYPE_TOSS,
    damage_t,
)
from game.monster.frames import Move, frames
from game.monster.sounds import Sounds
from game.monster.tank import tank_h

sounds = Sounds(pain="tank/tnkpain2.wav", thud="tank/tnkdeth2.wav", idle="tank/tnkidle1.wav",
                die="tank/death.wav", step="tank/step.wav", windup="tank/tnkatck4.wav",
                strike="tank/tnkatck5.wav",
                sight="tank/sight1.wav")

DAMAGE_YES = damage_t.DAMAGE_YES.value


def tank_sight(self: Any, other: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_VOICE, sounds.sight, 1, ATTN_NORM, 0)


def tank_footstep(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_BODY, sounds.step, 1, ATTN_NORM, 0)


def tank_thud(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_BODY, sounds.thud, 1, ATTN_NORM, 0)


def tank_windup(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_WEAPON, sounds.windup, 1, ATTN_NORM, 0)


def tank_idle(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_VOICE, sounds.idle, 1, ATTN_IDLE, 0)


def tank_stand(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = tank_move_stand


def tank_walk(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = tank_move_walk


def tank_run(self: Any) -> None:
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


def tank_pain(self: Any, other: Any, kick: float, damage: int) -> None:
    if not self:
        return
    if self.health < (self.max_health / 2):
        self.s.skinnum |= 1
    if damage <= 10:
        return
    if g_main.level.time < self.pain_debounce_time:
        return
    if damage <= 30:
        if local.random() > 0.2:
            return
    # If hard or nightmare, don't go into pain while attacking
    if g_main.skill.value >= local.SKILL_HARD:
        if (self.s.frame >= tank_h.FRAME_attak301) and (self.s.frame <= tank_h.FRAME_attak330):
            return
        if (self.s.frame >= tank_h.FRAME_attak101) and (self.s.frame <= tank_h.FRAME_attak116):
            return
    self.pain_debounce_time = g_main.level.time + 3
    g_main.gi.sound(self, CHAN_VOICE, sounds.pain, 1, ATTN_NORM, 0)
    if g_main.skill.value == local.SKILL_HARDPLUS:
        return
        # no pain anims in nightmare
    if damage <= 30:
        self.monsterinfo.currentmove = tank_move_pain1
    elif damage <= 60:
        self.monsterinfo.currentmove = tank_move_pain2
    else:
        self.monsterinfo.currentmove = tank_move_pain3


def TankBlaster(self: Any) -> None:  # noqa: N802
    if not self:
        return
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    start = np.zeros((3,), dtype=np.float32)
    end = np.zeros((3,), dtype=np.float32)
    dir = np.zeros((3,), dtype=np.float32)
    if self.s.frame == tank_h.FRAME_attak110:
        flash_number = MZ2_TANK_BLASTER_1
    elif self.s.frame == tank_h.FRAME_attak113:
        flash_number = MZ2_TANK_BLASTER_2
    else:
        # FRAME_attak116
        flash_number = MZ2_TANK_BLASTER_3
    shared_c.AngleVectors(self.s.angles, forward, right, None)
    G_ProjectSource(self.s.origin, flash.monster_flash_offset[flash_number], forward, right, start)
    end[:] = self.enemy.s.origin
    end[2] += self.enemy.viewheight
    shared.VectorSubtract(end, start, dir)
    monster_fire_blaster(self, start, dir, 30, 800, flash_number, EF_BLASTER)


def TankStrike(self: Any) -> None:  # noqa: N802
    g_main.gi.sound(self, CHAN_WEAPON, sounds.strike, 1, ATTN_NORM, 0)


def TankRocket(self: Any) -> None:  # noqa: N802
    if not self:
        return
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    start = np.zeros((3,), dtype=np.float32)
    dir = np.zeros((3,), dtype=np.float32)
    vec = np.zeros((3,), dtype=np.float32)
    if self.s.frame == tank_h.FRAME_attak324:
        flash_number = MZ2_TANK_ROCKET_1
    elif self.s.frame == tank_h.FRAME_attak327:
        flash_number = MZ2_TANK_ROCKET_2
    else:
        # FRAME_attak330
        flash_number = MZ2_TANK_ROCKET_3
    shared_c.AngleVectors(self.s.angles, forward, right, None)
    G_ProjectSource(self.s.origin, flash.monster_flash_offset[flash_number], forward, right, start)
    vec[:] = self.enemy.s.origin
    vec[2] += self.enemy.viewheight
    shared.VectorSubtract(vec, start, dir)
    shared_c.VectorNormalize(dir)
    monster_fire_rocket(self, start, dir, 50, 550, flash_number)


def TankMachineGun(self: Any) -> None:  # noqa: N802
    if not self:
        return
    dir = np.zeros((3,), dtype=np.float32)
    vec = np.zeros((3,), dtype=np.float32)
    start = np.zeros((3,), dtype=np.float32)
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    flash_number = MZ2_TANK_MACHINEGUN_1 + (self.s.frame - tank_h.FRAME_attak406)
    shared_c.AngleVectors(self.s.angles, forward, right, None)
    G_ProjectSource(self.s.origin, flash.monster_flash_offset[flash_number], forward, right, start)
    if self.enemy:
        vec[:] = self.enemy.s.origin
        vec[2] += self.enemy.viewheight
        shared.VectorSubtract(vec, start, vec)
        vectoangles(vec, vec)
        dir[0] = vec[0]
    else:
        dir[0] = 0
    if self.s.frame <= tank_h.FRAME_attak415:
        dir[1] = self.s.angles[1] - 8 * (self.s.frame - tank_h.FRAME_attak411)
    else:
        dir[1] = self.s.angles[1] + 8 * (self.s.frame - tank_h.FRAME_attak419)
    dir[2] = 0
    shared_c.AngleVectors(dir, forward, None, None)
    monster_fire_bullet(self, start, forward, 20, 4, DEFAULT_BULLET_HSPREAD,
                        DEFAULT_BULLET_VSPREAD, flash_number)


def tank_reattack_blaster(self: Any) -> None:
    if not self:
        return
    if g_main.skill.value >= local.SKILL_HARD:
        if g_ai.visible(self, self.enemy):
            if self.enemy.health > 0:
                if local.random() <= 0.6:
                    self.monsterinfo.currentmove = tank_move_reattack_blast
                    return
    self.monsterinfo.currentmove = tank_move_attack_post_blast


def tank_poststrike(self: Any) -> None:
    if not self:
        return
    self.enemy = None
    tank_run(self)


def tank_refire_rocket(self: Any) -> None:
    if not self:
        return
    # Only on hard or nightmare
    if g_main.skill.value >= local.SKILL_HARD:
        if self.enemy.health > 0:
            if g_ai.visible(self, self.enemy):
                if local.random() <= 0.4:
                    self.monsterinfo.currentmove = tank_move_attack_fire_rocket
                    return
    self.monsterinfo.currentmove = tank_move_attack_post_rocket


def tank_doattack_rocket(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = tank_move_attack_fire_rocket


def tank_attack(self: Any) -> None:
    if not self:
        return
    vec = np.zeros((3,), dtype=np.float32)
    if self.enemy.health < 0:
        self.monsterinfo.currentmove = tank_move_attack_strike
        self.monsterinfo.aiflags &= ~AI_BRUTAL
        return
    shared.VectorSubtract(self.enemy.s.origin, self.s.origin, vec)
    range = shared_c.VectorLength(vec)
    r = local.random()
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
            self.pain_debounce_time = g_main.level.time + 5.0  # no pain for a while
        else:
            self.monsterinfo.currentmove = tank_move_attack_blast


def tank_dead(self: Any) -> None:
    if not self:
        return
    self.mins[:] = (-16, -16, -16)
    self.maxs[:] = (16, 16, -0)
    self.movetype = MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    self.nextthink = 0
    g_main.gi.linkentity(self)


def tank_die(self: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    if not self:
        return
    # check for gib
    if self.health <= self.gib_health:
        g_main.gi.sound(self, CHAN_VOICE, g_main.gi.soundindex("misc/udeath.wav"), 1, ATTN_NORM, 0)
        ThrowGib(self, "models/objects/gibs/sm_meat/tris.md2", damage, GIB_ORGANIC)
        for _ in range(4):
            ThrowGib(self, "models/objects/gibs/sm_metal/tris.md2", damage, GIB_METALLIC)
        ThrowGib(self, "models/objects/gibs/chest/tris.md2", damage, GIB_ORGANIC)
        ThrowHead(self, "models/objects/gibs/gear/tris.md2", damage, GIB_METALLIC)
        self.deadflag = DEAD_DEAD
        return
    if self.deadflag == DEAD_DEAD:
        return
    # regular death
    g_main.gi.sound(self, CHAN_VOICE, sounds.die, 1, ATTN_NORM, 0)
    self.deadflag = DEAD_DEAD
    self.takedamage = DAMAGE_YES
    self.monsterinfo.currentmove = tank_move_death


def SP_monster_tank(self: Any) -> None:  # noqa: N802
    if not self:
        return
    if g_main.deathmatch.value:
        G_FreeEdict(self)
        return
    self.s.modelindex = g_main.gi.modelindex("models/monsters/tank/tris.md2")
    self.mins[:] = (-32, -32, -16)
    self.maxs[:] = (32, 32, 72)
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    sounds.load()
    g_main.gi.soundindex("tank/tnkatck1.wav")
    g_main.gi.soundindex("tank/tnkatk2a.wav")
    g_main.gi.soundindex("tank/tnkatk2b.wav")
    g_main.gi.soundindex("tank/tnkatk2c.wav")
    g_main.gi.soundindex("tank/tnkatk2d.wav")
    g_main.gi.soundindex("tank/tnkatk2e.wav")
    g_main.gi.soundindex("tank/tnkatck3.wav")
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
    g_main.gi.linkentity(self)
    self.monsterinfo.currentmove = tank_move_stand
    self.monsterinfo.scale = tank_h.MODEL_SCALE
    walkmonster_start(self)
    if (self.classname == "monster_tank_commander"):
        self.s.skinnum = 2


# the moves

_frame = tank_h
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
                                     think={9: TankBlaster, 12: TankBlaster, 15: TankBlaster}),
                              tank_reattack_blaster)
tank_move_reattack_blast = Move(_frame.FRAME_attak111, _frame.FRAME_attak116,
                                frames(ai_charge, count=6, think={2: TankBlaster, 5: TankBlaster}),
                                tank_reattack_blaster)
tank_move_attack_post_blast = Move(_frame.FRAME_attak117, _frame.FRAME_attak122,
                                   frames(ai_move, 0, 0, 2, 3, 2, -2, think={5: tank_footstep}),
                                   tank_run)
tank_move_attack_strike = Move(_frame.FRAME_attak201, _frame.FRAME_attak238,
                               frames(ai_move, 3, 2, 2, 1, 6, 7, 9, 2, 1, 2, 2, 2, 0, 0, 0, 0, -2,
                                      -2, 0, 0, 0, 0, 0, 0, 0, 0, 0, -1, -1, -1, -1, -1, -3, -10,
                                      -10, -2, -3, -2, think={6: tank_footstep, 10: tank_footstep,
                                      18: tank_windup, 25: TankStrike, 37: tank_footstep}),
                               tank_poststrike)
tank_move_attack_pre_rocket = Move(_frame.FRAME_attak301, _frame.FRAME_attak321,
                                   frames(ai_charge, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 2, 7, 7,
                                          7, 0, 0, 0, 0, -3, think={15: tank_footstep}),
                                   tank_doattack_rocket)
tank_move_attack_fire_rocket = Move(_frame.FRAME_attak322, _frame.FRAME_attak330,
                                    frames(ai_charge, -3, 0, 0, 0, 0, 0, 0, 0, -1,
                                           think={2: TankRocket, 5: TankRocket, 8: TankRocket}),
                                    tank_refire_rocket)
tank_move_attack_post_rocket = Move(_frame.FRAME_attak331, _frame.FRAME_attak353,
                                    frames(ai_charge, 0, -1, -1, 0, 2, 3, 4, 2, 0, 0, 0, -9, -8,
                                           -7, -1, -1, count=23, think={15: tank_footstep}),
                                    tank_run)
tank_move_attack_chain = Move(_frame.FRAME_attak401, _frame.FRAME_attak429,
                              frames(ai_charge, count=5) +
                              frames(None, count=19, think={0: TankMachineGun, 1: TankMachineGun,
                                     2: TankMachineGun, 3: TankMachineGun, 4: TankMachineGun,
                                     5: TankMachineGun, 6: TankMachineGun, 7: TankMachineGun,
                                     8: TankMachineGun, 9: TankMachineGun, 10: TankMachineGun,
                                     11: TankMachineGun, 12: TankMachineGun, 13: TankMachineGun,
                                     14: TankMachineGun, 15: TankMachineGun, 16: TankMachineGun,
                                     17: TankMachineGun, 18: TankMachineGun}) +
                              frames(ai_charge, count=5), tank_run)
tank_move_death = Move(_frame.FRAME_death101, _frame.FRAME_death132,
                       frames(ai_move, -7, -2, -2, 1, 3, 6, 1, 1, 2, 0, 0, 0, -2, 0, 0, -3, 0, 0,
                              0, 0, 0, 0, -4, -6, -4, -5, -7, -15, -5, count=32,
                              think={27: tank_thud}), tank_dead)
