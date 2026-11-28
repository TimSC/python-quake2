"""The spectators' chase camera (Yamagi's g_chase.c): a spectator can follow
another player, from behind and above them, and step through the players.

None of these is saved: a spectator's chase target isn't in the save games.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import Any

import numpy as np

from common.header import shared
from common.header.shared import ANGLE2SHORT, PITCH, ROLL, YAW
from common.shared import shared as shared_c
from common.shared.shared import TO_SHORT, vec3_origin
from game import g_main

MAX_PITCH = 56  # looking further down would put the camera under the floor
BEHIND = 30
ABOVE_FEET = 20
JUMP_LIFT = 16  # the jump animation lifts the player
FLOOR_PAD = 6
DEAD_VIEW = (-15, 40)  # pitch and roll, looking at a dead target's killer


def _trace(start: Any, end: Any, target: Any) -> Any:
    return g_main.gi.trace(start, vec3_origin, vec3_origin, end, target, shared.MASK_SOLID)


def update_chase_cam(ent: Any) -> None:
    """Put a spectator's view behind its chase target, or stop chasing when
    there's no one left."""
    if not ent:
        return
    client = ent.client
    target = client.chase_target
    if not target.inuse or target.client.resp.spectator:
        chase_next(ent)
        if client.chase_target is target:
            client.chase_target = None
            client.ps.pmove.pm_flags &= ~shared.PMF_NO_PREDICTION
            return
    target = client.chase_target

    eye = np.array(target.s.origin, dtype=np.float32)
    eye[2] += target.viewheight
    angles = np.array(target.client.v_angle, dtype=np.float32)
    if angles[PITCH] > MAX_PITCH:
        angles[PITCH] = MAX_PITCH
    forward = np.zeros(3, dtype=np.float32)
    shared_c.AngleVectors(angles, forward, None, None)
    shared_c.VectorNormalize(forward)
    camera = np.zeros(3, dtype=np.float32)
    shared_c.VectorMA(eye, -BEHIND, forward, camera)
    if camera[2] < target.s.origin[2] + ABOVE_FEET:
        camera[2] = target.s.origin[2] + ABOVE_FEET
    if not target.groundentity:
        camera[2] += JUMP_LIFT

    goal = np.array(_trace(eye, camera, target).endpos, dtype=np.float32)
    shared_c.VectorMA(goal, 2, forward, goal)
    # pad for floors and ceilings
    for side in (1, -1):
        camera[:] = goal
        camera[2] += side * FLOOR_PAD
        trace = _trace(goal, camera, target)
        if trace.fraction < 1:
            goal[:] = trace.endpos
            goal[2] -= side * FLOOR_PAD

    pmove = client.ps.pmove
    pm_type = shared.pmtype_t.PM_DEAD if target.deadflag else shared.pmtype_t.PM_FREEZE
    pmove.pm_type = pm_type.value
    ent.s.origin[:] = goal
    for i in range(3):
        pmove.delta_angles[i] = TO_SHORT(
            ANGLE2SHORT(target.client.v_angle[i] - client.resp.cmd_angles[i]))

    if target.deadflag:
        client.ps.viewangles[PITCH], client.ps.viewangles[ROLL] = DEAD_VIEW
        client.ps.viewangles[YAW] = target.client.killer_yaw
    else:
        client.ps.viewangles[:] = target.client.v_angle
        client.v_angle[:] = target.client.v_angle

    ent.viewheight = 0
    pmove.pm_flags |= shared.PMF_NO_PREDICTION
    g_main.gi.linkentity(ent)


def _chase_step(ent: Any, step: int) -> None:
    """Chase the next player who isn't a spectator, one way round; the same
    one if there's no other."""
    if not ent or not ent.client.chase_target:
        return
    maxclients = int(g_main.maxclients.value)
    current = ent.client.chase_target
    i = g_main.g_edicts.index(current)
    while True:
        i = (i - 1 + step) % maxclients + 1
        other = g_main.g_edicts[i]
        if other.inuse and (not other.client.resp.spectator or other is current):
            break
    ent.client.chase_target = other
    ent.client.update_chase = True


def chase_next(ent: Any) -> None:
    _chase_step(ent, 1)


def chase_prev(ent: Any) -> None:
    _chase_step(ent, -1)


def get_chase_target(ent: Any) -> None:
    """Start chasing the first player who isn't a spectator."""
    if not ent:
        return
    for other in g_main.g_edicts[1:int(g_main.maxclients.value) + 1]:
        if other.inuse and not other.client.resp.spectator:
            ent.client.chase_target = other
            ent.client.update_chase = True
            update_chase_cam(ent)
            return
    g_main.gi.centerprintf(ent, "No other players to chase.")
