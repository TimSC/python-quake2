"""Doors (Yamagi's g_func.c): sliding and rotating doors, opened together by
their team and a trigger around it; moving water; and secret doors, which
slide back, to the side, wait, and come home the same way.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from collections.abc import Callable
from typing import Any

import numpy as np

from quake2.engine import shared, vectors
from quake2.engine.vectors import ORIGIN
from quake2.game import local, main, utils
from quake2.game.edict import SOLID_BSP, SOLID_TRIGGER, SVF_MONSTER
from quake2.game.local import DAMAGE_NO, DAMAGE_YES, FL_TEAMSLAVE, FRAMETIME
from quake2.game.movers import (
    DOOR_ANIMATED,
    DOOR_ANIMATED_FAST,
    DOOR_CRUSHER,
    DOOR_NOMONSTER,
    DOOR_REVERSE,
    DOOR_SOUNDS,
    DOOR_START_OPEN,
    DOOR_TOGGLE,
    DOOR_X_AXIS,
    DOOR_Y_AXIS,
    SECRET_1ST_DOWN,
    SECRET_1ST_LEFT,
    SECRET_ALWAYS_SHOOT,
    STATE_BOTTOM,
    STATE_DOWN,
    STATE_TOP,
    STATE_UP,
    angle_move_calc,
    crush,
    crush_debris,
    default_speeds,
    end_sound,
    move_calc,
    move_distance,
    rotation_axis,
    set_moveinfo,
    start_sound,
    swap_positions,
    team_members,
)


def _door_sounds(ent: Any) -> None:
    ent.moveinfo.sound_start, ent.moveinfo.sound_middle, ent.moveinfo.sound_end = (
        main.game.gi.soundindex(name) for name in DOOR_SOUNDS)


def _door_message(ent: Any) -> None:
    """A door opened from elsewhere shows its message to who touches it."""
    main.game.gi.soundindex("misc/talk.wav")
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
    main.game.gi.linkentity(ent)
    ent.nextthink = main.game.level.time + FRAMETIME
    ent.think = calc_move_speed if ent.health or ent.targetname else spawn_door_trigger


def _door_use_areaportals(self: Any, open_: bool) -> None:
    if not self.target:
        return
    for portal in utils.find_all("targetname", self.target):
        if portal.classname.lower() == "func_areaportal":
            main.game.gi.set_area_portal_state(portal.style, open_)


def door_hit_top(self: Any) -> None:
    end_sound(self)
    self.moveinfo.state = STATE_TOP
    if self.spawnflags & DOOR_TOGGLE:
        return
    if self.moveinfo.wait >= 0:
        self.think = door_go_down
        self.nextthink = main.game.level.time + self.moveinfo.wait


def door_hit_bottom(self: Any) -> None:
    end_sound(self)
    self.moveinfo.state = STATE_BOTTOM
    _door_use_areaportals(self, False)


def _door_move(self: Any, dest: Any, endfunc: Callable[[Any], None]) -> None:
    # func_water and the secret doors are func_doors by now
    if self.classname == "func_door":
        move_calc(self, dest, endfunc)
    elif self.classname == "func_door_rotating":
        angle_move_calc(self, endfunc)


def door_go_down(self: Any) -> None:
    start_sound(self)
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
            self.nextthink = main.game.level.time + self.moveinfo.wait
        return
    start_sound(self)
    self.moveinfo.state = STATE_UP
    _door_move(self, self.moveinfo.end_origin, door_hit_top)
    utils.use_targets(self, activator)
    _door_use_areaportals(self, True)


def door_use(self: Any, other: Any, activator: Any) -> None:
    if self.flags & FL_TEAMSLAVE:
        return
    closing = self.spawnflags & DOOR_TOGGLE and self.moveinfo.state in (STATE_UP, STATE_TOP)
    for ent in team_members(self):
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
    if main.game.level.time < self.touch_debounce_time:
        return
    self.touch_debounce_time = main.game.level.time + 1.0
    door_use(self.owner, other, other)


def calc_move_speed(self: Any) -> None:
    """The team's speeds scaled so that they all arrive together."""
    if self.flags & FL_TEAMSLAVE:
        return  # only the master
    shortest = min(math.fabs(ent.moveinfo.distance) for ent in team_members(self))
    time = shortest / self.moveinfo.speed
    for ent in team_members(self):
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
    team = list(team_members(ent))
    mins = np.minimum.reduce([member.absmin for member in team])
    maxs = np.maximum.reduce([member.absmax for member in team])
    mins[:2] -= 60
    maxs[:2] += 60

    trigger = utils.spawn()
    trigger.mins[:] = mins
    trigger.maxs[:] = maxs
    trigger.owner = ent
    trigger.solid = SOLID_TRIGGER
    trigger.movetype = local.MOVETYPE_NONE
    trigger.touch = door_trigger_touch
    main.game.gi.linkentity(trigger)

    if ent.spawnflags & DOOR_START_OPEN:
        _door_use_areaportals(ent, True)
    calc_move_speed(ent)


