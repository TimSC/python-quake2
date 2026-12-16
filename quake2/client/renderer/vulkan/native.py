"""The native Vulkan renderer (`vid_renderer vkpt`, Q2RTX's name): the traced
world and the 2D drawing in Vulkan, presented to the game window without
OpenGL.

The opaque world, brush models and alias models are traced; what the tracer
leaves out is rasterized over it (scene.py). Work in progress:
devdocs/rtx_plan.md.
"""

import itertools
import math
import time
from contextlib import ExitStack
from dataclasses import dataclass, field, fields, replace
from typing import Any

import numpy as np

from quake2.client import scene
from quake2.client.renderer import image_cache, interface, mesh
from quake2.client.renderer import light as renderer_light
from quake2.client.renderer.common import models as common_models
from quake2.client.renderer.common import startup as common_startup
from quake2.client.renderer.common.frame import VideoSize
from quake2.client.renderer.files import images as files_images
from quake2.client.renderer.files import pcx as files_pcx
from quake2.client.renderer.shared import ImageType, char_tex_coords
from quake2.client.renderer.vulkan.atmosphere import (
    FACE_EDGE,
    PLANETS,
    SUN_PRESET_NONE,
    Atmosphere,
    Planet,
    animate_sun,
    encode_sky,
    preset_sun_direction,
    sky_luminance,
)
from quake2.client.renderer.vulkan.buffer import Buffer, allocate_buffer
from quake2.client.renderer.vulkan.device import (
    ComputeDevice,
    SurfaceFactory,
    VulkanDeviceError,
    open_compute_device,
    vulkan_errors,
    window_surface_factory,
)
from quake2.client.renderer.vulkan.draw2d import WHITE, Draw2D
from quake2.client.renderer.vulkan.effects import EffectSettings
from quake2.client.renderer.vulkan.fog import FogVolumes
from quake2.client.renderer.vulkan.materials import (
    LUMINANCE,
    TRANSPARENT_KINDS,
    MaterialKind,
    surface_kind,
)
from quake2.client.renderer.vulkan.photo_mode import (
    PhotoMode,
    ReferenceMode,
    depth_of_field_enabled,
)
from quake2.client.renderer.vulkan.resolution import (
    MAX_SCALE_RANGE,
    MIN_SCALE_RANGE,
    TARGET_RANGE,
    VIEWSIZE_RANGE,
    DynamicResolution,
    ResolutionSettings,
    render_size,
)
from quake2.client.renderer.vulkan.scene import (
    DepthFill,
    SceneContext,
    SceneRaster,
    SurfaceSet,
    build_view,
    particle_texels,
    surface_mesh,
)
from quake2.client.renderer.vulkan.sky import SKY_EDGE, load_sky, sky_box_average, sky_rays
from quake2.client.renderer.vulkan.sky_layers import CloudSettings, SkyLayers
from quake2.client.renderer.vulkan.space import ENVIRONMENT_SCALE as SPACE_ENVIRONMENT_SCALE
from quake2.client.renderer.vulkan.space import PlanetMaps, bake_space
from quake2.client.renderer.vulkan.swapchain import (
    TIMEOUT,
    OffscreenTarget,
    Swapchain,
    SwapchainOutOfDateError,
)
from quake2.client.renderer.vulkan.textures import Samplers, Texture, TextureSets
from quake2.client.renderer.vulkan.traced import TracedWorld, ViewWeapon
from quake2.client.renderer.vulkan.world import (
    Bloom,
    BloomTransition,
    Bounces,
    DebugViews,
    Denoiser,
    DepthOfField,
    Fsr,
    GodRays,
    LightingSwitches,
    MenuBloom,
    Projection,
    Refraction,
    Specular,
    StaticSky,
    SunLight,
    TextureFilter,
    ToneCurve,
    thick_glass_enabled,
)
from quake2.client.scene import Entity, RefDef, RefImport
from quake2.engine import printing, protocol
from quake2.engine.filesystem import SearchPath
from quake2.engine.protocol import ERR_DROP, ERR_FATAL
from quake2.platform.windowing import Window, WindowError, WindowFlag
from quake2.shared.contents import SURF_NODRAW, SURF_SKY
from quake2.shared.effects import RDF_IRGOGGLES, RDF_NOWORLDMODEL, RDF_UNDERWATER
from quake2.shared.game_api import CVAR_ARCHIVE, CVAR_USERINFO
from quake2.shared.limits import MAX_QPATH

REF_VERSION = "Yamagi Quake II Python Vulkan path tracer (vkpt)"
MAX_IMAGES = 1024
BGRA8 = 44  # VK_FORMAT_B8G8R8A8_UNORM
FILL_TEXTURE = "***white***"
PARTICLE_TEXTURE = "***particle***"
# the images drawn by rasterizing (the tracer loads the world's textures and
# the traced models' skins itself; the walls are the translucent surfaces')
RASTER_IMAGES = (ImageType.PIC, ImageType.SKIN, ImageType.SPRITE, ImageType.WALL)
# the player menu's model view, with nothing traced in it (GL clears to grey)
NO_WORLD_GREY = 0.3
# Q2RTX's env_map(remove_sun): its physical sky, seen by light samples and
# indirect rays, is held under (1 - cos) * 200 of the angle to the sun.
SUN_CLIP = 200.0

