"""What gl1 and gl3 do alike for alias models (Yamagi's gl1_mesh.c and
gl3_mesh.c): culling against the view, the light on the model, its skin,
and the vertices between two frames. The drawing is each renderer's own.

The arithmetic is the C's, in float32 (the vertices and vectors are), in
its order.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
import os
import re
from typing import Any

import numpy as np

from client import ref
from common import clientserver, sizebuf
from common.header import shared
from common.shared import shared as shared_c
from q2data import md2 as q2md2

SHADEDOT_QUANT = 16  # the yaws the dot products are worked out for

SHELLS = (shared.RF_SHELL_RED | shared.RF_SHELL_GREEN | shared.RF_SHELL_BLUE
          | shared.RF_SHELL_DOUBLE | shared.RF_SHELL_HALF_DAM)
COLOR_SHELLS = shared.RF_SHELL_RED | shared.RF_SHELL_GREEN | shared.RF_SHELL_BLUE


def _load_normal_dots() -> np.ndarray:
    """Each vertex normal's dot product with the light, for each yaw
    (anormtab.h, the C's r_avertexnormal_dots)."""
    path = os.path.join(os.path.dirname(__file__), "gl1", "anormtab.h")
    with open(path) as f:
        text = f.read()
    text = text[text.index("{"):]  # after the licence
    values = [float(x) for x in re.findall(r"\d+\.\d+", text)]
    return np.array(values, dtype=np.float32).reshape((SHADEDOT_QUANT, 256))


VERTEX_NORMAL_DOTS = _load_normal_dots()

# the bounding box's corners: corner i takes the mins on axis j when i & (1 << j)
BOX_CORNER_MINS = ((np.arange(8)[:, None] >> np.arange(3)) & 1).astype(bool)


def shade_dots(entity: Any) -> np.ndarray:
    """The normals' light for the entity's yaw."""
    return VERTEX_NORMAL_DOTS[int(entity.angles[1] * (SHADEDOT_QUANT / 360.0))
                              & (SHADEDOT_QUANT - 1)]


def cull_alias_model(model: Any, entity: Any, frustum: Any) -> tuple[bool, np.ndarray]:
    """Whether the model's box (both frames') is wholly outside a plane of
    the view's frustum, and the box's corners in the world. A bad frame is
    taken as 0."""
    header = model.extra_data
    if not 0 <= entity.frame < header.num_frames:
        clientserver.dprintf(f"R_CullAliasModel {model.name}: no such frame {entity.frame}\n")
        entity.frame = 0
    if not 0 <= entity.oldframe < header.num_frames:
        clientserver.dprintf(
            f"R_CullAliasModel {model.name}: no such oldframe {entity.oldframe}\n")
        entity.oldframe = 0
    frame = header.frames[entity.frame]
    oldframe = header.frames[entity.oldframe]

    mins = np.zeros(3, dtype=np.float32)
    maxs = np.zeros(3, dtype=np.float32)
    for i in range(3):
        this_min = frame.translate[i]
        this_max = this_min + frame.scale[i] * 255
        if frame is oldframe:
            mins[i], maxs[i] = this_min, this_max
            continue
        old_min = oldframe.translate[i]
        old_max = old_min + oldframe.scale[i] * 255
        mins[i] = this_min if this_min < old_min else old_min
        maxs[i] = this_max if this_max > old_max else old_max

    # the box's corners, turned with the entity (its yaw backwards, as the C)
    box = np.where(BOX_CORNER_MINS, mins, maxs).astype(np.float32)
    angles = np.array(entity.angles, dtype=np.float32)
    angles[shared.YAW] = -angles[shared.YAW]
    vectors = np.zeros((3, 3), dtype=np.float32)
    shared_c.AngleVectors(angles, vectors[0], vectors[1], vectors[2])
    box = box @ np.array((vectors[0], -vectors[1], vectors[2])).T + entity.origin

    # culled when all eight corners are behind the same plane
    planes = frustum[0:4]
    dots = box @ np.array([plane.normal for plane in planes]).T
    behind = (dots - np.array([plane.dist for plane in planes], dtype=np.float32)) < 0
    return bool(behind.all(axis=0).any()), box


def check_frames(entity: Any, model: Any) -> None:
    """Bad frames are taken as 0, both."""
    num_frames = model.extra_data.num_frames
    if not 0 <= entity.frame < num_frames:
        clientserver.dprintf(f"R_DrawAliasModel {model.name}: no such frame {entity.frame}\n")
        entity.frame = entity.oldframe = 0
    if not 0 <= entity.oldframe < num_frames:
        clientserver.dprintf(
            f"R_DrawAliasModel {model.name}: no such oldframe {entity.oldframe}\n")
        entity.frame = entity.oldframe = 0


def select_skin(entity: Any, model: Any, notexture: Any) -> Any:
    """The entity's own skin (a player's), else the model's skinnum (the first
    for a bad one), else notexture."""
    if entity.skin:
        return entity.skin
    if entity.skinnum >= q2md2.MAX_SKINS:
        skin = model.skins[0]
    else:
        skin = model.skins[entity.skinnum] or model.skins[0]
    return skin or notexture


def shade_light(entity: Any, light_point: Any, refdef: Any, light_level: Any,
                overbright: float) -> np.ndarray:
    """The model's light: its shell's colour, full, or the world's at its
    origin (the view's weapon sets r_lightlevel from it, for the server);
    raised to minlight, pulsing when it glows, times overbright (gl1's, 0 for
    none), and red in IR goggles."""
    flags = entity.flags
    light = np.zeros(3, dtype=np.float32)
    if flags & SHELLS:
        if flags & shared.RF_SHELL_HALF_DAM:
            light[:] = (0.56, 0.59, 0.45)
        if flags & shared.RF_SHELL_DOUBLE:
            light[0] = 0.9
            light[1] = 0.7
        if flags & shared.RF_SHELL_RED:
            light[0] = 1.0
        if flags & shared.RF_SHELL_GREEN:
            light[1] = 1.0
        if flags & shared.RF_SHELL_BLUE:
            light[2] = 1.0
    elif flags & shared.RF_FULLBRIGHT:
        light[:] = 1.0
    else:
        light[:] = light_point(entity, entity.origin)
        if flags & shared.RF_WEAPONMODEL:
            # the brightest, as the software renderer's mono value
            if light[0] > light[1]:
                brightest = light[0] if light[0] > light[2] else light[2]
            else:
                brightest = light[1] if light[1] > light[2] else light[2]
            light_level.value = 150 * brightest

    if flags & shared.RF_MINLIGHT and not any(light[i] > 0.1 for i in range(3)):
        light[:] = 0.1
    if flags & shared.RF_GLOW:
        # bonus items pulse with time
        scale = 0.1 * math.sin(refdef.time * 7)
        for i in range(3):
            least = light[i] * 0.8
            light[i] += scale
            if light[i] < least:
                light[i] = least
    if overbright:
        # else models look dimmer than the walls
        for i in range(3):
            light[i] *= overbright
    if refdef.rdflags & shared.RDF_IRGOGGLES and flags & shared.RF_IR_VISIBLE:
        light[:] = (1.0, 0.0, 0.0)
    return light


def shade_vector(entity: Any) -> np.ndarray:
    """Where the shadow falls: away from the entity's yaw, and down."""
    an = entity.angles[1] / 180 * math.pi
    vector = np.zeros(3, dtype=np.float32)
    vector[0] = math.cos(-an)
    vector[1] = math.sin(-an)
    vector[2] = 1
    shared_c.VectorNormalize(vector)
    return vector


def frame_lerp(entity: Any, frame: Any, oldframe: Any,
               backlerp: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(move, front, back): a vertex between the frames is move + its old
    position * back + its new * front (move: the way back to the old frame's
    origin, times backlerp)."""
    frontlerp = 1.0 - backlerp
    delta = np.zeros(3, dtype=np.float32)
    shared.VectorSubtract(entity.oldorigin, entity.origin, delta)
    vectors = np.zeros((3, 3), dtype=np.float32)
    shared_c.AngleVectors(entity.angles, vectors[0], vectors[1], vectors[2])
    move = np.zeros(3, dtype=np.float32)
    move[0] = shared.DotProduct(delta, vectors[0])  # forward
    move[1] = -shared.DotProduct(delta, vectors[1])  # left
    move[2] = shared.DotProduct(delta, vectors[2])  # up
    shared.VectorAdd(move, oldframe.translate, move)
    front = np.zeros(3, dtype=np.float32)
    back = np.zeros(3, dtype=np.float32)
    for i in range(3):
        move[i] = backlerp * move[i] + frontlerp * frame.translate[i]
        front[i] = frontlerp * frame.scale[i]
        back[i] = backlerp * oldframe.scale[i]
    return move, front, back


def lerp_vertices(shell: bool, count: int, frame: Any, oldframe: Any, out: np.ndarray,
                  move: np.ndarray, front: np.ndarray, back: np.ndarray) -> None:
    """The vertices between the frames into out (rows of xyz and one more);
    a shell pushes them out along their normals."""
    v, ov = frame.verts, oldframe.verts
    positions = move + ov[:count, :3] * back + v[:count, :3] * front
    if shell:
        positions = positions + sizebuf.VERTEX_NORMALS[v[:count, 3]] * ref.POWERSUIT_SCALE
    out[:count, :3] = positions
