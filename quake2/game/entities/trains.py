"""Trains (Yamagi's g_func.c): they go from path corner to path corner; and
the elevators that send them to a corner.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING

from quake2.game import utils
from quake2.game.edict import MOVETYPE_PUSH, SOLID_BSP, SVF_NOCLIENT, Edict
from quake2.game.entities.movers import (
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
from quake2.game.state import FRAMETIME
from quake2.shared import vectors
from quake2.shared.effects import EntityEvent
from quake2.shared.vectors import ORIGIN

if TYPE_CHECKING:
    from quake2.game.main import Game


def train_blocked(game: "Game", self: Edict, other: Edict) -> None:
    if crush_debris(game, self, other):
        return
    if game.level.time < self.touch_debounce_time or not self.dmg:
        return
    self.touch_debounce_time = game.level.time + 0.5
    crush(game, self, other, self.dmg)


def train_wait(game: "Game", self: Edict) -> None:
    """At a path corner: fire its pathtarget, then wait or go on."""
    corner = self.target_ent
    if corner.pathtarget:
        savetarget = corner.target
        corner.target = corner.pathtarget
        utils.use_targets(game, corner, self.activator)
        corner.target = savetarget
        if not self.inuse:
            return  # killed by a killtarget

    if self.moveinfo.wait:
        if self.moveinfo.wait > 0:
            self.nextthink = game.level.time + self.moveinfo.wait
            self.think = train_next
        elif self.spawnflags & TRAIN_TOGGLE:
            train_next(game, self)
            self.spawnflags &= ~TRAIN_START_ON
            self.velocity[:] = 0
            self.nextthink = 0
        end_sound(game, self)
    else:
        train_next(game, self)


def _train_move_to(game: "Game", self: Edict, corner: Edict) -> None:
    # the train's corner (its mins) goes to the path corner
    dest = ORIGIN.copy()
    vectors.vector_subtract(corner.s.origin, self.mins, dest)
    self.moveinfo.state = STATE_TOP
    self.moveinfo.start_origin[:] = self.s.origin
    self.moveinfo.end_origin[:] = dest
    move_calc(game, self, dest, train_wait)
    self.spawnflags |= TRAIN_START_ON


def train_next(game: "Game", self: Edict) -> None:
    first = True
    while True:
        if not self.target:
            return
        corner = utils.pick_target(game, self.target)
        if not corner:
            game.gi.dprintf("train_next: bad target %s\n", self.target)
            return
        self.target = corner.target
        if not corner.spawnflags & PATH_TELEPORT:
            break
        # a teleport corner: the train jumps there, and goes on to the next
        if not first:
            game.gi.dprintf("connected teleport path_corners, see %s at %s\n",
                            corner.classname, utils.vtos(corner.s.origin))
            return
        first = False
        vectors.vector_subtract(corner.s.origin, self.mins, self.s.origin)
        self.s.old_origin[:] = self.s.origin
        self.s.event = EntityEvent.OTHER_TELEPORT
        game.gi.linkentity(self)

    self.moveinfo.wait = corner.wait
    self.target_ent = corner
    start_sound(game, self)
    _train_move_to(game, self, corner)


def _train_resume(game: "Game", self: Edict) -> None:
    _train_move_to(game, self, self.target_ent)


def func_train_find(game: "Game", self: Edict) -> None:
    """The train at its first corner; it starts unless something triggers
    it."""
    if not self.target:
        game.gi.dprintf("train_find: no target\n")
        return
    corner = utils.pick_target(game, self.target)
    if not corner:
        game.gi.dprintf("train_find: target %s not found\n", self.target)
        return
    self.target = corner.target
    vectors.vector_subtract(corner.s.origin, self.mins, self.s.origin)
    game.gi.linkentity(self)

    if not self.targetname:
        self.spawnflags |= TRAIN_START_ON
    if self.spawnflags & TRAIN_START_ON:
        self.nextthink = game.level.time + FRAMETIME
        self.think = train_next
        self.activator = self


def train_use(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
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
        _train_resume(game, self)
    else:
        train_next(game, self)


def spawn_func_train(game: "Game", self: Edict) -> None:
    self.movetype = MOVETYPE_PUSH
    self.s.angles[:] = 0
    self.blocked = train_blocked
    if self.spawnflags & TRAIN_BLOCK_STOPS:
        self.dmg = 0
    elif not self.dmg:
        self.dmg = 100
    self.solid = SOLID_BSP
    game.gi.setmodel(self, self.model)

    if game.spawn_temp.noise:
        self.moveinfo.sound_middle = game.gi.soundindex(game.spawn_temp.noise)
    if not self.speed:
        self.speed = 100
    self.moveinfo.speed = self.speed
    self.moveinfo.accel = self.moveinfo.decel = self.moveinfo.speed

    self.use = train_use
    game.gi.linkentity(self)

    if self.target:
        # the second frame, once the path corners have spawned
        self.nextthink = game.level.time + FRAMETIME
        self.think = func_train_find
    else:
        game.gi.dprintf("func_train without a target at %s\n", utils.vtos(self.absmin))


def trigger_elevator_use(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    """Send the train to the user's pathtarget, if it's standing."""
    if not other:
        return
    train = self.movetarget
    if not train or not train.inuse or train.classname != "func_train":
        return
    if train.nextthink:
        return
    if not other.pathtarget:
        game.gi.dprintf("elevator used with no pathtarget\n")
        return
    target = utils.pick_target(game, other.pathtarget)
    if not target:
        game.gi.dprintf("elevator used with bad pathtarget: %s\n", other.pathtarget)
        return
    train.target_ent = target
    _train_resume(game, train)


def trigger_elevator_init(game: "Game", self: Edict) -> None:
    if not self.target:
        game.gi.dprintf("trigger_elevator has no target\n")
        return
    self.movetarget = utils.pick_target(game, self.target)
    if not self.movetarget:
        game.gi.dprintf("trigger_elevator unable to find target %s\n", self.target)
        return
    if self.movetarget.classname != "func_train":
        game.gi.dprintf("trigger_elevator target %s is not a train\n", self.target)
        return
    self.use = trigger_elevator_use
    self.svflags = SVF_NOCLIENT


def spawn_trigger_elevator(game: "Game", self: Edict) -> None:
    self.think = trigger_elevator_init
    self.nextthink = game.level.time + FRAMETIME
