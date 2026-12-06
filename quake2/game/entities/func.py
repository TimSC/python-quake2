"""The simpler movers (Yamagi's g_func.c, with doors.py and trains.py): plats,
rotating brushes, buttons, timers, conveyors and the kill box. How they move
is in movers.py.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from quake2.game import utils
from quake2.game.edict import (
    DAMAGE_NO,
    DAMAGE_YES,
    FL_TEAMSLAVE,
    MOVETYPE_NONE,
    MOVETYPE_PUSH,
    MOVETYPE_STOP,
    SOLID_BSP,
    SOLID_TRIGGER,
    SVF_NOCLIENT,
    Edict,
)
from quake2.game.entities.movers import (
    CONVEYOR_START_ON,
    CONVEYOR_TOGGLE,
    MOVER_CHANNEL,
    PLAT_LOW_TRIGGER,
    ROTATING_ANIMATED,
    ROTATING_ANIMATED_FAST,
    ROTATING_REVERSE,
    ROTATING_START_ON,
    ROTATING_STOP,
    ROTATING_TOUCH_PAIN,
    ROTATING_X_AXIS,
    ROTATING_Y_AXIS,
    STATE_BOTTOM,
    STATE_DOWN,
    STATE_TOP,
    STATE_UP,
    TIMER_START_ON,
    crush,
    crush_debris,
    default_speeds,
    end_sound,
    move_calc,
    move_distance,
    rotation_axis,
    set_moveinfo,
    start_sound,
)
from quake2.game.random_numbers import crandom
from quake2.game.state import FRAMETIME
from quake2.shared import vectors
from quake2.shared.collision import CollisionSurface, Plane
from quake2.shared.effects import EF_ANIM01, EF_ANIM23, EF_ANIM_ALL, EF_ANIM_ALLFAST
from quake2.shared.game_api import ATTN_STATIC
from quake2.shared.vectors import ORIGIN

if TYPE_CHECKING:
    from quake2.game.main import Game


def plat_hit_top(game: "Game", ent: Edict) -> None:
    end_sound(game, ent)
    ent.moveinfo.state = STATE_TOP
    ent.think = plat_go_down
    ent.nextthink = game.level.time + 3


def plat_hit_bottom(game: "Game", ent: Edict) -> None:
    end_sound(game, ent)
    ent.moveinfo.state = STATE_BOTTOM


def plat_go_down(game: "Game", ent: Edict) -> None:
    start_sound(game, ent)
    ent.moveinfo.state = STATE_DOWN
    move_calc(game, ent, ent.moveinfo.end_origin, plat_hit_bottom)


def plat_go_up(game: "Game", ent: Edict) -> None:
    start_sound(game, ent)
    ent.moveinfo.state = STATE_UP
    move_calc(game, ent, ent.moveinfo.start_origin, plat_hit_top)


def plat_blocked(game: "Game", self: Edict, other: Edict) -> None:
    if crush_debris(game, self, other):
        return
    crush(game, self, other, self.dmg)
    if self.moveinfo.state == STATE_UP:
        plat_go_down(game, self)
    elif self.moveinfo.state == STATE_DOWN:
        plat_go_up(game, self)


def plat_use(game: "Game", ent: Edict, other: Edict, activator: Edict | None) -> None:
    if ent.think:
        return  # already down
    plat_go_down(game, ent)


def wait_and_change_think(game: "Game", ent: Edict) -> None:
    afterwaitfunc = ent.moveinfo.endfunc
    ent.moveinfo.endfunc = None
    if afterwaitfunc:
        afterwaitfunc(game, ent)


def _wait_and_change(game: "Game", ent: Edict,
                     afterwaitfunc: Callable[["Game", Edict], None]) -> None:
    """In coop, wait coop_elevator_delay seconds before afterwaitfunc, for
    the other players to get on (Yamagi's)."""
    waittime = game.coop_elevator_delay.value
    if game.coop.value and waittime > 0.0:
        if ent.nextthink == 0:
            ent.moveinfo.endfunc = afterwaitfunc
            ent.think = wait_and_change_think
            ent.nextthink = game.level.time + waittime
    elif afterwaitfunc:
        afterwaitfunc(game, ent)


def plat_center_touch(game: "Game", ent: Edict, other: Edict, plane: Plane | None,
                      surf: CollisionSurface | None) -> None:
    if not other.client or other.health <= 0:
        return
    plat = ent.enemy
    if plat.moveinfo.state == STATE_BOTTOM:
        _wait_and_change(game, plat, plat_go_up)
    elif plat.moveinfo.state == STATE_TOP:
        plat.nextthink = game.level.time + 1  # the player is still on it: wait


def _plat_spawn_inside_trigger(game: "Game", ent: Edict) -> None:
    """The trigger on the plat that starts it moving."""
    trigger = utils.spawn(game)
    trigger.touch = plat_center_touch
    trigger.movetype = MOVETYPE_NONE
    trigger.solid = SOLID_TRIGGER
    trigger.enemy = ent

    tmin = ORIGIN.copy()
    tmax = ORIGIN.copy()
    tmin[0] = ent.mins[0] + 25
    tmin[1] = ent.mins[1] + 25
    tmax[0] = ent.maxs[0] - 25
    tmax[1] = ent.maxs[1] - 25
    tmax[2] = ent.maxs[2] + 8
    tmin[2] = tmax[2] - (ent.pos1[2] - ent.pos2[2] + game.spawn_temp.lip)
    if ent.spawnflags & PLAT_LOW_TRIGGER:
        tmax[2] = tmin[2] + 8
    # a plat narrower than the margins: a trigger a unit wide in its middle
    for i in (0, 1):
        if tmax[i] - tmin[i] <= 0:
            tmin[i] = (ent.mins[i] + ent.maxs[i]) * 0.5
            tmax[i] = tmin[i] + 1
    trigger.mins[:] = tmin
    trigger.maxs[:] = tmax
    game.gi.linkentity(trigger)


def _tenth_or(value: float, default: float) -> float:
    # a plat's speeds are a tenth of the map's: units a frame
    return value * 0.1 if value else default


def spawn_func_plat(game: "Game", ent: Edict) -> None:
    """Drawn at the top, so it lights right; it starts at the bottom, or at
    the top until triggered when something targets it."""
    ent.s.angles[:] = 0
    ent.solid = SOLID_BSP
    ent.movetype = MOVETYPE_PUSH
    game.gi.setmodel(ent, ent.model)
    ent.blocked = plat_blocked

    ent.speed = _tenth_or(ent.speed, 20)
    ent.accel = _tenth_or(ent.accel, 5)
    ent.decel = _tenth_or(ent.decel, 5)
    if not ent.dmg:
        ent.dmg = 2
    st = game.spawn_temp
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
    _plat_spawn_inside_trigger(game, ent)

    if ent.targetname:
        ent.moveinfo.state = STATE_UP
    else:
        ent.s.origin[:] = ent.pos2
        game.gi.linkentity(ent)
        ent.moveinfo.state = STATE_BOTTOM

    set_moveinfo(ent, ent.pos1, ent.s.angles, ent.pos2, ent.s.angles)
    ent.moveinfo.sound_start = game.gi.soundindex("plats/pt1_strt.wav")
    ent.moveinfo.sound_middle = game.gi.soundindex("plats/pt1_mid.wav")
    ent.moveinfo.sound_end = game.gi.soundindex("plats/pt1_end.wav")


def rotating_blocked(game: "Game", self: Edict, other: Edict) -> None:
    crush(game, self, other, self.dmg)


def rotating_touch(game: "Game", self: Edict, other: Edict, plane: Plane | None,
                   surf: CollisionSurface | None) -> None:
    if self.avelocity.any():
        crush(game, self, other, self.dmg)


def rotating_use(game: "Game", self: Edict, other: Edict | None, activator: Edict | None) -> None:
    if self.avelocity.any():
        self.s.sound = 0
        self.avelocity[:] = 0
        self.touch = None
    else:
        self.s.sound = self.moveinfo.sound_middle
        vectors.vector_scale(self.movedir, self.speed, self.avelocity)
        if self.spawnflags & ROTATING_TOUCH_PAIN:
            self.touch = rotating_touch


def spawn_func_rotating(game: "Game", ent: Edict) -> None:
    ent.solid = SOLID_BSP
    ent.movetype = MOVETYPE_STOP if ent.spawnflags & ROTATING_STOP else \
        MOVETYPE_PUSH
    rotation_axis(ent, ROTATING_X_AXIS, ROTATING_Y_AXIS, ROTATING_REVERSE)
    if not ent.speed:
        ent.speed = 100
    if not ent.dmg:
        ent.dmg = 2

    ent.use = rotating_use
    ent.blocked = rotating_blocked
    if ent.spawnflags & ROTATING_START_ON:
        ent.use(game, ent, None, None)
    if ent.spawnflags & ROTATING_ANIMATED:
        ent.s.effects |= EF_ANIM_ALL
    if ent.spawnflags & ROTATING_ANIMATED_FAST:
        ent.s.effects |= EF_ANIM_ALLFAST

    game.gi.setmodel(ent, ent.model)
    game.gi.linkentity(ent)


def button_done(game: "Game", self: Edict) -> None:
    self.moveinfo.state = STATE_BOTTOM
    self.s.effects &= ~EF_ANIM23
    self.s.effects |= EF_ANIM01


def button_return(game: "Game", self: Edict) -> None:
    self.moveinfo.state = STATE_DOWN
    move_calc(game, self, self.moveinfo.start_origin, button_done)
    self.s.frame = 0
    if self.health:
        self.takedamage = DAMAGE_YES


def button_wait(game: "Game", self: Edict) -> None:
    self.moveinfo.state = STATE_TOP
    self.s.effects &= ~EF_ANIM01
    self.s.effects |= EF_ANIM23
    utils.use_targets(game, self, self.activator)
    self.s.frame = 1
    if self.moveinfo.wait >= 0:
        self.nextthink = game.level.time + self.moveinfo.wait
        self.think = button_return


def _button_fire(game: "Game", self: Edict) -> None:
    if self.moveinfo.state in (STATE_UP, STATE_TOP):
        return
    self.moveinfo.state = STATE_UP
    if self.moveinfo.sound_start and not self.flags & FL_TEAMSLAVE:
        game.gi.sound(self, MOVER_CHANNEL, self.moveinfo.sound_start, 1, ATTN_STATIC,
                      0)
    move_calc(game, self, self.moveinfo.end_origin, button_wait)


def button_use(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    if not activator:
        return
    self.activator = activator
    _button_fire(game, self)


def button_touch(game: "Game", self: Edict, other: Edict, plane: Plane | None,
                 surf: CollisionSurface | None) -> None:
    if not other.client or other.health <= 0:
        return
    self.activator = other
    _button_fire(game, self)


def button_killed(game: "Game", self: Edict, inflictor: Edict, attacker: Edict, damage: int,
                  point: Any) -> None:
    self.activator = attacker
    self.health = self.max_health
    self.takedamage = DAMAGE_NO
    _button_fire(game, self)


def spawn_func_button(game: "Game", ent: Edict) -> None:
    utils.set_movedir(ent)
    ent.movetype = MOVETYPE_STOP
    ent.solid = SOLID_BSP
    game.gi.setmodel(ent, ent.model)
    if ent.sounds != 1:
        ent.moveinfo.sound_start = game.gi.soundindex("switches/butn2.wav")

    default_speeds(ent, 40)
    if not ent.wait:
        ent.wait = 3
    if not game.spawn_temp.lip:
        game.spawn_temp.lip = 4

    ent.pos1[:] = ent.s.origin
    vectors.vector_ma(ent.pos1, move_distance(ent, game.spawn_temp.lip), ent.movedir,
                      ent.pos2)

    ent.use = button_use
    ent.s.effects |= EF_ANIM01
    if ent.health:
        ent.max_health = ent.health
        ent.die = button_killed
        ent.takedamage = DAMAGE_YES
    elif not ent.targetname:
        ent.touch = button_touch

    ent.moveinfo.state = STATE_BOTTOM
    set_moveinfo(ent, ent.pos1, ent.s.angles, ent.pos2, ent.s.angles)
    game.gi.linkentity(ent)


def func_timer_think(game: "Game", self: Edict) -> None:
    utils.use_targets(game, self, self.activator)
    self.nextthink = game.level.time + self.wait + crandom(game) * self.random


def func_timer_use(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    if not activator:
        return
    self.activator = activator
    if self.nextthink:  # on: off
        self.nextthink = 0
    elif self.delay:
        self.nextthink = game.level.time + self.delay
    else:
        func_timer_think(game, self)


def spawn_func_timer(game: "Game", self: Edict) -> None:
    if not self.wait:
        self.wait = 1.0
    self.use = func_timer_use
    self.think = func_timer_think

    if self.random >= self.wait:
        self.random = self.wait - FRAMETIME
        game.gi.dprintf("func_timer at %s has random >= wait\n", utils.vtos(self.s.origin))
    if self.spawnflags & TIMER_START_ON:
        # "pausetime" only delays the first firing
        self.nextthink = (game.level.time + 1.0 + game.spawn_temp.pausetime
                          + self.delay + self.wait + crandom(game) * self.random)
        self.activator = self
    self.svflags = SVF_NOCLIENT


def func_conveyor_use(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    if self.spawnflags & CONVEYOR_START_ON:
        self.speed = 0
        self.spawnflags &= ~CONVEYOR_START_ON
    else:
        self.speed = self.count
        self.spawnflags |= CONVEYOR_START_ON
    if not self.spawnflags & CONVEYOR_TOGGLE:
        self.count = 0


def spawn_func_conveyor(game: "Game", self: Edict) -> None:
    if not self.speed:
        self.speed = 100
    if not self.spawnflags & CONVEYOR_START_ON:
        self.count = self.speed
        self.speed = 0
    self.use = func_conveyor_use
    game.gi.setmodel(self, self.model)
    self.solid = SOLID_BSP
    game.gi.linkentity(self)


def use_killbox(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    utils.kill_box(game, self)
    # fired count times, to be sure everything is killed (Yamagi's)
    self.count -= 1
    if not self.count:
        self.think = utils.free_edict
        self.nextthink = game.level.time + 1


def spawn_func_killbox(game: "Game", ent: Edict) -> None:
    game.gi.setmodel(ent, ent.model)
    ent.use = use_killbox
    ent.svflags = SVF_NOCLIENT
