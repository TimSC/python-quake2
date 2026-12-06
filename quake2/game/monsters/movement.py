"""The monsters' movement (Yamagi's monster/misc/move.c): walking and flying a
step, keeping off edges and out of (or in) water, turning, and chasing a goal.

The vectors keep the port's types (lists, float32 arrays) where it matters to
the arithmetic: where a monster ends up depends on the rounding.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game import utils
from quake2.game.edict import FL_FLY, FL_PARTIALGROUND, FL_SWIM, Edict
from quake2.game.monsters.info import AI_NOSTEP
from quake2.shared import vectors
from quake2.shared.contents import CONTENTS_SOLID, MASK_MONSTERSOLID, MASK_WATER
from quake2.shared.vectors import ORIGIN, YAW, angle_mod

if TYPE_CHECKING:
    from quake2.game.main import Game

STEPSIZE = 18
NO_DIRECTION = -1


def _corner(x: int, y: int, mins: list, maxs: list) -> tuple:
    return (maxs[0] if x else mins[0]), (maxs[1] if y else mins[1])


def check_bottom(game: "Game", ent: Edict) -> bool:
    """False if part of the monster's bottom is over an edge that isn't a stair."""
    if not ent:
        return False
    gi = game.gi
    mins = [0, 0, 0]
    maxs = [0, 0, 0]
    start = [0, 0, 0]
    stop = [0, 0, 0]
    vectors.vector_add(ent.s.origin, ent.mins, mins)
    vectors.vector_add(ent.s.origin, ent.maxs, maxs)
    # all four corners over solid world: done
    start[2] = mins[2] - 1
    corners = [(x, y) for x in (0, 1) for y in (0, 1)]
    for x, y in corners:
        start[0], start[1] = _corner(x, y, mins, maxs)
        if gi.pointcontents(start) != CONTENTS_SOLID:
            break
    else:
        return True
    # else the midpoint must be within a step of the ground below, and the
    # corners within a step of the midpoint
    start[2] = mins[2]
    start[0] = stop[0] = (mins[0] + maxs[0]) * 0.5
    start[1] = stop[1] = (mins[1] + maxs[1]) * 0.5
    stop[2] = start[2] - 2 * STEPSIZE
    trace = gi.trace(start, ORIGIN, ORIGIN, stop, ent, MASK_MONSTERSOLID)
    if trace.fraction == 1.0:
        return False
    mid = bottom = trace.endpos[2]
    for x, y in corners:
        start[0], start[1] = stop[0], stop[1] = _corner(x, y, mins, maxs)
        trace = gi.trace(start, ORIGIN, ORIGIN, stop, ent, MASK_MONSTERSOLID)
        if trace.fraction != 1.0 and trace.endpos[2] > bottom:
            bottom = trace.endpos[2]
        if trace.fraction == 1.0 or mid - trace.endpos[2] > STEPSIZE:
            return False
    return True


def _relink(game: "Game", ent: Edict, relink: bool) -> None:
    if relink:
        game.gi.linkentity(ent)
        utils.touch_triggers(game, ent)


def _contents_below(game: "Game", ent: Edict, trace: Any) -> int:
    """What's at the monster's feet at the end of the trace."""
    test = [trace.endpos[0], trace.endpos[1], trace.endpos[2] + ent.mins[2] + 1]
    return game.gi.pointcontents(test)


def _fly_step(game: "Game", ent: Edict, move: Any, neworg: list, relink: bool) -> bool:
    """A flying or swimming monster's step: with a move up or down to its goal
    first (if it has an enemy), then level."""
    gi = game.gi
    for attempt in range(2):
        vectors.vector_add(ent.s.origin, move, neworg)
        if attempt == 0 and ent.enemy:
            if not ent.goalentity:
                ent.goalentity = ent.enemy
            dz = ent.s.origin[2] - ent.goalentity.s.origin[2]
            if ent.goalentity.client:
                if dz > 40:
                    neworg[2] -= 8
                if not (ent.flags & FL_SWIM and ent.waterlevel < 2) and dz < 30:
                    neworg[2] += 8
            elif dz > 8:
                neworg[2] -= 8
            elif dz > 0:
                neworg[2] -= dz
            elif dz < -8:
                neworg[2] += 8
            else:
                neworg[2] += dz
        trace = gi.trace(ent.s.origin, ent.mins, ent.maxs, neworg, ent, MASK_MONSTERSOLID)
        # flyers don't go into water, swimmers don't leave it
        if ent.flags & FL_FLY and not ent.waterlevel:
            if _contents_below(game, ent, trace) & MASK_WATER:
                return False
        if ent.flags & FL_SWIM and ent.waterlevel < 2:
            if not (_contents_below(game, ent, trace) & MASK_WATER):
                return False
        if trace.fraction == 1:
            vectors.vector_copy(trace.endpos, ent.s.origin)
            _relink(game, ent, relink)
            return True
        if not ent.enemy:
            break
    return False


def move_step(game: "Game", ent: Edict, move: Any, relink: bool) -> bool:
    """Moves the monster a step, up stairs and down slopes; False (and not
    moved) if it can't."""
    if not ent:
        return False
    gi = game.gi
    oldorg = [0.0, 0.0, 0.0]
    neworg = [0.0, 0.0, 0.0]
    end = [0.0, 0.0, 0.0]
    vectors.vector_copy(ent.s.origin, oldorg)
    vectors.vector_add(ent.s.origin, move, neworg)
    if ent.flags & (FL_SWIM | FL_FLY):
        return _fly_step(game, ent, move, neworg, relink)
    # down from a step above where it wants to be
    stepsize = STEPSIZE if not (ent.monsterinfo.aiflags & AI_NOSTEP) else 1
    neworg[2] += stepsize
    vectors.vector_copy(neworg, end)
    end[2] -= stepsize * 2
    trace = gi.trace(neworg, ent.mins, ent.maxs, end, ent, MASK_MONSTERSOLID)
    if trace.allsolid:
        return False
    if trace.startsolid:
        neworg[2] -= stepsize
        trace = gi.trace(neworg, ent.mins, ent.maxs, end, ent, MASK_MONSTERSOLID)
        if trace.allsolid or trace.startsolid:
            return False
    if ent.waterlevel == 0 and _contents_below(game, ent, trace) & MASK_WATER:
        return False  # not into water
    if trace.fraction == 1:
        if ent.flags & FL_PARTIALGROUND:
            # the ground went from under it: it falls
            vectors.vector_add(ent.s.origin, move, ent.s.origin)
            _relink(game, ent, relink)
            ent.groundentity = None
            return True
        return False  # off an edge
    vectors.vector_copy(trace.endpos, ent.s.origin)
    if not check_bottom(game, ent):
        if ent.flags & FL_PARTIALGROUND:
            # most of the floor went from under it, and it's getting off
            _relink(game, ent, relink)
            return True
        vectors.vector_copy(oldorg, ent.s.origin)
        return False
    ent.flags &= ~FL_PARTIALGROUND
    ent.groundentity = trace.ent
    ent.groundentity_linkcount = trace.ent.linkcount
    _relink(game, ent, relink)
    return True


