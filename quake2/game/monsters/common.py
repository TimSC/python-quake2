"""The monsters' common code (Yamagi's g_monster.c): their weapons, the frame
loop, the ground and the water, starting them up, waking them and their deaths'
targets.

The callbacks the save games name keep their C names (``monster_think``,
``monster_use``, ``walkmonster_start_go``, ``flies_on``, ...).

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from typing import Any

import numpy as np

from quake2.engine import rand, shared, vectors
from quake2.game import combat, items, local, main, utils, weapon
from quake2.game.edict import SOLID_BBOX, SOLID_NOT, SVF_DEADMONSTER, SVF_MONSTER, SVF_NOCLIENT
from quake2.game.monsters import ai
from quake2.game.monsters import movement as m_move

SPAWN_AMBUSH = 1
SPAWN_TRIGGERED = 2  # waits to be used
SPAWN_SIGHT = 4  # the C's old flag: an ambush
NO_PAUSE = 100000000  # stands until it sees something


# the monsters' weapons: the shot, then the muzzle flash


def _muzzle_flash(self: Any, start: Any, flashtype: int) -> None:
    gi = main.game.gi
    gi.write_byte(local.SVC_MUZZLEFLASH2)
    gi.write_short(main.game.edicts.index(self))
    gi.write_byte(flashtype)
    gi.multicast(start, shared.Multicast.PVS)


def monster_fire_bullet(self: Any, start: Any, dir: Any, damage: int, kick: int, hspread: int,
                        vspread: int, flashtype: int) -> None:
    if not self:
        return
    weapon.fire_bullet(self, start, dir, damage, kick, hspread, vspread, local.MOD_UNKNOWN)
    _muzzle_flash(self, start, flashtype)


def monster_fire_shotgun(self: Any, start: Any, aimdir: Any, damage: int, kick: int,
                         hspread: int, vspread: int, count: int, flashtype: int) -> None:
    if not self:
        return
    weapon.fire_shotgun(self, start, aimdir, damage, kick, hspread, vspread, count,
                          local.MOD_UNKNOWN)
    _muzzle_flash(self, start, flashtype)


def monster_fire_blaster(self: Any, start: Any, dir: Any, damage: int, speed: int,
                         flashtype: int, effect: int) -> None:
    if not self:
        return
    weapon.fire_blaster(self, start, dir, damage, speed, effect, False)
    _muzzle_flash(self, start, flashtype)


def monster_fire_grenade(self: Any, start: Any, aimdir: Any, damage: int, speed: int,
                         flashtype: int) -> None:
    if not self:
        return
    weapon.fire_grenade(self, start, aimdir, damage, speed, 2.5, damage + 40)
    _muzzle_flash(self, start, flashtype)


def monster_fire_rocket(self: Any, start: Any, dir: Any, damage: int, speed: int,
                        flashtype: int) -> None:
    if not self:
        return
    weapon.fire_rocket(self, start, dir, damage, speed, damage + 20, damage)
    _muzzle_flash(self, start, flashtype)


def monster_fire_railgun(self: Any, start: Any, aimdir: Any, damage: int, kick: int,
                         flashtype: int) -> None:
    if not self:
        return
    weapon.fire_rail(self, start, aimdir, damage, kick)
    _muzzle_flash(self, start, flashtype)


def monster_fire_bfg(self: Any, start: Any, aimdir: Any, damage: int, speed: int, kick: int,
                     damage_radius: float, flashtype: int) -> None:
    if not self:
        return
    weapon.fire_bfg(self, start, aimdir, damage, speed, damage_radius)
    _muzzle_flash(self, start, flashtype)


# a dead monster's flies


def flies_off(self: Any) -> None:
    if not self:
        return
    self.s.effects &= ~shared.EF_FLIES
    self.s.sound = 0


def flies_on(self: Any) -> None:
    if not self or self.waterlevel:
        return
    self.s.effects |= shared.EF_FLIES
    self.s.sound = main.game.gi.soundindex("infantry/inflies1.wav")
    self.think = flies_off
    self.nextthink = main.game.level.time + 60


def fly_check(self: Any) -> None:
    """Flies on half the corpses out of water, after 5 to 15 seconds."""
    if not self or self.waterlevel:
        return
    if local.random() > 0.5:
        return
    self.think = flies_on
    self.nextthink = main.game.level.time + 5 + 10 * local.random()


def attack_finished(self: Any, time: float) -> None:
    """No attack for time seconds."""
    if not self:
        return
    self.monsterinfo.attack_finished = main.game.level.time + time


def check_ground(ent: Any) -> None:
    """Whether the monster stands on something (not too steep)."""
    if not ent or ent.flags & (local.FL_SWIM | local.FL_FLY):
        return
    if ent.velocity[2] > 100:
        ent.groundentity = None
        return
    # on the ground if a quarter unit down is solid
    point = [ent.s.origin[0], ent.s.origin[1], ent.s.origin[2] - 0.25]
    trace = main.game.gi.trace(ent.s.origin, ent.mins, ent.maxs, point, ent,
                               shared.MASK_MONSTERSOLID)
    if trace.plane.normal[2] < 0.7 and not trace.startsolid:
        ent.groundentity = None  # too steep
        return
    if not trace.startsolid and not trace.allsolid:
        vectors.vector_copy(trace.endpos, ent.s.origin)
        ent.groundentity = trace.ent
        ent.groundentity_linkcount = trace.ent.linkcount
        ent.velocity[2] = 0


def categorize_position(ent: Any) -> None:
    """The monster's water level and type: 1 at the feet, 2 at the waist, 3 under."""
    if not ent:
        return
    point = np.zeros((3,), dtype=np.float32)
    point[0] = (ent.absmax[0] + ent.absmin[0]) / 2
    point[1] = (ent.absmax[1] + ent.absmin[1]) / 2
    point[2] = ent.absmin[2] + 2
    contents = main.game.gi.pointcontents(point)
    if not (contents & shared.MASK_WATER):
        ent.waterlevel = 0
        ent.watertype = 0
        return
    ent.watertype = contents
    ent.waterlevel = 1
    for level, rise in ((2, 26), (3, 22)):
        point[2] += rise
        if not (main.game.gi.pointcontents(point) & shared.MASK_WATER):
            return
        ent.waterlevel = level