def door_blocked(self: Any, other: Any) -> None:
    if crush_debris(self, other):
        return
    crush(self, other, self.dmg)
    if self.spawnflags & DOOR_CRUSHER:
        return
    # a door with a negative wait would never come back: it crushes instead
    if self.moveinfo.wait >= 0:
        going_down = self.moveinfo.state == STATE_DOWN
        for ent in team_members(self.teammaster):
            if going_down:
                _door_go_up(ent, ent.activator)
            else:
                door_go_down(ent)


def door_killed(self: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    if not attacker:
        return
    for ent in team_members(self.teammaster):
        ent.health = ent.max_health
        ent.takedamage = DAMAGE_NO
    door_use(self.teammaster, attacker, attacker)


def door_touch(self: Any, other: Any, plane: Any, surf: Any) -> None:
    if not other.client:
        return
    if main.game.level.time < self.touch_debounce_time:
        return
    self.touch_debounce_time = main.game.level.time + 5.0
    main.game.gi.centerprintf(other, "%s", self.message)
    main.game.gi.sound(other, shared.CHAN_AUTO, main.game.gi.soundindex("misc/talk1.wav"), 1,
                       shared.ATTN_NORM, 0)


def spawn_func_door(ent: Any) -> None:
    if ent.sounds != 1:
        _door_sounds(ent)
    utils.set_movedir(ent)
    ent.movetype = local.MOVETYPE_PUSH
    ent.solid = SOLID_BSP
    main.game.gi.setmodel(ent, ent.model)
    ent.blocked = door_blocked
    ent.use = door_use

    if not ent.speed:
        ent.speed = 100
    if main.game.deathmatch.value:
        ent.speed *= 2
    default_speeds(ent, ent.speed)
    if not ent.wait:
        ent.wait = 3
    if not main.game.spawn_temp.lip:
        main.game.spawn_temp.lip = 8
    if not ent.dmg:
        ent.dmg = 2

    ent.pos1[:] = ent.s.origin
    ent.moveinfo.distance = move_distance(ent, main.game.spawn_temp.lip)
    vectors.vector_ma(ent.pos1, ent.moveinfo.distance, ent.movedir, ent.pos2)
    if ent.spawnflags & DOOR_START_OPEN:
        swap_positions(ent, "origin")

    ent.moveinfo.state = STATE_BOTTOM
    if ent.health:
        _door_shootable(ent)
    elif ent.targetname and ent.message:
        _door_message(ent)
    set_moveinfo(ent, ent.pos1, ent.s.angles, ent.pos2, ent.s.angles)

    if ent.spawnflags & DOOR_ANIMATED:
        ent.s.effects |= shared.EF_ANIM_ALL
    if ent.spawnflags & DOOR_ANIMATED_FAST:
        ent.s.effects |= shared.EF_ANIM_ALLFAST
    _door_start(ent)


def spawn_func_door_rotating(ent: Any) -> None:
    """pos1 and pos2 are angles: "distance" degrees around the axis."""
    ent.s.angles[:] = 0
    rotation_axis(ent, DOOR_X_AXIS, DOOR_Y_AXIS, DOOR_REVERSE)

    st = main.game.spawn_temp
    if not st.distance:
        main.game.gi.dprintf("%s at %s with no distance set\n", ent.classname,
                             utils.vtos(ent.s.origin))
        st.distance = 90
    ent.pos1[:] = ent.s.angles
    vectors.vector_ma(ent.s.angles, st.distance, ent.movedir, ent.pos2)
    ent.moveinfo.distance = st.distance

    ent.movetype = local.MOVETYPE_PUSH
    ent.solid = SOLID_BSP
    main.game.gi.setmodel(ent, ent.model)
    ent.blocked = door_blocked
    ent.use = door_use

    default_speeds(ent, 100)
    if not ent.wait:
        ent.wait = 3
    if not ent.dmg:
        ent.dmg = 2
    if ent.sounds != 1:
        _door_sounds(ent)

    if ent.spawnflags & DOOR_START_OPEN:
        swap_positions(ent, "angles")
        ent.movedir[:] = -ent.movedir

    if ent.health:
        _door_shootable(ent)
    if ent.targetname and ent.message:  # as the C: a shootable door too
        _door_message(ent)

    ent.moveinfo.state = STATE_BOTTOM
    set_moveinfo(ent, ent.s.origin, ent.pos1, ent.s.origin, ent.pos2)
    if ent.spawnflags & DOOR_ANIMATED:
        ent.s.effects |= shared.EF_ANIM_ALL
    _door_start(ent)


def spawn_func_water(self: Any) -> None:
    """A door that moves water; it toggles unless it has a wait."""
    utils.set_movedir(self)
    self.movetype = local.MOVETYPE_PUSH
    self.solid = SOLID_BSP
    main.game.gi.setmodel(self, self.model)
    if self.sounds in (1, 2):  # water, lava
        self.moveinfo.sound_start = main.game.gi.soundindex("world/mov_watr.wav")
        self.moveinfo.sound_end = main.game.gi.soundindex("world/stp_watr.wav")

    self.pos1[:] = self.s.origin
    self.moveinfo.distance = move_distance(self, main.game.spawn_temp.lip)
    vectors.vector_ma(self.pos1, self.moveinfo.distance, self.movedir, self.pos2)
    if self.spawnflags & DOOR_START_OPEN:
        swap_positions(self, "origin")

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
    main.game.gi.linkentity(self)


def door_secret_use(self: Any, other: Any, activator: Any) -> None:
    if self.s.origin.any():
        return  # moving already
    move_calc(self, self.pos1, door_secret_move1)
    _door_use_areaportals(self, True)


def door_secret_move1(self: Any) -> None:
    self.nextthink = main.game.level.time + 1.0
    self.think = door_secret_move2


def door_secret_move2(self: Any) -> None:
    move_calc(self, self.pos2, door_secret_move3)


def door_secret_move3(self: Any) -> None:
    if self.wait == -1:
        return  # stays open
    self.nextthink = main.game.level.time + self.wait
    self.think = door_secret_move4


def door_secret_move4(self: Any) -> None:
    move_calc(self, self.pos1, door_secret_move5)


def door_secret_move5(self: Any) -> None:
    self.nextthink = main.game.level.time + 1.0
    self.think = door_secret_move6


def door_secret_move6(self: Any) -> None:
    move_calc(self, ORIGIN, door_secret_done)


def door_secret_done(self: Any) -> None:
    if not self.targetname or self.spawnflags & SECRET_ALWAYS_SHOOT:
        self.health = 0
        self.takedamage = DAMAGE_YES
    _door_use_areaportals(self, False)


def door_secret_blocked(self: Any, other: Any) -> None:
    if crush_debris(self, other):
        return
    if main.game.level.time < self.touch_debounce_time:
        return
    self.touch_debounce_time = main.game.level.time + 0.5
    crush(self, other, self.dmg)


def door_secret_die(self: Any, inflictor: Any, attacker: Any, damage: int, point: Any) -> None:
    if not attacker:
        return
    self.takedamage = DAMAGE_NO
    door_secret_use(self, attacker, attacker)


def spawn_func_door_secret(ent: Any) -> None:
    _door_sounds(ent)
    ent.movetype = local.MOVETYPE_PUSH
    ent.solid = SOLID_BSP
    main.game.gi.setmodel(ent, ent.model)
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
    forward = ORIGIN.copy()
    right = ORIGIN.copy()
    up = ORIGIN.copy()
    vectors.angle_vectors(ent.s.angles, forward, right, up)
    ent.s.angles[:] = 0
    side = 1.0 - (ent.spawnflags & SECRET_1ST_LEFT)
    if ent.spawnflags & SECRET_1ST_DOWN:
        width = math.fabs(vectors.dot_product(up, ent.size))
    else:
        width = math.fabs(vectors.dot_product(right, ent.size))
    length = math.fabs(vectors.dot_product(forward, ent.size))
    if ent.spawnflags & SECRET_1ST_DOWN:
        vectors.vector_ma(ent.s.origin, -1 * width, up, ent.pos1)
    else:
        vectors.vector_ma(ent.s.origin, side * width, right, ent.pos1)
    vectors.vector_ma(ent.pos1, length, forward, ent.pos2)

    if ent.health:
        _door_shootable(ent)
    elif ent.targetname and ent.message:
        _door_message(ent)
    ent.classname = "func_door"
    main.game.gi.linkentity(ent)
