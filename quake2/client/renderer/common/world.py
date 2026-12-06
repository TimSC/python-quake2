"""What gl1's and gl3's world drawing (gl1_surf.c, gl3_surf.c) have in
common: marking the leaves in the view's PVS, and walking the BSP tree for
the visible surfaces.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import Any

from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer.files import surf as files_surf
from quake2.shared.contents import CONTENTS_SOLID, SURF_SKY, SURF_TRANS33, SURF_TRANS66

TRANSLUCENT = SURF_TRANS33 | SURF_TRANS66


class World:
    """The renderer's methods: The world's visible leaves and surfaces."""

    def _chain_surface(self, image: Any, surface: ref_shared.Surface, flags: int) -> None:
        """Puts a visible solid surface in its texture's chain (gl1 also in
        its lightmap's); flags are its texinfo's."""
        raise NotImplementedError

    def _recursive_world_node(self, entity: Any, node: Any) -> None:
        """The visible surfaces of the node's side the view is on first, chained
        by texture; the sky widens the sky box, the translucent wait."""
        if node.contents == CONTENTS_SOLID:
            return
        if node.vis_frame != self.view.vis_frame_count:
            return
        if self.cvars.r_cull.value and files_surf.cull_box(node.minmaxs[0:3], node.minmaxs[3:6],
                                                           self.view.frustum):
            return
        if node.contents != ref_shared.CONTENTS_NODE:
            # a leaf: its surfaces, if its area is connected (doors)
            if files_surf.area_visible(self.view.refdef.areabits, node):
                for mark in node.mark_surfaces[:node.num_mark_surfaces]:
                    mark.vis_frame = self.view.frame_count
            return

        if files_surf.plane_side(self.modelorg, node.plane) >= 0:
            side, side_bit = 0, 0
        else:
            side, side_bit = 1, ref_shared.SURF_PLANEBACK
        self._recursive_world_node(entity, node.children[side])

        framecount = self.view.frame_count
        surfaces = self.view.world_model.surfaces
        for surface in surfaces[node.first_surface:node.first_surface + node.num_surfaces]:
            if surface.vis_frame != framecount:
                continue
            if surface.flags & ref_shared.SURF_PLANEBACK != side_bit:
                continue  # the other side
            flags = surface.texinfo.flags
            if flags & SURF_SKY:
                self.add_sky_surface(surface)
            elif flags & TRANSLUCENT:
                self.alpha_surfaces.append(surface)
                surface.texinfo.image = files_surf.texture_animation(entity, surface.texinfo)
            else:
                image = files_surf.texture_animation(entity, surface.texinfo)
                self._chain_surface(image, surface, flags)

        self._recursive_world_node(entity, node.children[1 - side])

    def mark_leaves(self) -> None:
        """Marks the leaves and nodes in the view cluster's PVS, when it changed."""
        if (self.view.old_cluster == self.view.cluster
            and self.view.old_cluster2 == self.view.cluster2
            and not self.cvars.r_novis.value and self.view.cluster != -1):
            return
        if self.cvars.r_lockpvs.value:
            return  # to walk about and see where the PVS ends
        self.view.vis_frame_count += 1
        self.view.old_cluster = self.view.cluster
        self.view.old_cluster2 = self.view.cluster2
        files_surf.mark_leaves(self.view.world_model, self.view.vis_frame_count,
                               self.view.cluster, self.view.cluster2,
                               self.cluster_pvs,
                               bool(self.cvars.r_novis.value) or self.view.cluster == -1)
