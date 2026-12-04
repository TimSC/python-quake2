"""The lighting both renderers do the same way (Yamagi's gl1_light.c and
gl3_light.c): the light at a point, for models (a ray down to the world's
lightmaps, plus the dynamic lights), and which surfaces a dynamic light
reaches.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import Any

import numpy as np

from client.refresh import ref_shared
from common.header import shared
from common.shared import shared as shared_c
from q2data import bsp as q2bsp

_NO_LIGHTMAP = ref_shared.SURF_DRAWTURB | ref_shared.SURF_DRAWSKY


def mark_surface_lights(surfaces: list[Any], light: Any, bit: int, node: Any, frame: int,
                        reset_all: bool) -> None:
    """Gives bit to the node's surfaces that face the light. A surface's bits
    are cleared first in a new frame: gl1 clears only those facing the light,
    gl3 (reset_all) every surface of the node, as their C does."""
    for surface in surfaces[node.first_surface:node.first_surface + node.num_surfaces]:
        if reset_all and surface.dlight_frame != frame:
            surface.dlight_bits = 0
            surface.dlight_frame = frame
        dist = shared.DotProduct(light.origin, surface.plane.normal) - surface.plane.dist
        side = 0 if dist >= 0 else ref_shared.SURF_PLANEBACK
        if surface.flags & ref_shared.SURF_PLANEBACK != side:
            continue
        if not reset_all and surface.dlight_frame != frame:
            surface.dlight_bits = 0
            surface.dlight_frame = frame
        surface.dlight_bits |= bit


class PointLighting:
    """The light at a point: its colour from the lightmaps, and where the
    ray down from the point met the world (the models' shadows use it)."""

    def __init__(self) -> None:
        self.color = np.zeros(3, dtype=np.float32)  # the C's pointcolor
        self.spot = np.zeros(3, dtype=np.float32)  # the C's lightspot
        self.plane: Any = None  # the C's lightplane

    def trace(self, surfaces: list[Any], node: Any, start: Any, end: Any, light_styles: Any,
              modulate: float) -> int:
        """Down the BSP from start to end: 1 if a lit surface was hit (its
        light in color), 0 if a surface without light data, -1 if none.

        start, end and the midpoints are Python floats, as numpy's scalar
        arithmetic is slow here (this runs for each model). The sums are in
        doubles rather than the C's floats, so now and then (about one model
        in 500 in the demos) the texel picked is the neighbour of the C's."""
        if node.contents != ref_shared.CONTENTS_NODE:
            return -1
        if type(start) is np.ndarray:
            start = start.tolist()
        if type(end) is np.ndarray:
            end = end.tolist()

        plane = node.plane
        normal = plane.normal.tolist()
        front = shared.DotProduct(start, normal) - plane.dist
        back = shared.DotProduct(end, normal) - plane.dist
        side = int(front < 0)
        if int(back < 0) == side:
            return self.trace(surfaces, node.children[side], start, end, light_styles, modulate)

        frac = front / (front - back)
        mid = [start[i] + (end[i] - start[i]) * frac for i in range(3)]

        hit = self.trace(surfaces, node.children[side], start, mid, light_styles, modulate)
        if hit >= 0:
            return hit

        # the ray crosses the node's plane at mid: a surface there?
        self.spot[:] = mid
        self.plane = plane
        for surface in surfaces[node.first_surface:node.first_surface + node.num_surfaces]:
            if surface.flags & _NO_LIGHTMAP:
                continue
            vecs = surface.texinfo.vecs
            s = int(shared.DotProduct(mid, vecs[0]) + vecs[0][3])  # truncated, as the C's
            t = int(shared.DotProduct(mid, vecs[1]) + vecs[1][3])
            mins, extents = surface.texture_mins, surface.extents
            if s < mins[0] or t < mins[1]:
                continue
            ds, dt = s - mins[0], t - mins[1]
            if ds > extents[0] or dt > extents[1]:
                continue
            if surface.samples is None:
                return 0

            samples = surface.samples
            width = (extents[0] >> 4) + 1
            map_size = 3 * width * ((extents[1] >> 4) + 1)
            at = 3 * ((dt >> 4) * width + (ds >> 4))
            color = self.color
            color[:] = 0
            for style in surface.styles[:q2bsp.MAX_LIGHTMAPS]:
                if style == 255:
                    break
                rgb = light_styles[style].rgb
                for j in range(3):
                    scale = rgb[j] * modulate
                    color[j] += samples[at + j] * scale * (1.0 / 255)
                at += map_size
            return 1

        return self.trace(surfaces, node.children[1 - side], mid, end, light_styles, modulate)

    def light_point(self, world: Any, entity: Any, point: Any, refdef: Any,
                    modulate: float) -> np.ndarray:
        """The light on an entity at point: the world's below it, the dynamic
        lights' near the entity, times modulate (full light without light data)."""
        color = np.zeros(3, dtype=np.float32)
        if world.light_data is None or not entity:
            color[:] = 1.0
            return color

        end = np.array([point[0], point[1], point[2] - 2048], dtype=np.float32)
        if self.trace(world.surfaces, world.nodes[0], point, end, refdef.lightstyles,
                      modulate) != -1:
            shared.VectorCopy(self.color, color)

        dist = np.zeros(3, dtype=np.float32)
        for light in dynamic_lights(refdef):
            shared.VectorSubtract(entity.origin, light.origin, dist)
            add = light.intensity - shared_c.VectorLength(dist)
            add *= 1.0 / 256.0
            if add > 0:
                shared_c.VectorMA(color, add, light.color, color)
        shared_c.VectorScale(color, modulate, color)
        return color


def dynamic_lights(refdef: Any) -> list[Any]:
    """The scene's dynamic lights (the menus' model view has none: None)."""
    return refdef.dlights[:refdef.num_dlights] if refdef.num_dlights else []
