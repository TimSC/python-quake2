"""The traced world, as the GL3-composited preview (`vid_renderer rtx`) and
the native Vulkan renderer (`vid_renderer vkpt`) both draw it: loading a
level into a WorldTracer, the rtx_* cvars, and tracing a refdef's view."""

from collections.abc import Sequence
from contextlib import ExitStack
from dataclasses import dataclass
from typing import Any

import numpy as np

from q2data.archives import ZipArchive
from q2data.bsp import Bsp, load_bsp
from quake2.client.renderer.files import images
from quake2.client.renderer.files.models import AliasModel, MeshModel
from quake2.client.renderer.gl3.entities import rotation_zyx
from quake2.client.renderer.light import dynamic_lights
from quake2.client.renderer.mesh import SHELLS, select_part_skin, select_skin
from quake2.client.renderer.shared import ImageType, ModelType
from quake2.client.renderer.vulkan.alias import (
    AliasShadow,
    alias_shadow,
    part_shadows,
    shell_bits,
    view_weapon_pose,
)
from quake2.client.renderer.vulkan.blue_noise import load_blue_noise
from quake2.client.renderer.vulkan.cameras import load_cameras
from quake2.client.renderer.vulkan.device import ComputeDevice, VulkanDeviceError, vulkan_errors
from quake2.client.renderer.vulkan.effects import (
    Boxes,
    Effects,
    EffectSettings,
    Quads,
    beam_lights,
    refdef_beams,
    refdef_particles,
    refdef_sprites,
)
from quake2.client.renderer.vulkan.explosions import (
    EXPLOSION_MODELS,
    entity_alpha,
    explosion_radiance,
    is_explosion_model,
)
from quake2.client.renderer.vulkan.light_lists import load_patched_pvs
from quake2.client.renderer.vulkan.materials import (
    Material,
    MaterialKind,
    RtxMaterials,
    SurfaceLights,
    parse_materials,
)
from quake2.client.renderer.vulkan.mesh import Transparency
from quake2.client.renderer.vulkan.sky_lights import load_sky_file, load_sky_obj
from quake2.client.renderer.vulkan.world import (
    Bloom,
    Bounces,
    BrushInstance,
    DebugViews,
    Denoiser,
    DepthOfField,
    Fsr,
    GodRays,
    LightingSwitches,
    PreviewCamera,
    Projection,
    Refraction,
    Scaling,
    Specular,
    SunLight,
    TextureFilter,
    ToneCurve,
    WorldTracer,
    choose_scaling,
    trace_size,
)
from quake2.client.scene import Entity, LightStyle, RefDef
from quake2.engine import printing
from quake2.shared.effects import (
    RDF_IRGOGGLES,
    RF_BEAM,
    RF_DEPTHHACK,
    RF_FULLBRIGHT,
    RF_GLOW,
    RF_MINLIGHT,
    RF_NOSHADOW,
    RF_TRANSLUCENT,
    RF_VIEWERMODEL,
    RF_WEAPONMODEL,
)
from quake2.shared.game_api import CVAR_ARCHIVE, Cvar

# the material files of the models' skins (Q2RTX's MAT_ChangeMap: the game's, then the map's)
MATERIAL_FILES = ("materials/baseq2.mat", "maps/{}.mat")

# the entities that aren't traced as opaque models
UNTRACED_ALIAS_FLAGS = (
    RF_BEAM | RF_DEPTHHACK | RF_NOSHADOW | RF_TRANSLUCENT | RF_VIEWERMODEL | RF_WEAPONMODEL
    | SHELLS
)


def brush_instance(entity: Entity, name: str) -> BrushInstance:
    """Use GL3's brush rotation signs and Vulkan's row-major transform; a
    translucent entity keeps its alpha, as Q2RTX's."""
    pitch, yaw, roll = entity.angles
    matrix = rotation_zyx(yaw, pitch, roll)
    matrix[3, :3] = entity.origin
    alpha = entity.alpha if entity.flags & RF_TRANSLUCENT else 1.0
    return BrushInstance(name, matrix.T[:3].tolist(), entity.frame, alpha)


