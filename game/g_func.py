"""
Copyright (C) 1997-2001 Id Software, Inc.

This program is free software; you can redistribute it and/or modify
it under the terms of the GNU General Public License as published by
the Free Software Foundation; either version 2 of the License, or (at
your option) any later version.

This program is distributed in the hope that it will be useful, but
WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.

See the GNU General Public License for more details.

You should have received a copy of the GNU General Public License
along with this program; if not, write to the Free Software
Foundation, Inc., 59 Temple Place - Suite 330, Boston, MA
02111-1307, USA.

=======================================================================

Level functions. Platforms, buttons, dooors and so on.

=======================================================================
"""
from __future__ import annotations

from game import g_main, g_utils, g_monster, g_misc, g_combat
from math import floor, sqrt, fabs
from common.header import shared
from common.shared import shared as shared_c
from game.header import game as game_h
from game.header import local

"""
#include "header/local.h"
"""

#define PLAT_LOW_TRIGGER	1

#define	STATE_TOP			0
#define	STATE_BOTTOM		1
#define STATE_UP			2
#define STATE_DOWN			3

#define DOOR_START_OPEN		1
#define DOOR_REVERSE		2
#define DOOR_CRUSHER		4
#define DOOR_NOMONSTER		8
#define DOOR_TOGGLE			32
#define DOOR_X_AXIS			64
#define DOOR_Y_AXIS			128

PLAT_LOW_TRIGGER = 1
STATE_TOP = 0
STATE_BOTTOM = 1
STATE_UP = 2
STATE_DOWN = 3

DOOR_START_OPEN = 1
DOOR_REVERSE = 2
DOOR_CRUSHER = 4
DOOR_NOMONSTER = 8
DOOR_TOGGLE = 32
DOOR_X_AXIS = 64
DOOR_Y_AXIS = 128

TRAIN_START_ON = 1
TRAIN_TOGGLE = 2
TRAIN_BLOCK_STOPS = 4

SECRET_ALWAYS_SHOOT = 1
SECRET_1ST_LEFT = 2
SECRET_1ST_DOWN = 4

SOLID_BSP = game_h.solid_t.SOLID_BSP.value
SOLID_TRIGGER = game_h.solid_t.SOLID_TRIGGER.value
"""
/*
=========================================================

  PLATS

  movement options:

  linear
  smooth start, hard stop
  smooth start, smooth stop

  start
  end
  acceleration
  speed
  deceleration
  begin sound
  end sound
  target fired when reaching end
  wait at end

  object characteristics that use move segments
  ---------------------------------------------
  movetype_push, or movetype_stop
  action when touched
  action when blocked
  action when used
	disabled?
  auto trigger spawning

=========================================================
*/

#define PLAT_LOW_TRIGGER	1

#define	STATE_TOP			0
#define	STATE_BOTTOM		1
#define STATE_UP			2
#define STATE_DOWN			3

#define DOOR_START_OPEN		1
#define DOOR_REVERSE		2
#define DOOR_CRUSHER		4
#define DOOR_NOMONSTER		8
#define DOOR_TOGGLE			32
#define DOOR_X_AXIS			64
#define DOOR_Y_AXIS			128

//
// Support routines for movement (changes in origin using velocity)
//

//
// Support routines for angular movement (changes in angle using avelocity)
//
"""
"""
/*
==============
Think_AccelMove

The team has completed a frame of movement, so
change the speed for the next frame
==============
*/
#define AccelerationDistance(target, rate)	(target * ((target / rate) + 1) / 2)

/*QUAKED func_plat (0 .5 .8) ? PLAT_LOW_TRIGGER
speed	default 150

Plats are always drawn in the extended position, so they will light correctly.

If the plat is the target of another trigger or button, it will start out disabled in the extended position until it is trigger, when it will lower and become a normal plat.

"speed"	overrides default 200.
"accel" overrides default 500
"lip"	overrides default 8 pixel lip

If the "height" key is set, that will determine the amount the plat moves, instead of being implicitly determoveinfoned by the model's height.

Set "sounds" to one of the following:
1) base fast
2) chain slow
*/

//====================================================================

/*QUAKED func_rotating (0 .5 .8) ? START_ON REVERSE X_AXIS Y_AXIS TOUCH_PAIN STOP ANIMATED ANIMATED_FAST
You need to have an origin brush as part of this entity.  The center of that brush will be
the point around which it is rotated. It will rotate around the Z axis by default.  You can
check either the X_AXIS or Y_AXIS box to change that.

"speed" determines how fast it moves; default value is 100.
"dmg"	damage to inflict when blocked (2 default)

REVERSE will cause the it to rotate in the opposite direction.
STOP mean it will stop moving instead of pushing entities
*/
"""
"""
/*
======================================================================

BUTTONS

======================================================================
*/

/*QUAKED func_button (0 .5 .8) ?
When a button is touched, it moves some distance in the direction of it's angle, triggers all of it's targets, waits some time, then returns to it's original position where it can be triggered again.

"angle"		determines the opening direction
"target"	all entities with a matching targetname will be used
"speed"		override the default 40 speed
"wait"		override the default 1 second wait (-1 = never return)
"lip"		override the default 4 pixel lip remaining at end of move
"health"	if set, the button must be killed instead of touched
"sounds"
1) silent
2) steam metal
3) wooden clunk
4) metallic click
5) in-out
*/
"""
"""
/*
======================================================================

DOORS

  spawn a trigger surrounding the entire team unless it is
  already targeted by another

======================================================================
*/

/*QUAKED func_door (0 .5 .8) ? START_OPEN x CRUSHER NOMONSTER ANIMATED TOGGLE ANIMATED_FAST
TOGGLE		wait in both the start and end states for a trigger event.
START_OPEN	the door to moves to its destination when spawned, and operate in reverse.  It is used to temporarily or permanently close off an area when triggered (not useful for touch or takedamage doors).
NOMONSTER	monsters will not trigger this door

"message"	is printed when the door is touched if it is a trigger door and it hasn't been fired yet
"angle"		determines the opening direction
"targetname" if set, no touch field will be spawned and a remote button or trigger field activates the door.
"health"	if set, door must be shot open
"speed"		movement speed (100 default)
"wait"		wait before returning (3 default, -1 = never return)
"lip"		lip remaining at end of move (8 default)
"dmg"		damage to inflict when blocked (2 default)
"sounds"
1)	silent
2)	light
3)	medium
4)	heavy
*/

/*QUAKED func_door_rotating (0 .5 .8) ? START_OPEN REVERSE CRUSHER NOMONSTER ANIMATED TOGGLE X_AXIS Y_AXIS
TOGGLE causes the door to wait in both the start and end states for a trigger event.

START_OPEN	the door to moves to its destination when spawned, and operate in reverse.  It is used to temporarily or permanently close off an area when triggered (not useful for touch or takedamage doors).
NOMONSTER	monsters will not trigger this door

You need to have an origin brush as part of this entity.  The center of that brush will be
the point around which it is rotated. It will rotate around the Z axis by default.  You can
check either the X_AXIS or Y_AXIS box to change that.

"distance" is how many degrees the door will be rotated.
"speed" determines how fast the door moves; default value is 100.

REVERSE will cause the door to rotate in the opposite direction.

"message"	is printed when the door is touched if it is a trigger door and it hasn't been fired yet
"angle"		determines the opening direction
"targetname" if set, no touch field will be spawned and a remote button or trigger field activates the door.
"health"	if set, door must be shot open
"speed"		movement speed (100 default)
"wait"		wait before returning (3 default, -1 = never return)
"dmg"		damage to inflict when blocked (2 default)
"sounds"
1)	silent
2)	light
3)	medium
4)	heavy
*/

/*QUAKED func_water (0 .5 .8) ? START_OPEN
func_water is a moveable water brush.  It must be targeted to operate.  Use a non-water texture at your own risk.

START_OPEN causes the water to move to its destination when spawned and operate in reverse.

"angle"		determines the opening direction (up or down only)
"speed"		movement speed (25 default)
"wait"		wait before returning (-1 default, -1 = TOGGLE)
"lip"		lip remaining at end of move (0 default)
"sounds"	(yes, these need to be changed)
0)	no sound
1)	water
2)	lava
*/

#define TRAIN_START_ON		1
#define TRAIN_TOGGLE		2
#define TRAIN_BLOCK_STOPS	4

/*QUAKED func_train (0 .5 .8) ? START_ON TOGGLE BLOCK_STOPS
Trains are moving platforms that players can ride.
The targets origin specifies the min point of the train at each corner.
The train spawns at the first target it is pointing at.
If the train is the target of a button or trigger, it will not begin moving until activated.
speed	default 100
dmg		default	2
noise	looping sound to play when the train is in motion

*/

/*QUAKED trigger_elevator (0.3 0.1 0.6) (-8 -8 -8) (8 8 8)
*/

/*QUAKED func_timer (0.3 0.1 0.6) (-8 -8 -8) (8 8 8) START_ON
"wait"			base time between triggering all targets, default is 1
"random"		wait variance, default is 0

so, the basic time between firing is a random time between
(wait - random) and (wait + random)

"delay"			delay before first firing when turned on, default is 0

"pausetime"		additional delay used only the very first time
				and only if spawned with START_ON

These can used but not touched.
*/

/*QUAKED func_conveyor (0 .5 .8) ? START_ON TOGGLE
Conveyors are stationary brushes that move what's on them.
The brush should be have a surface with at least one current content enabled.
speed	default 100
*/

/*QUAKED func_door_secret (0 .5 .8) ? always_shoot 1st_left 1st_down
A secret door.  Slide back and then to the side.

open_once		doors never closes
1st_left		1st move is left of arrow
1st_down		1st move is down from arrow
always_shoot	door is shootebale even if targeted

"angle"		determines the direction
"dmg"		damage to inflic when blocked (default 2)
"wait"		how long to hold in the open position (default 5, -1 means hold)
*/

#define SECRET_ALWAYS_SHOOT	1
#define SECRET_1ST_LEFT		2
#define SECRET_1ST_DOWN		4

/*QUAKED func_killbox (1 0 0) ?
Kills everything inside when fired, irrespective of protection.
*/
"""