def change_yaw(ent: Edict) -> None:
    """Turns towards the ideal yaw, by the yaw speed at most."""
    if not ent:
        return
    current = angle_mod(ent.s.angles[YAW])
    ideal = ent.ideal_yaw
    if current == ideal:
        return
    move = ideal - current
    speed = ent.yaw_speed
    if ideal > current:
        if move >= 180:
            move = move - 360
    elif move <= -180:
        move = move + 360
    if move > 0:
        move = min(move, speed)
    elif move < -speed:
        move = -speed
    ent.s.angles[YAW] = angle_mod(current + move)


def _step_vector(yaw: float, dist: float) -> list:
    yaw = yaw * math.pi * 2 / 360
    return [math.cos(yaw) * dist, math.sin(yaw) * dist, 0]


def step_direction(game: "Game", ent: Edict, yaw: float, dist: float) -> bool:
    """Turns to the direction, and steps if facing near enough it."""
    if not ent:
        return False
    oldorigin = [0.0, 0.0, 0.0]
    ent.ideal_yaw = yaw
    change_yaw(ent)
    move = _step_vector(yaw, dist)
    vectors.vector_copy(ent.s.origin, oldorigin)
    moved = move_step(game, ent, move, False)
    if moved:
        delta = ent.s.angles[YAW] - ent.ideal_yaw
        if 45 < delta < 315:
            vectors.vector_copy(oldorigin, ent.s.origin)  # not turned far enough to step
    game.gi.linkentity(ent)
    utils.touch_triggers(game, ent)
    return moved


