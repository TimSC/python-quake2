"""Doors (Yamagi's g_func.c): sliding and rotating doors, opened together by
their team and a trigger around it; moving water; and secret doors, which
slide back, to the side, wait, and come home the same way.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.game import utils
from quake2.game.edict import (
    DAMAGE_NO,
    DAMAGE_YES,
    FL_TEAMSLAVE,
    MOVETYPE_NONE,
    MOVETYPE_PUSH,
    SOLID_BSP,
    SOLID_TRIGGER,
    SVF_MONSTER,
    Edict,
)
from quake2.game.entities.movers import (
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
from quake2.game.state import FRAMETIME
from quake2.shared import vectors
from quake2.shared.collision import CollisionSurface, Plane
from quake2.shared.effects import EF_ANIM_ALL, EF_ANIM_ALLFAST
from quake2.shared.game_api import ATTN_NORM, CHAN_AUTO
from quake2.shared.vectors import ORIGIN

if TYPE_CHECKING:
    from quake2.game.main import Game


def _door_sounds(game: "Game", ent: Edict) -> None:
    ent.moveinfo.sound_start, ent.moveinfo.sound_middle, ent.moveinfo.sound_end = (
        game.gi.soundindex(name) for name in DOOR_SOUNDS)


def _door_message(game: "Game", ent: Edict) -> None:
    """A door opened from elsewhere shows its message to who touches it."""
    game.gi.soundindex("misc/talk.wav")
    ent.touch = door_touch


def _door_shootable(ent: Edict) -> None:
    ent.takedamage = DAMAGE_YES
    ent.die = door_killed
    ent.max_health = ent.health


def _door_start(game: "Game", ent: Edict) -> None:
    """A door's team is a team of one where it has none; the next frame,
    the master evens the team's speeds, and spawns the trigger where nothing
    else opens the door."""
    if not ent.team:
        ent.teammaster = ent
    game.gi.linkentity(ent)
    ent.nextthink = game.level.time + FRAMETIME
    ent.think = calc_move_speed if ent.health or ent.targetname else spawn_door_trigger


def _door_use_areaportals(game: "Game", self: Edict, open_: bool) -> None:
    if not self.target:
        return
    for portal in utils.find_all(game, "targetname", self.target):
        if portal.classname.lower() == "func_areaportal":
            game.gi.set_area_portal_state(portal.style, open_)


def door_hit_top(game: "Game", self: Edict) -> None:
    end_sound(game, self)
    self.moveinfo.state = STATE_TOP
    if self.spawnflags & DOOR_TOGGLE:
        return
    if self.moveinfo.wait >= 0:
        self.think = door_go_down
        self.nextthink = game.level.time + self.moveinfo.wait


def door_hit_bottom(game: "Game", self: Edict) -> None:
    end_sound(game, self)
    self.moveinfo.state = STATE_BOTTOM
    _door_use_areaportals(game, self, False)


def _door_move(game: "Game", self: Edict, dest: Any,
               endfunc: Callable[["Game", Edict], None]) -> None:
    # func_water and the secret doors are func_doors by now
    if self.classname == "func_door":
        move_calc(game, self, dest, endfunc)
    elif self.classname == "func_door_rotating":
        angle_move_calc(game, self, endfunc)


def door_go_down(game: "Game", self: Edict) -> None:
    start_sound(game, self)
    if self.max_health:
        self.takedamage = DAMAGE_YES
        self.health = self.max_health
    self.moveinfo.state = STATE_DOWN
    _door_move(game, self, self.moveinfo.start_origin, door_hit_bottom)


def _door_go_up(game: "Game", self: Edict, activator: Edict | None) -> None:
    if self.moveinfo.state == STATE_UP:
        return
    if self.moveinfo.state == STATE_TOP:
        # open already: wait again
        if self.moveinfo.wait >= 0:
            self.nextthink = game.level.time + self.moveinfo.wait
        return
    start_sound(game, self)
    self.moveinfo.state = STATE_UP
    _door_move(game, self, self.moveinfo.end_origin, door_hit_top)
    utils.use_targets(game, self, activator)
    _door_use_areaportals(game, self, True)


def door_use(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    if self.flags & FL_TEAMSLAVE:
        return
    closing = self.spawnflags & DOOR_TOGGLE and self.moveinfo.state in (STATE_UP, STATE_TOP)
    for ent in team_members(self):
        ent.message = None
        ent.touch = None
        if closing:
            door_go_down(game, ent)
        else:
            _door_go_up(game, ent, activator)


def door_trigger_touch(game: "Game", self: Edict, other: Edict, plane: Plane | None,
                       surf: CollisionSurface | None) -> None:
    if not self.owner or other.health <= 0:
        return
    if not other.svflags & SVF_MONSTER and not other.client:
        return
    if self.owner.spawnflags & DOOR_NOMONSTER and other.svflags & SVF_MONSTER:
        return
    if game.level.time < self.touch_debounce_time:
        return
    self.touch_debounce_time = game.level.time + 1.0
    door_use(game, self.owner, other, other)


def calc_move_speed(game: "Game", self: Edict) -> None:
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


def spawn_door_trigger(game: "Game", ent: Edict) -> None:
    """The trigger around the whole team, 60 units wider each way."""
    if ent.flags & FL_TEAMSLAVE:
        return  # only the master
    team = list(team_members(ent))
    mins = np.minimum.reduce([member.absmin for member in team])
    maxs = np.maximum.reduce([member.absmax for member in team])
    mins[:2] -= 60
    maxs[:2] += 60

    trigger = utils.spawn(game)
    trigger.mins[:] = mins
    trigger.maxs[:] = maxs
    trigger.owner = ent
    trigger.solid = SOLID_TRIGGER
    trigger.movetype = MOVETYPE_NONE
    trigger.touch = door_trigger_touch
    game.gi.linkentity(trigger)

    if ent.spawnflags & DOOR_START_OPEN:
        _door_use_areaportals(game, ent, True)
    calc_move_speed(game, ent)


def door_blocked(game: "Game", self: Edict, other: Edict) -> None:
    if crush_debris(game, self, other):
        return
    crush(game, self, other, self.dmg)
    if self.spawnflags & DOOR_CRUSHER:
        return
    # a door with a negative wait would never come back: it crushes instead
    if self.moveinfo.wait >= 0:
        going_down = self.moveinfo.state == STATE_DOWN
        for ent in team_members(self.teammaster):
            if going_down:
                _door_go_up(game, ent, ent.activator)
            else:
                door_go_down(game, ent)


def door_killed(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
                point: Any) -> None:
    if not attacker:
        return
    for ent in team_members(self.teammaster):
        ent.health = ent.max_health
        ent.takedamage = DAMAGE_NO
    door_use(game, self.teammaster, attacker, attacker)


def door_touch(game: "Game", self: Edict, other: Edict, plane: Plane | None,
               surf: CollisionSurface | None) -> None:
    if not other.client:
        return
    if game.level.time < self.touch_debounce_time:
        return
    self.touch_debounce_time = game.level.time + 5.0
    game.gi.centerprintf(other, "%s", self.message)
    game.gi.sound(other, CHAN_AUTO, game.gi.soundindex("misc/talk1.wav"), 1,
                  ATTN_NORM, 0)


def spawn_func_door(game: "Game", ent: Edict) -> None:
    if ent.sounds != 1:
        _door_sounds(game, ent)
    utils.set_movedir(ent)
    ent.movetype = MOVETYPE_PUSH
    ent.solid = SOLID_BSP
    game.gi.setmodel(ent, ent.model)
    ent.blocked = door_blocked
    ent.use = door_use

    if not ent.speed:
        ent.speed = 100
    if game.deathmatch.value:
        ent.speed *= 2
    default_speeds(ent, ent.speed)
    if not ent.wait:
        ent.wait = 3
    if not game.spawn_temp.lip:
        game.spawn_temp.lip = 8
    if not ent.dmg:
        ent.dmg = 2

    ent.pos1[:] = ent.s.origin
    ent.moveinfo.distance = move_distance(ent, game.spawn_temp.lip)
    vectors.vector_ma(ent.pos1, ent.moveinfo.distance, ent.movedir, ent.pos2)
    if ent.spawnflags & DOOR_START_OPEN:
        swap_positions(ent, "origin")

    ent.moveinfo.state = STATE_BOTTOM
    if ent.health:
        _door_shootable(ent)
    elif ent.targetname and ent.message:
        _door_message(game, ent)
    set_moveinfo(ent, ent.pos1, ent.s.angles, ent.pos2, ent.s.angles)

    if ent.spawnflags & DOOR_ANIMATED:
        ent.s.effects |= EF_ANIM_ALL
    if ent.spawnflags & DOOR_ANIMATED_FAST:
        ent.s.effects |= EF_ANIM_ALLFAST
    _door_start(game, ent)


def spawn_func_door_rotating(game: "Game", ent: Edict) -> None:
    """pos1 and pos2 are angles: "distance" degrees around the axis."""
    ent.s.angles[:] = 0
    rotation_axis(ent, DOOR_X_AXIS, DOOR_Y_AXIS, DOOR_REVERSE)

    st = game.spawn_temp
    if not st.distance:
        game.gi.dprintf("%s at %s with no distance set\n", ent.classname,
                        utils.vtos(ent.s.origin))
        st.distance = 90
    ent.pos1[:] = ent.s.angles
    vectors.vector_ma(ent.s.angles, st.distance, ent.movedir, ent.pos2)
    ent.moveinfo.distance = st.distance

    ent.movetype = MOVETYPE_PUSH
    ent.solid = SOLID_BSP
    game.gi.setmodel(ent, ent.model)
    ent.blocked = door_blocked
    ent.use = door_use

    default_speeds(ent, 100)
    if not ent.wait:
        ent.wait = 3
    if not ent.dmg:
        ent.dmg = 2
    if ent.sounds != 1:
        _door_sounds(game, ent)

    if ent.spawnflags & DOOR_START_OPEN:
        swap_positions(ent, "angles")
        ent.movedir[:] = -ent.movedir

    if ent.health:
        _door_shootable(ent)
    if ent.targetname and ent.message:  # as the C: a shootable door too
        _door_message(game, ent)

    ent.moveinfo.state = STATE_BOTTOM
    set_moveinfo(ent, ent.s.origin, ent.pos1, ent.s.origin, ent.pos2)
    if ent.spawnflags & DOOR_ANIMATED:
        ent.s.effects |= EF_ANIM_ALL
    _door_start(game, ent)


def spawn_func_water(game: "Game", self: Edict) -> None:
    """A door that moves water; it toggles unless it has a wait."""
    utils.set_movedir(self)
    self.movetype = MOVETYPE_PUSH
    self.solid = SOLID_BSP
    game.gi.setmodel(self, self.model)
    if self.sounds in (1, 2):  # water, lava
        self.moveinfo.sound_start = game.gi.soundindex("world/mov_watr.wav")
        self.moveinfo.sound_end = game.gi.soundindex("world/stp_watr.wav")

    self.pos1[:] = self.s.origin
    self.moveinfo.distance = move_distance(self, game.spawn_temp.lip)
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
    game.gi.linkentity(self)


def door_secret_use(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    if self.s.origin.any():
        return  # moving already
    move_calc(game, self, self.pos1, door_secret_move1)
    _door_use_areaportals(game, self, True)


def door_secret_move1(game: "Game", self: Edict) -> None:
    self.nextthink = game.level.time + 1.0
    self.think = door_secret_move2


def door_secret_move2(game: "Game", self: Edict) -> None:
    move_calc(game, self, self.pos2, door_secret_move3)


def door_secret_move3(game: "Game", self: Edict) -> None:
    if self.wait == -1:
        return  # stays open
    self.nextthink = game.level.time + self.wait
    self.think = door_secret_move4


def door_secret_move4(game: "Game", self: Edict) -> None:
    move_calc(game, self, self.pos1, door_secret_move5)


def door_secret_move5(game: "Game", self: Edict) -> None:
    self.nextthink = game.level.time + 1.0
    self.think = door_secret_move6


def door_secret_move6(game: "Game", self: Edict) -> None:
    move_calc(game, self, ORIGIN, door_secret_done)


def door_secret_done(game: "Game", self: Edict) -> None:
    if not self.targetname or self.spawnflags & SECRET_ALWAYS_SHOOT:
        self.health = 0
        self.takedamage = DAMAGE_YES
    _door_use_areaportals(game, self, False)


def door_secret_blocked(game: "Game", self: Edict, other: Edict) -> None:
    if crush_debris(game, self, other):
        return
    if game.level.time < self.touch_debounce_time:
        return
    self.touch_debounce_time = game.level.time + 0.5
    crush(game, self, other, self.dmg)


def door_secret_die(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
                    point: Any) -> None:
    if not attacker:
        return
    self.takedamage = DAMAGE_NO
    door_secret_use(game, self, attacker, attacker)


def spawn_func_door_secret(game: "Game", ent: Edict) -> None:
    _door_sounds(game, ent)
    ent.movetype = MOVETYPE_PUSH
    ent.solid = SOLID_BSP
    game.gi.setmodel(ent, ent.model)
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
        _door_message(game, ent)
    ent.classname = "func_door"
    game.gi.linkentity(ent)