def Move_Done (ent):
	if not ent:

		return


	shared.VectorClear (ent.velocity)
	if ent.moveinfo.endfunc:

		ent.moveinfo.endfunc (ent)


def Move_Final (ent):
	if not ent:

		return


	if ent.moveinfo.remaining_distance == 0:
		Move_Done (ent)
		return

	shared_c.VectorScale (ent.moveinfo.dir, ent.moveinfo.remaining_distance / local.FRAMETIME, ent.velocity)

	ent.think = Move_Done
	ent.nextthink = g_main.level.time + local.FRAMETIME

def Move_Begin (ent):
	if not ent:

		return


	frames = 0.0

	if (ent.moveinfo.speed * local.FRAMETIME) >= ent.moveinfo.remaining_distance:
		Move_Final (ent)
		return
	shared_c.VectorScale (ent.moveinfo.dir, ent.moveinfo.speed, ent.velocity)
	frames = floor((ent.moveinfo.remaining_distance / ent.moveinfo.speed) / local.FRAMETIME)
	ent.moveinfo.remaining_distance -= frames * ent.moveinfo.speed * local.FRAMETIME
	ent.nextthink = g_main.level.time + (frames * local.FRAMETIME)
	ent.think = Move_Final

def Move_Calc (ent, dest, func):
	shared.VectorClear (ent.velocity)
	shared.VectorSubtract (dest, ent.s.origin, ent.moveinfo.dir)
	ent.moveinfo.remaining_distance = shared_c.VectorNormalize (ent.moveinfo.dir)
	ent.moveinfo.endfunc = func

	if ent.moveinfo.speed == ent.moveinfo.accel and ent.moveinfo.speed == ent.moveinfo.decel:
		if g_main.level.current_entity == ((ent.teammaster if (ent.flags & local.FL_TEAMSLAVE) else ent)):
			Move_Begin (ent)
		else:
			ent.nextthink = g_main.level.time + local.FRAMETIME
			ent.think = Move_Begin
	else:
		# accelerative
		ent.moveinfo.current_speed = 0
		ent.think = Think_AccelMove
		ent.nextthink = g_main.level.time + local.FRAMETIME

def AngleMove_Done (ent):
	if not ent:

		return


	shared.VectorClear (ent.avelocity)
	if ent.moveinfo.endfunc:

		ent.moveinfo.endfunc (ent)


def AngleMove_Final (ent):
	if not ent:

		return


	move = shared_c.vec3_origin.copy()

	if ent.moveinfo.state == STATE_UP:
		shared.VectorSubtract (ent.moveinfo.end_angles, ent.s.angles, move)
	else:
		shared.VectorSubtract (ent.moveinfo.start_angles, ent.s.angles, move)

	if shared_c.VectorCompare (move, shared_c.vec3_origin):
		AngleMove_Done (ent)
		return

	shared_c.VectorScale (move, 1.0/local.FRAMETIME, ent.avelocity)

	ent.think = AngleMove_Done
	ent.nextthink = g_main.level.time + local.FRAMETIME

def AngleMove_Begin (ent):
	if not ent:

		return


	destdelta = shared_c.vec3_origin.copy()
	len = 0.0
	traveltime = 0.0
	frames = 0.0

	# set destdelta to the vector needed to move
	if ent.moveinfo.state == STATE_UP:
		shared.VectorSubtract (ent.moveinfo.end_angles, ent.s.angles, destdelta)
	else:
		shared.VectorSubtract (ent.moveinfo.start_angles, ent.s.angles, destdelta)
	
	# calculate length of vector
	len = shared_c.VectorLength (destdelta)
	
	# divide by speed to get time to reach dest
	traveltime = len / ent.moveinfo.speed

	if traveltime < local.FRAMETIME:
		AngleMove_Final (ent)
		return

	frames = floor(traveltime / local.FRAMETIME)

	# scale the destdelta vector by the time spent traveling to get velocity
	shared_c.VectorScale (destdelta, 1.0 / traveltime, ent.avelocity)

	# set nextthink to trigger a think when dest is reached
	ent.nextthink = g_main.level.time + frames * local.FRAMETIME
	ent.think = AngleMove_Final

def AngleMove_Calc (ent, func):
	shared.VectorClear (ent.avelocity)
	ent.moveinfo.endfunc = func
	if g_main.level.current_entity == (ent.teammaster if (ent.flags & local.FL_TEAMSLAVE) else ent):
		AngleMove_Begin (ent)
	else:
		ent.nextthink = g_main.level.time + local.FRAMETIME
		ent.think = AngleMove_Begin

def _AccelerationDistance (target, rate):
	return target * ((target / rate) + 1) / 2


def _AddPointToBounds (p, mins, maxs):
	i = 0
	for i in range(3):
		if p[i] < mins[i]:
			mins[i] = p[i]
		if p[i] > maxs[i]:
			maxs[i] = p[i]


def plat_CalcAcceleratedMove (moveinfo):
	if not moveinfo:

		return


	accel_dist = 0.0
	decel_dist = 0.0

	moveinfo.move_speed = moveinfo.speed

	if moveinfo.remaining_distance < moveinfo.accel:
		moveinfo.current_speed = moveinfo.remaining_distance
		return

	accel_dist = _AccelerationDistance (moveinfo.speed, moveinfo.accel)
	decel_dist = _AccelerationDistance (moveinfo.speed, moveinfo.decel)

	if (moveinfo.remaining_distance - accel_dist - decel_dist) < 0:
		f = 0.0

		f = (moveinfo.accel + moveinfo.decel) / (moveinfo.accel * moveinfo.decel)
		moveinfo.move_speed = (-2 + sqrt(4 - 4 * f * (-2 * moveinfo.remaining_distance))) / (2 * f)
		decel_dist = _AccelerationDistance (moveinfo.move_speed, moveinfo.decel)

	moveinfo.decel_distance = decel_dist
	"""
;
	"""

