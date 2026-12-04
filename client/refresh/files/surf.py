"""The surface helpers both renderers use (Yamagi's files/surf.c): texture
animation, area visibility, marking the dynamic lights, the view frustum and
culling against it."""

from collections.abc import Callable, Sequence
from typing import Any

from client.refresh import ref_shared
from common.header import shared
from common.shared import shared as shared_c
from q2data import bsp as q2bsp

# what BoxOnPlaneSide returns: a bit for each side the box is on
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
        dist = shared.DotProduct(light.origin, plane.normal) - plane.dist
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
    BOX_ON_PLANE_SIDE always goes to BoxOnPlaneSide.
    """
    for plane in frustum[:4]:
        if shared_c.BoxOnPlaneSide(mins, maxs, plane) == BOX_BACK:
            return True
    return False


def set_frustum(vup: Any, vpn: Any, vright: Any, origin: Any, fov_x: float, fov_y: float,
                frustum: Sequence[Any]) -> None:
    """The view's four side planes, the forward vector turned by half the fov."""
    shared_c.RotatePointAroundVector(frustum[0].normal, vup, vpn, -(90 - fov_x / 2))  # right
    shared_c.RotatePointAroundVector(frustum[1].normal, vup, vpn, 90 - fov_x / 2)  # left
    shared_c.RotatePointAroundVector(frustum[2].normal, vright, vpn, 90 - fov_y / 2)  # up
    shared_c.RotatePointAroundVector(frustum[3].normal, vright, vpn, -(90 - fov_y / 2))  # down
    for plane in frustum[:4]:
        plane.type = q2bsp.PlaneType.ANY_Z
        plane.dist = shared.DotProduct(origin, plane.normal)
        plane.signbits = sum(1 << j for j in range(3) if plane.normal[j] < 0)
        # BoxOnPlaneSide reads the normal as a list: once a frame, not a call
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
        s = shared.DotProduct(position, vecs[0]) + vecs[0][3]
        t = shared.DotProduct(position, vecs[1]) + vecs[1][3]
        lightmap_s = (s - surface.texture_mins[0] + surface.light_s * 16 + 8) / (block_width * 16)
        lightmap_t = (t - surface.texture_mins[1] + surface.light_t * 16 + 8) / (block_height * 16)
        out.append((position, s / texinfo.image.width, t / texinfo.image.height,
                    lightmap_s, lightmap_t))
    return out
