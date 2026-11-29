"""Client-side movement prediction (Yamagi's cl_prediction.c).

The client runs the player's movement itself (``predict_movement``), from
the last player state the server sent and the commands it hasn't
acknowledged yet, so the view moves at once instead of a round trip
later. When the server's answer arrives, ``check_prediction_error`` keeps
the difference, which the view then smooths away.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import copy
from collections.abc import Iterator

import numpy as np

from client import cl_main
from client.header import client as client_h
from common import clientserver, collision, pmove
from common.header import shared
from common.shared import shared as shared_c

# an entity's `solid` value for a brush model; others encode a bounding box
SOLID_BMODEL = 31
# a prediction this far off (80 units, in 1/8 units) is a teleport, not an error
TELEPORT_DISTANCE = 640
# the step heights (in 1/8 units) smoothed when walking up or down stairs
STAIR_STEPS = ((62, 66), (94, 98), (126, 130))


def entity_bbox(solid: int) -> tuple[np.ndarray, np.ndarray]:
    """The bounding box the server packed into an entity's ``solid``.

    Bits 0-4 are the half width, 5-9 the depth below the origin, and 10-15
    the height above it plus 32, all in units of 8.
    """
    x = 8 * (solid & 31)
    zd = 8 * ((solid >> 5) & 31)
    zu = 8 * ((solid >> 10) & 63) - 32
    mins = np.array((-x, -x, -zd), dtype=np.float32)
    maxs = np.array((x, x, zu), dtype=np.float32)
    return mins, maxs


def prediction_error(server_origin: np.ndarray, predicted_origin: np.ndarray) -> np.ndarray:
    """How far the server's origin is from the predicted one, in 1/8 units."""
    return server_origin.astype(np.int32) - predicted_origin.astype(np.int32)


def is_stair_step(step: int) -> bool:
    """Whether a change in height (in 1/8 units) is a stair, to smooth the view over."""
    return any(low < step < high for low, high in STAIR_STEPS)


def check_prediction_error() -> None:
    """Keeps how far the last acknowledged prediction was from the server's origin."""
    cl = cl_main.cl
    pmove_state = cl.frame.player_state.pmove
    if not cl_main.client.cvars.predict.value or pmove_state.pm_flags & shared.PMF_NO_PREDICTION:
        return

    # the last command we sent that the server has processed
    frame = cl_main.cls.netchan.incoming_acknowledged & (client_h.CMD_BACKUP - 1)
    delta = prediction_error(pmove_state.origin, cl.predicted_origins[frame])

    if np.abs(delta).sum() > TELEPORT_DISTANCE:
        cl.prediction_error[:] = 0
        return

    if cl_main.client.cvars.showmiss.value and delta.any():
        clientserver.printf("prediction miss on %i: %i\n", cl.frame.server_frame,
                                int(delta.sum()))
    cl.predicted_origins[frame][:] = pmove_state.origin
    # kept for interpolating the error away
    cl.prediction_error[:] = delta * 0.125


def _frame_entities() -> Iterator[shared.entity_state_t]:
    """The entities in the current frame."""
    frame = cl_main.cl.frame
    entities = cl_main.client.parse_entities
    mask = client_h.MAX_PARSE_ENTITIES - 1
    for i in range(frame.num_entities):
        yield entities[(frame.parse_entities + i) & mask]


def _clip_to_entities(start: np.ndarray, mins: np.ndarray, maxs: np.ndarray,
                      end: np.ndarray, tr: shared.trace_t) -> shared.trace_t:
    """Clips a world trace against the solid entities of the frame, but the player."""
    player = cl_main.cl.player_number + 1
    for ent in _frame_entities():
        if not ent.solid or ent.number == player:
            continue
        if ent.solid == SOLID_BMODEL:
            cmodel = cl_main.cl.model_clip[ent.modelindex]
            if not cmodel:
                continue
            headnode = cmodel.headnode
            angles = ent.angles
        else:
            headnode = collision.world.headnode_for_box(*entity_bbox(ent.solid))
            angles = shared_c.vec3_origin  # boxes don't rotate

        if tr.allsolid:
            return tr

        hit = collision.world.transformed_box_trace(start, end, mins, maxs, headnode,
                                               shared.MASK_PLAYERSOLID, ent.origin, angles)
        if hit.allsolid or hit.startsolid or hit.fraction < tr.fraction:
            # the entity's state stands in for the server's edict
            hit.ent = ent
            # once the trace started in something solid it stays so
            hit.startsolid = hit.startsolid or tr.startsolid
            tr = hit
    return tr


def trace(start: np.ndarray, mins: np.ndarray, maxs: np.ndarray,
          end: np.ndarray) -> shared.trace_t:
    """Traces a box through the world and the frame's solid entities, as the player moves."""
    tr = collision.world.box_trace(start, end, mins, maxs, 0, shared.MASK_PLAYERSOLID)
    if tr.fraction < 1.0:
        # the world; pmove only checks that something was hit
        tr.ent = 1
    return _clip_to_entities(start, mins, maxs, end, tr)


def point_contents(point: np.ndarray) -> int:
    """The contents at a point, in the world and in the frame's brush models."""
    contents = collision.world.point_contents(point, 0)
    for ent in _frame_entities():
        if ent.solid != SOLID_BMODEL:
            continue
        cmodel = cl_main.cl.model_clip[ent.modelindex]
        if cmodel:
            contents |= collision.world.transformed_point_contents(point, cmodel.headnode,
                                                              ent.origin, ent.angles)
    return contents


def predict_movement() -> None:
    """Sets ``cl.predicted_origin`` and ``cl.predicted_angles``."""
    cl = cl_main.cl
    cls = cl_main.cls
    if cls.state != client_h.ConnectionState.ACTIVE or cl_main.client.cvars.paused.value:
        return

    server_state = cl.frame.player_state.pmove
    if not cl_main.client.cvars.predict.value or server_state.pm_flags & shared.PMF_NO_PREDICTION:
        # just the angles
        for i in range(3):
            cl.predicted_angles[i] = (cl.viewangles[i]
                                      + shared.SHORT2ANGLE(server_state.delta_angles[i]))
        return

    ack = cls.netchan.incoming_acknowledged
    current = cls.netchan.outgoing_sequence
    # too far out of date: freeze
    if current - ack >= client_h.CMD_BACKUP:
        if cl_main.client.cvars.showmiss.value:
            clientserver.printf("exceeded CMD_BACKUP\n")
        return

    pm = shared.pmove_t()
    pm.trace = trace
    pm.pointcontents = point_contents
    pmove.airaccelerate = shared_c.atof(cl.configstrings[shared.CS_AIRACCEL])
    pm.s = copy.deepcopy(server_state)

    # run the commands the server hasn't acknowledged
    for sequence in range(ack + 1, current + 1):
        frame = sequence & (client_h.CMD_BACKUP - 1)
        cmd = cl.cmds[frame]
        if not cmd.msec:
            continue
        pm.cmd = copy.deepcopy(cmd)
        pmove.pmove(pm)
        # kept for check_prediction_error
        cl.predicted_origins[frame][:] = pm.s.origin

    # smooth the view up and down stairs
    step = int(pm.s.origin[2]) - int(cl.predicted_origin[2] * 8)
    if is_stair_step(step) and pm.s.velocity.any() and pm.s.pm_flags & shared.PMF_ON_GROUND:
        cl.predicted_step = step * 0.125
        cl.predicted_step_time = cls.realtime - int(cls.net_frame_time * 500)

    # the results, for rendering
    cl.predicted_origin[:] = pm.s.origin * 0.125
    cl.predicted_angles[:] = pm.viewangles