def plat_Accelerate (moveinfo):
	# are we decelerating?
	if not moveinfo:

		return


	if moveinfo.remaining_distance <= moveinfo.decel_distance:
		if moveinfo.remaining_distance < moveinfo.decel_distance:
			if moveinfo.next_speed:
				moveinfo.current_speed = moveinfo.next_speed
				moveinfo.next_speed = 0
				return
			if moveinfo.current_speed > moveinfo.decel:
				moveinfo.current_speed -= moveinfo.decel
		return

	# are we at full speed and need to start decelerating during this move?
	if moveinfo.current_speed == moveinfo.move_speed:
		if (moveinfo.remaining_distance - moveinfo.current_speed) < moveinfo.decel_distance:
			p1_distance = 0.0
			p2_distance = 0.0
			distance = 0.0

			if not moveinfo.move_speed:	# Q2PORT: Yamagi's guards against dividing by 0
				return

			p1_distance = moveinfo.remaining_distance - moveinfo.decel_distance
			p2_distance = moveinfo.move_speed * (1.0 - (p1_distance / moveinfo.move_speed))
			distance = p1_distance + p2_distance

			if not distance:
				return

			moveinfo.current_speed = moveinfo.move_speed
			moveinfo.next_speed = moveinfo.move_speed - moveinfo.decel * (p2_distance / distance)
			return

	# are we accelerating?
	if moveinfo.current_speed < moveinfo.speed:
		old_speed = 0.0
		p1_distance = 0.0
		p1_speed = 0.0
		p2_distance = 0.0
		distance = 0.0

		old_speed = moveinfo.current_speed

		# figure simple acceleration up to move_speed
		moveinfo.current_speed += moveinfo.accel
		if moveinfo.current_speed > moveinfo.speed:
			moveinfo.current_speed = moveinfo.speed

		# are we accelerating throughout this entire move?
		if (moveinfo.remaining_distance - moveinfo.current_speed) >= moveinfo.decel_distance:
			return

		# during this move we will accelrate from current_speed to move_speed
		# and cross over the decel_distance; figure the average speed for the
		# entire move
		p1_distance = moveinfo.remaining_distance - moveinfo.decel_distance
		p1_speed = (old_speed + moveinfo.move_speed) / 2.0
		p2_distance = moveinfo.move_speed * (1.0 - (p1_distance / p1_speed))
		distance = p1_distance + p2_distance
		moveinfo.current_speed = (p1_speed * (p1_distance / distance)) + (moveinfo.move_speed * (p2_distance / distance))
		moveinfo.next_speed = moveinfo.move_speed - moveinfo.decel * (p2_distance / distance)
		return

	# we are at constant velocity (move_speed)
	return
	"""
;
	"""

def Think_AccelMove (ent):
	if not ent:

		return


	ent.moveinfo.remaining_distance -= ent.moveinfo.current_speed

	if ent.moveinfo.current_speed == 0:		# starting or blocked
		plat_CalcAcceleratedMove(ent.moveinfo)

	plat_Accelerate (ent.moveinfo)

	# will the entire move complete on next frame?
	if ent.moveinfo.remaining_distance <= ent.moveinfo.current_speed:
		Move_Final (ent)
		return

	shared_c.VectorScale (ent.moveinfo.dir, ent.moveinfo.current_speed*10, ent.velocity)
	ent.nextthink = g_main.level.time + local.FRAMETIME
	ent.think = Think_AccelMove

def plat_hit_top (ent):
	if not ent:

		return


	if not (ent.flags & local.FL_TEAMSLAVE):
		if ent.moveinfo.sound_end:
			g_main.gi.sound (ent, shared.CHAN_NO_PHS_ADD + shared.CHAN_VOICE, ent.moveinfo.sound_end, 1, shared.ATTN_STATIC, 0)
		ent.s.sound = 0
	ent.moveinfo.state = STATE_TOP

	ent.think = plat_go_down
	ent.nextthink = g_main.level.time + 3

def plat_hit_bottom (ent):
	if not ent:

		return


	if not (ent.flags & local.FL_TEAMSLAVE):
		if ent.moveinfo.sound_end:
			g_main.gi.sound (ent, shared.CHAN_NO_PHS_ADD + shared.CHAN_VOICE, ent.moveinfo.sound_end, 1, shared.ATTN_STATIC, 0)
		ent.s.sound = 0
	ent.moveinfo.state = STATE_BOTTOM

def plat_go_down (ent):
	if not ent:

		return


	if not (ent.flags & local.FL_TEAMSLAVE):
		if ent.moveinfo.sound_start:
			g_main.gi.sound (ent, shared.CHAN_NO_PHS_ADD + shared.CHAN_VOICE, ent.moveinfo.sound_start, 1, shared.ATTN_STATIC, 0)
		ent.s.sound = ent.moveinfo.sound_middle
	ent.moveinfo.state = STATE_DOWN
	Move_Calc (ent, ent.moveinfo.end_origin, plat_hit_bottom)

def plat_go_up (ent):
	if not ent:

		return


	if not (ent.flags & local.FL_TEAMSLAVE):
		if ent.moveinfo.sound_start:
			g_main.gi.sound (ent, shared.CHAN_NO_PHS_ADD + shared.CHAN_VOICE, ent.moveinfo.sound_start, 1, shared.ATTN_STATIC, 0)
		ent.s.sound = ent.moveinfo.sound_middle
	ent.moveinfo.state = STATE_UP
	Move_Calc (ent, ent.moveinfo.start_origin, plat_hit_top)

def plat_blocked (self, other):
	if not self or not other:

		return


	if not (other.svflags & game_h.SVF_MONSTER) and not other.client:
		# give it a chance to go away on it's own terms (like gibs)
		g_combat.T_Damage (other, self, self, shared_c.vec3_origin, other.s.origin, shared_c.vec3_origin, 100000, 1, 0, local.MOD_CRUSH)
		# if it's still there, nuke it
		if other.inuse:

			# Hack for entity without its origin near the model
			shared_c.VectorMA (other.absmin, 0.5, other.size, other.s.origin)
			g_misc.BecomeExplosion1 (other)

		return

	g_combat.T_Damage (other, self, self, shared_c.vec3_origin, other.s.origin, shared_c.vec3_origin, self.dmg, 1, 0, local.MOD_CRUSH)

	if self.moveinfo.state == STATE_UP:
		plat_go_down (self)
	elif self.moveinfo.state == STATE_DOWN:
		plat_go_up (self)

def Use_Plat (ent, other, activator):
	if not ent:

		return


	if ent.think:
		return		# already down
	plat_go_down (ent)

def wait_and_change_think(ent): #edict_t *

	#void (*afterwaitfunc)(edict_t *) = ent->moveinfo.endfunc;
	afterwaitfunc = ent.moveinfo.endfunc
	ent.moveinfo.endfunc = None

	if afterwaitfunc:

		afterwaitfunc(ent)

"""
 * In coop mode, this waits for coop_elevator_delay seconds
 * before calling afterwaitfunc(ent); otherwise it just calls
 * afterwaitfunc(ent);
"""
def wait_and_change(ent, afterwaitfunc): #edict_t *, void (*)(edict_t *) (static)

	#float waittime = coop_elevator_delay->value;
	waittime = g_main.coop_elevator_delay.value

	if g_main.coop.value and waittime > 0.0:

		if ent.nextthink == 0:

			ent.moveinfo.endfunc = afterwaitfunc
			ent.think = wait_and_change_think
			ent.nextthink = g_main.level.time + waittime


	elif afterwaitfunc:

		afterwaitfunc(ent)

def Touch_Plat_Center (ent, other, plane, surf):
	if not ent or not other:

		return


	if not other.client:

		return


	if other.health <= 0:
		return

	ent = ent.enemy	# now point at the plat, not the trigger
	if ent.moveinfo.state == STATE_BOTTOM:
		wait_and_change(ent, plat_go_up)
	elif ent.moveinfo.state == STATE_TOP:
		ent.nextthink = g_main.level.time + 1	# the player is still on the plat, so delay going down

def plat_spawn_inside_trigger (ent):
	if not ent:

		return


	trigger = None
	tmin = shared_c.vec3_origin.copy()
	tmax = shared_c.vec3_origin.copy()

#tmin[0] = tmin[1] = tmin[2] = 0.0
#tmax[0] = tmax[1] = tmax[2] = 0.0
# 
# middle trigger
#	
	trigger = g_utils.G_Spawn()
	trigger.touch = Touch_Plat_Center
	trigger.movetype = local.MOVETYPE_NONE
	trigger.solid = SOLID_TRIGGER
	trigger.enemy = ent
	
	tmin[0] = ent.mins[0] + 25
	tmin[1] = ent.mins[1] + 25

	tmax[0] = ent.maxs[0] - 25
	tmax[1] = ent.maxs[1] - 25
	# tmin[2] = ent.mins[2]
	tmax[2] = ent.maxs[2] + 8

	tmin[2] = tmax[2] - (ent.pos1[2] - ent.pos2[2] + g_main.st.lip)

	if ent.spawnflags & PLAT_LOW_TRIGGER:
		tmax[2] = tmin[2] + 8
	
	if tmax[0] - tmin[0] <= 0:
		tmin[0] = (ent.mins[0] + ent.maxs[0]) *0.5
		tmax[0] = tmin[0] + 1
	if tmax[1] - tmin[1] <= 0:
		tmin[1] = (ent.mins[1] + ent.maxs[1]) *0.5
		tmax[1] = tmin[1] + 1
	
	shared.VectorCopy (tmin, trigger.mins)
	shared.VectorCopy (tmax, trigger.maxs)

	g_main.gi.linkentity (trigger)

