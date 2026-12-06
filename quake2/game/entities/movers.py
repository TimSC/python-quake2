"""How the movers move (Yamagi's g_func.c): at a constant speed (move_calc),
turning (angle_move_calc), or accelerating and decelerating
(accel_move_think), a frame at a time; their states, spawnflags and sounds,
and what they do to what is in the way. A door team moves together, its
master deciding.

The saved callbacks with C names that weren't PEP 8 have new names, through
the save games' ``RENAMED`` table. The vectors are the entities' float32
arrays, and the arithmetic keeps the port's types: where a mover stops
depends on the rounding.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game import combat, gibs
from quake2.game.damage import MOD_CRUSH
from quake2.game.edict import FL_TEAMSLAVE, SVF_MONSTER, Edict
from quake2.game.state import FRAMETIME
from quake2.shared import vectors
from quake2.shared.game_api import ATTN_STATIC, CHAN_NO_PHS_ADD, CHAN_VOICE
from quake2.shared.vectors import ORIGIN

if TYPE_CHECKING:
    from quake2.game.main import Game

MOVER_CHANNEL = CHAN_NO_PHS_ADD + CHAN_VOICE

# where a mover is: moveinfo.state, stored in the save games
STATE_TOP = 0

STATE_BOTTOM = 1

STATE_UP = 2

STATE_DOWN = 3

# spawnflags
PLAT_LOW_TRIGGER = 1

ROTATING_START_ON = 1

ROTATING_REVERSE = 2

ROTATING_X_AXIS = 4

ROTATING_Y_AXIS = 8

ROTATING_TOUCH_PAIN = 16

ROTATING_STOP = 32

ROTATING_ANIMATED = 64

ROTATING_ANIMATED_FAST = 128

DOOR_START_OPEN = 1

DOOR_REVERSE = 2

DOOR_CRUSHER = 4

DOOR_NOMONSTER = 8

DOOR_ANIMATED = 16

DOOR_TOGGLE = 32

DOOR_X_AXIS = 64  # a rotating door's; a sliding door's ANIMATED_FAST

DOOR_Y_AXIS = 128

DOOR_ANIMATED_FAST = 64

TRAIN_START_ON = 1

TRAIN_TOGGLE = 2

TRAIN_BLOCK_STOPS = 4

PATH_TELEPORT = 1  # a path_corner's: the train jumps there

TIMER_START_ON = 1

CONVEYOR_START_ON = 1

CONVEYOR_TOGGLE = 2

SECRET_ALWAYS_SHOOT = 1

SECRET_1ST_LEFT = 2

SECRET_1ST_DOWN = 4

DOOR_SOUNDS = ("doors/dr1_strt.wav", "doors/dr1_mid.wav", "doors/dr1_end.wav")


def _master(ent: Edict) -> Edict:
    return ent.teammaster if ent.flags & FL_TEAMSLAVE else ent


def team_members(ent: Edict | None) -> Iterator[Edict]:
    """ent, then the rest of its team chain."""
    while ent:
        yield ent
        ent = ent.teamchain


def move_done(game: "Game", ent: Edict) -> None:
    ent.velocity[:] = 0
    if ent.moveinfo.endfunc:
        ent.moveinfo.endfunc(game, ent)


def move_final(game: "Game", ent: Edict) -> None:
    if ent.moveinfo.remaining_distance == 0:
        move_done(game, ent)
        return
    vectors.vector_scale(ent.moveinfo.dir, ent.moveinfo.remaining_distance / FRAMETIME,
                         ent.velocity)
    ent.think = move_done
    ent.nextthink = game.level.time + FRAMETIME


def move_begin(game: "Game", ent: Edict) -> None:
    moveinfo = ent.moveinfo
    if moveinfo.speed * FRAMETIME >= moveinfo.remaining_distance:
        move_final(game, ent)
        return
    vectors.vector_scale(moveinfo.dir, moveinfo.speed, ent.velocity)
    frames = math.floor((moveinfo.remaining_distance / moveinfo.speed) / FRAMETIME)
    moveinfo.remaining_distance -= frames * moveinfo.speed * FRAMETIME
    ent.nextthink = game.level.time + (frames * FRAMETIME)
    ent.think = move_final


def move_calc(game: "Game", ent: Edict, dest: Any, func: Callable[["Game", Edict], None]) -> None:
    """Start ent moving to dest, then call func."""
    moveinfo = ent.moveinfo
    ent.velocity[:] = 0
    vectors.vector_subtract(dest, ent.s.origin, moveinfo.dir)
    moveinfo.remaining_distance = vectors.vector_normalize(moveinfo.dir)
    moveinfo.endfunc = func

    if moveinfo.speed == moveinfo.accel and moveinfo.speed == moveinfo.decel:
        # the team's master starts this frame; the others the next, as the C
        if game.level.current_entity is _master(ent):
            move_begin(game, ent)
        else:
            ent.nextthink = game.level.time + FRAMETIME
            ent.think = move_begin
    else:
        moveinfo.current_speed = 0
        ent.think = accel_move_think
        ent.nextthink = game.level.time + FRAMETIME


def _angles_to_go(ent: Edict) -> Any:
    target = ent.moveinfo.end_angles if ent.moveinfo.state == STATE_UP else \
        ent.moveinfo.start_angles
    delta = ORIGIN.copy()
    vectors.vector_subtract(target, ent.s.angles, delta)
    return delta


def angle_move_done(game: "Game", ent: Edict) -> None:
    ent.avelocity[:] = 0
    if ent.moveinfo.endfunc:
        ent.moveinfo.endfunc(game, ent)


def angle_move_final(game: "Game", ent: Edict) -> None:
    move = _angles_to_go(ent)
    if not move.any():
        angle_move_done(game, ent)
        return
    vectors.vector_scale(move, 1.0 / FRAMETIME, ent.avelocity)
    ent.think = angle_move_done
    ent.nextthink = game.level.time + FRAMETIME


def angle_move_begin(game: "Game", ent: Edict) -> None:
    destdelta = _angles_to_go(ent)
    traveltime = vectors.vector_length(destdelta) / ent.moveinfo.speed
    if traveltime < FRAMETIME:
        angle_move_final(game, ent)
        return
    frames = math.floor(traveltime / FRAMETIME)
    # the speed that gets there in traveltime; the rest in the final frame
    vectors.vector_scale(destdelta, 1.0 / traveltime, ent.avelocity)
    ent.nextthink = game.level.time + frames * FRAMETIME
    ent.think = angle_move_final


def angle_move_calc(game: "Game", ent: Edict, func: Callable[["Game", Edict], None]) -> None:
    ent.avelocity[:] = 0
    ent.moveinfo.endfunc = func
    if game.level.current_entity is _master(ent):
        angle_move_begin(game, ent)
    else:
        ent.nextthink = game.level.time + FRAMETIME
        ent.think = angle_move_begin


def _acceleration_distance(target: float, rate: float) -> float:
    return target * ((target / rate) + 1) / 2


def _calc_accelerated_move(moveinfo: Any) -> None:
    moveinfo.move_speed = moveinfo.speed
    if moveinfo.remaining_distance < moveinfo.accel:
        moveinfo.current_speed = moveinfo.remaining_distance
        return

    accel_dist = _acceleration_distance(moveinfo.speed, moveinfo.accel)
    decel_dist = _acceleration_distance(moveinfo.speed, moveinfo.decel)
    if (moveinfo.remaining_distance - accel_dist - decel_dist) < 0:
        # too short to reach full speed: the top speed that turns in time
        f = (moveinfo.accel + moveinfo.decel) / (moveinfo.accel * moveinfo.decel)
        moveinfo.move_speed = (-2 + math.sqrt(4 - 4 * f * (-2 * moveinfo.remaining_distance))) / (
            2 * f)
        decel_dist = _acceleration_distance(moveinfo.move_speed, moveinfo.decel)
    moveinfo.decel_distance = decel_dist


def _accelerate(moveinfo: Any) -> None:
    """The next frame's speed."""
    if moveinfo.remaining_distance <= moveinfo.decel_distance:
        # decelerating
        if moveinfo.remaining_distance < moveinfo.decel_distance:
            if moveinfo.next_speed:
                moveinfo.current_speed = moveinfo.next_speed
                moveinfo.next_speed = 0
                return
            if moveinfo.current_speed > moveinfo.decel:
                moveinfo.current_speed -= moveinfo.decel
        return

    if moveinfo.current_speed == moveinfo.move_speed:
        # at full speed, and starting to decelerate during this move?
        if (moveinfo.remaining_distance - moveinfo.current_speed) < moveinfo.decel_distance:
            if not moveinfo.move_speed:
                return
            p1_distance = moveinfo.remaining_distance - moveinfo.decel_distance
            p2_distance = moveinfo.move_speed * (1.0 - (p1_distance / moveinfo.move_speed))
            distance = p1_distance + p2_distance
            if not distance:
                return
            moveinfo.current_speed = moveinfo.move_speed
            moveinfo.next_speed = moveinfo.move_speed - moveinfo.decel * (p2_distance / distance)
            return

    if moveinfo.current_speed < moveinfo.speed:
        # accelerating
        old_speed = moveinfo.current_speed
        moveinfo.current_speed = min(moveinfo.current_speed + moveinfo.accel, moveinfo.speed)
        if (moveinfo.remaining_distance - moveinfo.current_speed) >= moveinfo.decel_distance:
            return
        # this move speeds up to move_speed and crosses decel_distance: the
        # move's average speed
        p1_distance = moveinfo.remaining_distance - moveinfo.decel_distance
        p1_speed = (old_speed + moveinfo.move_speed) / 2.0
        p2_distance = moveinfo.move_speed * (1.0 - (p1_distance / p1_speed))
        distance = p1_distance + p2_distance
        moveinfo.current_speed = (p1_speed * (p1_distance / distance)) + (
            moveinfo.move_speed * (p2_distance / distance))
        moveinfo.next_speed = moveinfo.move_speed - moveinfo.decel * (p2_distance / distance)


