"""The movers (Yamagi's g_func.c): plats, rotating brushes, buttons, doors
(sliding, rotating, secret), moving water, trains and their elevators,
timers, conveyors and the kill box.

A mover moves at a constant speed (move_calc) or accelerates and decelerates
(accel_move_think), a frame at a time; a door team moves together, its
master deciding. The saved callbacks with C names that weren't PEP 8 have
new names, through the save games' ``RENAMED`` table; the spawn functions
keep their C names, the spawn table's.

The vectors are the entities' float32 arrays, and the arithmetic keeps the
port's types: where a mover stops depends on the rounding.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from collections.abc import Callable, Iterator
from typing import Any

import numpy as np

from common.header import shared
from common.shared import shared as shared_c
from common.shared.shared import vec3_origin
from game import g_combat, g_main, g_misc, g_utils
from game.header import local
from game.header.game import SOLID_BSP, SOLID_TRIGGER, SVF_MONSTER, SVF_NOCLIENT
from game.header.local import DAMAGE_NO, DAMAGE_YES, FL_TEAMSLAVE, FRAMETIME, MOD_CRUSH

MOVER_CHANNEL = shared.CHAN_NO_PHS_ADD + shared.CHAN_VOICE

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


def _master(ent: Any) -> Any:
    return ent.teammaster if ent.flags & FL_TEAMSLAVE else ent


def _team(ent: Any) -> Iterator[Any]:
    """ent, then the rest of its team chain."""
    while ent:
        yield ent
        ent = ent.teamchain


# moves at a constant speed: the whole frames, then what is left in one more


def move_done(ent: Any) -> None:
    ent.velocity[:] = 0
    if ent.moveinfo.endfunc:
        ent.moveinfo.endfunc(ent)


def move_final(ent: Any) -> None:
    if ent.moveinfo.remaining_distance == 0:
        move_done(ent)
        return
    shared_c.VectorScale(ent.moveinfo.dir, ent.moveinfo.remaining_distance / FRAMETIME,
                         ent.velocity)
    ent.think = move_done
    ent.nextthink = g_main.level.time + FRAMETIME


def move_begin(ent: Any) -> None:
    moveinfo = ent.moveinfo
    if moveinfo.speed * FRAMETIME >= moveinfo.remaining_distance:
        move_final(ent)
        return
    shared_c.VectorScale(moveinfo.dir, moveinfo.speed, ent.velocity)
    frames = math.floor((moveinfo.remaining_distance / moveinfo.speed) / FRAMETIME)
    moveinfo.remaining_distance -= frames * moveinfo.speed * FRAMETIME
    ent.nextthink = g_main.level.time + (frames * FRAMETIME)
    ent.think = move_final


def move_calc(ent: Any, dest: Any, func: Callable[[Any], None]) -> None:
    """Start ent moving to dest, then call func."""
    moveinfo = ent.moveinfo
    ent.velocity[:] = 0
    shared.VectorSubtract(dest, ent.s.origin, moveinfo.dir)
    moveinfo.remaining_distance = shared_c.VectorNormalize(moveinfo.dir)
    moveinfo.endfunc = func

    if moveinfo.speed == moveinfo.accel and moveinfo.speed == moveinfo.decel:
        # the team's master starts this frame; the others the next, as the C
        if g_main.level.current_entity is _master(ent):
            move_begin(ent)
        else:
            ent.nextthink = g_main.level.time + FRAMETIME
            ent.think = move_begin
    else:
        moveinfo.current_speed = 0
        ent.think = accel_move_think
        ent.nextthink = g_main.level.time + FRAMETIME


# turns, in angles


def _angles_to_go(ent: Any) -> Any:
    target = ent.moveinfo.end_angles if ent.moveinfo.state == STATE_UP else \
        ent.moveinfo.start_angles
    delta = vec3_origin.copy()
    shared.VectorSubtract(target, ent.s.angles, delta)
    return delta


def angle_move_done(ent: Any) -> None:
    ent.avelocity[:] = 0
    if ent.moveinfo.endfunc:
        ent.moveinfo.endfunc(ent)


def angle_move_final(ent: Any) -> None:
    move = _angles_to_go(ent)
    if not move.any():
        angle_move_done(ent)
        return
    shared_c.VectorScale(move, 1.0 / FRAMETIME, ent.avelocity)
    ent.think = angle_move_done
    ent.nextthink = g_main.level.time + FRAMETIME


def angle_move_begin(ent: Any) -> None:
    destdelta = _angles_to_go(ent)
    traveltime = shared_c.VectorLength(destdelta) / ent.moveinfo.speed
    if traveltime < FRAMETIME:
        angle_move_final(ent)
        return
    frames = math.floor(traveltime / FRAMETIME)
    # the speed that gets there in traveltime; the rest in the final frame
    shared_c.VectorScale(destdelta, 1.0 / traveltime, ent.avelocity)
    ent.nextthink = g_main.level.time + frames * FRAMETIME
    ent.think = angle_move_final


def angle_move_calc(ent: Any, func: Callable[[Any], None]) -> None:
    ent.avelocity[:] = 0
    ent.moveinfo.endfunc = func
    if g_main.level.current_entity is _master(ent):
        angle_move_begin(ent)
    else:
        ent.nextthink = g_main.level.time + FRAMETIME
        ent.think = angle_move_begin


# accelerated moves: the speeds are in units a frame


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


def accel_move_think(ent: Any) -> None:
    """A frame of the team's move done: the speed for the next."""
    moveinfo = ent.moveinfo
    moveinfo.remaining_distance -= moveinfo.current_speed
    if moveinfo.current_speed == 0:  # starting, or blocked
        _calc_accelerated_move(moveinfo)
    _accelerate(moveinfo)

    if moveinfo.remaining_distance <= moveinfo.current_speed:
        move_final(ent)
        return
    shared_c.VectorScale(moveinfo.dir, moveinfo.current_speed * 10, ent.velocity)
    ent.nextthink = g_main.level.time + FRAMETIME
    ent.think = accel_move_think