def SP_func_plat (ent):
	if not ent:

		return


	shared.VectorClear (ent.s.angles)
	ent.solid = SOLID_BSP
	ent.movetype = local.MOVETYPE_PUSH

	g_main.gi.setmodel (ent, ent.model)

	ent.blocked = plat_blocked

	if not ent.speed:
		ent.speed = 20
	else:
		ent.speed *= 0.1

	if not ent.accel:
		ent.accel = 5
	else:
		ent.accel *= 0.1

	if not ent.decel:
		ent.decel = 5
	else:
		ent.decel *= 0.1

	if not ent.dmg:
		ent.dmg = 2

	if not g_main.st.lip:
		g_main.st.lip = 8

	# pos1 is the top position, pos2 is the bottom
	shared.VectorCopy (ent.s.origin, ent.pos1)
	shared.VectorCopy (ent.s.origin, ent.pos2)
	if g_main.st.height:
		ent.pos2[2] -= g_main.st.height
	else:
		ent.pos2[2] -= (ent.maxs[2] - ent.mins[2]) - g_main.st.lip

	ent.use = Use_Plat

	plat_spawn_inside_trigger (ent)	# the "start moving" trigger	

	if ent.targetname:
		ent.moveinfo.state = STATE_UP
	else:
		shared.VectorCopy (ent.pos2, ent.s.origin)
		g_main.gi.linkentity (ent)
		ent.moveinfo.state = STATE_BOTTOM

	ent.moveinfo.speed = ent.speed
	ent.moveinfo.accel = ent.accel
	ent.moveinfo.decel = ent.decel
	ent.moveinfo.wait = ent.wait
	shared.VectorCopy (ent.pos1, ent.moveinfo.start_origin)
	shared.VectorCopy (ent.s.angles, ent.moveinfo.start_angles)
	shared.VectorCopy (ent.pos2, ent.moveinfo.end_origin)
	shared.VectorCopy (ent.s.angles, ent.moveinfo.end_angles)

	ent.moveinfo.sound_start = g_main.gi.soundindex ("plats/pt1_strt.wav")
	ent.moveinfo.sound_middle = g_main.gi.soundindex ("plats/pt1_mid.wav")
	ent.moveinfo.sound_end = g_main.gi.soundindex ("plats/pt1_end.wav")

def rotating_blocked (self, other):
	if not self or not other:

		return


	g_combat.T_Damage (other, self, self, shared_c.vec3_origin, other.s.origin, shared_c.vec3_origin, self.dmg, 1, 0, local.MOD_CRUSH)

def rotating_touch (self, other, plane, surf):
	if not self or not other:

		return


	if self.avelocity[0] or self.avelocity[1] or self.avelocity[2]:
		g_combat.T_Damage (other, self, self, shared_c.vec3_origin, other.s.origin, shared_c.vec3_origin, self.dmg, 1, 0, local.MOD_CRUSH)

def rotating_use (self, other, activator):
	if not self:

		return


	if not shared_c.VectorCompare (self.avelocity, shared_c.vec3_origin):
		self.s.sound = 0
		shared.VectorClear (self.avelocity)
		self.touch = None
	else:
		self.s.sound = self.moveinfo.sound_middle
		shared_c.VectorScale (self.movedir, self.speed, self.avelocity)
		if self.spawnflags & 16:
			self.touch = rotating_touch

def SP_func_rotating (ent):
	if not ent:

		return


	ent.solid = SOLID_BSP
	if ent.spawnflags & 32:
		ent.movetype = local.MOVETYPE_STOP
	else:
		ent.movetype = local.MOVETYPE_PUSH

	# set the axis of rotation
	shared.VectorClear(ent.movedir)
	if ent.spawnflags & 4:
		ent.movedir[2] = 1.0
	elif ent.spawnflags & 8:
		ent.movedir[0] = 1.0
	else: # Z_AXIS
		ent.movedir[1] = 1.0

	# check for reverse rotation
	if ent.spawnflags & 2:
		shared.VectorNegate (ent.movedir, ent.movedir)

	if not ent.speed:
		ent.speed = 100
	if not ent.dmg:
		ent.dmg = 2

#	ent.moveinfo.sound_middle = "doors/hydro1.wav";

	ent.use = rotating_use
	ent.blocked = rotating_blocked

	if ent.spawnflags & 1:
		ent.use (ent, None, None)

	if ent.spawnflags & 64:
		ent.s.effects |= shared.EF_ANIM_ALL
	if ent.spawnflags & 128:
		ent.s.effects |= shared.EF_ANIM_ALLFAST

	g_main.gi.setmodel (ent, ent.model)
	g_main.gi.linkentity (ent)

def button_done (self):
	if not self:

		return


	self.moveinfo.state = STATE_BOTTOM
	self.s.effects &= ~shared.EF_ANIM23
	self.s.effects |= shared.EF_ANIM01

def button_return (self):
	if not self:

		return


	self.moveinfo.state = STATE_DOWN

	Move_Calc (self, self.moveinfo.start_origin, button_done)

	self.s.frame = 0

	if self.health:
		self.takedamage = local.damage_t.DAMAGE_YES.value

def button_wait (self):
	if not self:

		return


	self.moveinfo.state = STATE_TOP
	self.s.effects &= ~shared.EF_ANIM01
	self.s.effects |= shared.EF_ANIM23

	g_utils.G_UseTargets (self, self.activator)
	self.s.frame = 1
	if self.moveinfo.wait >= 0:
		self.nextthink = g_main.level.time + self.moveinfo.wait
		self.think = button_return

def button_fire (self):
	if not self:

		return


	if self.moveinfo.state == STATE_UP or self.moveinfo.state == STATE_TOP:
		return

	self.moveinfo.state = STATE_UP
	if self.moveinfo.sound_start and not (self.flags & local.FL_TEAMSLAVE):
		g_main.gi.sound (self, shared.CHAN_NO_PHS_ADD + shared.CHAN_VOICE, self.moveinfo.sound_start, 1, shared.ATTN_STATIC, 0)
	Move_Calc (self, self.moveinfo.end_origin, button_wait)

def button_use (self, other, activator):
	if not self or not activator:

		return


	self.activator = activator
	button_fire (self)

def button_touch (self, other, plane, surf):
	if not self or not other:

		return


	if not other.client:

		return


	if other.health <= 0:
		return

	self.activator = other
	button_fire (self)

def button_killed (self, inflictor, attacker, damage, point):
	if not self:

		return


	self.activator = attacker
	self.health = self.max_health
	self.takedamage = local.damage_t.DAMAGE_NO.value
	button_fire (self)

def SP_func_button (ent):
	if not ent:

		return


	abs_movedir = shared_c.vec3_origin.copy()
	dist = 0.0

	g_utils.G_SetMovedir (ent.s.angles, ent.movedir)
	ent.movetype = local.MOVETYPE_STOP
	ent.solid = SOLID_BSP
	g_main.gi.setmodel (ent, ent.model)

	if ent.sounds != 1:
		ent.moveinfo.sound_start = g_main.gi.soundindex ("switches/butn2.wav")
	
	if not ent.speed:
		ent.speed = 40
	if not ent.accel:
		ent.accel = ent.speed
	if not ent.decel:
		ent.decel = ent.speed

	if not ent.wait:
		ent.wait = 3
	if not g_main.st.lip:
		g_main.st.lip = 4

	shared.VectorCopy (ent.s.origin, ent.pos1)
	abs_movedir[0] = fabs(ent.movedir[0])
	abs_movedir[1] = fabs(ent.movedir[1])
	abs_movedir[2] = fabs(ent.movedir[2])
	dist = abs_movedir[0] * ent.size[0] + abs_movedir[1] * ent.size[1] + abs_movedir[2] * ent.size[2] - g_main.st.lip
	shared_c.VectorMA (ent.pos1, dist, ent.movedir, ent.pos2)

	ent.use = button_use
	ent.s.effects |= shared.EF_ANIM01

	if ent.health:
		ent.max_health = ent.health
		ent.die = button_killed
		ent.takedamage = local.damage_t.DAMAGE_YES.value
	elif not ent.targetname:
		ent.touch = button_touch

	ent.moveinfo.state = STATE_BOTTOM

	ent.moveinfo.speed = ent.speed
	ent.moveinfo.accel = ent.accel
	ent.moveinfo.decel = ent.decel
	ent.moveinfo.wait = ent.wait
	shared.VectorCopy (ent.pos1, ent.moveinfo.start_origin)
	shared.VectorCopy (ent.s.angles, ent.moveinfo.start_angles)
	shared.VectorCopy (ent.pos2, ent.moveinfo.end_origin)
	shared.VectorCopy (ent.s.angles, ent.moveinfo.end_angles)

	g_main.gi.linkentity (ent)

