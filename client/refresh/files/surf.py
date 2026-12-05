"""The surface helpers both renderers use (Yamagi's files/surf.c): texture
animation, area visibility, marking the dynamic lights, the view frustum and
culling against it."""

from collections.abc import Callable, Sequence
from typing import Any

import numpy as np

from client.refresh import ref_shared
from common import mathlib
from q2data import bsp as q2bsp

# what mathlib.box_on_plane_side returns: a bit for each side the box is on
BOX_FRONT = 1
BOX_BACK = 2


def texture_animation(entity: Any, texinfo: Any) -> Any:
    """The image of an animated texture for the entity's frame."""
    if not texinfo.next or not entity:
        return texinfo.image
    for _ in range(entity.frame % texinfo.num_frames):
        texinfo = texinfo.next
    return texinfo.image


def area_visible(areabits: bytes | None, leaf: Any) -> bool:
    """Whether the leaf's area is connected to the view's (doors)."""
    if not areabits:
        return True
    area = leaf.area
    return bool(areabits[area >> 3] & (1 << (area & 7)))


MarkSurfaceLights = Callable[[Any, int, Any, int], None]


def mark_lights(light: Any, bit: int, node: Any, frame: int,
                mark_surface_lights: MarkSurfaceLights) -> None:
    """Gives `bit` (1 << the light's number) to the surfaces the light reaches."""
    while node.contents == ref_shared.CONTENTS_NODE:
        plane = node.plane
        dist = mathlib.dot_product(light.origin, plane.normal) - plane.dist
        intensity = light.intensity
        if dist > intensity - ref_shared.DLIGHT_CUTOFF:
            node = node.children[0]
        elif dist < -intensity + ref_shared.DLIGHT_CUTOFF:
            node = node.children[1]
        else:
            mark_surface_lights(light, bit, node, frame)
            mark_lights(light, bit, node.children[0], frame, mark_surface_lights)
            node = node.children[1]


def cull_box(mins: Sequence[float], maxs: Sequence[float], frustum: Sequence[Any]) -> bool:
    """Whether the box is wholly outside the view's frustum.

    The frustum's planes are never axial (set_frustum), so the C's
    BOX_ON_PLANE_SIDE always goes to mathlib.box_on_plane_side.
    """
    for plane in frustum[:4]:
        if mathlib.box_on_plane_side(mins, maxs, plane) == BOX_BACK:
            return True
    return False


def set_frustum(vup: Any, vpn: Any, vright: Any, origin: Any, fov_x: float, fov_y: float,
                frustum: Sequence[Any]) -> None:
    """The view's four side planes, the forward vector turned by half the fov."""
    mathlib.rotate_point_around_vector(frustum[0].normal, vup, vpn, -(90 - fov_x / 2))  # right
    mathlib.rotate_point_around_vector(frustum[1].normal, vup, vpn, 90 - fov_x / 2)  # left
    mathlib.rotate_point_around_vector(frustum[2].normal, vright, vpn, 90 - fov_y / 2)  # up
    mathlib.rotate_point_around_vector(frustum[3].normal, vright, vpn, -(90 - fov_y / 2))  # down
    for plane in frustum[:4]:
        plane.type = q2bsp.PlaneType.ANY_Z
        plane.dist = mathlib.dot_product(origin, plane.normal)
        plane.signbits = sum(1 << j for j in range(3) if plane.normal[j] < 0)
        # box_on_plane_side reads the normal as a list: once a frame, not a call
        plane.normal_l = plane.normal.tolist()


def polygon_vertices(brush: Any, surface: Any, block_width: int,
                     block_height: int) -> list[tuple[Any, Any, Any, Any, Any]]:
    """The surface's corners as (position, s, t, lightmap s, lightmap t): the
    texture's coordinates over its size, and the lightmap's at the texel's
    centre in a block_width x block_height block. The arithmetic is the C's,
    in float32 (the positions and texture vectors are)."""
    texinfo = surface.texinfo
    vecs = texinfo.vecs
    out = []
    for i in range(surface.num_edges):
        edge_number = brush.surfedges[surface.first_edge + i]
        if edge_number > 0:
            position = brush.vertexes[brush.edges[edge_number].v[0]].position
        else:
            position = brush.vertexes[brush.edges[-edge_number].v[1]].position
        s = mathlib.dot_product(position, vecs[0]) + vecs[0][3]
        t = mathlib.dot_product(position, vecs[1]) + vecs[1][3]
        lightmap_s = (s - surface.texture_mins[0] + surface.light_s * 16 + 8) / (block_width * 16)
        lightmap_t = (t - surface.texture_mins[1] + surface.light_t * 16 + 8) / (block_height * 16)
        out.append((position, s / texinfo.image.width, t / texinfo.image.height,
                    lightmap_s, lightmap_t))
    return out