# the shared parts of the movers


def _start_sound(ent: Any) -> None:
    """The start sound, then the moving loop; only the team's master's."""
    if not ent.flags & FL_TEAMSLAVE:
        if ent.moveinfo.sound_start:
            g_main.gi.sound(ent, MOVER_CHANNEL, ent.moveinfo.sound_start, 1, shared.ATTN_STATIC, 0)
        ent.s.sound = ent.moveinfo.sound_middle


def _end_sound(ent: Any) -> None:
    if not ent.flags & FL_TEAMSLAVE:
        if ent.moveinfo.sound_end:
            g_main.gi.sound(ent, MOVER_CHANNEL, ent.moveinfo.sound_end, 1, shared.ATTN_STATIC, 0)
        ent.s.sound = 0


def _crush(self: Any, other: Any, damage: int) -> None:
    g_combat.deal_damage(other, self, self, vec3_origin, other.s.origin, vec3_origin, damage, 1, 0,
                         MOD_CRUSH)


def _crush_debris(self: Any, other: Any) -> bool:
    """Anything in the way that isn't a monster or a player (gibs, items)
    is destroyed, and if it's still there, blown up: True if it was."""
    if other.svflags & SVF_MONSTER or other.client:
        return False
    # a chance to go away on its own terms (like gibs)
    _crush(self, other, 100000)
    if other.inuse:
        # for entities without their origin near the model
        shared_c.VectorMA(other.absmin, 0.5, other.size, other.s.origin)
        g_misc.become_explosion1(other)
    return True