def door_use_areaportals (self, open):
	if not self:

		return


	if not self.target:

		return


	t = None

	while True:
		t = g_utils.G_Find (t, "targetname", self.target)
		if not t:
			break
		if shared_c.Q_stricmp(t.classname, "func_areaportal") == 0:
			g_main.gi.SetAreaPortalState (t.style, open)

def door_hit_top (self):
	if not self:

		return


	if not (self.flags & local.FL_TEAMSLAVE):
		if self.moveinfo.sound_end:
			g_main.gi.sound (self, shared.CHAN_NO_PHS_ADD + shared.CHAN_VOICE, self.moveinfo.sound_end, 1, shared.ATTN_STATIC, 0)
		self.s.sound = 0
	self.moveinfo.state = STATE_TOP
	if self.spawnflags & DOOR_TOGGLE:
		return
	if self.moveinfo.wait >= 0:
		self.think = door_go_down
		self.nextthink = g_main.level.time + self.moveinfo.wait

def door_hit_bottom (self):
	if not self:

		return


	if not (self.flags & local.FL_TEAMSLAVE):
		if self.moveinfo.sound_end:
			g_main.gi.sound (self, shared.CHAN_NO_PHS_ADD + shared.CHAN_VOICE, self.moveinfo.sound_end, 1, shared.ATTN_STATIC, 0)
		self.s.sound = 0
	self.moveinfo.state = STATE_BOTTOM
	door_use_areaportals (self, False)

def door_go_down (self):
	if not self:

		return


	if not (self.flags & local.FL_TEAMSLAVE):
		if self.moveinfo.sound_start:
			g_main.gi.sound (self, shared.CHAN_NO_PHS_ADD + shared.CHAN_VOICE, self.moveinfo.sound_start, 1, shared.ATTN_STATIC, 0)
		self.s.sound = self.moveinfo.sound_middle
	if self.max_health:
		self.takedamage = local.damage_t.DAMAGE_YES.value
		self.health = self.max_health
	
	self.moveinfo.state = STATE_DOWN
	if self.classname == "func_door":
		Move_Calc (self, self.moveinfo.start_origin, door_hit_bottom)
	elif self.classname == "func_door_rotating":
		AngleMove_Calc (self, door_hit_bottom)

def door_go_up (self, activator):
	if not self:

		return


	if self.moveinfo.state == STATE_UP:
		return		# already going up

	if self.moveinfo.state == STATE_TOP:
		#	# reset top wait time
		if self.moveinfo.wait >= 0:
			self.nextthink = g_main.level.time + self.moveinfo.wait
		return
	
	if not (self.flags & local.FL_TEAMSLAVE):
		if self.moveinfo.sound_start:
			g_main.gi.sound (self, shared.CHAN_NO_PHS_ADD + shared.CHAN_VOICE, self.moveinfo.sound_start, 1, shared.ATTN_STATIC, 0)
		self.s.sound = self.moveinfo.sound_middle
	self.moveinfo.state = STATE_UP
	if self.classname == "func_door":
		Move_Calc (self, self.moveinfo.end_origin, door_hit_top)
	elif self.classname == "func_door_rotating":
		AngleMove_Calc (self, door_hit_top)

	g_utils.G_UseTargets (self, activator)
	door_use_areaportals (self, True)

def door_use (self, other, activator):
	if not self:

		return


	ent = None

	if self.flags & local.FL_TEAMSLAVE:
		return

	if self.spawnflags & DOOR_TOGGLE:
		if self.moveinfo.state == STATE_UP or self.moveinfo.state == STATE_TOP:
			# trigger all paired doors
			ent = self
			while ent:
				ent.message = None
				ent.touch = None
				door_go_down (ent)
				ent = ent.teamchain
			return
	
	# trigger all paired doors
	ent = self
	while ent:
		ent.message = None
		ent.touch = None
		door_go_up (ent, activator)
		ent = ent.teamchain
	"""
;
	"""

def Touch_DoorTrigger (self, other, plane, surf):
	if not self or not self.owner or not other:

		return


	if other.health <= 0:
		return

	if not (other.svflags & game_h.SVF_MONSTER) and not other.client:
		return

	if (self.owner.spawnflags & DOOR_NOMONSTER) and (other.svflags & game_h.SVF_MONSTER):
		return

	if g_main.level.time < self.touch_debounce_time:
		return
	self.touch_debounce_time = g_main.level.time + 1.0

	door_use (self.owner, other, other)

def Think_CalcMoveSpeed (self):
	if not self:

		return


	ent = None
	min = 0.0
	time = 0.0
	newspeed = 0.0
	ratio = 0.0
	dist = 0.0

	if self.flags & local.FL_TEAMSLAVE:
		return		# only the team master does this

	# find the smallest distance any member of the team will be moving
	min = fabs(self.moveinfo.distance)
	ent = self.teamchain
	while ent:
		dist = fabs(ent.moveinfo.distance)
		if dist < min:
			min = dist
		ent = ent.teamchain

	time = min / self.moveinfo.speed

	# adjust speeds so they will all complete at the same time
	ent = self
	while ent:
		newspeed = fabs(ent.moveinfo.distance) / time
		ratio = newspeed / ent.moveinfo.speed
		if ent.moveinfo.accel == ent.moveinfo.speed:
			ent.moveinfo.accel = newspeed
		else:
			ent.moveinfo.accel *= ratio
		if ent.moveinfo.decel == ent.moveinfo.speed:
			ent.moveinfo.decel = newspeed
		else:
			ent.moveinfo.decel *= ratio
		ent.moveinfo.speed = newspeed
		ent = ent.teamchain

def Think_SpawnDoorTrigger (ent):
	if not ent:

		return


	other = None
	mins = shared_c.vec3_origin.copy()
	maxs = shared_c.vec3_origin.copy()

	if ent.flags & local.FL_TEAMSLAVE:
		return		# only the team leader spawns a trigger

	shared.VectorCopy (ent.absmin, mins)
	shared.VectorCopy (ent.absmax, maxs)

	other = ent.teamchain
	while other:
		_AddPointToBounds (other.absmin, mins, maxs)
		_AddPointToBounds (other.absmax, mins, maxs)
		other = other.teamchain

	# expand 
	mins[0] -= 60
	mins[1] -= 60
	maxs[0] += 60
	maxs[1] += 60

	other = g_utils.G_Spawn ()
	shared.VectorCopy (mins, other.mins)
	shared.VectorCopy (maxs, other.maxs)
	other.owner = ent
	other.solid = SOLID_TRIGGER
	other.movetype = local.MOVETYPE_NONE
	other.touch = Touch_DoorTrigger
	g_main.gi.linkentity (other)

	if ent.spawnflags & DOOR_START_OPEN:
		door_use_areaportals (ent, True)

	Think_CalcMoveSpeed (ent)

def door_blocked (self, other):
	if not self or not other:

		return


	ent = None

	if not (other.svflags & game_h.SVF_MONSTER) and not other.client:
		# give it a chance to go away on it's own terms (like gibs)
		g_combat.T_Damage (other, self, self, shared_c.vec3_origin, other.s.origin, shared_c.vec3_origin, 100000, 1, 0, local.MOD_CRUSH)
		# if it's still there, nuke it
		if other.inuse:

			# Hack for entity without its origin near the model
			shared_c.VectorMA (other.absmin, 0.5, other.size, other.s.origin)
			g_misc.BecomeExplosion1 (other)

		return

	g_combat.T_Damage (other, self, self, shared_c.vec3_origin, other.s.origin, shared_c.vec3_origin, self.dmg, 1, 0, local.MOD_CRUSH)

	if self.spawnflags & DOOR_CRUSHER:
		return