BACKFACE_EPSILON = 0.01


def brush_model_bounds(entity: Any, model: Any) -> tuple[bool, np.ndarray, np.ndarray]:
    """(rotated, mins, maxs): a turned brush model's box is its radius around
    its origin."""
    mins = np.zeros(3, dtype=np.float32)
    maxs = np.zeros(3, dtype=np.float32)
    angles = entity.angles
    rotated = bool(angles[0] or angles[1] or angles[2])
    if rotated:
        for i in range(3):
            mins[i] = entity.origin[i] - model.radius
            maxs[i] = entity.origin[i] + model.radius
    else:
        mathlib.vector_add(entity.origin, model.mins, mins)
        mathlib.vector_add(entity.origin, model.maxs, maxs)
    return rotated, mins, maxs


def view_in_model(vieworg: Any, entity: Any, rotated: bool) -> np.ndarray:
    """The view's origin in the brush model's own space."""
    origin = np.zeros(3, dtype=np.float32)
    mathlib.vector_subtract(vieworg, entity.origin, origin)
    if rotated:
        temp = origin.copy()
        forward = np.zeros(3, dtype=np.float32)
        right = np.zeros(3, dtype=np.float32)
        up = np.zeros(3, dtype=np.float32)
        mathlib.angle_vectors(entity.angles, forward, right, up)
        origin[0] = mathlib.dot_product(temp, forward)
        origin[1] = -mathlib.dot_product(temp, right)
        origin[2] = mathlib.dot_product(temp, up)
    return origin


def faces_view(surface: Any, origin: Any) -> bool:
    """Whether the surface's front is towards origin (by more than the epsilon)."""
    plane = surface.plane
    dot = mathlib.dot_product(origin, plane.normal) - plane.dist
    if surface.flags & ref_shared.SURF_PLANEBACK:
        return dot < -BACKFACE_EPSILON
    return dot > BACKFACE_EPSILON


def plane_side(origin: Any, plane: Any) -> float:
    """origin's distance from the plane (axial planes without the product)."""
    if plane.type == q2bsp.PlaneType.X:
        return origin[0] - plane.dist
    if plane.type == q2bsp.PlaneType.Y:
        return origin[1] - plane.dist
    if plane.type == q2bsp.PlaneType.Z:
        return origin[2] - plane.dist
    return mathlib.dot_product(origin, plane.normal) - plane.dist


def mark_leaves(world: Any, frame: int, cluster: int, cluster2: int,
                cluster_pvs: Callable[[int, Any], Any], everything: bool) -> None:
    """Gives frame (vis_frame) to the leaves the view's clusters see, and to
    the nodes above them; everything (no vis) to all. Two clusters (the view
    in water at a boundary) see what either does."""
    if everything or world.vis is None:
        for leaf in world.leafs[:world.num_leafs]:
            leaf.vis_frame = frame
        for node in world.nodes[:world.num_nodes]:
            node.vis_frame = frame
        return
    vis = cluster_pvs(cluster, world)
    if cluster2 != cluster:
        # the C ORs ints of the two rows; bytes give the same
        both = bytearray(q2bsp.MAX_MAP_LEAFS // 8)
        n = (world.num_leafs + 7) // 8
        both[:n] = vis[:n]
        other = cluster_pvs(cluster2, world)
        for i in range(min(((world.num_leafs + 31) // 32) * 4, len(other))):
            both[i] |= other[i]
        vis = both
    for leaf in world.leafs[:world.num_leafs]:
        leaf_cluster = leaf.cluster
        if leaf_cluster == -1 or not vis[leaf_cluster >> 3] & (1 << (leaf_cluster & 7)):
            continue
        node = leaf
        while node is not None and node.vis_frame != frame:
            node.vis_frame = frame
            node = node.parent
