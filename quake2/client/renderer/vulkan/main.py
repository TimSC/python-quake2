"""Experimental ray-traced world preview composited with Yamagi's GL3 UI."""

from contextlib import ExitStack

import OpenGL.GL as GL  # type: ignore[import-untyped]

from q2data.bsp import load_bsp
from quake2.client.renderer.common import api
from quake2.client.renderer.gl3.main import Gl3Renderer
from quake2.client.renderer.interface import Renderer
from quake2.client.renderer.light import dynamic_lights
from quake2.client.renderer.vulkan.device import (
    ComputeDevice,
    VulkanDeviceError,
    open_compute_device,
    vulkan_errors,
)
from quake2.client.renderer.vulkan.world import PreviewCamera, WorldTracer, trace_size
from quake2.client.scene import RefDef, RefImport
from quake2.engine import printing
from quake2.shared.effects import RDF_NOWORLDMODEL, RDF_UNDERWATER
from quake2.shared.game_api import CVAR_ARCHIVE, Cvar


class PreviewRenderer(Gl3Renderer):
    """Replace the static world color pass while GL3 draws depth and entities."""

    def __init__(self, imports: RefImport) -> None:
        super().__init__(imports)
        self.device_resources = ExitStack()
        self.map_resources = ExitStack()
        self.device: ComputeDevice | None = None
        self.tracer: WorldTracer | None = None
        self.traced_frame = False
        self.trace_scale: Cvar = imports.cvar_get("rtx_scale", "50", CVAR_ARCHIVE)
        self.denoise: Cvar = imports.cvar_get("rtx_denoise", "1", CVAR_ARCHIVE)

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
        self.tracer = None
        self.device = None
        try:
            self.map_resources.close()
        finally:
            try:
                self.device_resources.close()
            finally:
                super().shutdown()

    def _read(self, name: str) -> bytes:
        _, data = self.ri.load_file(name)
        if data is None:
            raise FileNotFoundError(name)
        return bytes(data)

    def begin_registration(self, map_name: str) -> None:
        self.tracer = None
        self.map_resources.close()
        super().begin_registration(map_name)
        device = self.device
        assert device is not None
        try:
            with vulkan_errors(device.vk), ExitStack() as resources:
                bsp = load_bsp(self._read(f"maps/{map_name}.bsp"))
                tracer = WorldTracer(
                    device,
                    resources,
                    self._read,
                    bsp,
                    *trace_size(self.vid.width, self.vid.height, self.trace_scale.value),
                )
                self.map_resources = resources.pop_all()
                self.tracer = tracer
        except (OSError, ValueError, VulkanDeviceError) as error:
            printing.printf(f"RTX preview could not load {map_name}: {error}\n")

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

        camera = PreviewCamera(
            (refdef.vieworg[0], refdef.vieworg[1], refdef.vieworg[2]),
            (refdef.viewangles[0], refdef.viewangles[1], refdef.viewangles[2]),
            refdef.fov_x,
            refdef.fov_y,
        )
        try:
            width, height = trace_size(refdef.width, refdef.height, self.trace_scale.value)
            self.tracer.resize(width, height)
            pixels = self.tracer.frame(
                camera,
                dynamic_lights(refdef),
                denoise=bool(self.denoise.value),
            )
        except (ValueError, VulkanDeviceError) as error:
            printing.printf(f"RTX preview fell back to GL3 for this map: {error}\n")
            self.tracer = None
            self.map_resources.close()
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


def get_ref_api(imports: RefImport) -> Renderer:
    """Create a renderer for the opt-in `vid_renderer rtx` setting."""
    return api.get_ref_api(PreviewRenderer(imports))