def _set_moveinfo(ent: Any, start_origin: Any, start_angles: Any, end_origin: Any,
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


def _default_speeds(ent: Any, speed: float) -> None:
    if not ent.speed:
        ent.speed = speed
    if not ent.accel:
        ent.accel = ent.speed
    if not ent.decel:
        ent.decel = ent.speed


def _move_distance(ent: Any, lip: float) -> Any:
    """How far ent moves along movedir: its size that way, less the lip."""
    abs_movedir = np.abs(ent.movedir)
    return (abs_movedir[0] * ent.size[0] + abs_movedir[1] * ent.size[1]
            + abs_movedir[2] * ent.size[2] - lip)


def _swap_positions(ent: Any, field: str) -> None:
    """A mover that starts open: at pos2 (its origin or its angles), and
    moving back to pos1."""
    current = getattr(ent.s, field)
    current[:] = ent.pos2
    ent.pos2[:] = ent.pos1
    ent.pos1[:] = current


def _door_sounds(ent: Any) -> None:
    ent.moveinfo.sound_start, ent.moveinfo.sound_middle, ent.moveinfo.sound_end = (
        g_main.gi.soundindex(name) for name in DOOR_SOUNDS)


def _door_message(ent: Any) -> None:
    """A door opened from elsewhere shows its message to who touches it."""
    g_main.gi.soundindex("misc/talk.wav")
    ent.touch = door_touch


def _door_shootable(ent: Any) -> None:
    ent.takedamage = DAMAGE_YES
    ent.die = door_killed
    ent.max_health = ent.health


def _door_start(ent: Any) -> None:
    """A door's team is a team of one where it has none; the next frame,
    the master evens the team's speeds, and spawns the trigger where nothing
    else opens the door."""
    if not ent.team:
        ent.teammaster = ent
    g_main.gi.linkentity(ent)
    ent.nextthink = g_main.level.time + FRAMETIME
    ent.think = calc_move_speed if ent.health or ent.targetname else spawn_door_trigger


# plats


def plat_hit_top(ent: Any) -> None:
    _end_sound(ent)
    ent.moveinfo.state = STATE_TOP
    ent.think = plat_go_down
    ent.nextthink = g_main.level.time + 3


def plat_hit_bottom(ent: Any) -> None:
    _end_sound(ent)
    ent.moveinfo.state = STATE_BOTTOM


def plat_go_down(ent: Any) -> None:
    _start_sound(ent)
    ent.moveinfo.state = STATE_DOWN
    move_calc(ent, ent.moveinfo.end_origin, plat_hit_bottom)


def plat_go_up(ent: Any) -> None:
    _start_sound(ent)
    ent.moveinfo.state = STATE_UP
    move_calc(ent, ent.moveinfo.start_origin, plat_hit_top)


def plat_blocked(self: Any, other: Any) -> None:
    if _crush_debris(self, other):
        return
    _crush(self, other, self.dmg)
    if self.moveinfo.state == STATE_UP:
        plat_go_down(self)
    elif self.moveinfo.state == STATE_DOWN:
        plat_go_up(self)


def plat_use(ent: Any, other: Any, activator: Any) -> None:
    if ent.think:
        return  # already down
    plat_go_down(ent)


def wait_and_change_think(ent: Any) -> None:
    afterwaitfunc = ent.moveinfo.endfunc
    ent.moveinfo.endfunc = None
    if afterwaitfunc:
        afterwaitfunc(ent)


def _wait_and_change(ent: Any, afterwaitfunc: Callable[[Any], None]) -> None:
    """In coop, wait coop_elevator_delay seconds before afterwaitfunc, for
    the other players to get on (Yamagi's)."""
    waittime = g_main.coop_elevator_delay.value
    if g_main.coop.value and waittime > 0.0:
        if ent.nextthink == 0:
            ent.moveinfo.endfunc = afterwaitfunc
            ent.think = wait_and_change_think
            ent.nextthink = g_main.level.time + waittime
    elif afterwaitfunc:
        afterwaitfunc(ent)


def plat_center_touch(ent: Any, other: Any, plane: Any, surf: Any) -> None:
    if not other.client or other.health <= 0:
        return
    plat = ent.enemy
    if plat.moveinfo.state == STATE_BOTTOM:
        _wait_and_change(plat, plat_go_up)
    elif plat.moveinfo.state == STATE_TOP:
        plat.nextthink = g_main.level.time + 1  # the player is still on it: wait


def _plat_spawn_inside_trigger(ent: Any) -> None:
    """The trigger on the plat that starts it moving."""
    trigger = g_utils.spawn()
    trigger.touch = plat_center_touch
    trigger.movetype = local.MOVETYPE_NONE
    trigger.solid = SOLID_TRIGGER
    trigger.enemy = ent

    tmin = vec3_origin.copy()
    tmax = vec3_origin.copy()
    tmin[0] = ent.mins[0] + 25
    tmin[1] = ent.mins[1] + 25
    tmax[0] = ent.maxs[0] - 25
    tmax[1] = ent.maxs[1] - 25
    tmax[2] = ent.maxs[2] + 8
    tmin[2] = tmax[2] - (ent.pos1[2] - ent.pos2[2] + g_main.st.lip)
    if ent.spawnflags & PLAT_LOW_TRIGGER:
        tmax[2] = tmin[2] + 8
    # a plat narrower than the margins: a trigger a unit wide in its middle
    for i in (0, 1):
        if tmax[i] - tmin[i] <= 0:
            tmin[i] = (ent.mins[i] + ent.maxs[i]) * 0.5
            tmax[i] = tmin[i] + 1
    trigger.mins[:] = tmin
    trigger.maxs[:] = tmax
    g_main.gi.linkentity(trigger)


def _tenth_or(value: float, default: float) -> float:
    # a plat's speeds are a tenth of the map's: units a frame
    return value * 0.1 if value else default


def SP_func_plat(ent: Any) -> None:  # noqa: N802
    """Drawn at the top, so it lights right; it starts at the bottom, or at
    the top until triggered when something targets it."""
    ent.s.angles[:] = 0
    ent.solid = SOLID_BSP
    ent.movetype = local.MOVETYPE_PUSH
    g_main.gi.setmodel(ent, ent.model)
    ent.blocked = plat_blocked

    ent.speed = _tenth_or(ent.speed, 20)
    ent.accel = _tenth_or(ent.accel, 5)
    ent.decel = _tenth_or(ent.decel, 5)
    if not ent.dmg:
        ent.dmg = 2
    st = g_main.st
    if not st.lip:
        st.lip = 8

    # pos1 is the top, pos2 the bottom
    ent.pos1[:] = ent.s.origin
    ent.pos2[:] = ent.s.origin
    if st.height:
        ent.pos2[2] -= st.height
    else:
        ent.pos2[2] -= (ent.maxs[2] - ent.mins[2]) - st.lip

    ent.use = plat_use
    _plat_spawn_inside_trigger(ent)

    if ent.targetname:
        ent.moveinfo.state = STATE_UP
    else:
        ent.s.origin[:] = ent.pos2
        g_main.gi.linkentity(ent)
        ent.moveinfo.state = STATE_BOTTOM

    _set_moveinfo(ent, ent.pos1, ent.s.angles, ent.pos2, ent.s.angles)
    ent.moveinfo.sound_start = g_main.gi.soundindex("plats/pt1_strt.wav")
    ent.moveinfo.sound_middle = g_main.gi.soundindex("plats/pt1_mid.wav")
    ent.moveinfo.sound_end = g_main.gi.soundindex("plats/pt1_end.wav")


# rotating brushes


def rotating_blocked(self: Any, other: Any) -> None:
    _crush(self, other, self.dmg)


def rotating_touch(self: Any, other: Any, plane: Any, surf: Any) -> None:
    if self.avelocity.any():
        _crush(self, other, self.dmg)


def rotating_use(self: Any, other: Any, activator: Any) -> None:
    if self.avelocity.any():
        self.s.sound = 0
        self.avelocity[:] = 0
        self.touch = None
    else:
        self.s.sound = self.moveinfo.sound_middle
        shared_c.VectorScale(self.movedir, self.speed, self.avelocity)
        if self.spawnflags & ROTATING_TOUCH_PAIN:
            self.touch = rotating_touch


def _rotation_axis(ent: Any, x_axis: int, y_axis: int, reverse: int) -> None:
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


def SP_func_rotating(ent: Any) -> None:  # noqa: N802
    ent.solid = SOLID_BSP
    ent.movetype = local.MOVETYPE_STOP if ent.spawnflags & ROTATING_STOP else \
        local.MOVETYPE_PUSH
    _rotation_axis(ent, ROTATING_X_AXIS, ROTATING_Y_AXIS, ROTATING_REVERSE)
    if not ent.speed:
        ent.speed = 100
    if not ent.dmg:
        ent.dmg = 2

    ent.use = rotating_use
    ent.blocked = rotating_blocked
    if ent.spawnflags & ROTATING_START_ON:
        ent.use(ent, None, None)
    if ent.spawnflags & ROTATING_ANIMATED:
        ent.s.effects |= shared.EF_ANIM_ALL
    if ent.spawnflags & ROTATING_ANIMATED_FAST:
        ent.s.effects |= shared.EF_ANIM_ALLFAST

    g_main.gi.setmodel(ent, ent.model)
    g_main.gi.linkentity(ent)


# buttons: pressed, they move, fire their targets, wait, then come back


def button_done(self: Any) -> None:
    self.moveinfo.state = STATE_BOTTOM
    self.s.effects &= ~shared.EF_ANIM23
    self.s.effects |= shared.EF_ANIM01


def button_return(self: Any) -> None:
    self.moveinfo.state = STATE_DOWN
    move_calc(self, self.moveinfo.start_origin, button_done)
    self.s.frame = 0
    if self.health:
        self.takedamage = DAMAGE_YES


def button_wait(self: Any) -> None:
    self.moveinfo.state = STATE_TOP
    self.s.effects &= ~shared.EF_ANIM01
    self.s.effects |= shared.EF_ANIM23
    g_utils.use_targets(self, self.activator)
    self.s.frame = 1
    if self.moveinfo.wait >= 0:
        self.nextthink = g_main.level.time + self.moveinfo.wait
        self.think = button_return


def _button_fire(self: Any) -> None:
    if self.moveinfo.state in (STATE_UP, STATE_TOP):
        return
    self.moveinfo.state = STATE_UP
    if self.moveinfo.sound_start and not self.flags & FL_TEAMSLAVE:
        g_main.gi.sound(self, MOVER_CHANNEL, self.moveinfo.sound_start, 1, shared.ATTN_STATIC, 0)
    move_calc(self, self.moveinfo.end_origin, button_wait)


def button_use(self: Any, other: Any, activator: Any) -> None:
    if not activator:
        return
    self.activator = activator
    _button_fire(self)


def button_touch(self: Any, other: Any, plane: Any, surf: Any) -> None:
    if not other.client or other.health <= 0:
        return
    self.activator = other
    _button_fire(self)


def button_killed(self: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    self.activator = attacker
    self.health = self.max_health
    self.takedamage = DAMAGE_NO
    _button_fire(self)


def SP_func_button(ent: Any) -> None:  # noqa: N802
    g_utils.set_movedir(ent)
    ent.movetype = local.MOVETYPE_STOP
    ent.solid = SOLID_BSP
    g_main.gi.setmodel(ent, ent.model)
    if ent.sounds != 1:
        ent.moveinfo.sound_start = g_main.gi.soundindex("switches/butn2.wav")

    _default_speeds(ent, 40)
    if not ent.wait:
        ent.wait = 3
    if not g_main.st.lip:
        g_main.st.lip = 4

    ent.pos1[:] = ent.s.origin
    shared_c.VectorMA(ent.pos1, _move_distance(ent, g_main.st.lip), ent.movedir, ent.pos2)

    ent.use = button_use
    ent.s.effects |= shared.EF_ANIM01
    if ent.health:
        ent.max_health = ent.health
        ent.die = button_killed
        ent.takedamage = DAMAGE_YES
    elif not ent.targetname:
        ent.touch = button_touch

    ent.moveinfo.state = STATE_BOTTOM
    _set_moveinfo(ent, ent.pos1, ent.s.angles, ent.pos2, ent.s.angles)
    g_main.gi.linkentity(ent)


# doors: a door's team opens together; a trigger around the team opens it
# unless something else does


def _door_use_areaportals(self: Any, open_: bool) -> None:
    if not self.target:
        return
    for portal in g_utils.find_all("targetname", self.target):
        if portal.classname.lower() == "func_areaportal":
            g_main.gi.set_area_portal_state(portal.style, open_)


def door_hit_top(self: Any) -> None:
    _end_sound(self)
    self.moveinfo.state = STATE_TOP
    if self.spawnflags & DOOR_TOGGLE:
        return
    if self.moveinfo.wait >= 0:
        self.think = door_go_down
        self.nextthink = g_main.level.time + self.moveinfo.wait


def door_hit_bottom(self: Any) -> None:
    _end_sound(self)
    self.moveinfo.state = STATE_BOTTOM
    _door_use_areaportals(self, False)


def _door_move(self: Any, dest: Any, endfunc: Callable[[Any], None]) -> None:
    # func_water and the secret doors are func_doors by now
    if self.classname == "func_door":
        move_calc(self, dest, endfunc)
    elif self.classname == "func_door_rotating":
        angle_move_calc(self, endfunc)


def door_go_down(self: Any) -> None:
    _start_sound(self)
    if self.max_health:
        self.takedamage = DAMAGE_YES
        self.health = self.max_health
    self.moveinfo.state = STATE_DOWN
    _door_move(self, self.moveinfo.start_origin, door_hit_bottom)


def _door_go_up(self: Any, activator: Any) -> None:
    if self.moveinfo.state == STATE_UP:
        return
    if self.moveinfo.state == STATE_TOP:
        # open already: wait again
        if self.moveinfo.wait >= 0:
            self.nextthink = g_main.level.time + self.moveinfo.wait
        return
    _start_sound(self)
    self.moveinfo.state = STATE_UP
    _door_move(self, self.moveinfo.end_origin, door_hit_top)
    g_utils.use_targets(self, activator)
    _door_use_areaportals(self, True)


def door_use(self: Any, other: Any, activator: Any) -> None:
    if self.flags & FL_TEAMSLAVE:
        return
    closing = self.spawnflags & DOOR_TOGGLE and self.moveinfo.state in (STATE_UP, STATE_TOP)
    for ent in _team(self):
        ent.message = None
        ent.touch = None
        if closing:
            door_go_down(ent)
        else:
            _door_go_up(ent, activator)


def door_trigger_touch(self: Any, other: Any, plane: Any, surf: Any) -> None:
    if not self.owner or other.health <= 0:
        return
    if not other.svflags & SVF_MONSTER and not other.client:
        return
    if self.owner.spawnflags & DOOR_NOMONSTER and other.svflags & SVF_MONSTER:
        return
    if g_main.level.time < self.touch_debounce_time:
        return
    self.touch_debounce_time = g_main.level.time + 1.0
    door_use(self.owner, other, other)


def calc_move_speed(self: Any) -> None:
    """The team's speeds scaled so that they all arrive together."""
    if self.flags & FL_TEAMSLAVE:
        return  # only the master
    shortest = min(math.fabs(ent.moveinfo.distance) for ent in _team(self))
    time = shortest / self.moveinfo.speed
    for ent in _team(self):
        moveinfo = ent.moveinfo
        newspeed = math.fabs(moveinfo.distance) / time
        ratio = newspeed / moveinfo.speed
        if moveinfo.accel == moveinfo.speed:
            moveinfo.accel = newspeed
        else:
            moveinfo.accel *= ratio
        if moveinfo.decel == moveinfo.speed:
            moveinfo.decel = newspeed
        else:
            moveinfo.decel *= ratio
        moveinfo.speed = newspeed


def spawn_door_trigger(ent: Any) -> None:
    """The trigger around the whole team, 60 units wider each way."""
    if ent.flags & FL_TEAMSLAVE:
        return  # only the master
    team = list(_team(ent))
    mins = np.minimum.reduce([member.absmin for member in team])
    maxs = np.maximum.reduce([member.absmax for member in team])
    mins[:2] -= 60
    maxs[:2] += 60

    trigger = g_utils.spawn()
    trigger.mins[:] = mins
    trigger.maxs[:] = maxs
    trigger.owner = ent
    trigger.solid = SOLID_TRIGGER
    trigger.movetype = local.MOVETYPE_NONE
    trigger.touch = door_trigger_touch
    g_main.gi.linkentity(trigger)

    if ent.spawnflags & DOOR_START_OPEN:
        _door_use_areaportals(ent, True)
    calc_move_speed(ent)


def door_blocked(self: Any, other: Any) -> None:
    if _crush_debris(self, other):
        return
    _crush(self, other, self.dmg)
    if self.spawnflags & DOOR_CRUSHER:
        return
    # a door with a negative wait would never come back: it crushes instead
    if self.moveinfo.wait >= 0:
        going_down = self.moveinfo.state == STATE_DOWN
        for ent in _team(self.teammaster):
            if going_down:
                _door_go_up(ent, ent.activator)
            else:
                door_go_down(ent)


def door_killed(self: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    if not attacker:
        return
    for ent in _team(self.teammaster):
        ent.health = ent.max_health
        ent.takedamage = DAMAGE_NO
    door_use(self.teammaster, attacker, attacker)


def door_touch(self: Any, other: Any, plane: Any, surf: Any) -> None:
    if not other.client:
        return
    if g_main.level.time < self.touch_debounce_time:
        return
    self.touch_debounce_time = g_main.level.time + 5.0
    g_main.gi.centerprintf(other, "%s", self.message)
    g_main.gi.sound(other, shared.CHAN_AUTO, g_main.gi.soundindex("misc/talk1.wav"), 1,
                    shared.ATTN_NORM, 0)


def SP_func_door(ent: Any) -> None:  # noqa: N802
    if ent.sounds != 1:
        _door_sounds(ent)
    g_utils.set_movedir(ent)
    ent.movetype = local.MOVETYPE_PUSH
    ent.solid = SOLID_BSP
    g_main.gi.setmodel(ent, ent.model)
    ent.blocked = door_blocked
    ent.use = door_use

    if not ent.speed:
        ent.speed = 100
    if g_main.deathmatch.value:
        ent.speed *= 2
    _default_speeds(ent, ent.speed)
    if not ent.wait:
        ent.wait = 3
    if not g_main.st.lip:
        g_main.st.lip = 8
    if not ent.dmg:
        ent.dmg = 2

    ent.pos1[:] = ent.s.origin
    ent.moveinfo.distance = _move_distance(ent, g_main.st.lip)
    shared_c.VectorMA(ent.pos1, ent.moveinfo.distance, ent.movedir, ent.pos2)
    if ent.spawnflags & DOOR_START_OPEN:
        _swap_positions(ent, "origin")

    ent.moveinfo.state = STATE_BOTTOM
    if ent.health:
        _door_shootable(ent)
    elif ent.targetname and ent.message:
        _door_message(ent)
    _set_moveinfo(ent, ent.pos1, ent.s.angles, ent.pos2, ent.s.angles)

    if ent.spawnflags & DOOR_ANIMATED:
        ent.s.effects |= shared.EF_ANIM_ALL
    if ent.spawnflags & DOOR_ANIMATED_FAST:
        ent.s.effects |= shared.EF_ANIM_ALLFAST
    _door_start(ent)


def SP_func_door_rotating(ent: Any) -> None:  # noqa: N802
    """pos1 and pos2 are angles: "distance" degrees around the axis."""
    ent.s.angles[:] = 0
    _rotation_axis(ent, DOOR_X_AXIS, DOOR_Y_AXIS, DOOR_REVERSE)

    st = g_main.st
    if not st.distance:
        g_main.gi.dprintf("%s at %s with no distance set\n", ent.classname,
                          g_utils.vtos(ent.s.origin))
        st.distance = 90
    ent.pos1[:] = ent.s.angles
    shared_c.VectorMA(ent.s.angles, st.distance, ent.movedir, ent.pos2)
    ent.moveinfo.distance = st.distance

    ent.movetype = local.MOVETYPE_PUSH
    ent.solid = SOLID_BSP
    g_main.gi.setmodel(ent, ent.model)
    ent.blocked = door_blocked
    ent.use = door_use

    _default_speeds(ent, 100)
    if not ent.wait:
        ent.wait = 3
    if not ent.dmg:
        ent.dmg = 2
    if ent.sounds != 1:
        _door_sounds(ent)

    if ent.spawnflags & DOOR_START_OPEN:
        _swap_positions(ent, "angles")
        ent.movedir[:] = -ent.movedir

    if ent.health:
        _door_shootable(ent)
    if ent.targetname and ent.message:  # as the C: a shootable door too
        _door_message(ent)

    ent.moveinfo.state = STATE_BOTTOM
    _set_moveinfo(ent, ent.s.origin, ent.pos1, ent.s.origin, ent.pos2)
    if ent.spawnflags & DOOR_ANIMATED:
        ent.s.effects |= shared.EF_ANIM_ALL
    _door_start(ent)


def SP_func_water(self: Any) -> None:  # noqa: N802
    """A door that moves water; it toggles unless it has a wait."""
    g_utils.set_movedir(self)
    self.movetype = local.MOVETYPE_PUSH
    self.solid = SOLID_BSP
    g_main.gi.setmodel(self, self.model)
    if self.sounds in (1, 2):  # water, lava
        self.moveinfo.sound_start = g_main.gi.soundindex("world/mov_watr.wav")
        self.moveinfo.sound_end = g_main.gi.soundindex("world/stp_watr.wav")

    self.pos1[:] = self.s.origin
    self.moveinfo.distance = _move_distance(self, g_main.st.lip)
    shared_c.VectorMA(self.pos1, self.moveinfo.distance, self.movedir, self.pos2)
    if self.spawnflags & DOOR_START_OPEN:
        _swap_positions(self, "origin")

    moveinfo = self.moveinfo
    moveinfo.start_origin[:] = self.pos1
    moveinfo.start_angles[:] = self.s.angles
    moveinfo.end_origin[:] = self.pos2
    moveinfo.end_angles[:] = self.s.angles
    moveinfo.state = STATE_BOTTOM

    if not self.speed:
        self.speed = 25
    moveinfo.accel = moveinfo.decel = moveinfo.speed = self.speed
    if not self.wait:
        self.wait = -1
    moveinfo.wait = self.wait

    self.use = door_use
    if self.wait == -1:
        self.spawnflags |= DOOR_TOGGLE
    self.classname = "func_door"
    g_main.gi.linkentity(self)


# trains: they go from path corner to path corner


def train_blocked(self: Any, other: Any) -> None:
    if _crush_debris(self, other):
        return
    if g_main.level.time < self.touch_debounce_time or not self.dmg:
        return
    self.touch_debounce_time = g_main.level.time + 0.5
    _crush(self, other, self.dmg)


def train_wait(self: Any) -> None:
    """At a path corner: fire its pathtarget, then wait or go on."""
    corner = self.target_ent
    if corner.pathtarget:
        savetarget = corner.target
        corner.target = corner.pathtarget
        g_utils.use_targets(corner, self.activator)
        corner.target = savetarget
        if not self.inuse:
            return  # killed by a killtarget

    if self.moveinfo.wait:
        if self.moveinfo.wait > 0:
            self.nextthink = g_main.level.time + self.moveinfo.wait
            self.think = train_next
        elif self.spawnflags & TRAIN_TOGGLE:
            train_next(self)
            self.spawnflags &= ~TRAIN_START_ON
            self.velocity[:] = 0
            self.nextthink = 0
        _end_sound(self)
    else:
        train_next(self)


def _train_move_to(self: Any, corner: Any) -> None:
    # the train's corner (its mins) goes to the path corner
    dest = vec3_origin.copy()
    shared.VectorSubtract(corner.s.origin, self.mins, dest)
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
        corner = g_utils.pick_target(self.target)
        if not corner:
            g_main.gi.dprintf("train_next: bad target %s\n", self.target)
            return
        self.target = corner.target
        if not corner.spawnflags & PATH_TELEPORT:
            break
        # a teleport corner: the train jumps there, and goes on to the next
        if not first:
            g_main.gi.dprintf("connected teleport path_corners, see %s at %s\n",
                              corner.classname, g_utils.vtos(corner.s.origin))
            return
        first = False
        shared.VectorSubtract(corner.s.origin, self.mins, self.s.origin)
        self.s.old_origin[:] = self.s.origin
        self.s.event = shared.EV_OTHER_TELEPORT
        g_main.gi.linkentity(self)

    self.moveinfo.wait = corner.wait
    self.target_ent = corner
    _start_sound(self)
    _train_move_to(self, corner)


def _train_resume(self: Any) -> None:
    _train_move_to(self, self.target_ent)


def func_train_find(self: Any) -> None:
    """The train at its first corner; it starts unless something triggers
    it."""
    if not self.target:
        g_main.gi.dprintf("train_find: no target\n")
        return
    corner = g_utils.pick_target(self.target)
    if not corner:
        g_main.gi.dprintf("train_find: target %s not found\n", self.target)
        return
    self.target = corner.target
    shared.VectorSubtract(corner.s.origin, self.mins, self.s.origin)
    g_main.gi.linkentity(self)

    if not self.targetname:
        self.spawnflags |= TRAIN_START_ON
    if self.spawnflags & TRAIN_START_ON:
        self.nextthink = g_main.level.time + FRAMETIME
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


def SP_func_train(self: Any) -> None:  # noqa: N802
    self.movetype = local.MOVETYPE_PUSH
    self.s.angles[:] = 0
    self.blocked = train_blocked
    if self.spawnflags & TRAIN_BLOCK_STOPS:
        self.dmg = 0
    elif not self.dmg:
        self.dmg = 100
    self.solid = SOLID_BSP
    g_main.gi.setmodel(self, self.model)

    if g_main.st.noise:
        self.moveinfo.sound_middle = g_main.gi.soundindex(g_main.st.noise)
    if not self.speed:
        self.speed = 100
    self.moveinfo.speed = self.speed
    self.moveinfo.accel = self.moveinfo.decel = self.moveinfo.speed

    self.use = train_use
    g_main.gi.linkentity(self)

    if self.target:
        # the second frame, once the path corners have spawned
        self.nextthink = g_main.level.time + FRAMETIME
        self.think = func_train_find
    else:
        g_main.gi.dprintf("func_train without a target at %s\n", g_utils.vtos(self.absmin))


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
        g_main.gi.dprintf("elevator used with no pathtarget\n")
        return
    target = g_utils.pick_target(other.pathtarget)
    if not target:
        g_main.gi.dprintf("elevator used with bad pathtarget: %s\n", other.pathtarget)
        return
    train.target_ent = target
    _train_resume(train)


def trigger_elevator_init(self: Any) -> None:
    if not self.target:
        g_main.gi.dprintf("trigger_elevator has no target\n")
        return
    self.movetarget = g_utils.pick_target(self.target)
    if not self.movetarget:
        g_main.gi.dprintf("trigger_elevator unable to find target %s\n", self.target)
        return
    if self.movetarget.classname != "func_train":
        g_main.gi.dprintf("trigger_elevator target %s is not a train\n", self.target)
        return
    self.use = trigger_elevator_use
    self.svflags = SVF_NOCLIENT


def SP_trigger_elevator(self: Any) -> None:  # noqa: N802
    self.think = trigger_elevator_init
    self.nextthink = g_main.level.time + FRAMETIME


# timers: fire their targets every wait seconds, give or take random


def func_timer_think(self: Any) -> None:
    g_utils.use_targets(self, self.activator)
    self.nextthink = g_main.level.time + self.wait + local.crandom() * self.random


def func_timer_use(self: Any, other: Any, activator: Any) -> None:
    if not activator:
        return
    self.activator = activator
    if self.nextthink:  # on: off
        self.nextthink = 0
    elif self.delay:
        self.nextthink = g_main.level.time + self.delay
    else:
        func_timer_think(self)


def SP_func_timer(self: Any) -> None:  # noqa: N802
    if not self.wait:
        self.wait = 1.0
    self.use = func_timer_use
    self.think = func_timer_think

    if self.random >= self.wait:
        self.random = self.wait - FRAMETIME
        g_main.gi.dprintf("func_timer at %s has random >= wait\n", g_utils.vtos(self.s.origin))
    if self.spawnflags & TIMER_START_ON:
        # "pausetime" only delays the first firing
        self.nextthink = (g_main.level.time + 1.0 + g_main.st.pausetime + self.delay + self.wait
                          + local.crandom() * self.random)
        self.activator = self
    self.svflags = SVF_NOCLIENT


# conveyors: the speed of what's on them (their surface's current); count
# holds it while they're off


def func_conveyor_use(self: Any, other: Any, activator: Any) -> None:
    if self.spawnflags & CONVEYOR_START_ON:
        self.speed = 0
        self.spawnflags &= ~CONVEYOR_START_ON
    else:
        self.speed = self.count
        self.spawnflags |= CONVEYOR_START_ON
    if not self.spawnflags & CONVEYOR_TOGGLE:
        self.count = 0


def SP_func_conveyor(self: Any) -> None:  # noqa: N802
    if not self.speed:
        self.speed = 100
    if not self.spawnflags & CONVEYOR_START_ON:
        self.count = self.speed
        self.speed = 0
    self.use = func_conveyor_use
    g_main.gi.setmodel(self, self.model)
    self.solid = SOLID_BSP
    g_main.gi.linkentity(self)


# secret doors: back, to the side, wait, and the same way home. Their
# origin is the closed position's: (0, 0, 0)


def door_secret_use(self: Any, other: Any, activator: Any) -> None:
    if self.s.origin.any():
        return  # moving already
    move_calc(self, self.pos1, door_secret_move1)
    _door_use_areaportals(self, True)


def door_secret_move1(self: Any) -> None:
    self.nextthink = g_main.level.time + 1.0
    self.think = door_secret_move2


def door_secret_move2(self: Any) -> None:
    move_calc(self, self.pos2, door_secret_move3)


def door_secret_move3(self: Any) -> None:
    if self.wait == -1:
        return  # stays open
    self.nextthink = g_main.level.time + self.wait
    self.think = door_secret_move4


def door_secret_move4(self: Any) -> None:
    move_calc(self, self.pos1, door_secret_move5)


def door_secret_move5(self: Any) -> None:
    self.nextthink = g_main.level.time + 1.0
    self.think = door_secret_move6


def door_secret_move6(self: Any) -> None:
    move_calc(self, vec3_origin, door_secret_done)


def door_secret_done(self: Any) -> None:
    if not self.targetname or self.spawnflags & SECRET_ALWAYS_SHOOT:
        self.health = 0
        self.takedamage = DAMAGE_YES
    _door_use_areaportals(self, False)


def door_secret_blocked(self: Any, other: Any) -> None:
    if _crush_debris(self, other):
        return
    if g_main.level.time < self.touch_debounce_time:
        return
    self.touch_debounce_time = g_main.level.time + 0.5
    _crush(self, other, self.dmg)


def door_secret_die(self: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    if not attacker:
        return
    self.takedamage = DAMAGE_NO
    door_secret_use(self, attacker, attacker)


def SP_func_door_secret(ent: Any) -> None:  # noqa: N802
    _door_sounds(ent)
    ent.movetype = local.MOVETYPE_PUSH
    ent.solid = SOLID_BSP
    g_main.gi.setmodel(ent, ent.model)
    ent.blocked = door_secret_blocked
    ent.use = door_secret_use

    if not ent.targetname or ent.spawnflags & SECRET_ALWAYS_SHOOT:
        ent.health = 0
        ent.takedamage = DAMAGE_YES
        ent.die = door_secret_die
    if not ent.dmg:
        ent.dmg = 2
    if not ent.wait:
        ent.wait = 5
    ent.moveinfo.accel = ent.moveinfo.decel = ent.moveinfo.speed = 50

    # pos1 is back (or down), pos2 then to the side
    forward = vec3_origin.copy()
    right = vec3_origin.copy()
    up = vec3_origin.copy()
    shared_c.AngleVectors(ent.s.angles, forward, right, up)
    ent.s.angles[:] = 0
    side = 1.0 - (ent.spawnflags & SECRET_1ST_LEFT)
    if ent.spawnflags & SECRET_1ST_DOWN:
        width = math.fabs(shared.DotProduct(up, ent.size))
    else:
        width = math.fabs(shared.DotProduct(right, ent.size))
    length = math.fabs(shared.DotProduct(forward, ent.size))
    if ent.spawnflags & SECRET_1ST_DOWN:
        shared_c.VectorMA(ent.s.origin, -1 * width, up, ent.pos1)
    else:
        shared_c.VectorMA(ent.s.origin, side * width, right, ent.pos1)
    shared_c.VectorMA(ent.pos1, length, forward, ent.pos2)

    if ent.health:
        _door_shootable(ent)
    elif ent.targetname and ent.message:
        _door_message(ent)
    ent.classname = "func_door"
    g_main.gi.linkentity(ent)


def use_killbox(self: Any, other: Any, activator: Any) -> None:
    g_utils.kill_box(self)
    # fired count times, to be sure everything is killed (Yamagi's)
    self.count -= 1
    if not self.count:
        self.think = g_utils.free_edict
        self.nextthink = g_main.level.time + 1


def SP_func_killbox(ent: Any) -> None:  # noqa: N802
    g_main.gi.setmodel(ent, ent.model)
    ent.use = use_killbox
    ent.svflags = SVF_NOCLIENT