def accel_move_think(game: "Game", ent: Edict) -> None:
    """A frame of the team's move done: the speed for the next."""
    moveinfo = ent.moveinfo
    moveinfo.remaining_distance -= moveinfo.current_speed
    if moveinfo.current_speed == 0:  # starting, or blocked
        _calc_accelerated_move(moveinfo)
    _accelerate(moveinfo)

    if moveinfo.remaining_distance <= moveinfo.current_speed:
        move_final(game, ent)
        return
    vectors.vector_scale(moveinfo.dir, moveinfo.current_speed * 10, ent.velocity)
    ent.nextthink = game.level.time + FRAMETIME
    ent.think = accel_move_think


def start_sound(game: "Game", ent: Edict) -> None:
    """The start sound, then the moving loop; only the team's master's."""
    if not ent.flags & FL_TEAMSLAVE:
        if ent.moveinfo.sound_start:
            game.gi.sound(ent, MOVER_CHANNEL, ent.moveinfo.sound_start, 1, ATTN_STATIC,
                          0)
        ent.s.sound = ent.moveinfo.sound_middle


def end_sound(game: "Game", ent: Edict) -> None:
    if not ent.flags & FL_TEAMSLAVE:
        if ent.moveinfo.sound_end:
            game.gi.sound(ent, MOVER_CHANNEL, ent.moveinfo.sound_end, 1, ATTN_STATIC,
                          0)
        ent.s.sound = 0


