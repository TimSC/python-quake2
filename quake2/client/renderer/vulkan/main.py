"""Experimental ray-traced world preview composited with Yamagi's GL3 UI."""

from collections.abc import Sequence
from contextlib import ExitStack

import OpenGL.GL as GL  # type: ignore[import-untyped]

from quake2.client.renderer.common import api
from quake2.client.renderer.gl3.main import Gl3Renderer
from quake2.client.renderer.interface import Renderer
from quake2.client.renderer.shared import Model
from quake2.client.renderer.vulkan.device import VulkanDeviceError, open_compute_device
from quake2.client.renderer.vulkan.traced import TracedWorld
from quake2.client.scene import Entity, RefDef, RefImport
from quake2.engine import printing
from quake2.shared.effects import RDF_NOWORLDMODEL, RDF_UNDERWATER


class PreviewRenderer(TracedWorld, Gl3Renderer):
    """Replace the static world color pass while GL3 draws depth and entities."""

    def __init__(self, imports: RefImport) -> None:
        super().__init__(imports)
        self.device_resources = ExitStack()
        self.traced_frame = False
        self.init_traced_world()

    def init(self) -> bool:
        try:
            self.device = self.device_resources.enter_context(open_compute_device())
        except VulkanDeviceError as error:
            printing.printf(f"RTX preview startup failed: {error}\n")
            return False
        if not super().init():
            return False
        vk = self.device.vk
        name = vk.vkGetPhysicalDeviceProperties(self.device.physical).deviceName
        printing.printf(f"RTX world preview using {name} (GL3 presentation)\n")
        return True

    def shutdown(self) -> None:
        self.device = None
        try:
            self.close_traced_world()
        finally:
            try:
                self.device_resources.close()
            finally:
                super().shutdown()

    def begin_registration(self, map_name: str) -> None:
        self.close_traced_world()
        super().begin_registration(map_name)
        self.load_traced_world(map_name)

    def render_frame(self, refdef: RefDef) -> None:
        if (
            self.tracer is None
            or refdef.rdflags & (RDF_NOWORLDMODEL | RDF_UNDERWATER)
            or self.cvars.r_norefresh.value
            or not self.cvars.r_drawworld.value
            or refdef.width <= 0
            or refdef.height <= 0
        ):
            super().render_frame(refdef)
            return

        try:
            self.trace_view(refdef, self.alias_models.value)
            pixels = self.tracer.read_output()
            width, height = self.tracer.output_size
        except (ValueError, VulkanDeviceError) as error:
            printing.printf(f"RTX preview fell back to GL3 for this map: {error}\n")
            self.close_traced_world()
            super().render_frame(refdef)
            return

        self.set_gl_2d()
        self.draw_stretch_raw(
            refdef.x,
            refdef.y,
            refdef.width,
            refdef.height,
            width,
            height,
            pixels,
            bits=32,
        )
        self.traced_frame = True
        try:
            super().render_frame(refdef)
        finally:
            self.traced_frame = False

    def draw_world(self) -> None:
        if not self.traced_frame:
            super().draw_world()
            return
        GL.glColorMask(False, False, False, False)
        try:
            # Reuse GL3 world depth for the rasterized models and particles.
            super().draw_world()
        finally:
            GL.glColorMask(True, True, True, True)

    def draw_brush_model(self, entity: Entity, brush: Model) -> None:
        if not self.traced_frame or id(entity) not in self.traced_brushes:
            super().draw_brush_model(entity, brush)
            return
        # The opaque faces already have traced color. Write their raster depth
        # for later entities and keep queuing the brush's translucent faces.
        self.batch.draw()
        GL.glColorMask(False, False, False, False)
        try:
            super().draw_brush_model(entity, brush)
            self.batch.draw()
        finally:
            GL.glColorMask(True, True, True, True)

    def draw_opaque_entities(self, entities: Sequence[Entity]) -> None:
        tracer = self.tracer
        if not self.traced_frame or tracer is None or not tracer.primary_aliases:
            super().draw_opaque_entities(entities)
            return
        # Seed depth before compositing any GL3 color, including opaque
        # entities that may sit behind a traced model.
        GL.glColorMask(False, False, False, False)
        try:
            for entity in entities:
                if id(entity) in tracer.primary_aliases:
                    self.draw_alias_model(entity)
        finally:
            GL.glColorMask(True, True, True, True)
        super().draw_opaque_entities(
            [entity for entity in entities if id(entity) not in tracer.primary_aliases],
        )


def get_ref_api(imports: RefImport) -> Renderer:
    """Create a renderer for the opt-in `vid_renderer rtx` setting."""
    return api.get_ref_api(PreviewRenderer(imports))