# (the field, the cvar's name, its default, its flags)
CVARS = (
    ("r_vsync", "r_vsync", "1", CVAR_ARCHIVE),
    ("r_msaa_samples", "r_msaa_samples", "0", CVAR_ARCHIVE),
    ("r_retexturing", "r_retexturing", "1", CVAR_ARCHIVE),
    ("r_mode", "r_mode", "4", CVAR_ARCHIVE),
    ("r_customwidth", "r_customwidth", "1024", CVAR_ARCHIVE),
    ("r_customheight", "r_customheight", "768", CVAR_ARCHIVE),
    ("r_norefresh", "r_norefresh", "0", 0),
    ("r_drawentities", "r_drawentities", "1", 0),
    ("r_drawworld", "r_drawworld", "1", 0),
    ("r_fixsurfsky", "r_fixsurfsky", "0", CVAR_ARCHIVE),
    ("r_validation", "r_validation", "0", CVAR_ARCHIVE),
    ("r_nolerp_list", "r_nolerp_list",
     "pics/conchars.pcx pics/ch1.pcx pics/ch2.pcx pics/ch3.pcx", CVAR_ARCHIVE),
    ("r_lerp_list", "r_lerp_list", "", CVAR_ARCHIVE),
    ("r_2d_unfiltered", "r_2D_unfiltered", "0", CVAR_ARCHIVE),
    ("bilerp_chars", "pt_bilerp_chars", "0", CVAR_ARCHIVE),
    ("bilerp_pics", "pt_bilerp_pics", "0", CVAR_ARCHIVE),
    ("r_videos_unfiltered", "r_videos_unfiltered", "0", CVAR_ARCHIVE),
    ("vid_fullscreen", "vid_fullscreen", "0", CVAR_ARCHIVE),
    ("vid_gamma", "vid_gamma", "1.2", CVAR_ARCHIVE),
    # gl3_intensity and gl3_intensity_2D's role (both 1.5): the 2D drawing, the
    # traced view (which the GL3-composited preview draws as a 2D picture) and
    # the textured raster drawing
    ("intensity", "rtx_intensity", "1.5", CVAR_ARCHIVE),
    ("r_gunfov", "r_gunfov", "80", CVAR_ARCHIVE),
    # the client's (the player menu's), registered with its flags
    ("hand", "hand", "0", CVAR_USERINFO | CVAR_ARCHIVE),
    ("r_lightlevel", "r_lightlevel", "0", 0),
    ("r_modulate", "r_modulate", "1", CVAR_ARCHIVE),
    ("gl_polyblend", "gl_polyblend", "1", CVAR_ARCHIVE),
    # Q2RTX's sun and physical sky. physical_sky picks the sky: 0 is the map's sky box,
    # 1 Earth, 2 Stroggos; a sky bakes its own sunlight, so it works with rtx_sun 0.
    # physical_sky_brightness is the environment scale in stops. rtx_sun is this port's
    # manual sun (a directional light without a sky) for lighting comparisons; Q2RTX has
    # no equivalent, so it stays a port cvar. sun_preset aims the sun, and sun_latitude
    # is its latitude for the clock presets.
    ("physical_sky", "physical_sky", "2", 0),
    ("physical_sky_brightness", "physical_sky_brightness", "0", 0),
    ("envmap_brightness", "pt_envmap_brightness", "0.5", 0),
    ("envmap_desaturate", "pt_envmap_desaturate", "0.1", 0),
    # the physical sky's clouds: whether they're drawn, how much light they
    # scatter and stop, and their phase functions' forward bias for the sun
    # and for the sky's light
    ("physical_sky_draw_clouds", "physical_sky_draw_clouds", "1", 0),
    ("sky_scattering", "sky_scattering", "5.0", 0),
    ("sky_transmittance", "sky_transmittance", "10.0", 0),
    ("sky_phase_g", "sky_phase_g", "0.9", 0),
    ("sky_amb_phase_g", "sky_amb_phase_g", "0.3", 0),
    # the view from orbit, which the space maps' cfg files turn on
    ("physical_sky_space", "physical_sky_space", "0", 0),
    ("sun_enabled", "rtx_sun", "0", CVAR_ARCHIVE),
    ("sun_preset", "sun_preset", "5", CVAR_ARCHIVE),
    ("sun_latitude", "sun_latitude", "32.9", CVAR_ARCHIVE),
    ("sun_elevation", "sun_elevation", "45", 0),
    ("sun_azimuth", "sun_azimuth", "345", 0),
    # moves the manual sun (sun_preset 0) across the sky; 1 is a degree of
    # elevation every 3.6 seconds
    ("sun_animate", "sun_animate", "0", 0),
    # the limits, in stops, of the sky's luminance as Q2RTX weighs its sky
    # lights by it under the physical sky
    ("min_log_sky_luminance", "pt_min_log_sky_luminance", "-10", 0),
    ("max_log_sky_luminance", "pt_max_log_sky_luminance", "-3", 0),
    ("sun_angle", "sun_angle", "1.0", 0),
    ("sun_brightness", "sun_brightness", "10", 0),
    ("sun_red", "sun_color_r", "1.0", 0),
    ("sun_green", "sun_color_g", "1.0", 0),
    ("sun_blue", "sun_color_b", "1.0", 0),
    ("sun_bounce", "sun_bounce", "1.0", 0),
    ("tone_range", "tm_dyn_range_stops", "7", 0),
    ("tone_noise", "tm_noise_stops", "-12", 0),
    ("tone_sigma", "tm_slope_blur_sigma", "12", 0),
    ("tone_bias", "tm_exposure_bias", "-1", 0),
    ("tone_knee", "tm_knee_start", "0.6", 0),
    ("tone_white", "tm_white_point", "10", 0),
    ("tone_reinhard", "tm_reinhard", "0.5", 0),
    ("tone_up", "tm_exposure_speed_up", "2", 0),
    ("tone_down", "tm_exposure_speed_down", "1", 0),
    ("tone_noise_blend", "tm_noise_blend", "0.5", 0),
    ("tone_min_luminance", "tm_min_luminance", "0.0002", 0),
    ("tone_max_luminance", "tm_max_luminance", "1.0", 0),
    ("tone_enable", "tm_enable", "1", 0),
    ("blend_enable", "tm_blend_enable", "1", CVAR_ARCHIVE),
    ("blend_border", "tm_blend_scale_border", "1", 0),
    ("blend_center", "tm_blend_scale_center", "0", 0),
    ("blend_fade", "tm_blend_scale_fade_exp", "4", 0),
    ("blend_distance", "tm_blend_distance_factor", "1.2", 0),
    ("blend_max_alpha", "tm_blend_max_alpha", "0.2", 0),
    ("waterwarp", "pt_waterwarp", "0", CVAR_ARCHIVE),
    ("low_percentile", "tm_low_percentile", "70", 0),
    ("high_percentile", "tm_high_percentile", "90", 0),
    ("bloom", "bloom_enable", "1", 0),
    ("bloom_sigma", "bloom_sigma", "0.037", 0),
    ("bloom_intensity", "bloom_intensity", "0.002", 0),
    ("bloom_sigma_water", "bloom_sigma_water", "0.037", 0),
    ("bloom_intensity_water", "bloom_intensity_water", "0.2", 0),
    # Q2RTX's A-SVGF denoiser (registered with no flags, as Q2RTX's UBO
    # cvars). flt_enable replaces the preview's rtx_denoise.
    ("flt_enable", "flt_enable", "1", 0),
    *((f"flt_{setting.name}", f"flt_{setting.name}", f"{setting.default:g}", 0)
      for setting in fields(Denoiser)),
    # Q2RTX's FSR 1.0 (see world.Fsr), archived as Q2RTX's
    ("fsr_enable", "flt_fsr_enable", "0", CVAR_ARCHIVE),
    ("fsr_easu", "flt_fsr_easu", "1", CVAR_ARCHIVE),
    ("fsr_rcas", "flt_fsr_rcas", "1", CVAR_ARCHIVE),
    ("fsr_sharpness", "flt_fsr_sharpness", "0.2", CVAR_ARCHIVE),
    # Q2RTX's: the textures' level of detail, in mips (negative is sharper)
    ("texture_lod_bias", "pt_texture_lod_bias", "0", 0),
    # Q2RTX's photo mode, while the pause command pauses the game
    ("accumulation", "pt_accumulation_rendering", "1", CVAR_ARCHIVE),
    ("accumulation_frames", "pt_accumulation_rendering_framenum", "500", 0),
    # Q2RTX's depth of field
    ("dof", "pt_dof", "1", CVAR_ARCHIVE),
    # Q2RTX's debug views of the bloom and the tone mapping (DebugViews)
    ("bloom_debug", "bloom_debug", "0", 0),
    ("tm_debug", "tm_debug", "0", 0),
    # Q2RTX's render scale (the client's viewsize, which only shrinks the
    # view under the other renderers) and its dynamic resolution
    # (resolution.py)
    ("viewsize", "viewsize", "100", CVAR_ARCHIVE),
    ("drs_enable", "drs_enable", "0", CVAR_ARCHIVE),
    ("drs_target", "drs_target", "60", CVAR_ARCHIVE),
    ("drs_minscale", "drs_minscale", "50", 0),
    ("drs_maxscale", "drs_maxscale", "100", 0),
    ("drs_gain", "drs_gain", "20", 0),
    ("drs_adjust_up", "drs_adjust_up", "0.92", 0),
    ("drs_adjust_down", "drs_adjust_down", "0.98", 0),
    ("drs_last_scale", "drs_last_scale", "0", CVAR_ARCHIVE),
    ("aperture", "pt_aperture", "2", 0),
    ("aperture_angle", "pt_aperture_angle", "0", 0),
    ("aperture_type", "pt_aperture_type", "0", 0),
    ("focus", "pt_focus", "200", 0),
    ("nearest", "pt_nearest", "0", CVAR_ARCHIVE),
    ("projection", "pt_projection", "0", CVAR_ARCHIVE),
    # Q2RTX's reflections and refractions through water, slime, glass and
    # the TRANS walls: how many (0 to 10), and the extinction in water.
    ("reflect_refract", "pt_reflect_refract", "2", 0),
    # Q2RTX's thick glass: 0 off, 1 without the denoiser, 2 always
    ("thick_glass", "pt_thick_glass", "0", 0),
    ("water_density", "pt_water_density", "0.5", 0),
    ("caustics", "pt_caustics", "1", CVAR_ARCHIVE),
    # Q2RTX's indirect lighting: the bounce rays (0, 0.5, 1 or 2; archived,
    # as Q2RTX's), and the range of the sun's bounce light.
    ("num_bounce_rays", "pt_num_bounce_rays", "1", CVAR_ARCHIVE),
    ("sun_bounce_range", "pt_sun_bounce_range", "2000", 0),
    # Q2RTX's specular sampling (see world.Specular).
    ("direct_roughness_threshold", "pt_direct_roughness_threshold", "0.18", 0),
    ("fake_roughness_threshold", "pt_fake_roughness_threshold", "0.20", 0),
    ("specular_anti_flicker", "pt_specular_anti_flicker", "2", 0),
    ("sun_specular", "pt_sun_specular", "1.0", 0),
    ("specular_mis", "pt_specular_mis", "1", 0),
    ("ndf_trim", "pt_ndf_trim", "0.9", 0),
    ("toksvig", "pt_toksvig", "1", 0),
    # Q2RTX's switches for taking the lighting apart (see
    # world.LightingSwitches).
    ("direct_polygon_lights", "pt_direct_polygon_lights", "1", 0),
    ("direct_dyn_lights", "pt_direct_dyn_lights", "1", 0),
    ("direct_sun_light", "pt_direct_sun_light", "1", 0),
    ("indirect_polygon_lights", "pt_indirect_polygon_lights", "1", 0),
    ("indirect_dyn_lights", "pt_indirect_dyn_lights", "1", 0),
    ("roughness_override", "pt_roughness_override", "-1", 0),
    ("metallic_override", "pt_metallic_override", "-1", 0),
    ("bump_scale", "pt_bump_scale", "1.0", 0),
    # Q2RTX's security cameras on CAMERA monitors (see cameras.py).
    ("cameras", "pt_cameras", "1", 0),
    # Q2RTX's shadowing statistics for choosing lights (world.comp's
    # light_stats_share).
    ("light_stats", "pt_light_stats", "1", 0),
    # Q2RTX's god rays (see world.GodRays).
    ("god_rays", "gr_enable", "1", 0),
    ("god_rays_intensity", "gr_intensity", "2.0", 0),
    ("god_rays_eccentricity", "gr_eccentricity", "0.75", 0),
    # Q2RTX's traced particles, sprites and beams (see effects.py):
    # switched off, they aren't drawn, as Q2RTX's.
    ("particles", "pt_enable_particles", "1", 0),
    ("sprites", "pt_enable_sprites", "1", 0),
    ("beams", "pt_enable_beams", "1", 0),
    ("beam_width", "pt_beam_width", "1.0", 0),
    ("beam_softness", "pt_beam_softness", "1.0", 0),
    ("beam_lights", "pt_beam_lights", "1.0", 0),
    ("fog_brightness", "pt_fog_brightness", "0.01", 0),
    ("particle_size", "pt_particle_size", "0.5", 0),
    ("particle_softness", "pt_particle_softness", "0.7", 0),
    ("particle_brightness", "pt_particle_brightness", "100", 0),
    ("particle_emissive", "pt_particle_emissive", "10.0", 0),
)


@dataclass(slots=True)
class VkptCvars:
    """The renderer's cvars (made by register_cvars), by their fields in CVARS."""

    r_vsync: Any = None
    r_msaa_samples: Any = None
    r_retexturing: Any = None
    r_mode: Any = None
    r_customwidth: Any = None
    r_customheight: Any = None
    r_norefresh: Any = None
    r_drawentities: Any = None
    r_drawworld: Any = None
    r_fixsurfsky: Any = None
    r_validation: Any = None
    r_nolerp_list: Any = None
    r_lerp_list: Any = None
    r_2d_unfiltered: Any = None
    bilerp_chars: Any = None
    bilerp_pics: Any = None
    r_videos_unfiltered: Any = None
    vid_fullscreen: Any = None
    vid_gamma: Any = None
    intensity: Any = None
    r_gunfov: Any = None
    hand: Any = None
    r_lightlevel: Any = None
    r_modulate: Any = None
    gl_polyblend: Any = None
    physical_sky: Any = None
    physical_sky_brightness: Any = None
    envmap_brightness: Any = None
    envmap_desaturate: Any = None
    physical_sky_draw_clouds: Any = None
    sky_scattering: Any = None
    sky_transmittance: Any = None
    sky_phase_g: Any = None
    sky_amb_phase_g: Any = None
    physical_sky_space: Any = None
    sun_enabled: Any = None
    sun_preset: Any = None
    sun_latitude: Any = None
    sun_elevation: Any = None
    sun_azimuth: Any = None
    sun_animate: Any = None
    min_log_sky_luminance: Any = None
    max_log_sky_luminance: Any = None
    sun_angle: Any = None
    sun_brightness: Any = None
    sun_red: Any = None
    sun_green: Any = None
    sun_blue: Any = None
    sun_bounce: Any = None
    tone_range: Any = None
    tone_noise: Any = None
    tone_sigma: Any = None
    tone_bias: Any = None
    tone_knee: Any = None
    tone_white: Any = None
    tone_reinhard: Any = None
    tone_up: Any = None
    tone_down: Any = None
    tone_noise_blend: Any = None
    tone_min_luminance: Any = None
    tone_max_luminance: Any = None
    tone_enable: Any = None
    blend_enable: Any = None
    blend_border: Any = None
    blend_center: Any = None
    blend_fade: Any = None
    blend_distance: Any = None
    blend_max_alpha: Any = None
    waterwarp: Any = None
    low_percentile: Any = None
    high_percentile: Any = None
    bloom: Any = None
    bloom_sigma: Any = None
    bloom_intensity: Any = None
    bloom_sigma_water: Any = None
    bloom_intensity_water: Any = None
    reflect_refract: Any = None
    water_density: Any = None
    caustics: Any = None
    num_bounce_rays: Any = None
    sun_bounce_range: Any = None
    direct_roughness_threshold: Any = None
    fake_roughness_threshold: Any = None
    specular_anti_flicker: Any = None
    sun_specular: Any = None
    specular_mis: Any = None
    ndf_trim: Any = None
    toksvig: Any = None
    direct_polygon_lights: Any = None
    direct_dyn_lights: Any = None
    direct_sun_light: Any = None
    indirect_polygon_lights: Any = None
    indirect_dyn_lights: Any = None
    roughness_override: Any = None
    metallic_override: Any = None
    bump_scale: Any = None
    cameras: Any = None
    light_stats: Any = None
    god_rays: Any = None
    god_rays_intensity: Any = None
    god_rays_eccentricity: Any = None
    particles: Any = None
    sprites: Any = None
    beams: Any = None
    beam_width: Any = None
    beam_softness: Any = None
    beam_lights: Any = None
    fog_brightness: Any = None
    particle_size: Any = None
    particle_softness: Any = None
    particle_brightness: Any = None
    particle_emissive: Any = None
    flt_enable: Any = None
    fsr_enable: Any = None
    fsr_easu: Any = None
    fsr_rcas: Any = None
    fsr_sharpness: Any = None
    texture_lod_bias: Any = None
    accumulation: Any = None
    accumulation_frames: Any = None
    dof: Any = None
    thick_glass: Any = None
    bloom_debug: Any = None
    tm_debug: Any = None
    viewsize: Any = None
    drs_enable: Any = None
    drs_target: Any = None
    drs_minscale: Any = None
    drs_maxscale: Any = None
    drs_gain: Any = None
    drs_adjust_up: Any = None
    drs_adjust_down: Any = None
    drs_last_scale: Any = None
    aperture: Any = None
    aperture_angle: Any = None
    aperture_type: Any = None
    focus: Any = None
    nearest: Any = None
    projection: Any = None
    flt_taa: Any = None
    flt_taa_anti_sparkle: Any = None
    flt_taa_variance: Any = None
    flt_antilag_hf: Any = None
    flt_antilag_lf: Any = None
    flt_antilag_spec: Any = None
    flt_antilag_spec_motion: Any = None
    flt_atrous_depth: Any = None
    flt_atrous_deflicker_lf: Any = None
    flt_atrous_hf: Any = None
    flt_atrous_lf: Any = None
    flt_atrous_spec: Any = None
    flt_atrous_lum_hf: Any = None
    flt_atrous_normal_hf: Any = None
    flt_atrous_normal_lf: Any = None
    flt_atrous_normal_spec: Any = None
    flt_min_alpha_color_hf: Any = None
    flt_min_alpha_color_lf: Any = None
    flt_min_alpha_color_spec: Any = None
    flt_min_alpha_moments_hf: Any = None
    flt_scale_hf: Any = None
    flt_scale_lf: Any = None
    flt_scale_spec: Any = None
    flt_temporal_hf: Any = None
    flt_temporal_lf: Any = None
    flt_temporal_spec: Any = None
    flt_show_gradients: Any = None
    flt_fixed_albedo: Any = None
    flt_grad_weapon: Any = None
    flt_scale_overlay: Any = None