def _hurt_by_world(ent: Any, damage: int, dflags: int, mod: int) -> None:
    world = main.game.edicts[0]
    combat.deal_damage(ent, world, world, vectors.ORIGIN, ent.s.origin,
                       vectors.ORIGIN, damage, 0, dflags, mod)


def world_effects(ent: Any) -> None:
    """Drowning (or a swimmer's suffocating), lava and slime, and the water's
    sounds."""
    if not ent:
        return
    gi, time = main.game.gi, main.game.level.time
    if ent.health > 0:
        swimmer = ent.flags & local.FL_SWIM
        breathing = ent.waterlevel > 0 if swimmer else ent.waterlevel < 3
        if breathing:
            ent.air_finished = time + (9 if swimmer else 12)
        elif ent.air_finished < time and ent.pain_debounce_time < time:
            damage = min(2 + 2 * math.floor(time - ent.air_finished), 15)
            _hurt_by_world(ent, damage, local.DAMAGE_NO_ARMOR, local.MOD_WATER)
            ent.pain_debounce_time = time + 1
    if ent.waterlevel == 0:
        if ent.flags & local.FL_INWATER:
            gi.sound(ent, shared.CHAN_BODY, gi.soundindex("player/watr_out.wav"), 1,
                     shared.ATTN_NORM, 0)
            ent.flags &= ~local.FL_INWATER
        return
    if ent.watertype & shared.CONTENTS_LAVA and not (ent.flags & local.FL_IMMUNE_LAVA):
        if ent.damage_debounce_time < time:
            ent.damage_debounce_time = time + 0.2
            _hurt_by_world(ent, 10 * ent.waterlevel, 0, local.MOD_LAVA)
    if (ent.watertype & shared.CONTENTS_SLIME and not (ent.flags & local.FL_IMMUNE_SLIME)
            and not (ent.svflags & SVF_DEADMONSTER)):
        if ent.damage_debounce_time < time:
            ent.damage_debounce_time = time + 1
            _hurt_by_world(ent, 4 * ent.waterlevel, 0, local.MOD_SLIME)
    if not (ent.flags & local.FL_INWATER):
        if not (ent.svflags & SVF_DEADMONSTER):
            if ent.watertype & shared.CONTENTS_LAVA:
                sound = "player/lava1.wav" if local.random() <= 0.5 else "player/lava2.wav"
            elif ent.watertype & (shared.CONTENTS_SLIME | shared.CONTENTS_WATER):
                sound = "player/watr_in.wav"
            else:
                sound = None
            if sound:
                gi.sound(ent, shared.CHAN_BODY, gi.soundindex(sound), 1, shared.ATTN_NORM, 0)
        ent.flags |= local.FL_INWATER
        ent.damage_debounce_time = 0


