"""The simpler movers (Yamagi's g_func.c, with doors.py and trains.py): plats,
rotating brushes, buttons, timers, conveyors and the kill box. How they move
is in movers.py.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from collections.abc import Callable
from typing import Any

from quake2.engine import shared, vectors
from quake2.engine.vectors import ORIGIN
from quake2.game import local, main, utils
from quake2.game.edict import SOLID_BSP, SOLID_TRIGGER, SVF_NOCLIENT
from quake2.game.local import DAMAGE_NO, DAMAGE_YES, FL_TEAMSLAVE, FRAMETIME
from quake2.game.movers import (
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


def plat_hit_top(ent: Any) -> None:
    end_sound(ent)
    ent.moveinfo.state = STATE_TOP
    ent.think = plat_go_down
    ent.nextthink = main.game.level.time + 3


def plat_hit_bottom(ent: Any) -> None:
    end_sound(ent)
    ent.moveinfo.state = STATE_BOTTOM


def plat_go_down(ent: Any) -> None:
    start_sound(ent)
    ent.moveinfo.state = STATE_DOWN
    move_calc(ent, ent.moveinfo.end_origin, plat_hit_bottom)


def plat_go_up(ent: Any) -> None:
    start_sound(ent)
    ent.moveinfo.state = STATE_UP
    move_calc(ent, ent.moveinfo.start_origin, plat_hit_top)


def plat_blocked(self: Any, other: Any) -> None:
    if crush_debris(self, other):
        return
    crush(self, other, self.dmg)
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
    waittime = main.game.coop_elevator_delay.value
    if main.game.coop.value and waittime > 0.0:
        if ent.nextthink == 0:
            ent.moveinfo.endfunc = afterwaitfunc
            ent.think = wait_and_change_think
            ent.nextthink = main.game.level.time + waittime
    elif afterwaitfunc:
        afterwaitfunc(ent)


def plat_center_touch(ent: Any, other: Any, plane: Any, surf: Any) -> None:
    if not other.client or other.health <= 0:
        return
    plat = ent.enemy
    if plat.moveinfo.state == STATE_BOTTOM:
        _wait_and_change(plat, plat_go_up)
    elif plat.moveinfo.state == STATE_TOP:
        plat.nextthink = main.game.level.time + 1  # the player is still on it: wait


def _plat_spawn_inside_trigger(ent: Any) -> None:
    """The trigger on the plat that starts it moving."""
    trigger = utils.spawn()
    trigger.touch = plat_center_touch
    trigger.movetype = local.MOVETYPE_NONE
    trigger.solid = SOLID_TRIGGER
    trigger.enemy = ent

    tmin = ORIGIN.copy()
    tmax = ORIGIN.copy()
    tmin[0] = ent.mins[0] + 25
    tmin[1] = ent.mins[1] + 25
    tmax[0] = ent.maxs[0] - 25
    tmax[1] = ent.maxs[1] - 25
    tmax[2] = ent.maxs[2] + 8
    tmin[2] = tmax[2] - (ent.pos1[2] - ent.pos2[2] + main.game.spawn_temp.lip)
    if ent.spawnflags & PLAT_LOW_TRIGGER:
        tmax[2] = tmin[2] + 8
    # a plat narrower than the margins: a trigger a unit wide in its middle
    for i in (0, 1):
        if tmax[i] - tmin[i] <= 0:
            tmin[i] = (ent.mins[i] + ent.maxs[i]) * 0.5
            tmax[i] = tmin[i] + 1
    trigger.mins[:] = tmin
    trigger.maxs[:] = tmax
    main.game.gi.linkentity(trigger)


def _tenth_or(value: float, default: float) -> float:
    # a plat's speeds are a tenth of the map's: units a frame
    return value * 0.1 if value else default


def spawn_func_plat(ent: Any) -> None:
    """Drawn at the top, so it lights right; it starts at the bottom, or at
    the top until triggered when something targets it."""
    ent.s.angles[:] = 0
    ent.solid = SOLID_BSP
    ent.movetype = local.MOVETYPE_PUSH
    main.game.gi.setmodel(ent, ent.model)
    ent.blocked = plat_blocked

    ent.speed = _tenth_or(ent.speed, 20)
    ent.accel = _tenth_or(ent.accel, 5)
    ent.decel = _tenth_or(ent.decel, 5)
    if not ent.dmg:
        ent.dmg = 2
    st = main.game.spawn_temp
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
        main.game.gi.linkentity(ent)
        ent.moveinfo.state = STATE_BOTTOM

    set_moveinfo(ent, ent.pos1, ent.s.angles, ent.pos2, ent.s.angles)
    ent.moveinfo.sound_start = main.game.gi.soundindex("plats/pt1_strt.wav")
    ent.moveinfo.sound_middle = main.game.gi.soundindex("plats/pt1_mid.wav")
    ent.moveinfo.sound_end = main.game.gi.soundindex("plats/pt1_end.wav")


def rotating_blocked(self: Any, other: Any) -> None:
    crush(self, other, self.dmg)


def rotating_touch(self: Any, other: Any, plane: Any, surf: Any) -> None:
    if self.avelocity.any():
        crush(self, other, self.dmg)


def rotating_use(self: Any, other: Any, activator: Any) -> None:
    if self.avelocity.any():
        self.s.sound = 0
        self.avelocity[:] = 0
        self.touch = None
    else:
        self.s.sound = self.moveinfo.sound_middle
        vectors.vector_scale(self.movedir, self.speed, self.avelocity)
        if self.spawnflags & ROTATING_TOUCH_PAIN:
            self.touch = rotating_touch


def spawn_func_rotating(ent: Any) -> None:
    ent.solid = SOLID_BSP
    ent.movetype = local.MOVETYPE_STOP if ent.spawnflags & ROTATING_STOP else \
        local.MOVETYPE_PUSH
    rotation_axis(ent, ROTATING_X_AXIS, ROTATING_Y_AXIS, ROTATING_REVERSE)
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

    main.game.gi.setmodel(ent, ent.model)
    main.game.gi.linkentity(ent)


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
    utils.use_targets(self, self.activator)
    self.s.frame = 1
    if self.moveinfo.wait >= 0:
        self.nextthink = main.game.level.time + self.moveinfo.wait
        self.think = button_return


def _button_fire(self: Any) -> None:
    if self.moveinfo.state in (STATE_UP, STATE_TOP):
        return
    self.moveinfo.state = STATE_UP
    if self.moveinfo.sound_start and not self.flags & FL_TEAMSLAVE:
        main.game.gi.sound(self, MOVER_CHANNEL, self.moveinfo.sound_start, 1, shared.ATTN_STATIC,
                           0)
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


def spawn_func_button(ent: Any) -> None:
    utils.set_movedir(ent)
    ent.movetype = local.MOVETYPE_STOP
    ent.solid = SOLID_BSP
    main.game.gi.setmodel(ent, ent.model)
    if ent.sounds != 1:
        ent.moveinfo.sound_start = main.game.gi.soundindex("switches/butn2.wav")

    default_speeds(ent, 40)
    if not ent.wait:
        ent.wait = 3
    if not main.game.spawn_temp.lip:
        main.game.spawn_temp.lip = 4

    ent.pos1[:] = ent.s.origin
    vectors.vector_ma(ent.pos1, move_distance(ent, main.game.spawn_temp.lip), ent.movedir,
                      ent.pos2)

    ent.use = button_use
    ent.s.effects |= shared.EF_ANIM01
    if ent.health:
        ent.max_health = ent.health
        ent.die = button_killed
        ent.takedamage = DAMAGE_YES
    elif not ent.targetname:
        ent.touch = button_touch

    ent.moveinfo.state = STATE_BOTTOM
    set_moveinfo(ent, ent.pos1, ent.s.angles, ent.pos2, ent.s.angles)
    main.game.gi.linkentity(ent)


def func_timer_think(self: Any) -> None:
    utils.use_targets(self, self.activator)
    self.nextthink = main.game.level.time + self.wait + local.crandom() * self.random


def func_timer_use(self: Any, other: Any, activator: Any) -> None:
    if not activator:
        return
    self.activator = activator
    if self.nextthink:  # on: off
        self.nextthink = 0
    elif self.delay:
        self.nextthink = main.game.level.time + self.delay
    else:
        func_timer_think(self)


def spawn_func_timer(self: Any) -> None:
    if not self.wait:
        self.wait = 1.0
    self.use = func_timer_use
    self.think = func_timer_think

    if self.random >= self.wait:
        self.random = self.wait - FRAMETIME
        main.game.gi.dprintf("func_timer at %s has random >= wait\n", utils.vtos(self.s.origin))
    if self.spawnflags & TIMER_START_ON:
        # "pausetime" only delays the first firing
        self.nextthink = (main.game.level.time + 1.0 + main.game.spawn_temp.pausetime
                          + self.delay + self.wait + local.crandom() * self.random)
        self.activator = self
    self.svflags = SVF_NOCLIENT


def func_conveyor_use(self: Any, other: Any, activator: Any) -> None:
    if self.spawnflags & CONVEYOR_START_ON:
        self.speed = 0
        self.spawnflags &= ~CONVEYOR_START_ON
    else:
        self.speed = self.count
        self.spawnflags |= CONVEYOR_START_ON
    if not self.spawnflags & CONVEYOR_TOGGLE:
        self.count = 0


def spawn_func_conveyor(self: Any) -> None:
    if not self.speed:
        self.speed = 100
    if not self.spawnflags & CONVEYOR_START_ON:
        self.count = self.speed
        self.speed = 0
    self.use = func_conveyor_use
    main.game.gi.setmodel(self, self.model)
    self.solid = SOLID_BSP
    main.game.gi.linkentity(self)


def use_killbox(self: Any, other: Any, activator: Any) -> None:
    utils.kill_box(self)
    # fired count times, to be sure everything is killed (Yamagi's)
    self.count -= 1
    if not self.count:
        self.think = utils.free_edict
        self.nextthink = main.game.level.time + 1


def spawn_func_killbox(ent: Any) -> None:
    main.game.gi.setmodel(ent, ent.model)
    ent.use = use_killbox
    ent.svflags = SVF_NOCLIENT
