"""Makron (Yamagi's monster/boss3/boss32.c): the final boss, with its BFG,
railgun and hyperblaster; its torso is thrown when it dies.

The functions keep their C names: the save games name the callbacks and the
moves, and the spawn table the spawn function.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import Any

import numpy as np

from common.header import shared
from common.header.shared import (
    ATTN_NONE,
    ATTN_NORM,
    CHAN_AUTO,
    CHAN_BODY,
    CHAN_VOICE,
    CHAN_WEAPON,
    CONTENTS_LAVA,
    CONTENTS_MONSTER,
    CONTENTS_SLIME,
    CONTENTS_SOLID,
    EF_BLASTER,
    MZ2_MAKRON_BFG,
    MZ2_MAKRON_BLASTER_1,
    MZ2_MAKRON_RAILGUN_1,
)
from common.shared import flash
from common.shared import shared as shared_c
from game import g_ai, g_main, g_utils
from game.g_ai import ai_charge, ai_move, ai_range, ai_run, ai_stand, ai_walk, visible
from game.g_misc import ThrowGib, ThrowHead
from game.g_monster import (
    monster_fire_bfg,
    monster_fire_blaster,
    monster_fire_railgun,
    walkmonster_start,
)
from game.g_utils import G_FreeEdict, G_ProjectSource, vectoangles, vectoyaw
from game.header import game as game_h
from game.header import local
from game.header.game import SVF_DEADMONSTER, solid_t
from game.header.local import (
    AI_STAND_GROUND,
    AS_MELEE,
    AS_MISSILE,
    AS_SLIDING,
    AS_STRAIGHT,
    DEAD_DEAD,
    FL_FLY,
    FRAMETIME,
    GIB_METALLIC,
    GIB_ORGANIC,
    MOVETYPE_STEP,
    MOVETYPE_TOSS,
    RANGE_FAR,
    RANGE_MELEE,
    RANGE_MID,
    RANGE_NEAR,
    damage_t,
)
from game.monster.boss3 import boss32_h
from game.monster.frames import Move, frames
from game.monster.sounds import Sounds

sounds = Sounds(pain4="makron/pain3.wav", pain5="makron/pain2.wav", pain6="makron/pain1.wav",
                death="makron/death.wav", step_left="makron/step1.wav",
                step_right="makron/step2.wav", attack_bfg="makron/bfg_fire.wav",
                brainsplorch="makron/brain1.wav", prerailgun="makron/rail_up.wav",
                popup="makron/popup.wav", taunt1="makron/voice4.wav", taunt2="makron/voice3.wav",
                taunt3="makron/voice.wav", hit="makron/bhit.wav")

DAMAGE_YES = damage_t.DAMAGE_YES.value
DAMAGE_NO = damage_t.DAMAGE_NO.value
SOLID_BBOX = solid_t.SOLID_BBOX.value
SOLID_NOT = solid_t.SOLID_NOT.value


def makron_taunt(self: Any) -> None:
    if not self:
        return
    r = local.random()
    if r <= 0.3:
        g_main.gi.sound(self, CHAN_AUTO, sounds.taunt1, 1, ATTN_NONE, 0)
    elif r <= 0.6:
        g_main.gi.sound(self, CHAN_AUTO, sounds.taunt2, 1, ATTN_NONE, 0)
    else:
        g_main.gi.sound(self, CHAN_AUTO, sounds.taunt3, 1, ATTN_NONE, 0)


def makron_stand(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = makron_move_stand


def makron_hit(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_AUTO, sounds.hit, 1, ATTN_NONE, 0)


def makron_popup(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_BODY, sounds.popup, 1, ATTN_NONE, 0)


def makron_step_left(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_BODY, sounds.step_left, 1, ATTN_NORM, 0)


def makron_step_right(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_BODY, sounds.step_right, 1, ATTN_NORM, 0)


def makron_brainsplorch(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_VOICE, sounds.brainsplorch, 1, ATTN_NORM, 0)


def makron_prerailgun(self: Any) -> None:
    if not self:
        return
    g_main.gi.sound(self, CHAN_WEAPON, sounds.prerailgun, 1, ATTN_NORM, 0)


def makron_walk(self: Any) -> None:
    if not self:
        return
    self.monsterinfo.currentmove = makron_move_walk


def makron_run(self: Any) -> None:
    if not self:
        return
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        self.monsterinfo.currentmove = makron_move_stand
    else:
        self.monsterinfo.currentmove = makron_move_run


def makronBFG(self: Any) -> None:  # noqa: N802
    if not self:
        return
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    up = np.zeros((3,), dtype=np.float32)
    start = np.zeros((3,), dtype=np.float32)
    dir = np.zeros((3,), dtype=np.float32)
    vec = np.zeros((3,), dtype=np.float32)
    shared_c.AngleVectors(self.s.angles, forward, right, up)
    G_ProjectSource(self.s.origin, flash.monster_flash_offset[MZ2_MAKRON_BFG], forward, right,
                    start)
    vec[:] = self.enemy.s.origin
    vec[2] += self.enemy.viewheight
    shared.VectorSubtract(vec, start, dir)
    shared_c.VectorNormalize(dir)
    g_main.gi.sound(self, CHAN_VOICE, sounds.attack_bfg, 1, ATTN_NORM, 0)
    monster_fire_bfg(self, start, dir, 50, 300, 100, 300, MZ2_MAKRON_BFG)


def MakronSaveloc(self: Any) -> None:  # noqa: N802
    if not self:
        return
    shared.VectorCopy(self.enemy.s.origin, self.pos1)  # save for aiming the shot
    self.pos1[2] += self.enemy.viewheight


def MakronRailgun(self: Any) -> None:  # noqa: N802
    if not self:
        return
    start = np.zeros((3,), dtype=np.float32)
    dir = np.zeros((3,), dtype=np.float32)
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    up = np.zeros((3,), dtype=np.float32)
    shared_c.AngleVectors(self.s.angles, forward, right, up)
    G_ProjectSource(self.s.origin, flash.monster_flash_offset[MZ2_MAKRON_RAILGUN_1], forward,
                    right, start)
    # calc direction to where we targted
    shared.VectorSubtract(self.pos1, start, dir)
    shared_c.VectorNormalize(dir)
    monster_fire_railgun(self, start, dir, 50, 100, MZ2_MAKRON_RAILGUN_1)


def MakronHyperblaster(self: Any) -> None:  # noqa: N802
    if not self:
        return
    dir = np.zeros((3,), dtype=np.float32)
    vec = np.zeros((3,), dtype=np.float32)
    start = np.zeros((3,), dtype=np.float32)
    forward = np.zeros((3,), dtype=np.float32)
    right = np.zeros((3,), dtype=np.float32)
    up = np.zeros((3,), dtype=np.float32)
    flash_number = MZ2_MAKRON_BLASTER_1 + (self.s.frame - boss32_h.FRAME_attak405)
    shared_c.AngleVectors(self.s.angles, forward, right, up)
    G_ProjectSource(self.s.origin, flash.monster_flash_offset[flash_number], forward, right, start)
    if self.enemy:
        vec[:] = self.enemy.s.origin
        vec[2] += self.enemy.viewheight
        shared.VectorSubtract(vec, start, vec)
        vectoangles(vec, vec)
        dir[0] = vec[0]
    else:
        dir[0] = 0
    if self.s.frame <= boss32_h.FRAME_attak413:
        dir[1] = self.s.angles[1] - 10 * (self.s.frame - boss32_h.FRAME_attak413)
    else:
        dir[1] = self.s.angles[1] + 10 * (self.s.frame - boss32_h.FRAME_attak421)
    dir[2] = 0
    shared_c.AngleVectors(dir, forward, None, None)
    monster_fire_blaster(self, start, forward, 15, 1000, MZ2_MAKRON_BLASTER_1, EF_BLASTER)


def makron_pain(self: Any, other: Any, kick: float, damage: int) -> None:
    if not self:
        return
    if self.health < (self.max_health / 2):
        self.s.skinnum = 1
    if g_main.level.time < self.pain_debounce_time:
        return
    # Lessen the chance of him going into his pain frames
    if damage <= 25:
        if local.random() < 0.2:
            return
    self.pain_debounce_time = g_main.level.time + 3
    if g_main.skill.value == local.SKILL_HARDPLUS:
        return
        # no pain anims in nightmare
    if damage <= 40:
        g_main.gi.sound(self, CHAN_VOICE, sounds.pain4, 1, ATTN_NONE, 0)
        self.monsterinfo.currentmove = makron_move_pain4
    elif damage <= 110:
        g_main.gi.sound(self, CHAN_VOICE, sounds.pain5, 1, ATTN_NONE, 0)
        self.monsterinfo.currentmove = makron_move_pain5
    else:
        if damage <= 150:
            if local.random() <= 0.45:
                g_main.gi.sound(self, CHAN_VOICE, sounds.pain6, 1, ATTN_NONE, 0)
                self.monsterinfo.currentmove = makron_move_pain6
        else:
            if local.random() <= 0.35:
                g_main.gi.sound(self, CHAN_VOICE, sounds.pain6, 1, ATTN_NONE, 0)
                self.monsterinfo.currentmove = makron_move_pain6


def makron_sight(self: Any, other: Any) -> None:
    pass


def makron_attack(self: Any) -> None:
    if not self:
        return
    r = local.random()
    if r <= 0.3:
        self.monsterinfo.currentmove = makron_move_attack3
    elif r <= 0.6:
        self.monsterinfo.currentmove = makron_move_attack4
    else:
        self.monsterinfo.currentmove = makron_move_attack5


def makron_torso_think(self: Any) -> None:
    if not self:
        return
    # detach from the makron if the legs are gone completely
    if self.owner and (not self.owner.inuse or (self.owner.health <= self.owner.gib_health)):
        self.owner = None
    # if the makron is revived the torso was put back on him
    if self.owner and self.owner.deadflag != DEAD_DEAD:
        G_FreeEdict(self)
        return
    self.s.frame += 1  # the port's ++ didn't advance it: the torso stayed still
    if self.s.frame >= boss32_h.FRAME_death320:
        self.s.frame = boss32_h.FRAME_death301
    self.nextthink = g_main.level.time + FRAMETIME


def makron_torso_origin(self: Any, torso: Any) -> None:
    v = np.zeros((3,), dtype=np.float32)
    shared_c.AngleVectors(self.s.angles, v, None, None)
    shared_c.VectorMA(self.s.origin, -84.0, v, v)
    tr = g_main.gi.trace(self.s.origin, torso.mins, torso.maxs, v, self, shared.MASK_SOLID)
    torso.s.origin[:] = tr.endpos


def makron_torso_die(self: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    if self.health > self.gib_health:
        return
    g_main.gi.sound(self, CHAN_VOICE, g_main.gi.soundindex("misc/udeath.wav"), 1, ATTN_NORM, 0)
    ThrowGib(self, "models/objects/gibs/sm_meat/tris.md2", damage, GIB_ORGANIC)
    for _ in range(4):
        ThrowGib(self, "models/objects/gibs/sm_metal/tris.md2", damage, GIB_METALLIC)
    G_FreeEdict(self)


def makron_torso(self: Any) -> None:
    if not self:
        return
    torso = g_utils.G_SpawnOptional()
    if not torso:
        return
    torso.s.angles[:] = self.s.angles
    torso.mins[:] = (-24, -24, 0)
    torso.maxs[:] = (24, 24, 16)
    makron_torso_origin(self, torso)
    torso.gib_health = -800
    torso.takedamage = DAMAGE_YES
    torso.die = makron_torso_die
    torso.deadflag = DEAD_DEAD
    torso.owner = self
    torso.movetype = MOVETYPE_TOSS
    torso.solid = SOLID_BBOX
    torso.svflags = game_h.SVF_MONSTER|SVF_DEADMONSTER
    torso.clipmask = shared.MASK_MONSTERSOLID
    torso.s.frame = boss32_h.FRAME_death301
    torso.s.modelindex = g_main.gi.modelindex("models/monsters/boss3/rider/tris.md2")
    torso.think = makron_torso_think
    torso.nextthink = g_main.level.time + 2 * FRAMETIME
    torso.s.sound = g_main.gi.soundindex("makron/spine.wav")
    g_main.gi.linkentity(torso)


def makron_dead(self: Any) -> None:
    if not self:
        return
    self.mins[:] = (-48, -48, 0)
    self.maxs[:] = (48, 48, 24)
    self.movetype = MOVETYPE_TOSS
    self.svflags |= SVF_DEADMONSTER
    self.nextthink = 0
    g_main.gi.linkentity(self)


def makron_die(self: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    if not self:
        return
    self.s.sound = 0
    # check for gib
    if self.health <= self.gib_health:
        g_main.gi.sound(self, CHAN_VOICE, g_main.gi.soundindex("misc/udeath.wav"), 1, ATTN_NORM, 0)
        ThrowGib(self, "models/objects/gibs/sm_meat/tris.md2", damage, GIB_ORGANIC)
        for _ in range(4):
            ThrowGib(self, "models/objects/gibs/sm_metal/tris.md2", damage, GIB_METALLIC)
        ThrowHead(self, "models/objects/gibs/gear/tris.md2", damage, GIB_METALLIC)
        self.deadflag = DEAD_DEAD
        return
    if self.deadflag == DEAD_DEAD:
        return
    # regular death
    g_main.gi.sound(self, CHAN_VOICE, sounds.death, 1, ATTN_NONE, 0)
    self.deadflag = DEAD_DEAD
    self.takedamage = DAMAGE_YES
    makron_torso(self)
    # lower bbox since the torso is gone
    self.maxs[2] = 64
    g_main.gi.linkentity(self)
    self.monsterinfo.currentmove = makron_move_death2


def Makron_CheckAttack(self: Any) -> bool:  # noqa: N802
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
        tr = g_main.gi.trace(spot1, None, None, spot2, self,
                             CONTENTS_SOLID | CONTENTS_MONSTER | CONTENTS_SLIME | CONTENTS_LAVA)
        # do we have a clear shot?
        if tr.ent != self.enemy:
            return False
    enemy_range = ai_range(self, self.enemy)
    shared.VectorSubtract(self.enemy.s.origin, self.s.origin, temp)
    enemy_yaw = vectoyaw(temp)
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
    if g_main.level.time < self.monsterinfo.attack_finished:
        return False
    if enemy_range == RANGE_FAR:
        return False
    if self.monsterinfo.aiflags & AI_STAND_GROUND:
        chance = 0.4
    elif enemy_range == RANGE_NEAR:
        chance = 0.4
    elif enemy_range == RANGE_MID:
        chance = 0.2
    else:
        return False
    if local.random() < chance:
        self.monsterinfo.attack_state = AS_MISSILE
        self.monsterinfo.attack_finished = g_main.level.time + 2 * local.random()
        return True
    if self.flags & FL_FLY:
        if local.random() < 0.3:
            self.monsterinfo.attack_state = AS_SLIDING
        else:
            self.monsterinfo.attack_state = AS_STRAIGHT
    return False


def MakronPrecache() -> None:  # noqa: N802
    sounds.load()
    g_main.gi.modelindex("models/monsters/boss3/rider/tris.md2")


def SP_monster_makron(self: Any) -> None:  # noqa: N802
    if not self:
        return
    if g_main.deathmatch.value:
        G_FreeEdict(self)
        return
    MakronPrecache()
    self.movetype = MOVETYPE_STEP
    self.solid = SOLID_BBOX
    self.s.modelindex = g_main.gi.modelindex("models/monsters/boss3/rider/tris.md2")
    self.mins[:] = (-30, -30, 0)
    self.maxs[:] = (30, 30, 90)
    self.health = 3000
    self.gib_health = -2000
    self.mass = 500
    self.pain = makron_pain
    self.die = makron_die
    self.monsterinfo.stand = makron_stand
    self.monsterinfo.walk = makron_walk
    self.monsterinfo.run = makron_run
    self.monsterinfo.dodge = None
    self.monsterinfo.attack = makron_attack
    self.monsterinfo.melee = None
    self.monsterinfo.sight = None
    self.monsterinfo.checkattack = Makron_CheckAttack
    g_main.gi.linkentity(self)
    self.monsterinfo.currentmove = makron_move_sight
    self.monsterinfo.scale = boss32_h.MODEL_SCALE
    walkmonster_start(self)


def MakronSpawn(self: Any) -> None:  # noqa: N802
    vec = np.zeros((3,), dtype=np.float32)
    if not self:
        return
    # spawning can mess with enemy state so clear it temporarily
    enemy = self.enemy
    self.enemy = None
    oldenemy = self.oldenemy
    self.oldenemy = None
    SP_monster_makron(self)
    if self.think:
        self.think(self)
    # and re-link enemy state now that he's spawned
    if enemy and enemy.inuse and enemy.deadflag != DEAD_DEAD:
        self.enemy = enemy
    if oldenemy and oldenemy.inuse and oldenemy.deadflag != DEAD_DEAD:
        self.oldenemy = oldenemy
    if not self.enemy:
        self.enemy = self.oldenemy
        self.oldenemy = None
    enemy = self.enemy
    if enemy:
        g_ai.found_target(self)
        self.monsterinfo.last_sighting[:] = self.pos1
    if enemy and visible(self, enemy):
        shared.VectorSubtract(enemy.s.origin, self.s.origin, vec)
        self.s.angles[shared.YAW] = vectoyaw(vec)
        shared_c.VectorNormalize(vec)
    else:
        shared_c.AngleVectors(self.s.angles, vec, None, None)
    shared_c.VectorScale(vec, 400, self.velocity)
    # the jump frames are fixed length so best to normalize the up speed
    self.velocity[2] = 200.0 * (g_main.sv_gravity.value / 800.0)
    self.groundentity = None
    self.s.origin[2] += 1
    g_main.gi.linkentity(self)
    self.pain_debounce_time = g_main.level.time + 1
    self.monsterinfo.currentmove = makron_move_sight


def MakronToss(self: Any) -> None:  # noqa: N802
    if not self:
        return
    ent = g_utils.G_Spawn()
    ent.classname = "monster_makron"
    ent.nextthink = g_main.level.time + 0.8
    ent.think = MakronSpawn
    ent.target = self.target
    ent.s.origin[:] = self.s.origin
    ent.s.angles[:] = self.s.angles
    ent.pos1[:] = self.monsterinfo.last_sighting
    ent.enemy = self.enemy
    ent.oldenemy = self.oldenemy


# the moves

_frame = boss32_h
makron_move_stand = Move(_frame.FRAME_stand201, _frame.FRAME_stand260, frames(ai_stand, count=60))
makron_move_run = Move(_frame.FRAME_walk204, _frame.FRAME_walk213,
                       frames(ai_run, 3, 12, 8, 8, 8, 6, 12, 9, 6, 12, think={0: makron_step_left,
                              4: makron_step_right}))
makron_move_walk = Move(_frame.FRAME_walk204, _frame.FRAME_walk213,
                        frames(ai_walk, 3, 12, 8, 8, 8, 6, 12, 9, 6, 12,
                               think={0: makron_step_left, 4: makron_step_right}))
makron_move_pain6 = Move(_frame.FRAME_pain601, _frame.FRAME_pain627,
                         frames(ai_move, count=27, think={15: makron_popup, 23: makron_taunt}),
                         makron_run)
makron_move_pain5 = Move(_frame.FRAME_pain501, _frame.FRAME_pain504,
                         frames(ai_move, count=4), makron_run)
makron_move_pain4 = Move(_frame.FRAME_pain401, _frame.FRAME_pain404,
                         frames(ai_move, count=4), makron_run)
makron_move_death2 = Move(_frame.FRAME_death201, _frame.FRAME_death295,
                          frames(ai_move, -15, 3, -12, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 11, 12,
                                 11, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 5, 7, 6, 0, 0,
                                 -1, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, -6, -4, -6, -4, -4,
                                 0, 0, 0, 0, -2, -5, -3, -8, -3, -7, -4, -4, -6, -7, 0, 0, 0, 0, 0,
                                 0, 0, 0, 0, 0, 0, 0, 0, -2, 0, 0, 2, 0, 27, 26, count=95,
                                 think={3: makron_step_left, 17: makron_step_right,
                                 35: makron_step_left, 55: makron_step_right, 57: makron_step_left,
                                 64: makron_step_right, 66: makron_step_left,
                                 69: makron_step_right, 72: makron_step_left, 90: makron_hit,
                                 92: makron_brainsplorch}), makron_dead)
makron_move_death3 = Move(_frame.FRAME_death301, _frame.FRAME_death320, frames(ai_move, count=20))
makron_move_sight = Move(_frame.FRAME_active01, _frame.FRAME_active13,
                         frames(ai_move, count=13), makron_run)
makron_move_attack3 = Move(_frame.FRAME_attak301, _frame.FRAME_attak308,
                           frames(ai_charge, count=4, think={3: makronBFG}) +
                           frames(ai_move, count=4), makron_run)
makron_move_attack4 = Move(_frame.FRAME_attak401, _frame.FRAME_attak426,
                           frames(ai_charge, count=4) +
                           frames(ai_move, count=22, think={0: MakronHyperblaster,
                                  1: MakronHyperblaster, 2: MakronHyperblaster,
                                  3: MakronHyperblaster, 4: MakronHyperblaster,
                                  5: MakronHyperblaster, 6: MakronHyperblaster,
                                  7: MakronHyperblaster, 8: MakronHyperblaster,
                                  9: MakronHyperblaster, 10: MakronHyperblaster,
                                  11: MakronHyperblaster, 12: MakronHyperblaster,
                                  13: MakronHyperblaster, 14: MakronHyperblaster,
                                  15: MakronHyperblaster, 16: MakronHyperblaster}), makron_run)
makron_move_attack5 = Move(_frame.FRAME_attak501, _frame.FRAME_attak516,
                           frames(ai_charge, count=8, think={0: makron_prerailgun,
                                  7: MakronSaveloc}) +
                           frames(ai_move, count=8, think={0: MakronRailgun}), makron_run)
