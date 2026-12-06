"""What gl1's and gl3's main (gl1_main.c, gl3_main.c) have in common: the
cvars and commands, the frame's setup, r_lightlevel, the texture filter
cvars, the screenshot and the vsync.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from dataclasses import dataclass
from typing import Any

import numpy as np
import OpenGL.GL as GL

from quake2.client.renderer import gl_context
from quake2.client.renderer.files import models as files_models
from quake2.engine import printing
from quake2.engine.protocol import ERR_DROP
from quake2.shared import vectors
from quake2.shared.contents import CONTENTS_SOLID
from quake2.shared.effects import RDF_NOWORLDMODEL


@dataclass(slots=True)
class VideoSize:
    """The window's drawable size (the C's vid)."""

    width: int = 0
    height: int = 0


class Frame:
    """The renderer's methods: The cvars, the frame's setup and the light level."""

    # (the field, the cvar's name, its default, its flags): the renderer's cvars
    CVARS: tuple[tuple[str, str, str, int], ...] = ()
    # the C's name in setup_frame's error
    SETUP_FRAME_NAME = "R_SetupFrame"

    def register_cvars(self) -> None:
        """The cvars and the commands."""
        for name, cvar_name, default, flags in self.CVARS:
            setattr(self.cvars, name, self.ri.cvar_get(cvar_name, default, flags))
        self.ri.add_command("imagelist", self.image_list_command)
        self.ri.add_command("screenshot", self.screenshot)
        self.ri.add_command("modellist", self.model_list_command)
        self.ri.add_command("gl_strings", self.strings_command)

    def strings_command(self) -> None:
        """gl_strings"""
        self.print_strings(True)

    def screenshot(self) -> None:
        width, height = self.vid.width, self.vid.height
        self.ri.write_screenshot(width, height, 3, gl_context.read_screenshot(width, height))

    def set_vsync(self) -> None:
        self.context.set_vsync(self.cvars.r_vsync.value)

    def _other_cluster(self, point: np.ndarray) -> None:
        """The point's cluster as the second, when it's in a different one that
        isn't solid."""
        leaf = files_models.point_in_leaf(point, self.view.world_model.nodes[0])
        if not leaf.contents & CONTENTS_SOLID and leaf.cluster != self.view.cluster2:
            self.view.cluster2 = leaf.cluster

    def _set_blend(self, refdef: Any) -> None:
        """The view's flash from the refdef's."""
        raise NotImplementedError

    def setup_frame(self) -> None:
        """The view's vectors and PVS clusters, the flash and the frame's
        counts; clears the view of a refdef without a world (the player menu's
        model)."""
        refdef = self.view.refdef
        self.view.frame_count += 1
        self.view.origin[:] = refdef.vieworg
        vectors.angle_vectors(refdef.viewangles, self.view.forward, self.view.right, self.view.up)

        if not refdef.rdflags & RDF_NOWORLDMODEL:
            if self.view.world_model is None:
                printing.error(ERR_DROP, f"{self.SETUP_FRAME_NAME}: bad world model")
                return
            self.view.old_cluster = self.view.cluster
            self.view.old_cluster2 = self.view.cluster2
            leaf = files_models.point_in_leaf(self.view.origin, self.view.world_model.nodes[0])
            self.view.cluster = self.view.cluster2 = leaf.cluster
            # also the cluster a little below (in the open) or above, so that
            # crossing solid water doesn't draw wrong
            point = self.view.origin.copy()
            point[2] += -16 if not leaf.contents else 16
            self._other_cluster(point)

        self._set_blend(refdef)
        self.view.brush_polys = 0
        self.view.alias_polys = 0

        if refdef.rdflags & RDF_NOWORLDMODEL:
            GL.glEnable(GL.GL_SCISSOR_TEST)
            GL.glClearColor(0.3, 0.3, 0.3, 1)
            GL.glScissor(refdef.x, self.vid.height - refdef.height - refdef.y, refdef.width,
                         refdef.height)
            GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
            self.reset_clear_color()
            GL.glDisable(GL.GL_SCISSOR_TEST)

    def light_point(self, entity: Any, point: Any) -> np.ndarray:
        """The light on an entity at point (lighting.spot is where it was found)."""
        return self.lighting.light_point(self.view.world_model, entity, point, self.view.refdef,
                                         self.cvars.r_modulate.value)

    def set_light_level(self) -> None:
        """r_lightlevel, for the server: the brightest of the light at the
        view (as the software renderer's mono value)."""
        if self.view.refdef.rdflags & RDF_NOWORLDMODEL:
            return
        light = np.zeros(3, dtype=np.float32)
        light[:] = self.light_point(None, self.view.refdef.vieworg)
        if light[0] > light[1]:
            brightest = light[0] if light[0] > light[2] else light[2]
        else:
            brightest = light[1] if light[1] > light[2] else light[2]
        self.cvars.r_lightlevel.value = 150 * brightest

    def update_texture_filters(self) -> None:
        """At the frame's start: the texture filters again, when a cvar of
        theirs changed."""
        cvars = self.cvars
        filtering = (cvars.gl_texturemode, cvars.r_anisotropic, cvars.r_nolerp_list,
                     cvars.r_lerp_list, cvars.r_2d_unfiltered, cvars.r_videos_unfiltered)
        if (cvars.gl_texturemode.modified
                or (self.config.anisotropic and cvars.r_anisotropic.modified)
                or any(cvar.modified for cvar in filtering[2:])):
            self.texture_mode(self.cvars.gl_texturemode.string)
            for cvar in filtering:
                cvar.modified = False
