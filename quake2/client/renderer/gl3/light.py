"""gl3's lighting (Yamagi's gl3_light.c): the dynamic lights for the
shaders, the light on models, and the surfaces' lightmaps as gl3 keeps them
(one per light style, mixed in the shader).

Copyright (C) 1997-2001 Id Software, Inc.; (C) 2016-2017 Daniel Gibson;
GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.client import scene
from quake2.client.renderer import light
from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer.files import surf as files_surf
from quake2.client.renderer.gl3 import state
from quake2.engine import printing
from quake2.engine.protocol import ERR_DROP
from quake2.shared.contents import SURF_SKY, SURF_TRANS33, SURF_TRANS66, SURF_WARP

if TYPE_CHECKING:
    pass


class Lighting:
    """The renderer's methods: The dynamic lights and the light at a point."""

    def mark_surface_lights(self, dlight: Any, bit: int, node: Any, frame: int) -> None:
        light.mark_surface_lights(self.view.world_model.surfaces, dlight, bit, node, frame,
                                  reset_all=True)

    def push_dlights(self) -> None:
        """Marks the surfaces each dynamic light reaches, and puts the lights in
        the shaders' uniform buffer: count, then origin, padding, colour and
        intensity for each."""

        self.dlight_frame_count = self.view.frame_count + 1  # the frame hasn't advanced yet
        refdef = self.view.refdef
        data = self.state.uni_lights
        # a GLuint among the floats
        data.view(np.uint32)[state.UNI_LIGHTS_COUNT] = refdef.num_dlights
        world_nodes = self.view.world_model.nodes
        for i, dlight in enumerate(light.dynamic_lights(refdef)):
            files_surf.mark_lights(dlight, 1 << i, world_nodes[0], self.dlight_frame_count,
                                   self.mark_surface_lights)
            record = data[i * 8:i * 8 + 8]
            record[0:3] = dlight.origin
            record[4:7] = dlight.color
            record[7] = dlight.intensity
        # the shaders' uniform buffer has room for 32
        assert scene.MAX_DLIGHTS == 32
        if refdef.num_dlights < scene.MAX_DLIGHTS:
            data[refdef.num_dlights * 8:scene.MAX_DLIGHTS * 8] = 0
        self.update_ubo_lights()

    def light_point(self, entity: Any, point: Any) -> np.ndarray:
        """The light on an entity at point (lighting.spot is where it was found)."""
        return self.lighting.light_point(self.view.world_model, entity, point, self.view.refdef,
                                         self.cvars.r_modulate.value)

    def build_lightmap(self, surface: ref_shared.Surface, offset: int,
                       stride: int) -> None:
        """Copies the surface's lightmaps into the block's buffers, one a light
        style (the shader scales and mixes them), at offset with stride bytes a
        row; the alpha is the brightest of each texel's colours. Unused styles
        are black, so all four textures have the same layout."""
        if surface.texinfo.flags & (SURF_SKY | SURF_TRANS33 | SURF_TRANS66
                                    | SURF_WARP):
            printing.error(ERR_DROP, "GL3_BuildLightMap called for non-lit surface")
        width = (surface.extents[0] >> 4) + 1
        height = (surface.extents[1] >> 4) + 1
        size = width * height
        if size > 34 * 34 * 3:
            printing.error(ERR_DROP, "Bad s_blocklights size")
        row, column = divmod(offset, stride)

        def block(style: int) -> np.ndarray:
            buffer = np.frombuffer(self.lightmaps.lightmap_buffers[style], dtype=np.uint8)
            return buffer.reshape(-1, stride)[row:row + height, column:column + 4 * width]

        num_maps = 0
        while num_maps < state.MAX_LIGHTMAPS_PER_SURFACE and surface.styles[num_maps] != 255:
            num_maps += 1

        if surface.samples is None:
            # no light data: the first lightmap at full light
            num_maps = max(num_maps, 1)
            for style in range(state.MAX_LIGHTMAPS_PER_SURFACE):
                block(style)[:] = 255 if style < num_maps else 0
            return

        for style in range(state.MAX_LIGHTMAPS_PER_SURFACE):
            if style >= num_maps:
                block(style)[:] = 0
                continue
            rgb = np.frombuffer(surface.samples, dtype=np.uint8, count=size * 3,
                                offset=style * size * 3).reshape(height, width, 3)
            dest = block(style).reshape(height, width, 4)
            dest[:, :, 0:3] = rgb
            dest[:, :, 3] = rgb.max(axis=2)  # for the mono lightmap: not too dim