@dataclass(slots=True)
class Image:
    """A registered image (what find_pic and register_skin return). The pics,
    skins and sprites keep their texels, for the texture made when one is
    first drawn: the tracer loads the world's textures itself."""

    name: str = ""  # its game path, with the extension
    type: ImageType | int = 0
    width: int = 0
    height: int = 0
    registration_sequence: int = 0  # 0: the slot is free
    texture_chain: list[Any] | None = None  # (the model cache sets it)
    texnum: int = 0  # 0: the slot is free (image_cache's test)
    sl: float = 0.0
    tl: float = 0.0
    sh: float = 1.0
    th: float = 1.0
    has_alpha: bool = False
    nearest: bool = False  # drawn unfiltered
    pixels: np.ndarray | None = None  # RGBA rows, for the 2D drawing
    texture: Texture | None = None


@dataclass(slots=True)
class ModeState:
    prev_mode: int = 0  # the last mode that worked


@dataclass(slots=True)
class View:
    """The level's world model and the PVS cluster (common/models.py's)."""

    world_model: Any = None
    refdef: RefDef = field(default_factory=RefDef)
    cluster: int = -1
    old_cluster: int = -1


class WindowSurface:
    """The window the frames are presented to (the GL renderers' GLContext role)."""

    def __init__(self) -> None:
        self.window: Window | None = None
        self.high_dpi_aware = False
        self.vsync_active = False

    def drawable_size(self) -> tuple[int, int]:
        assert self.window is not None
        return self.window.drawable_size()

    def is_vsync_active(self) -> bool:
        return self.vsync_active


class Presentation:
    """The swapchain of the window and the pipelines for its render pass,
    made again with the window (resized, or remade for fullscreen)."""

    def __init__(self, device: ComputeDevice, window: Window, vsync: bool,
                 sets: TextureSets, sampler: Any) -> None:
        self.device, self.sets, self.sampler = device, sets, sampler
        self.offscreen: OffscreenTarget | None = None  # made when first needed
        self.generation = window.generation
        self.resources = ExitStack()
        with self.resources as resources:
            width, height = window.drawable_size()
            self.swapchain = Swapchain(device, width, height, vsync)
            resources.callback(self.swapchain.close)
            self.draw2d = Draw2D(device, resources, self.swapchain.render_pass, sets.layout)
            self.scene = SceneRaster(device, resources, self.swapchain.render_pass, sets.layout)
            self.resources = resources.pop_all()

    def offscreen_target(self) -> OffscreenTarget:
        """The off-screen view's target (for the view under water)."""
        if self.offscreen is None:
            with vulkan_errors(self.device.vk):
                self.offscreen = OffscreenTarget(self.device, self.swapchain, self.sets,
                                                 self.sampler)
            self.resources.callback(self.offscreen.close)
        return self.offscreen

    def close(self) -> None:
        self.resources.close()


def unshaded(value: float, gamma: float, intensity: float) -> float:
    """The colour that the 2D shader, brightening and gamma correcting, shows
    as value."""
    return value ** (1.0 / gamma) / intensity if intensity > 0 else value