# if a door has a negative wait, it would never come back if blocked,
# so let it just squash the object to death real fast
	if self.moveinfo.wait >= 0:
		if self.moveinfo.state == STATE_DOWN:
			ent = self.teammaster
			while ent:
				door_go_up (ent, ent.activator)
				ent = ent.teamchain
		else:
			ent = self.teammaster
			while ent:
				door_go_down (ent)
				ent = ent.teamchain

def door_killed (self, inflictor, attacker, damage, point):
	if not self or not attacker:

		return


	ent = None

	ent = self.teammaster
	while ent:
		ent.health = ent.max_health
		ent.takedamage = local.damage_t.DAMAGE_NO.value
		ent = ent.teamchain
	door_use (self.teammaster, attacker, attacker)

def door_touch (self, other, plane, surf):
	if not other.client:
		return

	if g_main.level.time < self.touch_debounce_time:
		return
	self.touch_debounce_time = g_main.level.time + 5.0

	g_main.gi.centerprintf (other, "%s", self.message)
	g_main.gi.sound (other, shared.CHAN_AUTO, g_main.gi.soundindex ("misc/talk1.wav"), 1, shared.ATTN_NORM, 0)

def SP_func_door (ent):
	if not ent:

		return


	abs_movedir = shared_c.vec3_origin.copy()

	if ent.sounds != 1:
		ent.moveinfo.sound_start = g_main.gi.soundindex  ("doors/dr1_strt.wav")
		ent.moveinfo.sound_middle = g_main.gi.soundindex  ("doors/dr1_mid.wav")
		ent.moveinfo.sound_end = g_main.gi.soundindex  ("doors/dr1_end.wav")

	g_utils.G_SetMovedir (ent.s.angles, ent.movedir)
	ent.movetype = local.MOVETYPE_PUSH
	ent.solid = SOLID_BSP
	g_main.gi.setmodel (ent, ent.model)

	ent.blocked = door_blocked
	ent.use = door_use
	
	if not ent.speed:
		ent.speed = 100
	if g_main.deathmatch.value:
		ent.speed *= 2

	if not ent.accel:
		ent.accel = ent.speed
	if not ent.decel:
		ent.decel = ent.speed

	if not ent.wait:
		ent.wait = 3
	if not g_main.st.lip:
		g_main.st.lip = 8
	if not ent.dmg:
		ent.dmg = 2

	# calculate second position
	shared.VectorCopy (ent.s.origin, ent.pos1)
	abs_movedir[0] = fabs(ent.movedir[0])
	abs_movedir[1] = fabs(ent.movedir[1])
	abs_movedir[2] = fabs(ent.movedir[2])
	ent.moveinfo.distance = abs_movedir[0] * ent.size[0] + abs_movedir[1] * ent.size[1] + abs_movedir[2] * ent.size[2] - g_main.st.lip
	shared_c.VectorMA (ent.pos1, ent.moveinfo.distance, ent.movedir, ent.pos2)

	# if it starts open, switch the positions
	if ent.spawnflags & DOOR_START_OPEN:
		shared.VectorCopy (ent.pos2, ent.s.origin)
		shared.VectorCopy (ent.pos1, ent.pos2)
		shared.VectorCopy (ent.s.origin, ent.pos1)

	ent.moveinfo.state = STATE_BOTTOM

	if ent.health:
		ent.takedamage = local.damage_t.DAMAGE_YES.value
		ent.die = door_killed
		ent.max_health = ent.health
	elif ent.targetname and ent.message:
		g_main.gi.soundindex ("misc/talk.wav")
		ent.touch = door_touch
	
	ent.moveinfo.speed = ent.speed
	ent.moveinfo.accel = ent.accel
	ent.moveinfo.decel = ent.decel
	ent.moveinfo.wait = ent.wait
	shared.VectorCopy (ent.pos1, ent.moveinfo.start_origin)
	shared.VectorCopy (ent.s.angles, ent.moveinfo.start_angles)
	shared.VectorCopy (ent.pos2, ent.moveinfo.end_origin)
	shared.VectorCopy (ent.s.angles, ent.moveinfo.end_angles)

	if ent.spawnflags & 16:
		ent.s.effects |= shared.EF_ANIM_ALL
	if ent.spawnflags & 64:
		ent.s.effects |= shared.EF_ANIM_ALLFAST

	# to simplify logic elsewhere, make non-teamed doors into a team of one
	if not ent.team:
		ent.teammaster = ent

	g_main.gi.linkentity (ent)

	ent.nextthink = g_main.level.time + local.FRAMETIME
	if ent.health or ent.targetname:
		ent.think = Think_CalcMoveSpeed
	else:
		ent.think = Think_SpawnDoorTrigger

def SP_func_door_rotating (ent):
	if not ent:

		return


	shared.VectorClear (ent.s.angles)

	# set the axis of rotation
	shared.VectorClear(ent.movedir)
	if ent.spawnflags & DOOR_X_AXIS:
		ent.movedir[2] = 1.0
	elif ent.spawnflags & DOOR_Y_AXIS:
		ent.movedir[0] = 1.0
	else: # Z_AXIS
		ent.movedir[1] = 1.0

	# check for reverse rotation
	if ent.spawnflags & DOOR_REVERSE:
		shared.VectorNegate (ent.movedir, ent.movedir)

	if not g_main.st.distance:
		g_main.gi.dprintf("%s at %s with no distance set\n", ent.classname, g_utils.vtos(ent.s.origin))
		g_main.st.distance = 90

	shared.VectorCopy (ent.s.angles, ent.pos1)
	shared_c.VectorMA (ent.s.angles, g_main.st.distance, ent.movedir, ent.pos2)
	ent.moveinfo.distance = g_main.st.distance

	ent.movetype = local.MOVETYPE_PUSH
	ent.solid = SOLID_BSP
	g_main.gi.setmodel (ent, ent.model)

	ent.blocked = door_blocked
	ent.use = door_use

	if not ent.speed:
		ent.speed = 100
	if not ent.accel:
		ent.accel = ent.speed
	if not ent.decel:
		ent.decel = ent.speed

	if not ent.wait:
		ent.wait = 3
	if not ent.dmg:
		ent.dmg = 2

	if ent.sounds != 1:
		ent.moveinfo.sound_start = g_main.gi.soundindex  ("doors/dr1_strt.wav")
		ent.moveinfo.sound_middle = g_main.gi.soundindex  ("doors/dr1_mid.wav")
		ent.moveinfo.sound_end = g_main.gi.soundindex  ("doors/dr1_end.wav")

	# if it starts open, switch the positions
	if ent.spawnflags & DOOR_START_OPEN:
		shared.VectorCopy (ent.pos2, ent.s.angles)
		shared.VectorCopy (ent.pos1, ent.pos2)
		shared.VectorCopy (ent.s.angles, ent.pos1)
		shared.VectorNegate (ent.movedir, ent.movedir)

	if ent.health:
		ent.takedamage = local.damage_t.DAMAGE_YES.value
		ent.die = door_killed
		ent.max_health = ent.health
	
	if ent.targetname and ent.message:
		g_main.gi.soundindex ("misc/talk.wav")
		ent.touch = door_touch

	ent.moveinfo.state = STATE_BOTTOM
	ent.moveinfo.speed = ent.speed
	ent.moveinfo.accel = ent.accel
	ent.moveinfo.decel = ent.decel
	ent.moveinfo.wait = ent.wait
	shared.VectorCopy (ent.s.origin, ent.moveinfo.start_origin)
	shared.VectorCopy (ent.pos1, ent.moveinfo.start_angles)
	shared.VectorCopy (ent.s.origin, ent.moveinfo.end_origin)
	shared.VectorCopy (ent.pos2, ent.moveinfo.end_angles)

	if ent.spawnflags & 16:
		ent.s.effects |= shared.EF_ANIM_ALL

	# to simplify logic elsewhere, make non-teamed doors into a team of one
	if not ent.team:
		ent.teammaster = ent

	g_main.gi.linkentity (ent)

	ent.nextthink = g_main.level.time + local.FRAMETIME
	if ent.health or ent.targetname:
		ent.think = Think_CalcMoveSpeed
	else:
		ent.think = Think_SpawnDoorTrigger