def crush(game: "Game", self: Edict, other: Edict, damage: int) -> None:
    combat.deal_damage(game, other, self, self, ORIGIN, other.s.origin, ORIGIN, damage, 1, 0,
                         MOD_CRUSH)


def crush_debris(game: "Game", self: Edict, other: Edict) -> bool:
    """Anything in the way that isn't a monster or a player (gibs, items)
    is destroyed, and if it's still there, blown up: True if it was."""
    if other.svflags & SVF_MONSTER or other.client:
        return False
    # a chance to go away on its own terms (like gibs)
    crush(game, self, other, 100000)
    if other.inuse:
        # for entities without their origin near the model
        vectors.vector_ma(other.absmin, 0.5, other.size, other.s.origin)
        gibs.become_explosion1(game, other)
    return True


def set_moveinfo(ent: Edict, start_origin: Any, start_angles: Any, end_origin: Any,
                  end_angles: Any) -> None:
    moveinfo = ent.moveinfo
    moveinfo.speed = ent.speed
    moveinfo.accel = ent.accel
    moveinfo.decel = ent.decel
    moveinfo.wait = ent.wait
    moveinfo.start_origin[:] = start_origin
    moveinfo.start_angles[:] = start_angles
    moveinfo.end_origin[:] = end_origin
    moveinfo.end_angles[:] = end_angles


def default_speeds(ent: Edict, speed: float) -> None:
    if not ent.speed:
        ent.speed = speed
    if not ent.accel:
        ent.accel = ent.speed
    if not ent.decel:
        ent.decel = ent.speed


def move_distance(ent: Edict, lip: float) -> Any:
    """How far ent moves along movedir: its size that way, less the lip."""
    abs_movedir = np.abs(ent.movedir)
    return (abs_movedir[0] * ent.size[0] + abs_movedir[1] * ent.size[1]
            + abs_movedir[2] * ent.size[2] - lip)


def swap_positions(ent: Edict, field: str) -> None:
    """A mover that starts open: at pos2 (its origin or its angles), and
    moving back to pos1."""
    current = getattr(ent.s, field)
    current[:] = ent.pos2
    ent.pos2[:] = ent.pos1
    ent.pos1[:] = current


def rotation_axis(ent: Edict, x_axis: int, y_axis: int, reverse: int) -> None:
    """movedir is the axis, as angles: around Z unless X_AXIS or Y_AXIS."""
    ent.movedir[:] = 0
    if ent.spawnflags & x_axis:
        ent.movedir[2] = 1.0
    elif ent.spawnflags & y_axis:
        ent.movedir[0] = 1.0
    else:
        ent.movedir[1] = 1.0
    if ent.spawnflags & reverse:
        ent.movedir[:] = -ent.movedir