@dataclass(frozen=True, slots=True)
class ViewWeapon:
    """How the view weapon is drawn: r_gunfov (vertical, below zero the
    view's) and hand (0 right, 1 left, 2 hidden)."""

    gun_fov: float
    hand: int


def refdef_camera(refdef: RefDef) -> PreviewCamera:
    return PreviewCamera(
        (refdef.vieworg[0], refdef.vieworg[1], refdef.vieworg[2]),
        (refdef.viewangles[0], refdef.viewangles[1], refdef.viewangles[2]),
        refdef.fov_x,
        refdef.fov_y,
    )


def skin_name(entity: Any, skin: Any, names: list[str], notexture: Any) -> str:
    """The name a model's traced material is found by. A skin whose picture
    is missing keeps its name, as Q2RTX's MAT_Find makes a material for it
    with no base image: the model is traced in Q2RTX's invalid texture
    (magenta, see WorldTracer._alias_texture) rather than left to the raster
    drawing."""
    if skin is not notexture:
        return str(skin.name)
    if entity.skin or not names:
        return ""
    # get_mesh_material: the entity's skinnum, else the first
    return names[entity.skinnum] if 0 <= entity.skinnum < len(names) else names[0]


class TracedWorld:
    """The renderer's methods: the level's WorldTracer and tracing its view.

    The renderer has ri, cvars (r_drawentities, r_retexturing), vid, palette
    and notexture, and calls init_traced_world first."""

    ri: Any
    cvars: Any
    vid: Any
    palette: Any
    notexture: Any

    def render_size(self, width: int, height: int) -> tuple[int, int]:
        """The size a view of width x height is traced at: rtx_scale's
        percentage of it."""
        assert self.trace_scale is not None
        return trace_size(width, height, self.trace_scale.value)

    def init_traced_world(
        self, *, denoise_cvar: bool = True,
        trace_transparent: bool = False, asynchronous: bool = False,
    ) -> None:
        """Register the cvars. vkpt passes denoise_cvar=False: Q2RTX's
        flt_enable takes rtx_denoise's place there, and its viewsize and
        dynamic resolution take rtx_scale's (vkpt's render_size). With trace_transparent
        (vkpt's), the tracer draws the water, glass and TRANS walls, which
        the raster drawing then leaves out. With asynchronous (vkpt's), a
        trace runs on while the next frame is built (WorldTracer.asynchronous)."""
        self.device: ComputeDevice | None = None
        self.trace_transparent = trace_transparent
        self.asynchronous_trace = asynchronous
        self.map_resources = ExitStack()
        self.tracer: WorldTracer | None = None
        self.traced_brushes: set[int] = set()
        cvar_get = self.ri.cvar_get
        self.trace_scale: Cvar | None = (
            cvar_get("rtx_scale", "50", CVAR_ARCHIVE) if denoise_cvar else None
        )
        self.denoise: Cvar | None = (
            cvar_get("rtx_denoise", "1", CVAR_ARCHIVE) if denoise_cvar else None
        )
        # vkpt has Q2RTX's TAAU and FSR in its place (see trace_view)
        self.upscale: Cvar | None = (
            cvar_get("rtx_upscale", "0", CVAR_ARCHIVE) if denoise_cvar else None
        )
        self.reflections: Cvar = cvar_get("rtx_reflections", "1", CVAR_ARCHIVE)
        self.media_pack: Cvar = cvar_get("rtx_media", "", CVAR_ARCHIVE)
        self.alias_shadows: Cvar = cvar_get("rtx_alias_shadows", "0", CVAR_ARCHIVE)
        self.alias_models: Cvar = cvar_get("rtx_alias_models", "0", CVAR_ARCHIVE)
        # Q2RTX's: nonzero removes the SURF_NODRAW surfaces from the world.
        self.nodraw: Cvar = cvar_get("pt_enable_nodraw", "0", 0)
        # Q2RTX's: the brightness of the traced explosion fireballs.
        self.explosion_brightness: Cvar = cvar_get("pt_explosion_brightness", "4.0", 0)
        # Q2RTX's: which sky surfaces become area lights. 0 (its default) takes
        # only the clusters the map's maps/sky/<map>.txt lists; 1 also the sky
        # surfaces with the LIGHT flag; 2 also the NODRAW ones. Q2RTX registers
        # it with no flags, so it is not saved.
        self.bsp_sky_lights: Cvar = cvar_get("pt_bsp_sky_lights", "0", 0)
        # Q2RTX's lights of the BSP's LIGHT surfaces (materials.SurfaceLights).
        # Q2RTX reloads the map's resources when one changes (CVAR_FILES);
        # here a change takes effect at the next map.
        self.surface_light_cvars: tuple[Cvar, ...] = (
            cvar_get("pt_enable_surface_lights", "1", 0),
            cvar_get("pt_enable_surface_lights_warp", "0", 0),
            cvar_get("pt_surface_lights_fake_emissive_algo", "1", 0),
            cvar_get("pt_surface_lights_threshold", "215", 0),
            cvar_get("pt_bsp_radiance_scale", "0.001", 0),
        )
        self.model_materials: dict[str, Material] = {}
        # Q2RTX's blue noise, read at the first map (see traced_blue_noise)
        self.blue_noise: np.ndarray | None = None
        self.blue_noise_read = False

    def surface_lights(self) -> SurfaceLights:
        """The surface-light settings from their cvars, as the map loads."""
        enable, warp, algorithm, threshold, scale = self.surface_light_cvars
        return SurfaceLights(int(enable.value), int(warp.value), int(algorithm.value),
                             int(threshold.value), scale.value)

    def traced_blue_noise(self) -> np.ndarray | None:
        """Q2RTX's blue noise from the game's files, read once; None, with
        a message, when they don't have it."""
        if not self.blue_noise_read:
            self.blue_noise_read = True
            self.blue_noise = load_blue_noise(self._read)
            if self.blue_noise is None:
                printing.printf("No blue noise (blue_noise.pkz): hashing random numbers\n")
        return self.blue_noise

    def close_traced_world(self) -> None:
        if self.tracer is not None:
            self.tracer.device.finish()
        self.tracer = None
        self.map_resources.close()

    def exec_map_configs(self, map_name: str) -> None:
        """Q2RTX runs maps/default.cfg and then maps/<map>.cfg at map
        registration, before the BSP loads, so their cvar values shape the
        traced world. A missing file is not an error."""
        self.ri.add_config_file("maps/default.cfg")
        self.ri.add_config_file(f"maps/{map_name}.cfg")

    def _read(self, name: str) -> bytes:
        _, data = self.ri.load_file(name)
        if data is None:
            raise FileNotFoundError(name)
        return bytes(data)

    def _load_skin(self, name: str, kind: ImageType = ImageType.SKIN) -> np.ndarray | None:
        """Resolve the same game skin (or sprite picture, by kind) and
        true-color replacements as GL3."""
        stem, dot, extension = name.rpartition(".")
        if not dot:
            return None

        def rgba(
            _name: str, pixels: Any, width: int, _real_width: int, height: int,
            _real_height: int, _size: int, loaded_kind: ImageType, bits: int,
        ) -> np.ndarray | None:
            if bits == 8:
                pixels = bytearray(pixels[: width * height])
                if loaded_kind is ImageType.SKIN:
                    images.flood_fill_skin(pixels, width, height, self.palette)
                pixels = images.palette_to_rgba(pixels, width, height, self.palette)
            if pixels is None:
                return None
            return np.frombuffer(bytes(pixels), dtype=np.uint8).reshape(height, width, 4)

        skin = images.load_image(
            self.ri.load_file, name, stem, extension, kind,
            self.cvars.r_retexturing.value, rgba,
        )
        return skin if isinstance(skin, np.ndarray) else None

    def surface_material(self, image: Any) -> Material | None:
        """The Q2RTX material of an image (by its name without the extension,
        as MAT_Find does), or None when no definition names it."""
        name = getattr(image, "name", None)
        if not name:
            return None
        return self.model_materials.get((name.rpartition(".")[0] or name).lower())

    def material_kind(self, image: Any) -> MaterialKind:
        """The Q2RTX material kind of an image's material (by its name without
        the extension, as Q2RTX's MAT_Find)."""
        material = self.surface_material(image)
        return material.kind if material is not None else MaterialKind.REGULAR

    def _load_model_materials(self, map_name: str) -> None:
        self.model_materials = {}
        for name in MATERIAL_FILES:
            try:
                self.model_materials.update(parse_materials(self._read(name.format(map_name))))
            except FileNotFoundError:
                continue

    def load_traced_world(self, map_name: str, *, mounted_materials: bool = False) -> None:
        """The level's tracer (None, with a message, if it can't be made)."""
        self.close_traced_world()
        self._load_model_materials(map_name)
        device = self.device
        assert device is not None
        try:
            with vulkan_errors(device.vk), ExitStack() as resources:
                bsp = load_bsp(self._read(f"maps/{map_name}.bsp"))
                tracer = self._load_world(device, resources, bsp, map_name, mounted_materials)
                tracer.asynchronous = self.asynchronous_trace
                self.map_resources = resources.pop_all()
                self.tracer = tracer
        except (OSError, ValueError, VulkanDeviceError) as error:
            printing.printf(f"RTX could not load {map_name}: {error}\n")

    def _load_world(
        self,
        device: ComputeDevice,
        resources: ExitStack,
        bsp: Bsp,
        map_name: str,
        mounted_materials: bool,
    ) -> WorldTracer:
        size = self.render_size(self.vid.width, self.vid.height)
        surface_lights = self.surface_lights()
        if self.media_pack.string:
            try:
                with ExitStack() as attempt:
                    # The media archive has to outlive this scope: a model's
                    # emissive and normal maps are read lazily while tracing,
                    # after the tracer is built. Entering it into ``attempt``
                    # reparents it into the map's resources below, so it closes
                    # with the tracer instead of here.
                    archive = attempt.enter_context(ZipArchive(self.media_pack.string))
                    overrides = RtxMaterials(archive, map_name, surface_lights)
                    sky = load_sky_file(archive.read, map_name)
                    custom_sky = load_sky_obj(archive.read, map_name)
                    cameras = load_cameras(archive.read, map_name)
                    # the media pack ships the patched PVS; a mod may keep
                    # its own in the game's files
                    pvs = load_patched_pvs(archive.read, map_name, bsp.visibility.num_clusters)
                    if pvs is None:
                        pvs = self._patched_pvs(bsp, map_name)
                    with vulkan_errors(device.vk):
                        tracer = WorldTracer(
                            device,
                            attempt,
                            self._read,
                            bsp,
                            *size,
                            overrides=overrides,
                            load_skin=self._load_skin,
                            drop_nodraw=int(self.nodraw.value) != 0,
                            sky_clusters=sky.clusters,
                            all_lava=sky.all_lava,
                            bsp_sky_lights=int(self.bsp_sky_lights.value),
                            custom_sky=custom_sky,
                            trace_transparent=self.trace_transparent,
                            cameras=cameras,
                            patched_pvs=pvs,
                            blue_noise=self.traced_blue_noise(),
                            surface_lights=surface_lights,
                        )
                    resources.enter_context(attempt.pop_all())
                    return tracer
            except (OSError, ValueError, VulkanDeviceError) as error:
                printing.printf(f"RTX media pack unavailable: {error}\n")
        # without the pack, or when it can't be read, the materials the game
        # data mounts (Q2RTX's own baseq2/materials), as Q2RTX reads them
        if mounted_materials and self.model_materials:
            try:
                with ExitStack() as attempt:
                    overrides = RtxMaterials(self._read, map_name, surface_lights)
                    sky = load_sky_file(self._read, map_name)
                    tracer = WorldTracer(
                        device, attempt, self._read, bsp, *size,
                        overrides=overrides, load_skin=self._load_skin,
                        drop_nodraw=int(self.nodraw.value) != 0,
                        sky_clusters=sky.clusters, all_lava=sky.all_lava,
                        bsp_sky_lights=int(self.bsp_sky_lights.value),
                        custom_sky=load_sky_obj(self._read, map_name),
                        trace_transparent=self.trace_transparent,
                        cameras=load_cameras(self._read, map_name),
                        patched_pvs=self._patched_pvs(bsp, map_name),
                        blue_noise=self.traced_blue_noise(),
                        surface_lights=surface_lights,
                    )
                    resources.enter_context(attempt.pop_all())
                    return tracer
            except (OSError, ValueError, VulkanDeviceError) as error:
                printing.printf(f"RTX mounted materials unavailable, using WALs: {error}\n")
        return WorldTracer(
            device, resources, self._read, bsp, *size,
            load_skin=self._load_skin, drop_nodraw=int(self.nodraw.value) != 0,
            trace_transparent=self.trace_transparent,
            patched_pvs=self._patched_pvs(bsp, map_name),
            blue_noise=self.traced_blue_noise(),
            surface_lights=surface_lights,
        )

    def _patched_pvs(self, bsp: Bsp, map_name: str) -> np.ndarray | None:
        """Q2RTX reads the patched PVS from the game's files whatever its
        materials come from."""
        return load_patched_pvs(self._read, map_name, bsp.visibility.num_clusters)

    def _brush_instances(self, refdef: RefDef, tracer: WorldTracer) -> list[BrushInstance]:
        self.traced_brushes.clear()
        instances = []
        if self.cvars.r_drawentities.value and refdef.num_entities:
            for entity in refdef.entities[: refdef.num_entities]:
                model = entity.model
                # a translucent one only where the tracer traces Q2RTX's
                # transparent surfaces (vkpt); the preview rasterizes it
                untraced = RF_BEAM if tracer.traces_transparent else RF_TRANSLUCENT | RF_BEAM
                if (
                    model is not None
                    and model.type is ModelType.BRUSH
                    and model.name in tracer.brush_models
                    and not entity.flags & untraced
                ):
                    instances.append(brush_instance(entity, model.name))
                    self.traced_brushes.add(id(entity))
        return instances

    def _alias_shadows(self, refdef: RefDef, color_mode: float,
                       all_primary: bool = False,
                       weapon: ViewWeapon | None = None) -> list[AliasShadow]:
        """The models to trace: as shadows (rtx_alias_shadows), in colour
        (color_mode 1), and seen by the camera (2). With all_primary, as
        Q2RTX's: every one, even the bright ones GL3 would draw, and the
        see-through and shelled ones, under the IR goggles too. With weapon,
        the view weapon is traced too, as Q2RTX's."""
        if not (
            (self.alias_shadows.value or color_mode)
            and self.cvars.r_drawentities.value
            and refdef.num_entities
        ):
            return []
        # what only Q2RTX's way traces: the rest of the time the raster
        # draws these
        traced_flags = RF_TRANSLUCENT | SHELLS if all_primary else 0
        ir_goggles = bool(refdef.rdflags & RDF_IRGOGGLES)
        poses = []
        for entity in refdef.entities[: refdef.num_entities]:
            model = entity.model
            if model is None or model.type is not ModelType.ALIAS:
                continue
            # Q2RTX classes the explosion and flash models by name and traces
            # them whatever their flags say (main.c), so the tracer draws them
            # and the raster pass leaves them their depth only.
            explosion = is_explosion_model(model.name or "")
            untraced = UNTRACED_ALIAS_FLAGS if not explosion else (
                RF_VIEWERMODEL | RF_WEAPONMODEL | SHELLS)
            untraced &= ~traced_flags
            is_weapon = bool(entity.flags & RF_WEAPONMODEL)
            # the player's own model, for shadows and reflections
            viewer = bool(entity.flags & RF_VIEWERMODEL) and not explosion and not (
                entity.flags & (UNTRACED_ALIAS_FLAGS & ~RF_VIEWERMODEL & ~traced_flags))
            if is_weapon:
                # a shell or a see-through weapon stays with the raster
                # drawing, but for Q2RTX's way
                if (weapon is None or color_mode < 2 or weapon.hand == 2
                        or entity.flags & (SHELLS | RF_TRANSLUCENT) & ~traced_flags):
                    continue
            elif entity.flags & untraced and not viewer:
                continue
            header = model.extra_data
            if isinstance(header, AliasModel):
                pieces = [(alias_shadow(entity, header), skin_name(
                    entity, select_skin(entity, model, self.notexture), header.skin_names,
                    self.notexture))]
                if explosion:
                    radiance = explosion_radiance(
                        model.name or "", entity_alpha(entity.flags, entity.alpha),
                        self.explosion_brightness.value)
                    for pose, _skin in pieces:
                        pose.radiance = radiance
                        pose.fire = (model.name or "") in EXPLOSION_MODELS
            elif isinstance(header, MeshModel):
                skins = [select_part_skin(entity, part.skins, self.notexture)
                         for part in header.parts]
                kinds = [self.material_kind(skin) for skin in skins]
                pieces = []
                for pose, skin, kind, part in zip(part_shadows(entity, header), skins, kinds,
                                                  header.parts, strict=True):
                    if kind is MaterialKind.INVISIBLE:
                        continue
                    if kind is MaterialKind.GLASS:
                        # traced as glass, as Q2RTX's (the health packs')
                        pose.transparency = Transparency.GLASS
                    pieces.append((pose, skin_name(entity, skin, part.skin_names, self.notexture)))
            else:
                continue
            bright = entity.flags & (RF_FULLBRIGHT | RF_MINLIGHT | RF_GLOW)
            # the camera sees the traced model only if all of it is traced
            primary = bool(
                color_mode >= 2
                and (all_primary or not ir_goggles and (not bright or is_weapon))
                and all(name for _, name in pieces)
            )
            if is_weapon and not primary:
                continue
            alpha = 1.0
            if explosion:
                # the any-hit's fade (world.comp's explosion_color)
                alpha = entity_alpha(entity.flags, entity.alpha)
            elif entity.flags & RF_TRANSLUCENT and all_primary:
                alpha = entity.alpha
            shell = shell_bits(entity.flags, ir_goggles) if all_primary and not explosion else 0
            for part, (pose, name) in enumerate(pieces):
                pose.alpha = alpha
                # Q2RTX gives glass no shell
                pose.shell = 0 if pose.transparency else shell
                if entity.id:
                    pose.motion_key = (entity.id, id(model), part)
                # GL3 uses skin RGB for opaque MD2s even when a PCX
                # palette contains transparent padding.
                if color_mode and name:
                    pose.skin = name
                    pose.entity_id = id(entity)
                    pose.primary = primary
                if viewer:
                    pose.viewer = True
                    pose.primary = False
                if is_weapon:
                    assert weapon is not None
                    view_weapon_pose(pose, refdef, weapon.gun_fov, weapon.hand == 1)
                    poses.append(pose)
                elif pose.skin or self.alias_shadows.value:
                    poses.append(pose)
        return poses

    def _effects(self, refdef: RefDef, tracer: WorldTracer,
                 settings: EffectSettings | None) -> Effects:
        """The refdef's particles, sprites and beams, as the settings switch
        them."""
        if settings is None:
            return Effects()
        return Effects(
            refdef_particles(refdef, np.asarray(self.palette), settings)
            if settings.particles else Quads.empty(),
            refdef_sprites(refdef, tracer.sprite_texture) if settings.sprites else Quads.empty(),
            refdef_beams(refdef, np.asarray(self.palette), settings)
            if settings.beams else Boxes.empty(),
            # Q2RTX lights the beams whether or not it draws them
            beam_lights(refdef, np.asarray(self.palette), settings, tracer.bsp),
        )

    def trace_view(
        self, refdef: RefDef, color_mode: float, all_primary: bool = False, *,
        sun: SunLight | None = None, exposure: float = 0.0, auto_exposure: bool = False,
        exposure_percentiles: tuple[float, float] = (70.0, 90.0),
        lightstyles: Sequence[LightStyle] | None = None,
        preview_lamp: bool = True,
        bloom: Bloom | None = None,
        tone_curve: ToneCurve | None = None,
        denoiser: Denoiser | None = None,
        filtered: bool = True,
        accumulate: float = 0.0,
        depth_of_field: DepthOfField | None = None,
        debug_views: DebugViews | None = None,
        refraction: Refraction | None = None,
        bounces: Bounces | None = None,
        specular: Specular | None = None,
        lighting: LightingSwitches | None = None,
        god_rays: GodRays | None = None,
        weapon: ViewWeapon | None = None,
        show_cameras: bool = True,
        effects: EffectSettings | None = None,
        light_stats: bool = True,
        fsr: Fsr | None = None,
        texture_lod_bias: float = 0.0,
        texture_filter: TextureFilter = TextureFilter.ANISOTROPIC,
        projection: Projection = Projection.RECTILINEAR,
    ) -> None:
        """Trace the refdef's view into the tracer's output (output_size).
        With a denoiser, it sets the filter and the denoise cvar is unused;
        without filtered (flt_enable 0) the denoiser's fields go through
        unfiltered, as Q2RTX's compositing.comp, and with accumulate (the
        photo mode's temporal_blend_factor) averaged over the frames.
        vkpt's output is the window's size where Q2RTX's TAAU (flt_taa 2)
        or FSR 1.0 (fsr's settings, off if None) upscales the trace; the
        preview's, where rtx_upscale asks.
        With weapon, the view weapon is traced (else the raster draws it).
        With effects, the particles, sprites and beams are traced as its
        switches say (else the raster draws them)."""
        tracer = self.tracer
        assert tracer is not None
        width, height = self.render_size(refdef.width, refdef.height)
        window = (refdef.width, refdef.height)
        if self.denoise is not None:
            denoise = bool(self.denoise.value)
        else:
            denoise = denoiser is not None
        fsr = fsr or Fsr()
        if self.upscale is None:
            # Q2RTX's evaluate_taa_settings: no TAA without the filter
            scaling = choose_scaling((width, height), window, denoise=denoise and filtered,
                                     taa=int(denoiser.taa) if denoiser is not None else 0,
                                     fsr=fsr)
        else:
            scaling = Scaling(window if self.upscale.value else None)
        tracer.resize(width, height, output_size=scaling.output_size,
                      upscaler=scaling.upscaler, sharpen=scaling.sharpen,
                      bloom=bloom is not None and bloom.enabled, tone_curve=tone_curve is not None,
                      denoise=denoise)
        tracer.trace(
            refdef_camera(refdef),
            dynamic_lights(refdef),
            denoise=denoise,
            reflections=bool(self.reflections.value),
            brushes=self._brush_instances(refdef, tracer),
            aliases=self._alias_shadows(refdef, color_mode, all_primary, weapon),
            sky_time=refdef.time,
            sun=sun,
            exposure=exposure,
            auto_exposure=auto_exposure,
            exposure_percentiles=exposure_percentiles,
            lightstyles=lightstyles,
            preview_lamp=preview_lamp,
            bloom=bloom,
            tone_curve=tone_curve,
            denoiser=denoiser,
            filtered=filtered,
            accumulate=accumulate,
            depth_of_field=depth_of_field,
            debug_views=debug_views,
            refraction=refraction,
            bounces=bounces,
            specular=specular,
            lighting=lighting,
            god_rays=god_rays,
            show_cameras=show_cameras,
            light_stats=light_stats,
            sharpness=fsr.sharpness,
            texture_lod_bias=texture_lod_bias,
            texture_filter=texture_filter,
            projection=projection,
            effects=self._effects(refdef, tracer, effects),
            effect_settings=effects,
        )