def SP_func_water (self):
	if not self:

		return


	abs_movedir = shared_c.vec3_origin.copy()

	g_utils.G_SetMovedir (self.s.angles, self.movedir)
	self.movetype = local.MOVETYPE_PUSH
	self.solid = SOLID_BSP
	g_main.gi.setmodel (self, self.model)

	if self.sounds == 1 or self.sounds == 2: # water, lava
		self.moveinfo.sound_start = g_main.gi.soundindex  ("world/mov_watr.wav")
		self.moveinfo.sound_end = g_main.gi.soundindex  ("world/stp_watr.wav")

	# calculate second position
	shared.VectorCopy (self.s.origin, self.pos1)
	abs_movedir[0] = fabs(self.movedir[0])
	abs_movedir[1] = fabs(self.movedir[1])
	abs_movedir[2] = fabs(self.movedir[2])
	self.moveinfo.distance = abs_movedir[0] * self.size[0] + abs_movedir[1] * self.size[1] + abs_movedir[2] * self.size[2] - g_main.st.lip
	shared_c.VectorMA (self.pos1, self.moveinfo.distance, self.movedir, self.pos2)

# if it starts open, switch the positions
	if self.spawnflags & DOOR_START_OPEN:
		shared.VectorCopy (self.pos2, self.s.origin)
		shared.VectorCopy (self.pos1, self.pos2)
		shared.VectorCopy (self.s.origin, self.pos1)

	shared.VectorCopy (self.pos1, self.moveinfo.start_origin)
	shared.VectorCopy (self.s.angles, self.moveinfo.start_angles)
	shared.VectorCopy (self.pos2, self.moveinfo.end_origin)
	shared.VectorCopy (self.s.angles, self.moveinfo.end_angles)

	self.moveinfo.state = STATE_BOTTOM

	if not self.speed:
		self.speed = 25
	self.moveinfo.accel = self.moveinfo.decel = self.moveinfo.speed = self.speed

	if not self.wait:
		self.wait = -1
	self.moveinfo.wait = self.wait

	self.use = door_use

	if self.wait == -1:
		self.spawnflags |= DOOR_TOGGLE

	self.classname = "func_door"

	g_main.gi.linkentity (self)

def train_blocked (self, other):
	if not self or not other:

		return


	if not (other.svflags & game_h.SVF_MONSTER) and not other.client:
		# give it a chance to go away on it's own terms (like gibs)
		g_combat.T_Damage (other, self, self, shared_c.vec3_origin, other.s.origin, shared_c.vec3_origin, 100000, 1, 0, local.MOD_CRUSH)
		# if it's still there, nuke it
		if other.inuse:

			# Hack for entity without its origin near the model
			shared_c.VectorMA (other.absmin, 0.5, other.size, other.s.origin)
			g_misc.BecomeExplosion1 (other)

		return

	if g_main.level.time < self.touch_debounce_time:
		return

	if not self.dmg:
		return
	self.touch_debounce_time = g_main.level.time + 0.5
	g_combat.T_Damage (other, self, self, shared_c.vec3_origin, other.s.origin, shared_c.vec3_origin, self.dmg, 1, 0, local.MOD_CRUSH)

def train_wait (self):
	if not self:

		return


	if self.target_ent.pathtarget:
		savetarget = ""
		ent = None

		ent = self.target_ent
		savetarget = ent.target
		ent.target = ent.pathtarget
		g_utils.G_UseTargets (ent, self.activator)
		ent.target = savetarget

		# make sure we didn't get killed by a killtarget
		if not self.inuse:
			return

	if self.moveinfo.wait:
		if self.moveinfo.wait > 0:
			self.nextthink = g_main.level.time + self.moveinfo.wait
			self.think = train_next
		elif self.spawnflags & TRAIN_TOGGLE:  # && wait < 0
			train_next (self)
			self.spawnflags &= ~TRAIN_START_ON
			shared.VectorClear (self.velocity)
			self.nextthink = 0

		if not (self.flags & local.FL_TEAMSLAVE):
			if self.moveinfo.sound_end:
				g_main.gi.sound (self, shared.CHAN_NO_PHS_ADD + shared.CHAN_VOICE, self.moveinfo.sound_end, 1, shared.ATTN_STATIC, 0)
			self.s.sound = 0
	else:
		train_next (self)
	

def train_next (self):
	if not self:

		return


	ent = None
	dest = shared_c.vec3_origin.copy()

	first = True
	while True:
		if not self.target:
	#		g_main.gi.dprintf ("train_next: no next target\n");
			return

		ent = g_utils.G_PickTarget (self.target)
		if not ent:
			g_main.gi.dprintf ("train_next: bad target %s\n", self.target)
			return

		self.target = ent.target

		# check for a teleport path_corner
		if ent.spawnflags & 1:
			if not first:
				g_main.gi.dprintf ("connected teleport path_corners, see %s at %s\n", ent.classname, g_utils.vtos(ent.s.origin))
				return
			first = False
			shared.VectorSubtract (ent.s.origin, self.mins, self.s.origin)
			shared.VectorCopy (self.s.origin, self.s.old_origin)
			self.s.event = shared.EV_OTHER_TELEPORT
			g_main.gi.linkentity (self)
			continue

		self.moveinfo.wait = ent.wait
		self.target_ent = ent

		if not (self.flags & local.FL_TEAMSLAVE):
			if self.moveinfo.sound_start:
				g_main.gi.sound (self, shared.CHAN_NO_PHS_ADD + shared.CHAN_VOICE, self.moveinfo.sound_start, 1, shared.ATTN_STATIC, 0)
			self.s.sound = self.moveinfo.sound_middle

		shared.VectorSubtract (ent.s.origin, self.mins, dest)
		self.moveinfo.state = STATE_TOP
		shared.VectorCopy (self.s.origin, self.moveinfo.start_origin)
		shared.VectorCopy (dest, self.moveinfo.end_origin)
		Move_Calc (self, dest, train_wait)
		self.spawnflags |= TRAIN_START_ON
		break

def train_resume (self):
	if not self:

		return


	ent = None
	dest = shared_c.vec3_origin.copy()

	ent = self.target_ent

	shared.VectorSubtract (ent.s.origin, self.mins, dest)
	self.moveinfo.state = STATE_TOP
	shared.VectorCopy (self.s.origin, self.moveinfo.start_origin)
	shared.VectorCopy (dest, self.moveinfo.end_origin)
	Move_Calc (self, dest, train_wait)
	self.spawnflags |= TRAIN_START_ON

def func_train_find (self):
	if not self:

		return


	ent = None

	if not self.target:
		g_main.gi.dprintf ("train_find: no target\n")
		return
	ent = g_utils.G_PickTarget (self.target)
	if not ent:
		g_main.gi.dprintf ("train_find: target %s not found\n", self.target)
		return
	self.target = ent.target

	shared.VectorSubtract (ent.s.origin, self.mins, self.s.origin)
	g_main.gi.linkentity (self)

	# if not triggered, start immediately
	if not self.targetname:
		self.spawnflags |= TRAIN_START_ON

	if self.spawnflags & TRAIN_START_ON:
		self.nextthink = g_main.level.time + local.FRAMETIME
		self.think = train_next
		self.activator = self

def train_use (self, other, activator):
	if not self or not activator:

		return


	self.activator = activator

	if self.spawnflags & TRAIN_START_ON:
		if not (self.spawnflags & TRAIN_TOGGLE):
			return
		self.spawnflags &= ~TRAIN_START_ON
		shared.VectorClear (self.velocity)
		self.nextthink = 0
	else:
		if self.target_ent:
			train_resume(self)
		else:
			train_next(self)

def SP_func_train (self):
	if not self:

		return


	self.movetype = local.MOVETYPE_PUSH

	shared.VectorClear (self.s.angles)
	self.blocked = train_blocked
	if self.spawnflags & TRAIN_BLOCK_STOPS:
		self.dmg = 0
	else:
		if not self.dmg:
			self.dmg = 100
	self.solid = SOLID_BSP
	g_main.gi.setmodel (self, self.model)

	if g_main.st.noise:
		self.moveinfo.sound_middle = g_main.gi.soundindex  (g_main.st.noise)

	if not self.speed:
		self.speed = 100

	self.moveinfo.speed = self.speed
	self.moveinfo.accel = self.moveinfo.decel = self.moveinfo.speed

	self.use = train_use

	g_main.gi.linkentity (self)

	if self.target:
		# start trains on the second frame, to make sure their targets have had
		# a chance to spawn
		self.nextthink = g_main.level.time + local.FRAMETIME
		self.think = func_train_find
	else:
		g_main.gi.dprintf ("func_train without a target at %s\n", g_utils.vtos(self.absmin))

