"""Trains (Yamagi's g_func.c): they go from path corner to path corner; and
the elevators that send them to a corner.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import Any

from quake2.engine import shared, vectors
from quake2.engine.vectors import ORIGIN
from quake2.game import local, main, utils
from quake2.game.edict import SOLID_BSP, SVF_NOCLIENT
from quake2.game.local import FRAMETIME
from quake2.game.movers import (
    PATH_TELEPORT,
    STATE_TOP,
    TRAIN_BLOCK_STOPS,
    TRAIN_START_ON,
    TRAIN_TOGGLE,
    crush,
    crush_debris,
    end_sound,
    move_calc,
    start_sound,
)


def train_blocked(self: Any, other: Any) -> None:
    if crush_debris(self, other):
        return
    if main.game.level.time < self.touch_debounce_time or not self.dmg:
        return
    self.touch_debounce_time = main.game.level.time + 0.5
    crush(self, other, self.dmg)


def train_wait(self: Any) -> None:
    """At a path corner: fire its pathtarget, then wait or go on."""
    corner = self.target_ent
    if corner.pathtarget:
        savetarget = corner.target
        corner.target = corner.pathtarget
        utils.use_targets(corner, self.activator)
        corner.target = savetarget
        if not self.inuse:
            return  # killed by a killtarget

    if self.moveinfo.wait:
        if self.moveinfo.wait > 0:
            self.nextthink = main.game.level.time + self.moveinfo.wait
            self.think = train_next
        elif self.spawnflags & TRAIN_TOGGLE:
            train_next(self)
            self.spawnflags &= ~TRAIN_START_ON
            self.velocity[:] = 0
            self.nextthink = 0
        end_sound(self)
    else:
        train_next(self)


def _train_move_to(self: Any, corner: Any) -> None:
    # the train's corner (its mins) goes to the path corner
    dest = ORIGIN.copy()
    vectors.vector_subtract(corner.s.origin, self.mins, dest)
    self.moveinfo.state = STATE_TOP
    self.moveinfo.start_origin[:] = self.s.origin
    self.moveinfo.end_origin[:] = dest
    move_calc(self, dest, train_wait)
    self.spawnflags |= TRAIN_START_ON


def train_next(self: Any) -> None:
    first = True
    while True:
        if not self.target:
            return
        corner = utils.pick_target(self.target)
        if not corner:
            main.game.gi.dprintf("train_next: bad target %s\n", self.target)
            return
        self.target = corner.target
        if not corner.spawnflags & PATH_TELEPORT:
            break
        # a teleport corner: the train jumps there, and goes on to the next
        if not first:
            main.game.gi.dprintf("connected teleport path_corners, see %s at %s\n",
                                 corner.classname, utils.vtos(corner.s.origin))
            return
        first = False
        vectors.vector_subtract(corner.s.origin, self.mins, self.s.origin)
        self.s.old_origin[:] = self.s.origin
        self.s.event = shared.EntityEvent.OTHER_TELEPORT
        main.game.gi.linkentity(self)

    self.moveinfo.wait = corner.wait
    self.target_ent = corner
    start_sound(self)
    _train_move_to(self, corner)


def _train_resume(self: Any) -> None:
    _train_move_to(self, self.target_ent)


def func_train_find(self: Any) -> None:
    """The train at its first corner; it starts unless something triggers
    it."""
    if not self.target:
        main.game.gi.dprintf("train_find: no target\n")
        return
    corner = utils.pick_target(self.target)
    if not corner:
        main.game.gi.dprintf("train_find: target %s not found\n", self.target)
        return
    self.target = corner.target
    vectors.vector_subtract(corner.s.origin, self.mins, self.s.origin)
    main.game.gi.linkentity(self)

    if not self.targetname:
        self.spawnflags |= TRAIN_START_ON
    if self.spawnflags & TRAIN_START_ON:
        self.nextthink = main.game.level.time + FRAMETIME
        self.think = train_next
        self.activator = self


def train_use(self: Any, other: Any, activator: Any) -> None:
    if not activator:
        return
    self.activator = activator
    if self.spawnflags & TRAIN_START_ON:
        if not self.spawnflags & TRAIN_TOGGLE:
            return
        self.spawnflags &= ~TRAIN_START_ON
        self.velocity[:] = 0
        self.nextthink = 0
    elif self.target_ent:
        _train_resume(self)
    else:
        train_next(self)


def spawn_func_train(self: Any) -> None:
    self.movetype = local.MOVETYPE_PUSH
    self.s.angles[:] = 0
    self.blocked = train_blocked
    if self.spawnflags & TRAIN_BLOCK_STOPS:
        self.dmg = 0
    elif not self.dmg:
        self.dmg = 100
    self.solid = SOLID_BSP
    main.game.gi.setmodel(self, self.model)

    if main.game.spawn_temp.noise:
        self.moveinfo.sound_middle = main.game.gi.soundindex(main.game.spawn_temp.noise)
    if not self.speed:
        self.speed = 100
    self.moveinfo.speed = self.speed
    self.moveinfo.accel = self.moveinfo.decel = self.moveinfo.speed

    self.use = train_use
    main.game.gi.linkentity(self)

    if self.target:
        # the second frame, once the path corners have spawned
        self.nextthink = main.game.level.time + FRAMETIME
        self.think = func_train_find
    else:
        main.game.gi.dprintf("func_train without a target at %s\n", utils.vtos(self.absmin))


def trigger_elevator_use(self: Any, other: Any, activator: Any) -> None:
    """Send the train to the user's pathtarget, if it's standing."""
    if not other:
        return
    train = self.movetarget
    if not train or not train.inuse or train.classname != "func_train":
        return
    if train.nextthink:
        return
    if not other.pathtarget:
        main.game.gi.dprintf("elevator used with no pathtarget\n")
        return
    target = utils.pick_target(other.pathtarget)
    if not target:
        main.game.gi.dprintf("elevator used with bad pathtarget: %s\n", other.pathtarget)
        return
    train.target_ent = target
    _train_resume(train)


def trigger_elevator_init(self: Any) -> None:
    if not self.target:
        main.game.gi.dprintf("trigger_elevator has no target\n")
        return
    self.movetarget = utils.pick_target(self.target)
    if not self.movetarget:
        main.game.gi.dprintf("trigger_elevator unable to find target %s\n", self.target)
        return
    if self.movetarget.classname != "func_train":
        main.game.gi.dprintf("trigger_elevator target %s is not a train\n", self.target)
        return
    self.use = trigger_elevator_use
    self.svflags = SVF_NOCLIENT


def spawn_trigger_elevator(self: Any) -> None:
    self.think = trigger_elevator_init
    self.nextthink = main.game.level.time + FRAMETIME