def new_chase_dir(game: "Game", actor: Edict, enemy: Edict, dist: float) -> None:
    """A new direction towards the enemy: straight at it, along either axis,
    the old way, any way but back, and back."""
    if not actor or not enemy:
        return
    d = np.zeros((3,), dtype=np.float32)
    # the old way snapped to 45 degrees: the port didn't truncate as the C
    olddir = angle_mod(int(actor.ideal_yaw / 45) * 45)
    turnaround = angle_mod(olddir - 180)
    deltax = enemy.s.origin[0] - actor.s.origin[0]
    deltay = enemy.s.origin[1] - actor.s.origin[1]
    d[1] = 0 if deltax > 10 else 180 if deltax < -10 else NO_DIRECTION
    d[2] = 270 if deltay < -10 else 90 if deltay > 10 else NO_DIRECTION
    if d[1] != NO_DIRECTION and d[2] != NO_DIRECTION:
        if d[1] == 0:
            tdir = 45 if d[2] == 90 else 315
        else:
            tdir = 135 if d[2] == 90 else 215
        if tdir != turnaround and step_direction(game, actor, tdir, dist):
            return
    # along the axes, the longer first (or at random)
    if (game.random.randk() & 3) & 1 or abs(deltay) > abs(deltax):
        d[1], d[2] = d[2], d[1]
    for axis in (1, 2):
        if d[axis] != NO_DIRECTION and d[axis] != turnaround and step_direction(
                game, actor, d[axis], dist):
            return
    # no direct way to the enemy
    if olddir != NO_DIRECTION and step_direction(game, actor, olddir, dist):
        return
    directions = range(0, 316, 45) if game.random.randk() & 1 else range(315, -1, -45)
    for tdir in directions:
        if tdir != turnaround and step_direction(game, actor, tdir, dist):
            return
    if turnaround != NO_DIRECTION and step_direction(game, actor, turnaround, dist):
        return
    actor.ideal_yaw = olddir
    # a bridge pulled out from under it can leave it nowhere to stand
    if not check_bottom(game, actor):
        actor.flags |= FL_PARTIALGROUND


def close_enough(ent: Edict, goal: Edict, dist: float) -> bool:
    """Whether the goal is within dist of the monster's box on every axis."""
    if not ent or not goal:
        return False
    return all(goal.absmin[i] <= ent.absmax[i] + dist and goal.absmax[i] >= ent.absmin[i] - dist
               for i in range(3))


def move_to_goal(game: "Game", ent: Edict, dist: float) -> None:
    """A step towards the goal, finding a way around what's in the way."""
    if not ent:
        return
    goal = ent.goalentity
    if not ent.groundentity and not (ent.flags & (FL_FLY | FL_SWIM)):
        return
    if ent.enemy and close_enough(ent, ent.enemy, dist):
        return  # the next step would hit the enemy
    # bump around
    if (game.random.randk() & 3) == 1 or not step_direction(game, ent, ent.ideal_yaw, dist):
        if ent.inuse:
            new_chase_dir(game, ent, goal, dist)


def walk_move(game: "Game", ent: Edict, yaw: float, dist: float) -> bool:
    """A step along yaw; False if something's in the way."""
    if not ent:
        return False
    if not ent.groundentity and not (ent.flags & (FL_FLY | FL_SWIM)):
        return False
    return move_step(game, ent, _step_vector(yaw, dist), True)