def drop_to_floor(ent: Any) -> None:
    if not ent:
        return
    end = [0, 0, 0]
    ent.s.origin[2] += 1
    vectors.vector_copy(ent.s.origin, end)
    end[2] -= 256
    trace = main.game.gi.trace(ent.s.origin, ent.mins, ent.maxs, end, ent,
                               shared.MASK_MONSTERSOLID)
    if trace.fraction == 1 or trace.allsolid:
        return
    vectors.vector_copy(trace.endpos, ent.s.origin)
    main.game.gi.linkentity(ent)
    check_ground(ent)
    categorize_position(ent)


def set_effects(ent: Any) -> None:
    """The shells: red while a medic brings it back, the power armor's."""
    if not ent:
        return
    ent.s.effects &= ~(shared.EF_COLOR_SHELL | shared.EF_POWERSCREEN)
    ent.s.renderfx &= ~(shared.RF_SHELL_RED | shared.RF_SHELL_GREEN | shared.RF_SHELL_BLUE)
    if ent.monsterinfo.aiflags & local.AI_RESURRECTING:
        ent.s.effects |= shared.EF_COLOR_SHELL
        ent.s.renderfx |= shared.RF_SHELL_RED
    if ent.health <= 0:
        return
    if ent.powerarmor_time > main.game.level.time:
        if ent.monsterinfo.power_armor_type == local.POWER_ARMOR_SCREEN:
            ent.s.effects |= shared.EF_POWERSCREEN
        elif ent.monsterinfo.power_armor_type == local.POWER_ARMOR_SHIELD:
            ent.s.effects |= shared.EF_COLOR_SHELL
            ent.s.renderfx |= shared.RF_SHELL_GREEN


def move_frame(self: Any) -> None:
    """The next frame of the monster's move: its AI function (with the frame's
    distance, unless holding the frame) and its think; the move's end after its
    last frame."""
    if not self:
        return
    info = self.monsterinfo
    move = info.currentmove
    self.nextthink = main.game.level.time + local.FRAMETIME
    if not move:
        return
    if info.nextframe and move.first_frame <= info.nextframe <= move.last_frame:
        if self.s.frame != info.nextframe:
            self.s.frame = info.nextframe
            info.aiflags &= ~local.AI_HOLD_FRAME
        info.nextframe = 0
    else:
        info.nextframe = 0  # not into a later move
        if self.s.frame == move.last_frame and move.end:
            move.end(self)
            move = info.currentmove  # the end very likely changed it
            if self.svflags & SVF_DEADMONSTER:
                return
        if self.s.frame < move.first_frame or self.s.frame > move.last_frame:
            info.aiflags &= ~local.AI_HOLD_FRAME
            self.s.frame = move.first_frame
        elif not (info.aiflags & local.AI_HOLD_FRAME):
            self.s.frame += 1
            if self.s.frame > move.last_frame:
                self.s.frame = move.first_frame
    frame = move.frames[self.s.frame - move.first_frame]
    if frame.ai:
        if not (info.aiflags & local.AI_HOLD_FRAME):
            frame.ai(self, frame.dist * info.scale)
        else:
            frame.ai(self, 0)
    if frame.think:
        frame.think(self)