class VkptRenderer(TracedWorld, common_startup.StartUp, common_models.Models):
    """The native Vulkan renderer: one is made each time it is loaded."""

    SET_MODE_NAME = "ref_vkpt::R_SetMode()"

    def __init__(self, imports: RefImport) -> None:
        self.ri = imports
        self.cvars = VkptCvars()
        self.state = ModeState()
        self.vid = VideoSize()
        self.view = View()
        self.context = WindowSurface()
        self.palette: list[tuple[int, int, int, int]] = [(0, 0, 0, 0)] * 256
        self.raw_palette = np.zeros((256, 4), dtype=np.uint8)
        self.images = image_cache.ImageCache(Image, MAX_IMAGES)
        self.texture_numbers = itertools.count(1)
        self.notexture: Image | None = None
        self.white: Image | None = None
        self.particle: Image | None = None
        self.draw_chars: Image | None = None
        self.lighting = renderer_light.PointLighting()
        # Q2RTX's models: an .md2's .md3, where the game data has one
        self.models = self.make_model_cache(lambda _model, _surface: None,
                                            lambda _model, _surface: None, md3=True)
        self.init_traced_world(denoise_cvar=False, trace_transparent=True,
                               asynchronous=True)
        # The RTX media pack, mounted in init() and unmounted in shutdown()
        self.media_search: SearchPath | None = None
        self.bloom_transition = BloomTransition()
        self.menu_bloom = MenuBloom()
        self.photo_mode = PhotoMode()
        self.reference_mode: ReferenceMode | None = None
        self.alpha_scale = 1.0  # set_alpha_scale's
        self.resolution = DynamicResolution()
        self.fog = FogVolumes()
        self.sky_box: tuple[tuple[np.ndarray, ...] | None, float, tuple[float, ...]] = (
            None, 0.0, (0.0, 0.0, 0.0),
        )
        self.atmosphere: Atmosphere | None = None
        self.atmosphere_key: tuple[int, SunLight, float, CloudSettings, bool] | None = None
        # the clouds and terrain the physical sky draws, loaded with its first
        # bake; without the media pack's files it's drawn without them
        self.sky_layers: SkyLayers | None = None
        self.sky_layers_loaded = False
        # the planet of the space view, loaded when a map first shows it
        self.planet_maps: PlanetMaps | None = None
        self.atmosphere_sun: SunLight | None = None
        # sun_animate's speed when it last changed, and the time it did
        self.sun_animate_speed = 0.0
        self.sun_animate_start = 0.0
        # The local time latched when the map loaded, for the clock sun presets.
        self.latched_time: float = time.time()

        self.device_resources = ExitStack()
        self.samplers: Samplers | None = None
        self.sets: TextureSets | None = None
        self.presentation: Presentation | None = None
        self.command: Any = None
        self.image_available: Any = None
        self.frame_done: Any = None
        # The last frame's drawing was submitted with frame_done and not
        # waited for: it is pending on the device (device.finish), and the
        # fence is reset before it is used again
        self.frame_pending = False
        self.scene_texture: Texture | None = None
        self.scene_traced = False  # the tracer's output is copied this frame
        self.raw_texture: Texture | None = None
        self.remake_presentation = False
        self.surface_generation = 0  # the window generation the surface was made for
        # the brush models' translucent faces, by (model, all faces)
        self.surface_meshes: dict[tuple[str, bool], SurfaceSet] = {}

    # The model cache's lightmaps: the tracer lights the world itself

    def begin_building_lightmaps(self, _model: Any) -> None:
        pass

    def create_surface_lightmap(self, _surface: Any) -> None:
        pass

    def end_building_lightmaps(self) -> None:
        pass

    # Starting and stopping

    def register_cvars(self) -> None:
        for name, cvar_name, default, flags in CVARS:
            setattr(self.cvars, name, self.ri.cvar_get(cvar_name, default, flags))
        self.ri.add_command("imagelist", self.image_list_command)
        self.ri.add_command("modellist", self.model_list_command)
        self.ri.add_command("screenshot", self.screenshot)
        self.ri.add_command("fog", self.fog_command)

    # The RTX media pack. Q2RTX searches q2rtx_media.pkz ahead of pak0.pak, so
    # its models, textures and sky LUTs take precedence over baseq2's. It is
    # mounted only for as long as this renderer lives, and unmounted again in
    # shutdown(), so gl1 and gl3 never see it.

    def _mount_media_pack(self) -> None:
        if not self.media_pack.string:
            return
        self.media_search = self.ri.add_pack(self.media_pack.string)
        if self.media_search is None:
            printing.printf("vkpt: rtx_media '%s' could not be mounted\n",
                            self.media_pack.string)

    def _unmount_media_pack(self) -> None:
        if self.media_search is not None:
            self.ri.remove_pack(self.media_search)
            self.media_search = None

    def init(self) -> bool:
        printing.printf(f"Refresh: {REF_VERSION}\n")
        printing.printf(f"Client: {protocol.YQ2VERSION}\n\n")
        self.palette[:] = files_pcx.load_palette(self.ri.load_file)
        self.set_palette(None)
        self.register_cvars()
        self._mount_media_pack()
        self.state.prev_mode = 4  # safe
        if not self.set_mode():
            printing.printf(f"{self.SET_MODE_NAME} - could not set the video mode\n")
            return False
        self.ri.menu_init()
        self.models.registration_sequence = 1
        self.init_models()
        checks = np.array([[0, 255], [255, 0]], dtype=np.uint8).repeat(4, 0).repeat(4, 1)
        self.notexture = self._new_image("***r_notexture***", ImageType.WALL,
                                         np.dstack([checks] * 3 + [np.full_like(checks, 255)]))
        self.white = self._new_image(FILL_TEXTURE, ImageType.PIC,
                                     np.full((1, 1, 4), 255, dtype=np.uint8))
        self.particle = self._new_image(PARTICLE_TEXTURE, ImageType.SPRITE, particle_texels())
        self.draw_chars = files_images.find_pic("conchars", self.find_image)
        if self.draw_chars is None:
            printing.error(ERR_FATAL, "vkpt: Couldn't load pics/conchars.pcx")
            return False
        printing.printf("\n")
        return True

    def shutdown(self) -> None:
        for command in ("modellist", "imagelist", "screenshot", "fog"):
            self.ri.remove_command(command)
        if self.resolution.current:
            # the next run starts near it
            self.ri.cvar_set("drs_last_scale", str(self.resolution.current))
        try:
            if self.device is not None:
                self.device.finish()
                self.device.vk.vkDeviceWaitIdle(self.device.handle)
            self.free_all_models()
            self.images.shutdown(self._free_texture)
            self.close_traced_world()
            self._close_texture("scene_texture")
            self._close_texture("raw_texture")
            self.shutdown_context()
        finally:
            self.device = None
            self.device_resources.close()
            self._unmount_media_pack()

    def prepare_for_window(self) -> int:
        return int(WindowFlag.VULKAN)

    def init_context(self, window: Window) -> bool:
        """Open the device on the window's surface (on the first window; a new
        window takes its new surface), and present to it."""
        if window is None:
            printing.error(ERR_FATAL, "R_InitContext() must not be called with NULL argument!")
            return False
        try:
            surface_factory = window_surface_factory(window)
            if self.device is None:
                self._open_device(surface_factory)
            else:
                with vulkan_errors(self.device.vk):
                    self.device.replace_surface(surface_factory)
            self.context.window = window
            self.surface_generation = window.generation
            self._make_presentation()
        except (VulkanDeviceError, WindowError) as error:
            printing.printf(f"vkpt: Vulkan presentation failed: {error}\n")
            return False
        window.set_title(f"{protocol.APPNAME} {protocol.YQ2VERSION} - Vulkan")
        return True

    def _open_device(self, surface_factory: SurfaceFactory) -> None:
        device = self.device_resources.enter_context(open_compute_device(surface_factory))
        self.device = device
        vk = device.vk
        resources = self.device_resources
        with vulkan_errors(vk):
            self.samplers = Samplers(device, resources)
            self.sets = TextureSets(device, resources)
            self.command = vk.vkAllocateCommandBuffers(
                device.handle,
                vk.VkCommandBufferAllocateInfo(
                    commandPool=device.command_pool,
                    level=vk.VK_COMMAND_BUFFER_LEVEL_PRIMARY,
                    commandBufferCount=1,
                ),
            )[0]
            self.image_available = vk.vkCreateSemaphore(
                device.handle, vk.VkSemaphoreCreateInfo(), None,
            )
            resources.callback(vk.vkDestroySemaphore, device.handle, self.image_available, None)
            self.frame_done = vk.vkCreateFence(device.handle, vk.VkFenceCreateInfo(), None)
            resources.callback(vk.vkDestroyFence, device.handle, self.frame_done, None)
        name = vk.vkGetPhysicalDeviceProperties(device.physical).deviceName
        printing.printf(f"vkpt: using {name}\n")

    def _make_presentation(self) -> None:
        """(Re)make the swapchain, for the window as it is now."""
        device, window, sets = self.device, self.context.window, self.sets
        assert device is not None and window is not None and sets is not None
        self._close_presentation()
        with vulkan_errors(device.vk):
            # Pyglet may recreate the native drawable when fullscreen changes.
            if window.generation != self.surface_generation:
                device.replace_surface(window_surface_factory(window))
                self.surface_generation = window.generation
            assert self.samplers is not None
            self.presentation = Presentation(device, window, bool(self.cvars.r_vsync.value),
                                             sets, self.samplers.linear)
        swapchain = self.presentation.swapchain
        self.context.vsync_active = swapchain.present_mode == device.vk.VK_PRESENT_MODE_FIFO_KHR
        self.remake_presentation = False

    def _close_presentation(self) -> None:
        if self.presentation is not None:
            if self.device is not None:
                self.device.finish()  # the last frame may still draw with it
            self.presentation.close()
            self.presentation = None

    def shutdown_context(self) -> None:
        """The window is going: nothing may present to it."""
        self._close_presentation()
        self.context.window = None

    # Images

    def _new_image(self, name: str, kind: ImageType, pixels: np.ndarray | None,
                   width: int = 0, height: int = 0) -> Image:
        if len(name) >= MAX_QPATH:
            printing.error(ERR_DROP, f'vkpt LoadPic: "{name}" is too long')
        _, image = self.images.free_slot("MAX_TEXTURES")
        image.name = name
        image.type = kind
        image.registration_sequence = self.models.registration_sequence
        image.texnum = next(self.texture_numbers)
        if pixels is not None:
            height, width = pixels.shape[:2]
            image.has_alpha = bool(np.any(pixels[..., 3] != 255))
        image.width, image.height = width, height
        image.pixels = pixels if kind in RASTER_IMAGES else None
        return image

    def load_pic(self, name: str, pic: Any, width: int, real_width: int, height: int,
                 real_height: int, _data_size: int, kind: ImageType, bits: int) -> Image:
        """An image from 8 bit (palette) or 32 bit (RGBA) texels; real_width and
        real_height are the original's size, for a high resolution replacement."""
        pixels = None
        if kind in RASTER_IMAGES:
            if bits == 8:
                indices = bytearray(pic[: width * height])
                if kind is ImageType.SKIN:
                    files_images.flood_fill_skin(indices, width, height, self.palette)
                image_cache.whiten_crosshair(name, indices, width, height, self.palette)
                pic = files_images.palette_to_rgba(indices, width, height, self.palette)
            count = width * height * 4
            flat = (pic.reshape(-1)[:count] if isinstance(pic, np.ndarray)
                    else np.frombuffer(bytes(pic[:count]), dtype=np.uint8))
            pixels = flat.astype(np.uint8, copy=False).reshape(height, width, 4)
        image = self._new_image(name, kind, pixels, width, height)
        image.nearest = image_cache.unfiltered(
            name, kind, self.cvars.r_2d_unfiltered.value != 0, self.cvars.r_lerp_list.string,
            self.cvars.r_nolerp_list.string,
        )
        if real_width and real_height:
            if real_width <= image.width and real_height <= image.height:
                image.width, image.height = real_width, real_height
            else:
                printing.dprintf(
                    f"Warning, image '{name}' has hi-res replacement smaller than the original! "
                    f"({image.width} x {image.height}) < ({real_width} x {real_height})\n")
        return image

    def find_image(self, name: str | None, kind: ImageType) -> Image | None:
        def load(full_name: str, base: str, ext: str) -> Any:
            return files_images.load_image_any_format(
                self.ri.load_file, full_name, base, ext, kind,
                self.cvars.r_retexturing.value, self.load_pic)

        return self.images.find(name, kind, self.models.registration_sequence, load,
                                bool(self.cvars.r_validation.value), "vkpt FindImage")

    def find_pic(self, name: str) -> Image | None:
        return files_images.find_pic(name, self.find_image)

    def pic_size(self, name: str) -> tuple[int, int]:
        """(-1, -1) if there's no such pic."""
        image = self.find_pic(name)
        return (-1, -1) if image is None else (image.width, image.height)

    def register_skin(self, name: str) -> Image | None:
        return self.find_image(name, ImageType.SKIN)

    def _free_texture(self, image: Image) -> None:
        if image.texture is not None:
            image.texture.close()

    def image_has_free_space(self) -> bool:
        return self.images.has_free_space(self.models.registration_sequence)

    def free_unused_images(self) -> None:
        keep = [image for image in (self.notexture, self.white, self.particle)
                if image is not None]
        self.images.free_unused(self.models.registration_sequence, keep, self._free_texture)

    def image_list_command(self) -> None:
        """imagelist: the loaded images (type, size, alpha)."""
        sequence = self.models.registration_sequence
        printing.printf("------------------\n")
        texels = used = 0
        for image in self.images.loaded():
            if not image.texnum:
                continue
            in_use = ""
            if image.registration_sequence == sequence:
                in_use = "*"
                used += 1
            texels += image.width * image.height
            kind = image_cache.TYPE_LETTERS.get(image.type, "?")
            texture_format = "RGBA" if image.has_alpha else "RGB "
            printing.printf(f" {kind}  {image.width:3} {image.height:3} {texture_format}: "
                            f"{image.name} {in_use}\n")
        printing.printf(f"Total texel count: {texels}\n")
        free = self.image_has_free_space()
        printing.printf(f"Used {used} of {self.images.max_used} images"
                        f"{', has free space' if free else ''}.\n")

    def _ui_sampler(self, image: Image) -> Any:
        assert self.samplers is not None
        if image is self.draw_chars:
            bilerp = int(self.cvars.bilerp_chars.value) != 0
        elif self.cvars.r_2d_unfiltered.value:
            # Keep Yamagi's picture filter overrides, including r_lerp_list.
            bilerp = not image.nearest
        else:
            bilerp = not image.nearest and int(self.cvars.bilerp_pics.value) != 0
        return self.samplers.linear if bilerp else self.samplers.nearest

    def _refresh_ui_samplers(self, device: ComputeDevice) -> None:
        chars, pics = self.cvars.bilerp_chars, self.cvars.bilerp_pics
        if not (chars.modified or pics.modified):
            return
        # A submitted frame can still read these descriptor sets.
        self._wait_frame(device)
        for image in self.images.loaded():
            if (image.type is ImageType.PIC and image.texture is not None
                    and (chars.modified if image is self.draw_chars else pics.modified)):
                image.texture.set_sampler(self._ui_sampler(image))
        chars.modified = pics.modified = False

    def _texture(self, image: Image) -> Texture | None:
        """The image's texture, made when it is first drawn."""
        if image.texture is None:
            if image.pixels is None or self.device is None:
                return None
            assert self.sets is not None and self.samplers is not None
            # mipmapped as GL3's are: all but the pics (the sky is traced)
            mipmapped = image.type is not ImageType.PIC
            samplers = self.samplers
            if mipmapped:
                sampler = samplers.mipmapped_nearest if image.nearest else samplers.mipmapped
            else:
                sampler = self._ui_sampler(image)
            with vulkan_errors(self.device.vk):
                texture = Texture(self.device, self.sets, sampler, image.pixels.shape[1],
                                  image.pixels.shape[0], mipmapped)
                texture.upload(image.pixels)
            image.texture = texture
        return image.texture

    def _close_texture(self, name: str) -> None:
        texture = getattr(self, name)
        if texture is not None:
            texture.close()
            setattr(self, name, None)

    # Registration

    def set_sky(self, name: str, rotate: float, axis: Any) -> None:
        if self.tracer is not None and self.tracer.sky_capacity:
            self.sky_box = load_sky(self._read, name[:MAX_QPATH - 1]), rotate, tuple(axis[:3])
            self.tracer.set_sky(*self.sky_box)
            self.atmosphere_key = None

    def translucent_surfaces(self, model: Any, whole: bool) -> SurfaceSet:
        """A brush model's translucent faces (with whole, all that are drawn),
        made once a level."""
        key = (model.name, whole)
        meshes = self.surface_meshes.get(key)
        if meshes is None:
            first = model.first_model_surface
            meshes = SurfaceSet.of([
                surface_mesh(model, surface)
                for surface in model.surfaces[first: first + model.num_model_surfaces]
                if not surface.texinfo.flags & (SURF_SKY | SURF_NODRAW)
                and (whole or self.surface_is_translucent(surface))
            ])
            self.surface_meshes[key] = meshes
        return meshes

    def surface_is_translucent(self, surface: Any) -> bool:
        """Whether Q2RTX draws this surface in its transparent pass: the
        resolved material kind is water, slime, glass or transparent
        (filter_static_transparent), which is the transparency flag alone
        when no material definition names the texture."""
        material = self.surface_material(surface.texinfo.image)
        return surface_kind(
            MaterialKind.REGULAR if material is None else material.kind,
            material is not None and material.is_light,
            surface.texinfo.flags,
        ) in TRANSPARENT_KINDS

    def begin_registration(self, map_name: str) -> None:
        # Q2RTX runs the map's config files first, so their cvar values
        # shape the traced world loaded below.
        # Q2RTX clears the fog volumes before the map's configs, which may
        # set them again
        self.fog.reset()
        self.exec_map_configs(map_name)
        self.surface_meshes.clear()
        self.bloom_transition = BloomTransition()
        self.atmosphere = None
        self.atmosphere_key = None
        self.sky_box = None, 0.0, (0.0, 0.0, 0.0)
        # Q2RTX latches the local time when the map loads, for the clock sun presets.
        self.latched_time = time.time()
        self.resolution.last_frame_world = False
        self.close_traced_world()
        super().begin_registration(map_name)
        self.load_traced_world(map_name, mounted_materials=True)

    # 2D drawing

    def _quad(self, image: Image, x: float, y: float, width: float, height: float,
              color: tuple[int, int, int, int] = WHITE) -> None:
        texture = self._texture(image)
        if texture is not None and self.presentation is not None:
            self.presentation.draw2d.quad(texture, x, y, width, height, image.sl, image.tl,
                                          image.sh, image.th, self._faded(color))

    def _fill(self, x: float, y: float, width: float, height: float,
              rgba: tuple[float, float, float, float]) -> None:
        assert self.white is not None
        color = tuple(max(0, min(255, round(c * 255))) for c in rgba)
        self._quad(self.white, x, y, width, height, color)  # type: ignore[arg-type]

    def _find_or_print(self, name: str) -> Image | None:
        image = self.find_pic(name)
        if image is None:
            printing.printf(f"Can't find pic: {name}\n")
        return image

    def draw_pic_scaled(self, x: int, y: int, name: str, factor: float) -> None:
        image = self._find_or_print(name)
        if image is not None:
            self._quad(image, x, y, image.width * factor, image.height * factor)

    def draw_pic_scaled_col(self, x: int, y: int, name: str, factor: float, color: Any) -> None:
        """A pic tinted with color (the crosshair)."""
        image = self._find_or_print(name)
        if image is not None:
            tint = tuple(max(0, min(255, round(c * 255))) for c in color[:3]) + (255,)
            self._quad(image, x, y, image.width * factor, image.height * factor,
                       tint)

    def draw_stretch_pic(self, x: int, y: int, w: int, h: int, name: str) -> None:
        image = self._find_or_print(name)
        if image is not None:
            self._quad(image, x, y, w, h)

    def set_alpha_scale(self, alpha: float) -> None:
        """The opacity of the 2D drawing that follows (Q2RTX's
        R_SetAlphaScale): the client's HUD's, which the photo mode fades."""
        self.alpha_scale = max(0.0, min(1.0, alpha))

    def _faded(self, color: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
        if self.alpha_scale >= 1.0:
            return color
        red, green, blue, alpha = color
        return red, green, blue, round(alpha * self.alpha_scale)

    def draw_char_scaled(self, x: int, y: int, num: int, scale: float) -> None:
        """An 8x8 character; one above the screen's top isn't drawn."""
        self._draw_char(x, y, num, scale, WHITE)

    def _draw_char(self, x: float, y: float, num: int, scale: float,
                   color: tuple[int, int, int, int]) -> None:
        chars = self.draw_chars
        if chars is None or y <= -8:
            return
        coords = char_tex_coords(chars, num)
        texture = self._texture(chars)
        if coords is None or texture is None or self.presentation is None:
            return
        size = 8 * scale
        self.presentation.draw2d.quad(texture, x, y, size, size, *coords,
                                      color=self._faded(color))

    def draw_tile_clear(self, x: int, y: int, w: int, h: int, name: str) -> None:
        """Repeats a tile over the rectangle, around a smaller view."""
        if w <= 0 or h <= 0:
            return
        image = self.find_pic(name)
        if image is None:
            printing.printf(f"vkpt Draw_TileClear(): Can't find pic: {name}\n")
            return
        texture = self._texture(image)
        if texture is None or self.presentation is None:
            return
        for x2 in range(0, w, image.width):
            tile_w = min(image.width, w - x2)
            for y2 in range(0, h, image.height):
                tile_h = min(image.height, h - y2)
                self.presentation.draw2d.quad(texture, x + x2, y + y2, tile_w, tile_h, 0.0, 0.0,
                                              tile_w / image.width, tile_h / image.height)

    def draw_fill(self, x: int, y: int, w: int, h: int, c: int) -> None:
        """A rectangle in palette colour c."""
        if c < 0 or c > 255:
            printing.error(ERR_FATAL, "Draw_Fill: bad color")
        r, g, b, _ = self.palette[c]
        self._fill(x, y, w, h, (r / 255, g / 255, b / 255, 1.0))

    def draw_fade_screen(self) -> None:
        self._fill(0, 0, self.vid.width, self.vid.height, (0, 0, 0, 0.6))

    def draw_stretch_raw(self, x: int, y: int, w: int, h: int, cols: int, rows: int,
                         data: Any, bits: int = 8) -> None:
        """A cinematic frame (8 bits through the cinematic palette, or RGBA)."""
        device, sets, samplers = self.device, self.sets, self.samplers
        if device is None or sets is None or samplers is None or self.presentation is None:
            return
        if bits == 32:
            pixels = np.frombuffer(bytes(data[: cols * rows * 4]), dtype=np.uint8)
        else:
            indices = np.frombuffer(bytes(data[: cols * rows]), dtype=np.uint8)
            pixels = self.raw_palette[indices]
        sampler = samplers.nearest if self.cvars.r_videos_unfiltered.value else samplers.linear
        with vulkan_errors(device.vk):
            texture = self.raw_texture
            if texture is None or (texture.width, texture.height) != (cols, rows):
                self._close_texture("raw_texture")
                texture = self.raw_texture = Texture(device, sets, sampler, cols, rows)
            else:
                texture.set_sampler(sampler)
            texture.upload(pixels)
        self.presentation.draw2d.quad(texture, x, y, w, h)

    def set_palette(self, palette: Any) -> None:
        """The palette for the cinematics: the given one, or the game's for None."""
        if palette is not None:
            self.raw_palette[:, :3] = np.frombuffer(bytes(palette[:768]),
                                                    dtype=np.uint8).reshape(256, 3)
        else:
            self.raw_palette[:, :3] = np.array(self.palette, dtype=np.uint8)[:, :3]
        self.raw_palette[:, 3] = 255

    # The 3D view

    def set_light_level(self, refdef: RefDef) -> None:
        """r_lightlevel, for the server: the brightest of the light at the view."""
        if refdef.rdflags & RDF_NOWORLDMODEL or self.view.world_model is None:
            return
        light = self.lighting.light_point(self.view.world_model, None, refdef.vieworg, refdef,
                                          self.cvars.r_modulate.value)
        self.cvars.r_lightlevel.value = 150 * float(max(light[0], light[1], light[2]))

    def light_point(self, entity: Entity, point: Any) -> np.ndarray:
        """The light on an entity at point (full light without a world)."""
        if self.view.world_model is None:
            return np.ones(3, dtype=np.float32)
        return self.lighting.light_point(self.view.world_model, entity, point, self.view.refdef,
                                         self.cvars.r_modulate.value)

    def render_frame(self, refdef: RefDef) -> None:
        if self.cvars.r_norefresh.value or refdef.width <= 0 or refdef.height <= 0:
            return
        if self.view.world_model is None and not refdef.rdflags & RDF_NOWORLDMODEL:
            printing.error(ERR_DROP, "R_RenderView: NULL worldmodel")
            return
        self.view.refdef = refdef
        # set again by this frame's trace, when it traces
        self.reference_mode = None
        x, y, width, height = refdef.x, refdef.y, refdef.width, refdef.height
        blend = tuple(float(c) for c in refdef.blend[:4])
        # under water, with Q2RTX's pt_waterwarp, the view is drawn off screen
        # and warped into place, with the blend mixed in whatever
        # gl_polyblend is, as GL3 does
        presentation = self.presentation
        underwater = (refdef.rdflags & (RDF_NOWORLDMODEL | RDF_UNDERWATER) == RDF_UNDERWATER
                      and bool(self.cvars.waterwarp.value))
        start = presentation.draw2d.mark() if underwater and presentation is not None else 0
        fill = None
        if refdef.rdflags & RDF_NOWORLDMODEL or self.tracer is None:
            gamma, intensity = self.cvars.vid_gamma.value, self.cvars.intensity.value
            grey = unshaded(NO_WORLD_GREY, 1.0 / gamma, intensity)
            self._fill(x, y, width, height, (grey, grey, grey, 1.0))
        elif self.cvars.r_drawworld.value:
            fill = self._trace(refdef)
        if fill is not None:
            # its time is the world's: the dynamic resolution may use it
            self.resolution.last_frame_world = True
            # the tone curve mixed the blend into the traced view, as Q2RTX's
            # tone mapping does (ToneCurve.blend)
            blend = (0.0, 0.0, 0.0, 0.0)
        self._raster(refdef, fill)
        self.set_light_level(refdef)
        if underwater and presentation is not None:
            if presentation.draw2d.warp(start, presentation.swapchain.extent, x, y, width,
                                        height, refdef.time, blend):  # type: ignore[arg-type]
                return
        if blend[3] and self.cvars.gl_polyblend.value:
            self._fill(x, y, width, height, blend)  # type: ignore[arg-type]
        self._draw_photo_progress(refdef)

    def _raster(self, refdef: RefDef, fill: DepthFill | None) -> None:
        """What the tracer doesn't draw, in its place among the 2D drawing."""
        presentation = self.presentation
        white, particle = self.white, self.particle
        if presentation is None or white is None or particle is None:
            return
        white_texture, particle_texture = self._texture(white), self._texture(particle)
        assert white_texture is not None and particle_texture is not None
        traced = set(self.traced_brushes)
        traced_translucent = False
        traced_effects = False
        if self.tracer is not None and fill is not None:
            traced |= self.tracer.primary_aliases
            traced_translucent = self.tracer.traces_transparent
            traced_effects = True
        context = SceneContext(
            texture=self._texture, white=white_texture, particle=particle_texture,
            palette=self.palette,
            light=lambda entity: mesh.shade_light(entity, self.light_point, refdef,
                                                  self.cvars.r_lightlevel, 0),
            notexture=self.notexture, intensity=self.cvars.intensity.value,
            gun_fov=self.cvars.r_gunfov.value, hand=self.cvars.hand.value, traced=traced,
            world_model=self._world_faces(refdef),
            draw_world=bool(self.cvars.r_drawworld.value),
            traced_translucent=traced_translucent,
            traced_effects=traced_effects,
            null_models=not traced_effects,
            translucent_surfaces=self.translucent_surfaces,
            light_point=lambda entity: self.light_point(entity, entity.origin),
            material_kind=self.material_kind,
        )
        # Q2RTX traces every 3D thing; under its other projections the
        # raster's rectilinear drawing would not line up with the traced
        # view, so it draws only where the projection is rectilinear
        draw_entities = bool(self.cvars.r_drawentities.value) and (
            fill is None or Projection.from_cvar(self.cvars.projection.value)
            is Projection.RECTILINEAR)
        view = build_view(refdef, context, fill, draw_entities)
        assert self.device is not None
        # the last frame's drawing reads the scene's buffers; this frame's
        # trace runs on meanwhile
        self._wait_frame(self.device)
        presentation.scene.prepare(view)
        scene = presentation.scene
        presentation.draw2d.view(lambda command, stream: scene.record(command, stream, view),
                                 view.vertex_bytes())

    def _world_faces(self, refdef: RefDef) -> Any:
        """The world's own faces: its first inline model, *0."""
        world = self.view.world_model
        if refdef.rdflags & RDF_NOWORLDMODEL or world is None or not world.submodels:
            return None
        return world.submodels[0]

    def _frame_sun(self, time: float) -> SunLight | None:
        """The frame's sun at refdef time (seconds), baking the physical sky
        anew when it, or the sun, changes."""
        cvars = self.cvars
        mode = int(cvars.physical_sky.value)
        tracer = self.tracer
        assert tracer is not None
        physical = 1 <= mode <= len(PLANETS) and bool(tracer.sky_capacity)
        manual = bool(cvars.sun_enabled.value)
        if not physical and self.atmosphere_key is not None:
            tracer.set_sky(*self.sky_box)
            self.atmosphere_key = None
        if not physical:
            self._static_sky(tracer)
            if not manual:
                return None

        # The preset aims the sun in both modes; a sky takes the sun's angular diameter
        # from its planet, the manual sun from sun_angle.
        azimuth, elevation = self._sun_direction()
        animating = self._sun_animated(time)
        if animating is not None:
            azimuth, elevation = animating
        diameter = PLANETS[mode - 1].angular_diameter if physical else cvars.sun_angle.value
        strength = max(0.0, cvars.sun_brightness.value)
        sun = SunLight(
            azimuth, elevation, diameter,
            (strength * max(0.0, cvars.sun_red.value), strength * max(0.0, cvars.sun_green.value),
             strength * max(0.0, cvars.sun_blue.value)),
            max(0.0, cvars.sun_bounce.value),
        )
        if not physical:
            return sun

        space = cvars.physical_sky_space.value > 0
        env_scale = self._environment_scale()
        clouds = CloudSettings(
            cvars.physical_sky_draw_clouds.value != 0, cvars.sky_scattering.value,
            cvars.sky_transmittance.value, cvars.sky_phase_g.value, cvars.sky_amb_phase_g.value,
        )
        moving = sun
        if animating is not None:
            # a moving sun bakes the sky at each whole degree it reaches, as
            # a bake takes seconds; its light and disc move smoothly
            sun = replace(sun, azimuth=round(azimuth), elevation=round(elevation))
        key = mode, sun, env_scale, clouds, space
        if self.atmosphere_key != key:
            planet = PLANETS[mode - 1]
            # Q2RTX's light colour: the sun cvars' (the preset's colour, here
            # a factor of it) times sun_brightness
            light = np.array(sun.color) * np.array(planet.sun_color)
            try:
                if space:
                    faces, direct = self._bake_space(sun, light)
                else:
                    faces, direct = self._bake_atmosphere(planet, sun, light * env_scale, clouds)
                # Q2RTX turns its physical sky with the map's sky box,
                # and the sun with it
                # Q2RTX picks its sky lights by the sky's luminance, within limits
                low, high = (math.exp2(cvars.min_log_sky_luminance.value),
                             math.exp2(cvars.max_log_sky_luminance.value))
                mass = max(low, min(high, sky_luminance(faces)))
                # its light samples and indirect rays clip the sky near
                # the sun at 200 times pt_env_scale (env_map's remove_sun)
                tracer.set_sky(faces, self.sky_box[1], self.sky_box[2], hdr=True,
                               sky_light_mass=mass, sun_clip=SUN_CLIP * env_scale)
                self.atmosphere_sun = replace(sun, color=direct, orbit=space)
            except (OSError, ValueError) as error:
                printing.printf(f"RTX atmosphere unavailable, using sky box: {error}\n")
                tracer.set_sky(*self.sky_box)
                self.atmosphere_sun = None
            self.atmosphere_key = key
        if self.atmosphere_sun is None:
            return moving if manual else None
        return replace(self.atmosphere_sun, azimuth=moving.azimuth, elevation=moving.elevation)

    def _environment_scale(self) -> float:
        """Q2RTX's pt_env_scale: two stops down at the default
        physical_sky_brightness, clamped to [-10, 2] stops; fixed in space."""
        cvars = self.cvars
        if cvars.physical_sky_space.value > 0:
            return SPACE_ENVIRONMENT_SCALE
        return math.exp2(max(-10.0, min(2.0, cvars.physical_sky_brightness.value)) - 2.0)

    def _static_sky(self, tracer: Any) -> None:
        """Q2RTX's static environment, with the physical sky off: the sky box
        times pt_envmap_brightness and pt_env_scale, desaturated, and its sky
        lights weighed by half the luminance of its mean stored colour times
        pt_env_scale (main.c's sky_radiance)."""
        cvars = self.cvars
        env_scale = self._environment_scale()
        tracer.static_sky = StaticSky(max(0.0, cvars.envmap_brightness.value) * env_scale,
                                      cvars.envmap_desaturate.value)
        faces = self.sky_box[0]
        if faces is not None:
            average = sky_box_average(faces) * env_scale * 0.5
            tracer.sky_light_mass = float(average @ LUMINANCE)

    def _sun_animated(self, time: float) -> tuple[float, float] | None:
        """The animated sun's azimuth and elevation, or None when it stands
        still. As Q2RTX, sun_animate moves only the manual sun
        (sun_preset 0), and the time runs from when sun_animate last changed."""
        cvars = self.cvars
        speed = cvars.sun_animate.value
        if speed != self.sun_animate_speed:
            self.sun_animate_speed = speed
            self.sun_animate_start = time
        if speed <= 0 or int(cvars.sun_preset.value) != SUN_PRESET_NONE:
            return None
        return animate_sun(cvars.sun_azimuth.value, cvars.sun_elevation.value,
                           time - self.sun_animate_start, speed)

    def _bake_atmosphere(
        self, planet: Planet, sun: SunLight, color: np.ndarray, clouds: CloudSettings,
    ) -> tuple[tuple[np.ndarray, ...], tuple[float, float, float]]:
        """The physical sky seen from the ground, and the sun's light through it."""
        if self.atmosphere is None or self.atmosphere.planet != planet:
            self.atmosphere = Atmosphere.load(self._read, planet)
        layers = self._sky_layers()
        # the terrain's detail wants the sky box's full size; the plain sky
        # is smooth enough for the bake's default
        edge = SKY_EDGE if layers is not None else FACE_EDGE
        return self.atmosphere.bake(
            sun.direction, (color[0], color[1], color[2]), edge, layers, clouds, sun.diameter)

    def _bake_space(
        self, sun: SunLight, light: np.ndarray,
    ) -> tuple[tuple[np.ndarray, ...], tuple[float, float, float]]:
        """Q2RTX's space view: the map's sky box with a planet in it."""
        if self.planet_maps is None:
            self.planet_maps = PlanetMaps.load(self._read)
        rays = sky_rays(SKY_EDGE)
        half_angle = math.radians(max(1.0, min(10.0, sun.diameter))) / 2
        radiance, direct = bake_space(rays, np.array(sun.direction), light, self.sky_box[0],
                                      self.planet_maps, math.cos(half_angle))
        faces = encode_sky(radiance * SPACE_ENVIRONMENT_SCALE)
        direct = direct * SPACE_ENVIRONMENT_SCALE
        return faces, (float(direct[0]), float(direct[1]), float(direct[2]))

    def _sky_layers(self) -> SkyLayers | None:
        """The physical sky's clouds and terrain, loaded once."""
        if not self.sky_layers_loaded:
            self.sky_layers_loaded = True
            try:
                self.sky_layers = SkyLayers.load(self._read)
            except (OSError, ValueError) as error:
                printing.printf(f"RTX sky clouds and terrain unavailable: {error}\n")
        return self.sky_layers

    def _sun_direction(self) -> tuple[float, float]:
        """The sun's azimuth and elevation in degrees, from sun_preset; see
        atmosphere.preset_sun_direction."""
        cvars = self.cvars
        return preset_sun_direction(int(cvars.sun_preset.value), cvars.sun_latitude.value,
                                    cvars.sun_azimuth.value, cvars.sun_elevation.value,
                                    self.latched_time)

    def _reference_mode(self, refdef: RefDef, sun: SunLight | None) -> ReferenceMode | None:
        """Q2RTX's photo mode, while the pause command pauses the game with
        pt_accumulation_rendering on. The view's size, camera and sun are
        its key: a change starts the average again."""
        paused = self.ri.paused_by_command is not None and self.ri.paused_by_command()
        cvars = self.cvars
        # Q2RTX's accumulation_cvar_changed: the depth of field restarts it
        lens = (cvars.dof.value, cvars.aperture.value, cvars.aperture_type.value,
                cvars.aperture_angle.value, cvars.focus.value)
        key = (refdef.x, refdef.y, refdef.width, refdef.height, tuple(refdef.vieworg),
               tuple(refdef.viewangles), refdef.fov_x, sun, lens)
        return self.photo_mode.evaluate(
            paused and self.cvars.accumulation.value > 0,
            self.cvars.accumulation_frames.value, self.cvars.reflect_refract.value, key,
        )

    def _draw_photo_progress(self, refdef: RefDef) -> None:
        """Q2RTX's progress line, centred above the view, with
        pt_accumulation_rendering 1, the HUD fading with it; with 2 the
        HUD is hidden at once."""
        if self.reference_mode is None:
            return
        mode = self.cvars.accumulation.value
        if mode == 2:
            self._set_hud_alpha(0.0)
            return
        if mode != 1:
            return
        text, alpha = self.photo_mode.progress(self.cvars.accumulation_frames.value)
        self._set_hud_alpha(alpha)
        if alpha <= 0.0:
            return
        scale = 2.0
        x = refdef.x + (refdef.width - len(text) * 8 * scale) / 2
        y = refdef.y + 60
        opacity = round(255 * alpha)
        lines = [(x, y, text)]
        if self.cvars.dof.value:
            # Q2RTX's lens settings, at the left; its freecam's mouse wheel
            # sets them, which the port doesn't have: the cvars do
            left, top = refdef.x + 10, refdef.y + refdef.height - 110
            lines += [(left, top, f"Focal Distance: {self.cvars.focus.value:.1f}"),
                      (left, top + 20, f"Aperture: {self.cvars.aperture.value:.2f}")]
        for color, offset in (((0, 0, 0, opacity), scale), ((255, 255, 255, opacity), 0.0)):
            for line_x, line_y, line in lines:
                for index, char in enumerate(line):
                    self._draw_char(line_x + index * 8 * scale + offset, line_y + offset,
                                    ord(char), scale, color)

    def _resolution_settings(self) -> ResolutionSettings:
        """The render scale's cvars, clamped as Q2RTX's change callbacks
        clamp them."""
        cvars = self.cvars
        for cvar, (low, high) in ((cvars.viewsize, VIEWSIZE_RANGE),
                                  (cvars.drs_target, TARGET_RANGE),
                                  (cvars.drs_minscale, MIN_SCALE_RANGE),
                                  (cvars.drs_maxscale, MAX_SCALE_RANGE)):
            if not cvar.modified:
                continue
            cvar.modified = False
            clamped = max(low, min(high, int(cvar.value)))
            if clamped != cvar.value:
                self.ri.cvar_set(cvar.name, str(clamped))
            if cvar is cvars.viewsize:
                printing.printf(f"Resolution scale: {clamped}%\n")
        return ResolutionSettings(
            viewsize=int(cvars.viewsize.value),
            enable=bool(int(cvars.drs_enable.value)),
            target=float(int(cvars.drs_target.value)),
            min_scale=int(cvars.drs_minscale.value),
            max_scale=int(cvars.drs_maxscale.value),
            adjust_up=cvars.drs_adjust_up.value,
            adjust_down=cvars.drs_adjust_down.value,
            gain=cvars.drs_gain.value,
            last_scale=int(cvars.drs_last_scale.value),
        )

    def _process_resolution(self) -> None:
        """Q2RTX's drs_process, at the start of each frame, from the last
        trace's GPU time."""
        accumulating = (self.cvars.accumulation.value > 0 and self.ri.paused_by_command is not None
                        and self.ri.paused_by_command())
        milliseconds = None
        if self.tracer is not None:
            milliseconds = self.tracer.gpu_milliseconds
            self.tracer.gpu_milliseconds = None
        self.resolution.process(self._resolution_settings(), accumulating, milliseconds)

    def render_size(self, width: int, height: int) -> tuple[int, int]:
        """Q2RTX's render extent: viewsize's percentage of the view, or the
        dynamic resolution's."""
        return render_size(width, height, self.resolution.scale(self._resolution_settings()))

    def _set_hud_alpha(self, alpha: float) -> None:
        if self.ri.set_hud_alpha is not None:
            self.ri.set_hud_alpha(alpha)

    def _draw_tone_debug(self) -> None:
        """Q2RTX's tm_debug text (vkpt_tone_mapping_draw_debug): the
        adapted luminance, at the bottom left of the window."""
        if not self.cvars.tm_debug.value or self.tracer is None or self.presentation is None:
            return
        adapted_ev = self.tracer.adapted_ev()
        if adapted_ev is None:
            return
        text = f"Adapted luminance: {2.0**adapted_ev:8.6f} (ev: {adapted_ev:f})"
        y = self.presentation.swapchain.extent[1] - 10
        for index, char in enumerate(text):
            self._draw_char(10 + index * 8, y, ord(char), 1.0, (255, 255, 255, 255))

    def _screen_blend(self, refdef: RefDef) -> tuple[float, float, float, float]:
        """The refdef's full-screen blend for the tone curve: Q2RTX's
        tm_blend_enable turns it off."""
        if not self.cvars.blend_enable.value:
            return (0.0, 0.0, 0.0, 0.0)
        red, green, blue, alpha = (float(value) for value in refdef.blend[:4])
        return (red, green, blue, alpha)

    def _trace(self, refdef: RefDef) -> DepthFill | None:
        """Trace the view and draw it (copied from the tracer's output on the
        GPU); the depth it gives the raster drawing."""
        device, sets, samplers = self.device, self.sets, self.samplers
        assert device is not None and sets is not None and samplers is not None
        try:
            # every opaque model is seen, even the bright ones GL3 would draw
            cvars = self.cvars
            # Q2RTX blurs the view under a pausing menu even with bloom off
            bloom = self.menu_bloom.sample(refdef.menu_mode, time.monotonic())
            if bloom is None and cvars.bloom.value:
                dry = Bloom(cvars.bloom_intensity.value, cvars.bloom_sigma.value)
                wet = Bloom(cvars.bloom_intensity_water.value, cvars.bloom_sigma_water.value)
                bloom = self.bloom_transition.sample(
                    dry, wet, refdef.time, bool(refdef.rdflags & RDF_UNDERWATER),
                )
            tone_curve = ToneCurve(
                display_range=cvars.tone_range.value,
                noise_floor=cvars.tone_noise.value,
                slope_sigma=cvars.tone_sigma.value,
                bias=cvars.tone_bias.value,
                knee=cvars.tone_knee.value,
                white_point=cvars.tone_white.value,
                reinhard_mix=cvars.tone_reinhard.value,
                speed_up=cvars.tone_up.value,
                speed_down=cvars.tone_down.value,
                noise_blend=cvars.tone_noise_blend.value,
                min_luminance=cvars.tone_min_luminance.value,
                max_luminance=cvars.tone_max_luminance.value,
                enabled=bool(cvars.tone_enable.value),
                blend=self._screen_blend(refdef),
                ir_goggles=bool(refdef.rdflags & RDF_IRGOGGLES),
                blend_border=cvars.blend_border.value,
                blend_center=cvars.blend_center.value,
                blend_fade=cvars.blend_fade.value,
                blend_distance=cvars.blend_distance.value,
                blend_max_alpha=cvars.blend_max_alpha.value,
            )
            # flt_enable 0 keeps the denoiser's fields, unfiltered, and no
            # TAA (Q2RTX's evaluate_taa_settings leaves AA_MODE_OFF)
            denoiser = Denoiser(**{
                setting.name: getattr(cvars, f"flt_{setting.name}").value
                for setting in fields(Denoiser)
            })
            sun = self._frame_sun(refdef.time)
            reference = self.reference_mode = self._reference_mode(refdef, sun)
            filtered = bool(cvars.flt_enable.value) and reference is None
            if not filtered:
                denoiser = replace(denoiser, taa=0.0)
            reflect_refract = (int(cvars.reflect_refract.value) if reference is None
                               else reference.reflect_refract)
            bounces = (Bounces(cvars.num_bounce_rays.value, cvars.sun_bounce_range.value)
                       if reference is None
                       else Bounces(reference.num_bounce_rays, reference.sun_bounce_range))
            anti_flicker, ndf_trim, lod_bias = (
                (cvars.specular_anti_flicker.value, cvars.ndf_trim.value,
                 cvars.texture_lod_bias.value) if reference is None
                else (reference.specular_anti_flicker, reference.ndf_trim,
                      reference.texture_lod_bias)
            )
            self.trace_view(
                refdef, 2, all_primary=True, sun=sun,
                exposure_percentiles=(cvars.low_percentile.value, cvars.high_percentile.value),
                lightstyles=refdef.lightstyles,
                preview_lamp=False,
                bloom=bloom,
                tone_curve=tone_curve,
                denoiser=denoiser,
                filtered=filtered,
                accumulate=0.0 if reference is None else reference.blend,
                depth_of_field=DepthOfField(
                    cvars.aperture.value, cvars.focus.value, cvars.aperture_type.value,
                    cvars.aperture_angle.value,
                ) if depth_of_field_enabled(cvars.dof.value, reference is not None, filtered,
                                            cvars.projection.value) else None,
                debug_views=DebugViews(int(cvars.bloom_debug.value), int(cvars.tm_debug.value)),
                refraction=Refraction(reflect_refract,
                                      max(0.0, cvars.water_density.value),
                                      cvars.caustics.value != 0,
                                      thick_glass_enabled(cvars.thick_glass.value, filtered)),
                bounces=bounces,
                specular=Specular(
                    cvars.direct_roughness_threshold.value,
                    cvars.fake_roughness_threshold.value,
                    anti_flicker,
                    cvars.sun_specular.value,
                    cvars.specular_mis.value != 0,
                    ndf_trim,
                    cvars.toksvig.value,
                ),
                lighting=LightingSwitches(
                    direct_polygon_lights=cvars.direct_polygon_lights.value,
                    direct_dynamic_lights=cvars.direct_dyn_lights.value,
                    direct_sun=cvars.direct_sun_light.value,
                    indirect_polygon_lights=cvars.indirect_polygon_lights.value,
                    indirect_dynamic_lights=cvars.indirect_dyn_lights.value,
                    roughness_override=cvars.roughness_override.value,
                    metallic_override=cvars.metallic_override.value,
                    bump_scale=cvars.bump_scale.value,
                ),
                # Q2RTX turns god rays off in space: they'd show outside
                # the station too
                god_rays=GodRays(
                    cvars.god_rays.value != 0 and not (sun is not None and sun.orbit),
                    cvars.god_rays_intensity.value,
                    cvars.god_rays_eccentricity.value,
                ),
                weapon=ViewWeapon(cvars.r_gunfov.value, int(cvars.hand.value)),
                # Q2RTX shows the cameras only with reflections and
                # refractions on; otherwise the monitors are screens.
                show_cameras=cvars.cameras.value != 0 and reflect_refract > 0,
                light_stats=cvars.light_stats.value != 0,
                fsr=Fsr(int(cvars.fsr_enable.value), cvars.fsr_easu.value != 0,
                        cvars.fsr_rcas.value != 0, cvars.fsr_sharpness.value),
                texture_lod_bias=lod_bias,
                texture_filter=TextureFilter.from_cvar(cvars.nearest.value),
                projection=Projection.from_cvar(cvars.projection.value),
                effects=EffectSettings(
                    particles=cvars.particles.value != 0,
                    sprites=cvars.sprites.value != 0,
                    beams=cvars.beams.value != 0,
                    particle_size=cvars.particle_size.value,
                    softness=cvars.particle_softness.value,
                    brightness=cvars.particle_brightness.value,
                    emissive=cvars.particle_emissive.value,
                    beam_width=cvars.beam_width.value,
                    beam_softness=cvars.beam_softness.value,
                    beam_lights=cvars.beam_lights.value,
                    fog_volumes=self.fog.rows(),
                    fog_brightness=cvars.fog_brightness.value,
                ),
            )
        except (ValueError, VulkanDeviceError) as error:
            printing.printf(f"vkpt: tracing failed, the world is not drawn: {error}\n")
            self.close_traced_world()
            return None
        tracer = self.tracer
        assert tracer is not None
        width, height = tracer.output_size
        texture = self.scene_texture
        if texture is None or (texture.width, texture.height) != (width, height):
            self._close_texture("scene_texture")
            with vulkan_errors(device.vk):
                texture = self.scene_texture = Texture(device, sets, samplers.linear, width,
                                                       height)
        self.scene_traced = True
        if self.presentation is not None:
            # Q2RTX shows its traced view as it is: no vid_gamma or intensity.
            self.presentation.draw2d.quad(texture, refdef.x, refdef.y, refdef.width,
                                          refdef.height, graded=False)
        return DepthFill(tracer.surface_history, tracer.width, tracer.height,
                         math.tan(math.radians(refdef.fov_x) * 0.5),
                         math.tan(math.radians(refdef.fov_y) * 0.5), tracer.field_swap)

    # Frames

    def begin_frame(self, _camera_separation: float) -> None:
        self.scene_traced = False
        self.alpha_scale = 1.0
        self._process_resolution()
        if self.cvars.r_vsync.modified:
            self.cvars.r_vsync.modified = False
            self.remake_presentation = True
        window = self.context.window
        if window is None or self.device is None:
            return
        presentation = self.presentation
        if (presentation is None or self.remake_presentation
                or presentation.generation != window.generation
                or presentation.swapchain.extent != window.drawable_size()):
            try:
                self._make_presentation()
            except SwapchainOutOfDateError:
                self._close_presentation()  # minimized: nothing is drawn
            except (VulkanDeviceError, WindowError) as error:
                printing.printf(f"vkpt: could not present to the window: {error}\n")
                self._close_presentation()
        if self.presentation is not None:
            self._refresh_ui_samplers(self.device)
            self.presentation.draw2d.begin()

    def end_world_renderpass(self) -> bool:
        return True

    def end_frame(self) -> None:
        presentation, device = self.presentation, self.device
        if presentation is None or device is None:
            return
        # Q2RTX's R_EndFrame draws it over the HUD
        if self.scene_traced:
            self._draw_tone_debug()
        try:
            with vulkan_errors(device.vk):
                self._draw_frame(device, presentation)
        except SwapchainOutOfDateError:
            self.remake_presentation = True
        except VulkanDeviceError as error:
            printing.printf(f"vkpt: frame failed: {error}\n")
            self.remake_presentation = True

    def fog_command(self) -> None:
        """fog: set the fog volumes (see fog.FogVolumes.command)."""
        args = [self.ri.argv(index) for index in range(1, self.ri.argc())]
        # "here" is where the last view was, as Q2RTX's vkpt_refdef
        self.fog.command(args, lambda: self.view.refdef.vieworg.tolist())

    def screenshot(self) -> None:
        """screenshot: draw the last frame again, and keep its pixels (the
        command runs between frames, while the frame's quads are still there)."""
        presentation, device = self.presentation, self.device
        if presentation is None or device is None:
            printing.printf("vkpt: nothing to take a screenshot of\n")
            return
        width, height = presentation.swapchain.extent
        vk = device.vk
        try:
            with vulkan_errors(vk), allocate_buffer(
                device, width * height * 4, vk.VK_BUFFER_USAGE_TRANSFER_DST_BIT,
                host_visible=True,
            ) as capture:
                self._draw_frame(device, presentation, capture)
                device.finish()
                with capture.mapped() as mapped:
                    pixels = np.frombuffer(bytes(mapped[:]), dtype=np.uint8)
        except (SwapchainOutOfDateError, VulkanDeviceError) as error:
            printing.printf(f"vkpt: screenshot failed: {error}\n")
            return
        rgb = screenshot_rgb(pixels, width, height, presentation.swapchain.format)
        self.ri.write_screenshot(width, height, 3, rgb)

    def _wait_frame(self, device: ComputeDevice) -> None:
        """Wait for the last frame's drawing, and the work submitted before
        it, but not for what came after (this frame's trace)."""
        if self.frame_pending:
            device.vk.vkWaitForFences(device.handle, 1, [self.frame_done], True, TIMEOUT)
            device.vk.vkResetFences(device.handle, 1, [self.frame_done])
            self.frame_pending = False

    def _draw_frame(self, device: ComputeDevice, presentation: Presentation,
                    capture: Buffer | None = None) -> None:
        """Draw the frame's quads and present them; the image is copied into
        capture (RGBA or BGRA rows, top first) too, for a screenshot."""
        vk = device.vk
        # one frame drawn at a time: this frame's uploads and command buffer
        # reuse what the last one reads. Its trace runs on, and the frame
        # runs on while the CPU builds the next, up to the next trace.
        self._wait_frame(device)
        swapchain = presentation.swapchain
        index, suboptimal = swapchain.acquire(self.image_available)
        command = self.command
        vk.vkResetCommandBuffer(command, 0)
        vk.vkBeginCommandBuffer(command, vk.VkCommandBufferBeginInfo(
            flags=vk.VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT,
        ))
        if self.scene_traced and self.scene_texture is not None and self.tracer is not None:
            # the trace's writes (an earlier submission on the queue) before
            # the copy reads its output and the depth fill its history
            vk.vkCmdPipelineBarrier(
                command, vk.VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                vk.VK_PIPELINE_STAGE_TRANSFER_BIT | vk.VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT,
                0, 1,
                [vk.VkMemoryBarrier(srcAccessMask=vk.VK_ACCESS_SHADER_WRITE_BIT,
                                    dstAccessMask=vk.VK_ACCESS_TRANSFER_READ_BIT
                                    | vk.VK_ACCESS_SHADER_READ_BIT)],
                0, None, 0, None,
            )
            self.scene_texture.record_copy(command, self.tracer.output)
        width, height = swapchain.extent
        gamma, intensity = 1.0 / self.cvars.vid_gamma.value, self.cvars.intensity.value
        presentation.scene.gamma = gamma
        draw2d = presentation.draw2d
        draw2d.prepare()
        target = presentation.offscreen_target() if draw2d.offscreen else None
        draw2d.record_offscreen(command, target, gamma, intensity)
        vk.vkCmdBeginRenderPass(
            command,
            vk.VkRenderPassBeginInfo(
                renderPass=swapchain.render_pass,
                framebuffer=swapchain.framebuffers[index],
                renderArea=vk.VkRect2D(offset=vk.VkOffset2D(x=0, y=0),
                                       extent=vk.VkExtent2D(width=width, height=height)),
                pClearValues=[
                    vk.VkClearValue(color=vk.VkClearColorValue(float32=[0.0, 0.0, 0.0, 1.0])),
                    vk.VkClearValue(depthStencil=vk.VkClearDepthStencilValue(depth=1.0)),
                ],
            ),
            vk.VK_SUBPASS_CONTENTS_INLINE,
        )
        draw2d.record(command, width, height, gamma, intensity, target)
        vk.vkCmdEndRenderPass(command)
        if capture is not None:
            record_capture(vk, command, swapchain.images[index], width, height, capture)
        vk.vkEndCommandBuffer(command)
        vk.vkQueueSubmit(device.queue, 1, [vk.VkSubmitInfo(
            pWaitSemaphores=[self.image_available],
            pWaitDstStageMask=[vk.VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT],
            pCommandBuffers=[command],
            pSignalSemaphores=[swapchain.rendered[index]],
        )], self.frame_done)
        self.frame_pending = True
        device.pending.append([])  # self.command is reused, not freed
        presented = swapchain.present(index)
        if suboptimal or not presented:
            self.remake_presentation = True


def record_capture(vk: Any, command: Any, image: Any, width: int, height: int,
                   capture: Buffer) -> None:
    """Copy a presentable swapchain image into a buffer, and give it back for
    presenting."""
    stages = (
        vk.VK_PIPELINE_STAGE_TRANSFER_BIT | vk.VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT,
        vk.VK_PIPELINE_STAGE_TRANSFER_BIT | vk.VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT,
    )

    def barrier(old: int, new: int, source: int, destination: int) -> None:
        vk.vkCmdPipelineBarrier(
            command, *stages, 0, 0, None, 0, None, 1,
            [vk.VkImageMemoryBarrier(
                srcAccessMask=source, dstAccessMask=destination, oldLayout=old, newLayout=new,
                srcQueueFamilyIndex=vk.VK_QUEUE_FAMILY_IGNORED,
                dstQueueFamilyIndex=vk.VK_QUEUE_FAMILY_IGNORED, image=image,
                subresourceRange=vk.VkImageSubresourceRange(
                    aspectMask=vk.VK_IMAGE_ASPECT_COLOR_BIT, levelCount=1, layerCount=1,
                ),
            )],
        )

    present, transfer = vk.VK_IMAGE_LAYOUT_PRESENT_SRC_KHR, vk.VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL
    barrier(present, transfer, vk.VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT,
            vk.VK_ACCESS_TRANSFER_READ_BIT)
    vk.vkCmdCopyImageToBuffer(command, image, transfer, capture.handle, 1, [
        vk.VkBufferImageCopy(
            imageSubresource=vk.VkImageSubresourceLayers(
                aspectMask=vk.VK_IMAGE_ASPECT_COLOR_BIT, layerCount=1,
            ),
            imageExtent=vk.VkExtent3D(width=width, height=height, depth=1),
        )
    ])
    barrier(transfer, present, vk.VK_ACCESS_TRANSFER_READ_BIT, 0)


def screenshot_rgb(pixels: np.ndarray, width: int, height: int, image_format: int) -> bytes:
    """RGB rows, top first, from a swapchain image's RGBA or BGRA rows."""
    rgba = pixels[: width * height * 4].reshape(height, width, 4)
    channels = (2, 1, 0) if image_format == BGRA8 else (0, 1, 2)
    return np.ascontiguousarray(rgba[..., channels]).tobytes()


def get_ref_api(imports: RefImport) -> interface.Renderer:
    """The renderer for `vid_renderer vkpt`."""
    renderer = VkptRenderer(imports)
    imports.request_restart(scene.RestartKind.NO)
    return interface.Renderer(
        init=renderer.init,
        shutdown=renderer.shutdown,
        prepare_for_window=renderer.prepare_for_window,
        init_context=renderer.init_context,
        get_drawable_size=renderer.context.drawable_size,
        shutdown_context=renderer.shutdown_context,
        is_vsync_active=renderer.context.is_vsync_active,
        begin_registration=renderer.begin_registration,
        register_model=renderer.register_model,
        register_skin=renderer.register_skin,
        set_sky=renderer.set_sky,
        end_registration=renderer.end_registration,
        render_frame=renderer.render_frame,
        find_pic=renderer.find_pic,
        pic_size=renderer.pic_size,
        draw_pic_scaled=renderer.draw_pic_scaled,
        draw_pic_scaled_col=renderer.draw_pic_scaled_col,
        draw_stretch_pic=renderer.draw_stretch_pic,
        draw_char_scaled=renderer.draw_char_scaled,
        draw_tile_clear=renderer.draw_tile_clear,
        draw_fill=renderer.draw_fill,
        draw_fade_screen=renderer.draw_fade_screen,
        draw_stretch_raw=renderer.draw_stretch_raw,
        set_palette=renderer.set_palette,
        begin_frame=renderer.begin_frame,
        end_world_renderpass=renderer.end_world_renderpass,
        end_frame=renderer.end_frame,
        path_traced=True,
        set_alpha_scale=renderer.set_alpha_scale,
    )
