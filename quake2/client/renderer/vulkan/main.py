"""Experimental ray-traced world preview composited with Yamagi's GL3 UI."""

from contextlib import ExitStack

import OpenGL.GL as GL  # type: ignore[import-untyped]

from q2data.archives import ZipArchive
from q2data.bsp import Bsp, load_bsp
from quake2.client.renderer.common import api
from quake2.client.renderer.files.models import AliasModel
from quake2.client.renderer.gl3.entities import rotation_zyx
from quake2.client.renderer.gl3.main import Gl3Renderer
from quake2.client.renderer.interface import Renderer
from quake2.client.renderer.light import dynamic_lights
from quake2.client.renderer.mesh import SHELLS
from quake2.client.renderer.shared import Model, ModelType
from quake2.client.renderer.vulkan.alias import AliasShadow, alias_shadow
from quake2.client.renderer.vulkan.device import (
    ComputeDevice,
    VulkanDeviceError,
    open_compute_device,
    vulkan_errors,
)
from quake2.client.renderer.vulkan.materials import RtxMaterials
from quake2.client.renderer.vulkan.world import (
    BrushInstance,
    PreviewCamera,
    WorldTracer,
    trace_size,
)
from quake2.client.scene import Entity, RefDef, RefImport
from quake2.engine import printing
from quake2.shared.effects import (
    RDF_NOWORLDMODEL,
    RDF_UNDERWATER,
    RF_BEAM,
    RF_DEPTHHACK,
    RF_NOSHADOW,
    RF_TRANSLUCENT,
    RF_VIEWERMODEL,
    RF_WEAPONMODEL,
)
from quake2.shared.game_api import CVAR_ARCHIVE, Cvar


def brush_instance(entity: Entity, name: str) -> BrushInstance:
    """Use GL3's brush rotation signs and Vulkan's row-major transform."""
    pitch, yaw, roll = entity.angles
    matrix = rotation_zyx(yaw, pitch, roll)
    matrix[3, :3] = entity.origin
    return BrushInstance(name, matrix.T[:3].tolist())


class PreviewRenderer(Gl3Renderer):
    """Replace the static world color pass while GL3 draws depth and entities."""

    def __init__(self, imports: RefImport) -> None:
        super().__init__(imports)
        self.device_resources = ExitStack()
        self.map_resources = ExitStack()
        self.device: ComputeDevice | None = None
        self.tracer: WorldTracer | None = None
        self.traced_frame = False
        self.traced_brushes: set[int] = set()
        self.trace_scale: Cvar = imports.cvar_get("rtx_scale", "50", CVAR_ARCHIVE)
        self.denoise: Cvar = imports.cvar_get("rtx_denoise", "1", CVAR_ARCHIVE)
        self.media_pack: Cvar = imports.cvar_get("rtx_media", "", CVAR_ARCHIVE)
        self.alias_shadows: Cvar = imports.cvar_get("rtx_alias_shadows", "0", CVAR_ARCHIVE)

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
                tracer = self._load_world(device, resources, bsp, map_name)
                self.map_resources = resources.pop_all()
                self.tracer = tracer
        except (OSError, ValueError, VulkanDeviceError) as error:
            printing.printf(f"RTX preview could not load {map_name}: {error}\n")

    def _load_world(
        self,
        device: ComputeDevice,
        resources: ExitStack,
        bsp: Bsp,
        map_name: str,
    ) -> WorldTracer:
        size = trace_size(self.vid.width, self.vid.height, self.trace_scale.value)
        if self.media_pack.string:
            try:
                with ZipArchive(self.media_pack.string) as archive, ExitStack() as attempt:
                    overrides = RtxMaterials(archive, map_name)
                    with vulkan_errors(device.vk):
                        tracer = WorldTracer(
                            device,
                            attempt,
                            self._read,
                            bsp,
                            *size,
                            overrides=overrides,
                        )
                    resources.enter_context(attempt.pop_all())
                    return tracer
            except (OSError, ValueError, VulkanDeviceError) as error:
                printing.printf(f"RTX media pack unavailable, using stock materials: {error}\n")
        return WorldTracer(device, resources, self._read, bsp, *size)

    def _brush_instances(self, refdef: RefDef, tracer: WorldTracer) -> list[BrushInstance]:
        self.traced_brushes.clear()
        instances = []
        if self.cvars.r_drawentities.value and refdef.num_entities:
            for entity in refdef.entities[: refdef.num_entities]:
                model = entity.model
                if (
                    model is not None
                    and model.type is ModelType.BRUSH
                    and model.name in tracer.brush_models
                    and not entity.flags & (RF_TRANSLUCENT | RF_BEAM)
                ):
                    instances.append(brush_instance(entity, model.name))
                    self.traced_brushes.add(id(entity))
        return instances

    def _alias_shadows(self, refdef: RefDef) -> list[AliasShadow]:
        if not (
            self.alias_shadows.value and self.cvars.r_drawentities.value and refdef.num_entities
        ):
            return []
        excluded = (
            RF_BEAM
            | RF_DEPTHHACK
            | RF_NOSHADOW
            | RF_TRANSLUCENT
            | RF_VIEWERMODEL
            | RF_WEAPONMODEL
            | SHELLS
        )
        poses = []
        for entity in refdef.entities[: refdef.num_entities]:
            model = entity.model
            if model is not None and model.type is ModelType.ALIAS and not entity.flags & excluded:
                header = model.extra_data
                if isinstance(header, AliasModel):
                    poses.append(alias_shadow(entity, header))
        return poses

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
                brushes=self._brush_instances(refdef, self.tracer),
                aliases=self._alias_shadows(refdef),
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


def get_ref_api(imports: RefImport) -> Renderer:
    """Create a renderer for the opt-in `vid_renderer rtx` setting."""
    return api.get_ref_api(PreviewRenderer(imports))
