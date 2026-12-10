"""The player movement over a flat floor at z = 0 (tests/harness checks it
against the C on a real map)."""

import numpy as np
import pytest

from quake2.shared import vectors
from tests.unit.shared_engine import engine
from quake2.shared.collision import CollisionSurface, Trace
from quake2.shared.movement import PMF_DUCKED, PMF_JUMP_HELD, PMF_ON_GROUND, PMF_TIME_TELEPORT, PmType, Pmove, UserCmd

GROUND = object()


def floor_trace(start, mins, maxs, end):
    """A solid floor: the box can't go below z = -mins[2]."""
    trace = Trace()
    lowest = -mins[2]
    trace.endpos[:] = end
    if end[2] < lowest:
        span = start[2] - end[2]
        trace.fraction = np.float32((start[2] - lowest) / span) if span else 0.0
        trace.endpos[:] = start + (np.asarray(end) - start) * trace.fraction
        trace.endpos[2] = lowest
        trace.plane.normal[:] = (0, 0, 1)
        trace.ent = GROUND
        trace.surface = CollisionSurface()
    return trace


def mover(origin=(0, 0, 24), velocity=(0, 0, 0), **cmd):
    pm = Pmove()
    pm.trace = floor_trace
    pm.pointcontents = lambda point: 0
    pm.s.origin[:] = [int(v * 8) for v in origin]
    pm.s.velocity[:] = [int(v * 8) for v in velocity]
    pm.s.gravity = 800
    pm.cmd = UserCmd()
    pm.cmd.msec = 25
    for name, value in cmd.items():
        setattr(pm.cmd, name, value)
    return pm


def run(pm, frames):
    for _ in range(frames):
        engine.movement.run(pm)
    return pm


def test_standing_still():
    pm = run(mover(), 4)
    assert list(pm.s.origin) == [0, 0, 24 * 8] and not pm.s.velocity.any()
    assert pm.groundentity is GROUND and pm.s.pm_flags & PMF_ON_GROUND
    assert pm.viewheight == 22 and list(pm.maxs) == [16, 16, 32]


def test_walking_forward_reaches_full_speed():
    pm = run(mover(forwardmove=400), 40)
    speed, speedxy = engine.movement.player_speed()
    assert speedxy == pytest.approx(300, abs=1) and pm.s.origin[0] > 0
    assert pm.s.origin[2] == 24 * 8


def test_a_jump():
    pm = run(mover(upmove=200), 1)
    assert pm.s.velocity[2] > 0 and pm.groundentity is None
    assert pm.s.pm_flags & PMF_JUMP_HELD
    # held: no second jump until released
    run(pm, 60)
    assert pm.s.pm_flags & PMF_JUMP_HELD


def test_ducking():
    pm = run(mover(upmove=-200), 2)  # ducks once on the ground
    assert pm.s.pm_flags & PMF_DUCKED and pm.viewheight == -2 and pm.maxs[2] == 4
    pm.cmd.upmove = 0
    run(pm, 1)
    assert not pm.s.pm_flags & PMF_DUCKED


def test_a_spectator_flies_through_the_floor():
    pm = mover(forwardmove=400)
    pm.s.pm_type = PmType.SPECTATOR
    pm.cmd.angles = [vectors.angle_to_short(45), 0, 0]  # looking down
    run(pm, 20)
    assert pm.s.origin[2] < 0


def test_the_teleport_pause():
    pm = mover(forwardmove=400)
    pm.s.pm_flags = PMF_TIME_TELEPORT
    pm.s.pm_time = 20
    run(pm, 1)
    assert pm.s.origin[0] == 0 and pm.s.pm_time == 20 - (25 >> 3)


def test_air_acceleration_is_the_servers():
    pm = mover(origin=(0, 0, 500), sidemove=400)
    engine.movement.airaccelerate = 0
    try:
        run(pm, 2)
        # without it, a little control in the air; with it, up to 30 at once
        assert abs(pm.s.velocity[1]) == 15 * 8
        engine.movement.airaccelerate = 10
        pm = run(mover(origin=(0, 0, 500), sidemove=400), 2)
        assert abs(pm.s.velocity[1]) == 30 * 8
    finally:
        engine.movement.airaccelerate = 0


def test_falling_out_of_the_map_wraps_around() -> None:
    # Quake II stores the origin in shorts of 1/8 units: falling past
    # -4096 wraps to the top of the world instead of failing
    void = Trace()
    pm = mover(origin=(0, 0, -4095), velocity=(0, 0, -1000))
    pm.trace = lambda start, mins, maxs, end: (
        setattr(void, "endpos", np.array(end, dtype=np.float32)) or void)
    run(pm, 1)
    assert pm.s.origin[2] > 4000 * 8


def test_as_short_truncates_and_wraps_like_a_c_short() -> None:
    from quake2.engine.player_movement import as_short

    assert [as_short(v) for v in (-1.9, 32767.5, 32768, -32769, 65536 + 5)] == [
        -1, 32767, -32768, 32767, 5]