def monster_think(self: Any) -> None:
    if not self:
        return
    move_frame(self)
    if self.linkcount != self.monsterinfo.linkcount:
        self.monsterinfo.linkcount = self.linkcount
        check_ground(self)
    categorize_position(self)
    world_effects(self)
    set_effects(self)


def monster_use(self: Any, other: Any, activator: Any) -> None:
    """Used: angry at the activator (a player, or a good guy)."""
    if not self or not activator or self.enemy or self.health <= 0:
        return
    if activator.flags & local.FL_NOTARGET:
        return
    if not activator.client and not (activator.monsterinfo.aiflags & local.AI_GOOD_GUY):
        return
    # the reaction waits, so a teleported monster's sound is heard
    self.enemy = activator
    ai.found_target(self)


def monster_triggered_spawn(self: Any) -> None:
    if not self:
        return
    self.s.origin[2] += 1
    utils.kill_box(self)
    self.solid = SOLID_BBOX
    self.movetype = local.MOVETYPE_STEP
    self.svflags &= ~SVF_NOCLIENT
    self.air_finished = main.game.level.time + 12
    main.game.gi.linkentity(self)
    monster_start_go(self)
    if (self.enemy and not (self.spawnflags & SPAWN_AMBUSH)
            and not (self.enemy.flags & local.FL_NOTARGET)):
        ai.found_target(self)
    else:
        self.enemy = None


def monster_triggered_spawn_use(self: Any, other: Any, activator: Any) -> None:
    """A triggered monster appears a frame later, so it doesn't telefrag
    whoever used it."""
    if not self or not activator:
        return
    self.think = monster_triggered_spawn
    self.nextthink = main.game.level.time + local.FRAMETIME
    if activator.client:
        self.enemy = activator
    self.use = monster_use


def monster_triggered_start(self: Any) -> None:
    if not self:
        return
    self.solid = SOLID_NOT
    self.movetype = local.MOVETYPE_NONE
    self.svflags |= SVF_NOCLIENT
    self.nextthink = 0
    self.use = monster_triggered_spawn_use


def monster_death_use(self: Any) -> None:
    """A dead monster drops its item and fires its targets, the enemy the
    activator."""
    if not self:
        return
    self.flags &= ~(local.FL_FLY | local.FL_SWIM)
    self.monsterinfo.aiflags &= local.AI_GOOD_GUY
    if self.item:
        items.drop_item(self, self.item)
        self.item = None
    if self.deathtarget:
        self.target = self.deathtarget
    if not self.target:
        return
    utils.use_targets(self, self.enemy)


def monster_start(self: Any) -> bool:
    """The setup every monster's spawn shares; False if it went (deathmatch)."""
    if not self:
        return False
    if main.game.deathmatch.value:
        utils.free_edict(self)
        return False
    info, level = self.monsterinfo, main.game.level
    if self.spawnflags & SPAWN_SIGHT and not (info.aiflags & local.AI_GOOD_GUY):
        self.spawnflags = (self.spawnflags & ~SPAWN_SIGHT) | SPAWN_AMBUSH
    if self.spawnflags & SPAWN_TRIGGERED and not self.targetname:
        if main.game.g_fix_triggered.value:
            self.spawnflags &= ~SPAWN_TRIGGERED
        main.game.gi.dprintf("triggered %s at %s has no targetname\n", self.classname,
                             utils.vtos(self.s.origin))
    if not (info.aiflags & local.AI_GOOD_GUY):
        level.total_monsters += 1
    self.nextthink = level.time + local.FRAMETIME
    self.svflags |= SVF_MONSTER
    self.s.renderfx |= shared.RF_FRAMELERP
    self.takedamage = local.DAMAGE_AIM
    self.air_finished = level.time + 12
    self.use = monster_use
    if not self.max_health:
        self.max_health = self.health
    self.clipmask = shared.MASK_MONSTERSOLID
    self.s.skinnum = 0
    self.deadflag = local.DEAD_NO
    self.svflags &= ~SVF_DEADMONSTER
    if not info.checkattack:
        info.checkattack = ai.check_attack
    vectors.vector_copy(self.s.origin, self.s.old_origin)
    if main.game.spawn_temp.item:
        self.item = items.find_item_by_classname(main.game.spawn_temp.item)
        if not self.item:
            main.game.gi.dprintf("%s at %s has bad item: %s\n", self.classname,
                                 utils.vtos(self.s.origin), main.game.spawn_temp.item)
    move = info.currentmove
    if move:  # a random frame to start on
        self.s.frame = move.first_frame + rand.randk() % (move.last_frame - move.first_frame + 1)
    return True


