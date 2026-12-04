"""The player movement (Yamagi's common/pmove.c), which the server runs for
each move command and the client runs again to predict: walking, stepping
up stairs, friction, swimming and the currents, ladders, jumping out of
water, ducking, flying and noclip.

The numbers must be the C's: the client's prediction and the server's
moves agree only if both round alike, and tests/harness/pmharness checks
them against the C. The vectors are float32 arrays, the steps the C's.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from typing import Any

import numpy as np

from common.header import shared
from common.shared import shared as shared_c

STOPSPEED = 100.0
MAXSPEED = 300.0
DUCKSPEED = 100.0
ACCELERATE = 10.0
WATERACCELERATE = 10.0
FRICTION = 6.0
WATERFRICTION = 1.0
WATERSPEED = 400.0

STEPSIZE = 18
STOP_EPSILON = 0.1
MIN_STEP_NORMAL = 0.7  # no stepping onto steeper slopes
MAX_CLIP_PLANES = 5

PMF_TIMERS = shared.PMF_TIME_WATERJUMP | shared.PMF_TIME_LAND | shared.PMF_TIME_TELEPORT

# deathmatch's sv_airaccelerate, as the server or the server's configstring
# sets it: the process's, as the C's global
airaccelerate: float = 0.0

PM_NORMAL = shared.pmtype_t.PM_NORMAL.value
PM_SPECTATOR = shared.pmtype_t.PM_SPECTATOR.value
PM_DEAD = shared.pmtype_t.PM_DEAD.value
PM_GIB = shared.pmtype_t.PM_GIB.value
PM_FREEZE = shared.pmtype_t.PM_FREEZE.value

# the currents' directions by content
CURRENTS = ((shared.CONTENTS_CURRENT_0, 0, 1), (shared.CONTENTS_CURRENT_90, 1, 1),
            (shared.CONTENTS_CURRENT_180, 0, -1), (shared.CONTENTS_CURRENT_270, 1, -1),
            (shared.CONTENTS_CURRENT_UP, 2, 1), (shared.CONTENTS_CURRENT_DOWN, 2, -1))

# the order the snap tries the eight corners in
JITTER_BITS = (0, 4, 1, 2, 3, 5, 6, 7)


def _vec3() -> np.ndarray:
    return np.zeros(3, dtype=np.float32)


def _pm_type(pm_type: Any) -> int:
    if isinstance(pm_type, shared.pmtype_t):
        return pm_type.value
    return 0 if pm_type is None else int(pm_type)


def _current(contents: int) -> np.ndarray:
    v = _vec3()
    for flag, axis, sign in CURRENTS:
        if contents & flag:
            v[axis] += sign
    return v


def clip_velocity(in_vec: Any, normal: Any, out_vec: Any, overbounce: float) -> None:
    backoff = shared.DotProduct(in_vec, normal) * overbounce
    for i in range(3):
        out_vec[i] = in_vec[i] - normal[i] * backoff
        if -STOP_EPSILON < out_vec[i] < STOP_EPSILON:
            out_vec[i] = 0.0


class _Move:
    """One move's state (the C's pml), kept between moves: the speedometer
    reads the last one's velocity, and the underwater sound its water."""

    def __init__(self) -> None:
        self.pm: Any = None
        self.origin = _vec3()  # full float precision
        self.velocity = _vec3()
        self.forward = _vec3()
        self.right = _vec3()
        self.up = _vec3()
        self.frametime = 0.0
        self.groundsurface: Any = None
        self.groundplane = shared.cplane_t()
        self.groundcontents = 0
        self.previous_origin = _vec3()
        self.ladder = False
        self.underwater = False

    def clear(self) -> None:
        for vector in (self.origin, self.velocity, self.forward, self.right, self.up,
                       self.previous_origin):
            vector[:] = 0
        self.frametime = 0.0
        self.groundsurface = None
        self.groundplane = shared.cplane_t()
        self.groundcontents = 0
        self.ladder = False

    def _touch(self, ent: Any) -> None:
        pm = self.pm
        if pm.numtouch < shared.MAXTOUCH and ent is not None:
            pm.touchents[pm.numtouch] = ent
            pm.numtouch += 1

    def _slide_move(self) -> None:
        """Along each plane hit, up to four times a frame."""
        pm = self.pm
        primal_velocity = self.velocity.copy()
        numplanes = 0
        planes = [_vec3() for _ in range(MAX_CLIP_PLANES)]
        time_left = self.frametime
        for _ in range(4):
            end = _vec3()
            for i in range(3):
                end[i] = self.origin[i] + time_left * self.velocity[i]
            trace = pm.trace(self.origin, pm.mins, pm.maxs, end)
            if trace.allsolid:
                # entity is trapped in another solid
                self.velocity[2] = 0
                return
            if trace.fraction > 0:
                self.origin[:] = trace.endpos
                numplanes = 0
            if trace.fraction == 1:
                break  # moved the entire distance
            self._touch(trace.ent)
            time_left -= time_left * trace.fraction

            if numplanes >= MAX_CLIP_PLANES:
                # this shouldn't really happen
                self.velocity[:] = 0
                break
            planes[numplanes][:] = trace.plane.normal
            numplanes += 1

            # a velocity along one plane that leaves all the others
            for i in range(numplanes):
                clip_velocity(self.velocity, planes[i], self.velocity, 1.01)
                if not any(j != i and shared.DotProduct(self.velocity, planes[j]) < 0
                           for j in range(numplanes)):
                    break
            else:
                # along the crease of two planes, or stop
                if numplanes != 2:
                    self.velocity[:] = 0
                    break
                direction = _vec3()
                shared_c.CrossProduct(planes[0], planes[1], direction)
                d = shared.DotProduct(direction, self.velocity)
                shared_c.VectorScale(direction, d, self.velocity)

            # turned against the original velocity: stop, against the
            # oscillations in corners
            if shared.DotProduct(self.velocity, primal_velocity) <= 0:
                self.velocity[:] = 0
                break

        if pm.s.pm_time:
            self.velocity[:] = primal_velocity

    def _step_slide_move(self) -> None:
        """A slide, and a slide a step up then down again: whichever went
        further."""
        pm = self.pm
        start_o = self.origin.copy()
        start_v = self.velocity.copy()
        self._slide_move()
        down_o = self.origin.copy()
        down_v = self.velocity.copy()

        up = start_o.copy()
        up[2] += STEPSIZE
        trace = pm.trace(up, pm.mins, pm.maxs, up)
        if trace.allsolid:
            return  # can't step up

        # try sliding above
        self.origin[:] = up
        self.velocity[:] = start_v
        self._slide_move()

        # push down the final amount
        down = self.origin.copy()
        down[2] -= STEPSIZE
        trace = pm.trace(self.origin, pm.mins, pm.maxs, down)
        if not trace.allsolid:
            self.origin[:] = trace.endpos

        up[:] = self.origin
        # decide which one went farther
        down_dist = (down_o[0] - start_o[0]) * (down_o[0] - start_o[0]) + \
            (down_o[1] - start_o[1]) * (down_o[1] - start_o[1])
        up_dist = (up[0] - start_o[0]) * (up[0] - start_o[0]) + \
            (up[1] - start_o[1]) * (up[1] - start_o[1])
        plane_z = trace.plane.normal[2] if trace.plane is not None else 0.0
        if down_dist > up_dist or plane_z < MIN_STEP_NORMAL:
            self.origin[:] = down_o
            self.velocity[:] = down_v
            return
        # stepped up: keep the slide's vertical speed
        self.velocity[2] = down_v[2]

    def _friction(self) -> None:
        """The ground's friction and the water's."""
        pm = self.pm
        vel = self.velocity
        speed = np.float32(math.sqrt(vel[0] * vel[0] + vel[1] * vel[1] + vel[2] * vel[2]))
        if speed < 1:
            vel[0] = 0
            vel[1] = 0
            return

        drop = 0.0
        on_ground = (pm.groundentity is not None and self.groundsurface is not None
                     and not self.groundsurface.flags & shared.SURF_SLICK)
        if on_ground or self.ladder:
            control = STOPSPEED if speed < STOPSPEED else speed
            drop += control * FRICTION * self.frametime
        if pm.waterlevel and not self.ladder:
            drop += speed * WATERFRICTION * pm.waterlevel * self.frametime

        newspeed = speed - drop
        if newspeed < 0:
            newspeed = 0
        newspeed /= speed
        vel[0] *= newspeed
        vel[1] *= newspeed
        vel[2] *= newspeed

    def _accelerate(self, wishdir: Any, wishspeed: Any, accel: float) -> None:
        currentspeed = shared.DotProduct(self.velocity, wishdir)
        addspeed = wishspeed - currentspeed
        if addspeed <= 0:
            return
        accelspeed = accel * self.frametime * wishspeed
        if accelspeed > addspeed:
            accelspeed = addspeed
        for i in range(3):
            self.velocity[i] += accelspeed * wishdir[i]

    def _air_accelerate(self, wishdir: Any, wishspeed: Any, accel: float) -> None:
        wishspd = min(wishspeed, 30)
        currentspeed = shared.DotProduct(self.velocity, wishdir)
        addspeed = wishspd - currentspeed
        if addspeed <= 0:
            return
        accelspeed = accel * wishspeed * self.frametime
        if accelspeed > addspeed:
            accelspeed = addspeed
        for i in range(3):
            self.velocity[i] += accelspeed * wishdir[i]

    def _add_currents(self, wishvel: Any) -> None:
        """The ladders', the water's currents and the conveyors'."""
        pm = self.pm
        if self.ladder and abs(self.velocity[2]) <= 200:
            pitch = pm.viewangles[shared.PITCH]
            if pitch <= -15 and pm.cmd.forwardmove > 0:
                wishvel[2] = 200
            elif pitch >= 15 and pm.cmd.forwardmove > 0:
                wishvel[2] = -200
            elif pm.cmd.upmove > 0:
                wishvel[2] = 200
            elif pm.cmd.upmove < 0:
                wishvel[2] = -200
            else:
                wishvel[2] = 0
            # limit horizontal speed when on a ladder
            for i in (0, 1):
                if wishvel[i] < -25:
                    wishvel[i] = -25
                elif wishvel[i] > 25:
                    wishvel[i] = 25

        if pm.watertype & shared.MASK_CURRENT:
            s = WATERSPEED
            if pm.waterlevel == 1 and pm.groundentity is not None:
                s /= 2
            shared_c.VectorMA(wishvel, s, _current(pm.watertype), wishvel)

        if pm.groundentity is not None:
            shared_c.VectorMA(wishvel, 100, _current(self.groundcontents), wishvel)

    def _wish(self, wishvel: Any, maxspeed: float) -> tuple[Any, Any]:
        # the wished direction and speed, the velocity scaled to maxspeed
        wishdir = wishvel.copy()
        wishspeed = shared_c.VectorNormalize(wishdir)
        if wishspeed > maxspeed:
            shared_c.VectorScale(wishvel, maxspeed / wishspeed, wishvel)
            wishspeed = maxspeed
        return wishdir, wishspeed

    def _water_move(self) -> None:
        pm = self.pm
        wishvel = _vec3()
        for i in range(3):
            wishvel[i] = self.forward[i] * pm.cmd.forwardmove + self.right[i] * pm.cmd.sidemove
        if not pm.cmd.forwardmove and not pm.cmd.sidemove and not pm.cmd.upmove:
            wishvel[2] -= 60  # drift towards the bottom
        else:
            wishvel[2] += pm.cmd.upmove
        self._add_currents(wishvel)
        wishdir, wishspeed = self._wish(wishvel, MAXSPEED)
        wishspeed *= 0.5
        self._accelerate(wishdir, wishspeed, WATERACCELERATE)
        self._step_slide_move()

    def _gravity_towards_zero(self) -> None:
        # on a ladder with no vertical wish: gravity brings the speed to 0
        pm = self.pm
        if self.velocity[2] > 0:
            self.velocity[2] -= pm.s.gravity * self.frametime
            if self.velocity[2] < 0:
                self.velocity[2] = 0
        else:
            self.velocity[2] += pm.s.gravity * self.frametime
            if self.velocity[2] > 0:
                self.velocity[2] = 0

    def _air_move(self) -> None:
        pm = self.pm
        fmove = pm.cmd.forwardmove
        smove = pm.cmd.sidemove
        wishvel = _vec3()
        for i in range(2):
            wishvel[i] = self.forward[i] * fmove + self.right[i] * smove
        wishvel[2] = 0
        self._add_currents(wishvel)
        maxspeed = DUCKSPEED if pm.s.pm_flags & shared.PMF_DUCKED else MAXSPEED
        wishdir, wishspeed = self._wish(wishvel, maxspeed)

        if self.ladder:
            self._accelerate(wishdir, wishspeed, ACCELERATE)
            if not wishvel[2]:
                self._gravity_towards_zero()
            self._step_slide_move()
        elif pm.groundentity is not None:
            # walking on ground
            self.velocity[2] = 0  # this is before the accel, as the C
            self._accelerate(wishdir, wishspeed, ACCELERATE)
            if pm.s.gravity > 0:
                self.velocity[2] = 0
            else:
                self.velocity[2] -= pm.s.gravity * self.frametime
            if not self.velocity[0] and not self.velocity[1]:
                return
            self._step_slide_move()
        else:
            # not on ground, so little effect on velocity
            if airaccelerate:
                self._air_accelerate(wishdir, wishspeed, ACCELERATE)
            else:
                self._accelerate(wishdir, wishspeed, 1)
            self.velocity[2] -= pm.s.gravity * self.frametime
            self._step_slide_move()

    def _categorize_position(self) -> None:
        """The ground under the player (or none), and how deep in water it
        is."""
        pm = self.pm
        # see if standing on something solid
        point = _vec3()
        point[0] = self.origin[0]
        point[1] = self.origin[1]
        point[2] = self.origin[2] - 0.25
        if self.velocity[2] > 180:  # going up too fast to land
            pm.s.pm_flags &= ~shared.PMF_ON_GROUND
            pm.groundentity = None
        else:
            trace = pm.trace(self.origin, pm.mins, pm.maxs, point)
            self.groundplane = trace.plane
            self.groundsurface = trace.surface
            self.groundcontents = trace.contents
            if trace.ent is None or (trace.plane.normal[2] < 0.7 and not trace.startsolid):
                pm.groundentity = None
                pm.s.pm_flags &= ~shared.PMF_ON_GROUND
            else:
                pm.groundentity = trace.ent
                # hitting solid ground ends a waterjump
                if pm.s.pm_flags & shared.PMF_TIME_WATERJUMP:
                    pm.s.pm_flags &= ~PMF_TIMERS
                    pm.s.pm_time = 0
                if not pm.s.pm_flags & shared.PMF_ON_GROUND:
                    # just hit the ground
                    pm.s.pm_flags |= shared.PMF_ON_GROUND
                    # don't do landing time if we were just going down a slope
                    if self.velocity[2] < -200:
                        pm.s.pm_flags |= shared.PMF_TIME_LAND
                        # don't allow another jump for a little while
                        pm.s.pm_time = 25 if self.velocity[2] < -400 else 18
            self._touch(trace.ent)

        # the water level, at three points (feet, waist, eyes)
        pm.waterlevel = 0
        pm.watertype = 0
        sample2 = np.float32(pm.viewheight - pm.mins[2])
        sample1 = sample2 / 2
        point[2] = self.origin[2] + pm.mins[2] + 1
        cont = pm.pointcontents(point)
        if cont & shared.MASK_WATER:
            pm.watertype = cont
            pm.waterlevel = 1
            point[2] = self.origin[2] + pm.mins[2] + sample1
            cont = pm.pointcontents(point)
            if cont & shared.MASK_WATER:
                pm.waterlevel = 2
                point[2] = self.origin[2] + pm.mins[2] + sample2
                cont = pm.pointcontents(point)
                if cont & shared.MASK_WATER:
                    pm.waterlevel = 3

    def _check_jump(self) -> None:
        pm = self.pm
        if pm.s.pm_flags & shared.PMF_TIME_LAND:
            return  # hasn't been long enough since landing to jump again
        if pm.cmd.upmove < 10:
            # not holding jump
            pm.s.pm_flags &= ~shared.PMF_JUMP_HELD
            return
        # must wait for jump to be released
        if pm.s.pm_flags & shared.PMF_JUMP_HELD:
            return
        if _pm_type(pm.s.pm_type) == PM_DEAD:
            return
        if pm.waterlevel >= 2:
            # swimming, not jumping
            pm.groundentity = None
            if self.velocity[2] <= -300:
                return
            if pm.watertype == shared.CONTENTS_WATER:
                self.velocity[2] = 100
            elif pm.watertype == shared.CONTENTS_SLIME:
                self.velocity[2] = 80
            else:
                self.velocity[2] = 50
            return
        if pm.groundentity is None:
            return  # in air, so no effect
        pm.s.pm_flags |= shared.PMF_JUMP_HELD
        pm.groundentity = None
        self.velocity[2] += 270
        if self.velocity[2] < 270:
            self.velocity[2] = 270

    def _check_special_movement(self) -> None:
        """A ladder ahead, and the jump out of water onto a ledge."""
        pm = self.pm
        if pm.s.pm_time:
            return
        self.ladder = False

        # check for ladder
        flatforward = _vec3()
        flatforward[0] = self.forward[0]
        flatforward[1] = self.forward[1]
        shared_c.VectorNormalize(flatforward)
        spot = _vec3()
        shared_c.VectorMA(self.origin, 1, flatforward, spot)
        trace = pm.trace(self.origin, pm.mins, pm.maxs, spot)
        if trace.fraction < 1 and trace.contents & shared.CONTENTS_LADDER:
            self.ladder = True

        # check for water jump
        if pm.waterlevel != 2:
            return
        shared_c.VectorMA(self.origin, 30, flatforward, spot)
        spot[2] += 4
        if not pm.pointcontents(spot) & shared.CONTENTS_SOLID:
            return
        spot[2] += 16
        if pm.pointcontents(spot):
            return
        # jump out of water
        shared_c.VectorScale(flatforward, 50, self.velocity)
        self.velocity[2] = 350
        pm.s.pm_flags |= shared.PMF_TIME_WATERJUMP
        pm.s.pm_time = 255

    def _fly_move(self, doclip: bool) -> None:
        """A spectator's: through walls unless doclip."""
        pm = self.pm
        pm.viewheight = 22

        # friction
        speed = shared_c.VectorLength(self.velocity)
        if speed < 1:
            self.velocity[:] = 0
        else:
            drop = 0.0
            friction = FRICTION * 1.5  # extra friction
            control = STOPSPEED if speed < STOPSPEED else speed
            drop += control * friction * self.frametime
            newspeed = speed - drop
            if newspeed < 0:
                newspeed = 0
            newspeed /= speed
            shared_c.VectorScale(self.velocity, newspeed, self.velocity)

        # accelerate
        fmove = pm.cmd.forwardmove
        smove = pm.cmd.sidemove
        shared_c.VectorNormalize(self.forward)
        shared_c.VectorNormalize(self.right)
        wishvel = _vec3()
        for i in range(3):
            wishvel[i] = self.forward[i] * fmove + self.right[i] * smove
        wishvel[2] += pm.cmd.upmove
        wishdir, wishspeed = self._wish(wishvel, MAXSPEED)

        currentspeed = shared.DotProduct(self.velocity, wishdir)
        addspeed = wishspeed - currentspeed
        if addspeed <= 0:
            return
        accelspeed = ACCELERATE * self.frametime * wishspeed
        if accelspeed > addspeed:
            accelspeed = addspeed
        for i in range(3):
            self.velocity[i] += accelspeed * wishdir[i]

        if doclip:
            end = _vec3()
            for i in range(3):
                end[i] = self.origin[i] + self.frametime * self.velocity[i]
            trace = pm.trace(self.origin, pm.mins, pm.maxs, end)
            self.origin[:] = trace.endpos
        else:
            # move
            shared_c.VectorMA(self.origin, self.frametime, self.velocity, self.origin)

    def _check_duck(self) -> None:
        """The bounds and the view height, ducked or standing."""
        pm = self.pm
        pm.mins[0] = -16
        pm.mins[1] = -16
        pm.maxs[0] = 16
        pm.maxs[1] = 16
        pm_type = _pm_type(pm.s.pm_type)
        if pm_type == PM_GIB:
            pm.mins[2] = 0
            pm.maxs[2] = 16
            pm.viewheight = 8
            return
        pm.mins[2] = -24
        if pm_type == PM_DEAD:
            pm.s.pm_flags |= shared.PMF_DUCKED
        elif pm.cmd.upmove < 0 and pm.s.pm_flags & shared.PMF_ON_GROUND:
            # duck
            pm.s.pm_flags |= shared.PMF_DUCKED
        elif pm.s.pm_flags & shared.PMF_DUCKED:
            # stand up if possible
            pm.maxs[2] = 32
            trace = pm.trace(self.origin, pm.mins, pm.maxs, self.origin)
            if not trace.allsolid:
                pm.s.pm_flags &= ~shared.PMF_DUCKED
        if pm.s.pm_flags & shared.PMF_DUCKED:
            pm.maxs[2] = 4
            pm.viewheight = -2
        else:
            pm.maxs[2] = 32
            pm.viewheight = 22

    def _dead_move(self) -> None:
        if self.pm.groundentity is None:
            return
        # extra friction
        forward = shared_c.VectorLength(self.velocity)
        forward -= 20
        if forward <= 0:
            self.velocity[:] = 0
        else:
            shared_c.VectorNormalize(self.velocity)
            shared_c.VectorScale(self.velocity, forward, self.velocity)

    def _good_position(self) -> bool:
        pm = self.pm
        if _pm_type(pm.s.pm_type) == PM_SPECTATOR:
            return True
        origin = _vec3()
        end = _vec3()
        for i in range(3):
            origin[i] = end[i] = pm.s.origin[i] * 0.125
        return not pm.trace(origin, pm.mins, pm.maxs, end).allsolid

    def _snap_position(self) -> None:
        """The origin in the network's 1/8 units, at a valid position: the
        nearest corner that is, else the previous origin."""
        pm = self.pm
        for i in range(3):
            pm.s.velocity[i] = int(self.velocity[i] * 8)
        sign = [0, 0, 0]
        for i in range(3):
            sign[i] = 1 if self.origin[i] >= 0 else -1
            pm.s.origin[i] = int(self.origin[i] * 8)
            if pm.s.origin[i] * 0.125 == self.origin[i]:
                sign[i] = 0
        base = pm.s.origin.copy()
        # try all combinations
        for bits in JITTER_BITS:
            pm.s.origin[:] = base
            for i in range(3):
                if bits & (1 << i):
                    pm.s.origin[i] += sign[i]
            if self._good_position():
                return
        # go back to the last position
        pm.s.origin[:] = self.previous_origin

    def _initial_snap_position(self) -> None:
        pm = self.pm
        base = pm.s.origin.copy()
        offset = (0, -1, 1)
        for z in range(3):
            pm.s.origin[2] = base[2] + offset[z]
            for y in range(3):
                pm.s.origin[1] = base[1] + offset[y]
                for x in range(3):
                    pm.s.origin[0] = base[0] + offset[x]
                    if self._good_position():
                        self.origin[0] = pm.s.origin[0] * 0.125
                        self.origin[1] = pm.s.origin[1] * 0.125
                        self.origin[2] = pm.s.origin[2] * 0.125
                        self.previous_origin[:] = pm.s.origin
                        return

    def _clamp_angles(self) -> None:
        pm = self.pm
        if pm.s.pm_flags & shared.PMF_TIME_TELEPORT:
            # the C adds these as ints
            pm.viewangles[shared.YAW] = shared.SHORT2ANGLE(
                int(pm.cmd.angles[shared.YAW]) + int(pm.s.delta_angles[shared.YAW]))
            pm.viewangles[shared.PITCH] = 0
            pm.viewangles[shared.ROLL] = 0
        else:
            # circularly clamp the angles with deltas, as shorts
            for i in range(3):
                temp = int(pm.cmd.angles[i]) + int(pm.s.delta_angles[i])
                temp = ((temp + 0x8000) & 0xFFFF) - 0x8000
                pm.viewangles[i] = shared.SHORT2ANGLE(temp)
            # don't let the player look up or down more than 90 degrees
            pitch = pm.viewangles[shared.PITCH]
            if 89 < pitch < 180:
                pm.viewangles[shared.PITCH] = 89
            elif 180 <= pitch < 271:
                pm.viewangles[shared.PITCH] = 271
        shared_c.AngleVectors(pm.viewangles, self.forward, self.right, self.up)

    def _demo_view_height(self) -> None:
        pm = self.pm
        if pm.s.pm_type == PM_GIB:
            pm.viewheight = 8
        else:
            pm.viewheight = -2 if pm.s.pm_flags & shared.PMF_DUCKED else 22

    def _demo_water_level(self) -> None:
        pm = self.pm
        point = _vec3()
        point[0] = self.origin[0]
        point[1] = self.origin[1]
        point[2] = self.origin[2] + pm.viewheight
        pm.waterlevel = 0
        pm.watertype = 0
        cont = pm.pointcontents(point)
        if cont & shared.MASK_WATER:
            pm.waterlevel = 3
            pm.watertype = cont

    def _update_underwater_sound(self) -> None:
        """The sound's underwater filter, as the view goes under or out."""
        from client.sound import sound  # here: the client's sound imports this module

        underwater = self.pm.waterlevel == 3
        if underwater == self.underwater:
            return
        self.underwater = underwater
        system = sound.system
        system.underwater = underwater
        if system.backend is not None:
            if underwater:
                system.backend.underwater()
            else:
                system.backend.overwater()

    def run(self, pm: Any) -> None:
        self.pm = pm
        # clear results
        pm.numtouch = 0
        shared.VectorClear(pm.viewangles)
        pm.viewheight = 0
        pm.groundentity = None
        pm.watertype = 0
        pm.waterlevel = 0
        self.clear()
        if pm.s.pm_flags is None:
            pm.s.pm_flags = 0
        if pm.s.pm_time is None:
            pm.s.pm_time = 0
        if pm.s.gravity is None:
            pm.s.gravity = 0

        # convert origin and velocity to float values
        for i in range(3):
            self.origin[i] = pm.s.origin[i] * 0.125
        for i in range(3):
            self.velocity[i] = pm.s.velocity[i] * 0.125
        # save old org in case we get stuck
        self.previous_origin[:] = pm.s.origin
        self.frametime = pm.cmd.msec * np.float32(0.001)  # float, as msec * 0.001f

        self._clamp_angles()
        pm_type = _pm_type(pm.s.pm_type)
        if pm_type == PM_SPECTATOR:
            self._fly_move(False)
            self._snap_position()
            return
        if pm_type >= PM_DEAD:
            pm.cmd.forwardmove = 0
            pm.cmd.sidemove = 0
            pm.cmd.upmove = 0
        if pm_type == PM_FREEZE:
            from client import cl_main  # here: the client imports this module

            if cl_main.cl.attract_loop:
                self._demo_view_height()
                self._demo_water_level()
                self._update_underwater_sound()
            return  # no movement at all

        # set mins, maxs, and viewheight
        self._check_duck()
        if pm.snapinitial:
            self._initial_snap_position()
        # set groundentity, watertype, and waterlevel
        self._categorize_position()
        if pm_type == PM_DEAD:
            self._dead_move()
        self._check_special_movement()

        # drop timing counter
        if pm.s.pm_time:
            msec = pm.cmd.msec >> 3
            if not msec:
                msec = 1
            if msec >= pm.s.pm_time:
                pm.s.pm_flags &= ~PMF_TIMERS
                pm.s.pm_time = 0
            else:
                pm.s.pm_time -= msec

        if pm.s.pm_flags & shared.PMF_TIME_TELEPORT:
            pass  # teleport pause stays exactly in place
        elif pm.s.pm_flags & shared.PMF_TIME_WATERJUMP:
            # waterjump has no control, but falls
            self.velocity[2] -= pm.s.gravity * self.frametime
            if self.velocity[2] < 0:
                # cancel as soon as we are falling down again
                pm.s.pm_flags &= ~PMF_TIMERS
                pm.s.pm_time = 0
            self._step_slide_move()
        else:
            self._check_jump()
            self._friction()
            if pm.waterlevel >= 2:
                self._water_move()
            else:
                angles = _vec3()
                angles[:] = pm.viewangles
                if angles[shared.PITCH] > 180:
                    angles[shared.PITCH] -= 360
                angles[shared.PITCH] /= 3
                shared_c.AngleVectors(angles, self.forward, self.right, self.up)
                self._air_move()

        # set groundentity, watertype, and waterlevel for final spot
        self._categorize_position()
        self._update_underwater_sound()
        self._snap_position()


# The process's move state: the client and the server take turns with it,
# as the C's static pml.
_move = _Move()


def pmove(pm: Any) -> None:
    """A move command's movement of pm (the server's, or the client's
    prediction)."""
    _move.run(pm)


def get_player_speed() -> tuple[float, float]:
    """The last move's speed, and its horizontal speed (the speedometer)."""
    velocity = _move.velocity
    speedxy = math.sqrt(velocity[0] * velocity[0] + velocity[1] * velocity[1])
    return shared_c.VectorLength(velocity), speedxy