def trigger_elevator_use (self, other, activator):
	if not self or not other:

		return


	target = None

	train = self.movetarget

	if not train or not train.inuse or \
		not train.classname or train.classname != "func_train":

		return


	if train.nextthink:

		return


	if not other.pathtarget:
		g_main.gi.dprintf("elevator used with no pathtarget\n")
		return

	target = g_utils.G_PickTarget (other.pathtarget)
	if not target:
		g_main.gi.dprintf("elevator used with bad pathtarget: %s\n", other.pathtarget)
		return

	train.target_ent = target
	train_resume (train)

def trigger_elevator_init (self):
	if not self:

		return


	if not self.target:
		g_main.gi.dprintf("trigger_elevator has no target\n")
		return
	self.movetarget = g_utils.G_PickTarget (self.target)
	if not self.movetarget:
		g_main.gi.dprintf("trigger_elevator unable to find target %s\n", self.target)
		return
	if self.movetarget.classname != "func_train":
		g_main.gi.dprintf("trigger_elevator target %s is not a train\n", self.target)
		return

	self.use = trigger_elevator_use
	self.svflags = game_h.SVF_NOCLIENT


def SP_trigger_elevator (self):
	if not self:

		return


	self.think = trigger_elevator_init
	self.nextthink = g_main.level.time + local.FRAMETIME

def func_timer_think (self):
	if not self:

		return


	g_utils.G_UseTargets (self, self.activator)
	self.nextthink = g_main.level.time + self.wait + local.crandom() * self.random

def func_timer_use (self, other, activator):
	if not self or not activator:

		return


	self.activator = activator

	# if on, turn it off
	if self.nextthink:
		self.nextthink = 0
		return

	# turn it on
	if self.delay:
		self.nextthink = g_main.level.time + self.delay
	else:
		func_timer_think (self)

def SP_func_timer (self):
	if not self:

		return


	if not self.wait:
		self.wait = 1.0

	self.use = func_timer_use
	self.think = func_timer_think

	if self.random >= self.wait:
		self.random = self.wait - local.FRAMETIME
		g_main.gi.dprintf("func_timer at %s has random >= wait\n", g_utils.vtos(self.s.origin))

	if self.spawnflags & 1:
		self.nextthink = g_main.level.time + 1.0 + g_main.st.pausetime + self.delay + self.wait + local.crandom() * self.random
		self.activator = self

	self.svflags = game_h.SVF_NOCLIENT

def func_conveyor_use (self, other, activator):
	if not self:

		return


	if self.spawnflags & 1:
		self.speed = 0
		self.spawnflags &= ~1
	else:
		self.speed = self.count
		self.spawnflags |= 1

	if not (self.spawnflags & 2):
		self.count = 0

def SP_func_conveyor (self):
	if not self:

		return


	if not self.speed:
		self.speed = 100

	if not (self.spawnflags & 1):
		self.count = self.speed
		self.speed = 0

	self.use = func_conveyor_use

	g_main.gi.setmodel (self, self.model)
	self.solid = SOLID_BSP
	g_main.gi.linkentity (self)

def door_secret_use (self, other, activator):
	# make sure we're not already moving
	if not self:

		return


	if not shared_c.VectorCompare(self.s.origin, shared_c.vec3_origin):
		return

	Move_Calc (self, self.pos1, door_secret_move1)
	door_use_areaportals (self, True)

def door_secret_move1 (self):
	if not self:

		return


	self.nextthink = g_main.level.time + 1.0
	self.think = door_secret_move2

def door_secret_move2 (self):
	if not self:

		return


	Move_Calc (self, self.pos2, door_secret_move3)

def door_secret_move3 (self):
	if not self:

		return


	if self.wait == -1:
		return
	self.nextthink = g_main.level.time + self.wait
	self.think = door_secret_move4

def door_secret_move4 (self):
	if not self:

		return


	Move_Calc (self, self.pos1, door_secret_move5)

def door_secret_move5 (self):
	if not self:

		return


	self.nextthink = g_main.level.time + 1.0
	self.think = door_secret_move6

def door_secret_move6 (self):
	if not self:

		return


	Move_Calc (self, shared_c.vec3_origin, door_secret_done)

def door_secret_done (self):
	if not self:

		return


	if not (self.targetname) or (self.spawnflags & SECRET_ALWAYS_SHOOT):
		self.health = 0
		self.takedamage = local.damage_t.DAMAGE_YES.value
	door_use_areaportals (self, False)

def door_secret_blocked (self, other):
	if not self or not other:

		return


	if not (other.svflags & game_h.SVF_MONSTER) and not other.client:
		# give it a chance to go away on it's own terms (like gibs)
		g_combat.T_Damage (other, self, self, shared_c.vec3_origin, other.s.origin, shared_c.vec3_origin, 100000, 1, 0, local.MOD_CRUSH)
		# if it's still there, nuke it
		if other.inuse:

			# Hack for entity without its origin near the model
			shared_c.VectorMA (other.absmin, 0.5, other.size, other.s.origin)
			g_misc.BecomeExplosion1 (other)

		return

	if g_main.level.time < self.touch_debounce_time:
		return
	self.touch_debounce_time = g_main.level.time + 0.5

	g_combat.T_Damage (other, self, self, shared_c.vec3_origin, other.s.origin, shared_c.vec3_origin, self.dmg, 1, 0, local.MOD_CRUSH)

def door_secret_die (self, inflictor, attacker, damage, point):
	if not self or not attacker:

		return


	self.takedamage = local.damage_t.DAMAGE_NO.value
	door_secret_use (self, attacker, attacker)

def SP_func_door_secret (ent):
	if not ent:

		return


	forward = shared_c.vec3_origin.copy()
	right = shared_c.vec3_origin.copy()
	up = shared_c.vec3_origin.copy()
	side = 0.0
	width = 0.0
	length = 0.0

	ent.moveinfo.sound_start = g_main.gi.soundindex  ("doors/dr1_strt.wav")
	ent.moveinfo.sound_middle = g_main.gi.soundindex  ("doors/dr1_mid.wav")
	ent.moveinfo.sound_end = g_main.gi.soundindex  ("doors/dr1_end.wav")

	ent.movetype = local.MOVETYPE_PUSH
	ent.solid = SOLID_BSP
	g_main.gi.setmodel (ent, ent.model)

	ent.blocked = door_secret_blocked
	ent.use = door_secret_use

	if not (ent.targetname) or (ent.spawnflags & SECRET_ALWAYS_SHOOT):
		ent.health = 0
		ent.takedamage = local.damage_t.DAMAGE_YES.value
		ent.die = door_secret_die

	if not ent.dmg:
		ent.dmg = 2

	if not ent.wait:
		ent.wait = 5

	ent.moveinfo.accel = ent.moveinfo.decel = ent.moveinfo.speed = 50

	# calculate positions
	shared_c.AngleVectors (ent.s.angles, forward, right, up)
	shared.VectorClear (ent.s.angles)
	side = 1.0 - (ent.spawnflags & SECRET_1ST_LEFT)
	if ent.spawnflags & SECRET_1ST_DOWN:
		width = fabs(shared.DotProduct(up, ent.size))
	else:
		width = fabs(shared.DotProduct(right, ent.size))
	length = fabs(shared.DotProduct(forward, ent.size))
	if ent.spawnflags & SECRET_1ST_DOWN:
		shared_c.VectorMA (ent.s.origin, -1 * width, up, ent.pos1)
	else:
		shared_c.VectorMA (ent.s.origin, side * width, right, ent.pos1)
	shared_c.VectorMA (ent.pos1, length, forward, ent.pos2)

	if ent.health:
		ent.takedamage = local.damage_t.DAMAGE_YES.value
		ent.die = door_killed
		ent.max_health = ent.health
	elif ent.targetname and ent.message:
		g_main.gi.soundindex ("misc/talk.wav")
		ent.touch = door_touch
	
	ent.classname = "func_door"

	g_main.gi.linkentity (ent)

def use_killbox (self, other, activator):
	if not self:

		return


	g_utils.KillBox (self)

	# Hack to make sure that really everything is killed
	self.count -= 1

	if not self.count:

		self.think = g_utils.G_FreeEdict
		self.nextthink = g_main.level.time + 1


def SP_func_killbox (ent):
	if not ent:

		return


	g_main.gi.setmodel (ent, ent.model)
	ent.use = use_killbox
	ent.svflags = game_h.SVF_NOCLIENT