def _check_targets(self: Any) -> None:
    """Targets that are all combat points are the combat target."""
    gi = main.game.gi
    if self.target:
        notcombat = fixup = False
        target = None
        while target := utils.find(target, "targetname", self.target):
            if target.classname == "point_combat":
                self.combattarget = self.target
                fixup = True
            else:
                notcombat = True
        if notcombat and self.combattarget:
            gi.dprintf("%s at %s has target with mixed types\n", self.classname,
                       utils.vtos(self.s.origin))
        if fixup:
            self.target = None
    if self.combattarget:
        target = None
        while target := utils.find(target, "targetname", self.combattarget):
            if target.classname != "point_combat":
                origin, other = self.s.origin, target.s.origin
                gi.dprintf("%s at (%i %i %i) has a bad combattarget %s : %s at (%i %i %i)\n",
                           self.classname, int(origin[0]), int(origin[1]), int(origin[2]),
                           self.combattarget, target.classname, int(other[0]), int(other[1]),
                           int(other[2]))


def monster_start_go(self: Any) -> None:
    """Off on its path, or standing."""
    if not self or self.health <= 0:
        return
    info = self.monsterinfo
    v = [0, 0, 0]
    _check_targets(self)
    if self.target:
        self.goalentity = self.movetarget = utils.pick_target(self.target)
        if not self.movetarget:
            main.game.gi.dprintf("%s can't find target %s at %s\n", self.classname, self.target,
                                 utils.vtos(self.s.origin))
            self.target = None
            info.pausetime = NO_PAUSE
            info.stand(self)
        elif self.movetarget.classname == "path_corner":
            vectors.vector_subtract(self.goalentity.s.origin, self.s.origin, v)
            self.ideal_yaw = self.s.angles[shared.YAW] = utils.vector_to_yaw(v)
            info.walk(self)
            self.target = None
        else:
            self.goalentity = self.movetarget = None
            info.pausetime = NO_PAUSE
            info.stand(self)
    else:
        info.pausetime = NO_PAUSE
        info.stand(self)
    self.think = monster_think
    self.nextthink = main.game.level.time + local.FRAMETIME


def _start_go(self: Any, yaw_speed: float, viewheight: int) -> None:
    if not self.yaw_speed:
        self.yaw_speed = yaw_speed
    if not self.viewheight:
        self.viewheight = viewheight
    if self.spawnflags & SPAWN_TRIGGERED:
        monster_triggered_start(self)
    else:
        monster_start_go(self)


def walkmonster_start_go(self: Any) -> None:
    if not self:
        return
    if not (self.spawnflags & SPAWN_TRIGGERED) and main.game.level.time < 1:
        drop_to_floor(self)
        if self.groundentity and not m_move.walk_move(self, 0, 0):
            main.game.gi.dprintf("%s in solid at %s\n", self.classname,
                                 utils.vtos(self.s.origin))
    _start_go(self, 20, 25)


def walkmonster_start(self: Any) -> None:
    if not self:
        return
    self.think = walkmonster_start_go
    monster_start(self)


def flymonster_start_go(self: Any) -> None:
    if not self:
        return
    if not m_move.walk_move(self, 0, 0):
        main.game.gi.dprintf("%s in solid at %s\n", self.classname, utils.vtos(self.s.origin))
    _start_go(self, 10, 25)


def flymonster_start(self: Any) -> None:
    if not self:
        return
    self.flags |= local.FL_FLY
    self.think = flymonster_start_go
    monster_start(self)


def swimmonster_start_go(self: Any) -> None:
    if not self:
        return
    _start_go(self, 10, 10)


def swimmonster_start(self: Any) -> None:
    if not self:
        return
    self.flags |= local.FL_SWIM
    self.think = swimmonster_start_go
    monster_start(self)
