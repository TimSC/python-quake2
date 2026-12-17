"""Build and trace the static BSP scene with Vulkan ray queries."""

import math
import struct
from collections.abc import Callable, Hashable, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import astuple, dataclass, field, replace
from enum import Enum, IntEnum, IntFlag
from pathlib import Path
from typing import Any

import numpy as np

from q2data.bsp import Bsp, SurfaceFlags, point_clusters, point_leaf
from q2data.errors import FormatError
from q2data.pcx import load_palette
from q2data.pictures import load_picture
from q2data.wal import load_wal
from quake2.client.renderer.shared import ImageType
from quake2.client.renderer.vulkan.acceleration import (
    AccelerationBuild,
    TriangleInstance,
    acceleration_address,
    instance_data,
    prepare_instance_buffer,
    prepare_triangle_geometry,
)
from quake2.client.renderer.vulkan.alias import (
    ANIMATION_RECORD_ROWS,
    NORMAL_ROW,
    SHADOW_ONLY_INSTANCE,
    SURFACE_ROWS,
    AliasGeometry,
    AliasShadow,
    AliasTexture,
    MeshBuffer,
    PoseBlend,
    TracedMesh,
    animation_record,
    load_alias_geometry,
    load_mesh_buffer,
    pose_points,
    stock_rows,
    translucent_flags,
)
from quake2.client.renderer.vulkan.alias import SPECULAR_ROW as RECORD_SPECULAR_ROW
from quake2.client.renderer.vulkan.buffer import Buffer, allocate_buffer
from quake2.client.renderer.vulkan.cameras import MAX_CAMERAS, SecurityCamera, face_cameras
from quake2.client.renderer.vulkan.device import ComputeDevice, vulkan_errors
from quake2.client.renderer.vulkan.effects import (
    BEAM_CAPACITY,
    BEAM_RECORD_ROWS,
    EFFECT_RECORD_BYTES,
    EFFECTS_MASK,
    PARTICLE_CAPACITY,
    SPRITE_CAPACITY,
    Boxes,
    EffectGeometry,
    Effects,
    EffectSettings,
    Quads,
)
from quake2.client.renderer.vulkan.fog import FOG_VOLUME_ROWS, MAX_FOG_VOLUMES
from quake2.client.renderer.vulkan.light_lists import (
    LIGHT_POLY_VEC4S,
    MAX_LIGHT_LIST_NODES,
    EmissiveRegion,
    build_light_lists,
    clipped_light_triangles,
    cluster_points,
    emissive_region,
    inject_model_lights,
    join_pvs,
    model_light_cluster,
    pvs_matrix,
    see_through_pairs,
    srgb_to_linear,
    triangle_clusters,
    union_region,
)
from quake2.client.renderer.vulkan.materials import (
    DEFAULT_SURFACE_LIGHTS,
    Material,
    MaterialKind,
    Mirror,
    RtxMaterials,
    SurfaceLights,
    as_surface_light,
    surface_kind,
    surface_light_textures,
    with_surface_lights,
)
from quake2.client.renderer.vulkan.mesh import (
    TRANSPARENCY_FLOWING,
    Transparency,
    WorldMesh,
    world_mesh,
)
from quake2.client.renderer.vulkan.model_lights import (
    MAX_MODEL_LIGHTS,
    LightPoly,
    ModelMesh,
    extract_model_lights,
    instance_model_lights,
)
from quake2.client.renderer.vulkan.query import ComputePass, create_query_pipelines, dispatch_query
from quake2.client.renderer.vulkan.sky import SKY_TEXTURE_BYTES
from quake2.client.renderer.vulkan.sky_lights import bounce_sky_geometry, lava_lights
from quake2.client.renderer.vulkan.textures import mip_chain, mip_levels
from quake2.client.scene import (
    MAX_DLIGHTS,
    MAX_ENTITIES,
    MAX_LIGHTSTYLES,
    DynamicLight,
    LightStyle,
)
from quake2.engine import printing
from quake2.shared.contents import CONTENTS_LAVA, CONTENTS_SLIME, CONTENTS_WATER
from quake2.shared.vectors import angle_vectors

# std430: camera, lights, history, previous camera, materials, then sky rotation and faces.
HISTORY_ROW = 4 + 2 * MAX_DLIGHTS
MATERIAL_ROW = HISTORY_ROW + 5
SKY_ROW = MATERIAL_ROW + 1
SUN_ROW = SKY_ROW + 7
DISPLAY_ROW = SUN_ROW + 2
POST_ROW = DISPLAY_ROW + 1
TONE_ROW = POST_ROW + 1
# the full-screen blend the tone pass mixes in, two rows (see ToneCurve)
BLEND_ROW = TONE_ROW + 3
# how much the IR goggles turn the picture red (tone_curve.comp's colorize)
IR_GOGGLES_COLORIZE = 0.8
# Q2RTX's tm_min_luminance and tm_max_luminance: the limits of the auto
# exposure's luminance, in stops (see ToneCurve)
LUMINANCE_ROW = BLEND_ROW + 2
# the image's sizes and FSR's settings, two rows (see Scaling.write)
SCALE_ROW = LUMINANCE_ROW + 1
# Q2RTX's debug views: bloom_debug and tm_debug (see DebugViews)
DEBUG_ROW = SCALE_ROW + 2
STYLE_ROW = DEBUG_ROW + 1
PREVIOUS_STYLE_ROW = STYLE_ROW + MAX_LIGHTSTYLES // 4
FILTER_ROW = PREVIOUS_STYLE_ROW + MAX_LIGHTSTYLES // 4
# the last row's x is Q2RTX's temporal_blend_factor (the photo mode's)
FILTER_ROWS = 9
# Reflection and refraction: the bounces, the time, the camera's medium and
# the water density.
REFRACT_ROW = FILTER_ROW + FILTER_ROWS
# Q2RTX's most reflection and refraction bounces (main.c)
MAX_REFLECT_REFRACT = 10
# Q2RTX's tex_invalid_texture_image: a model skin with no picture is
# traced in it
INVALID_TEXTURE = np.array([[[255, 0, 255, 255]]], dtype=np.uint8)
# the water normal map's atlas descriptor, and the world's transparent
# instance (see WorldTracer.transparent_world); the second row's w is
# pt_caustics (see Refraction)
TRANSPARENT_ROW = REFRACT_ROW + 1
# the diffuse bounces (see Bounces)
BOUNCE_ROW = TRANSPARENT_ROW + 2
# the specular sampling settings, two rows (see Specular)
SPECULAR_ROW = BOUNCE_ROW + 1
# the god rays and the world's box, two rows (see GodRays)
GOD_RAYS_ROW = SPECULAR_ROW + 2
# the security cameras: how many are shown (0 with pt_cameras off), then
# each camera's frustum, four rows (see cameras.SecurityCamera.frustum)
CAMERA_ROW = GOD_RAYS_ROW + 2
# the traced effects, two rows: pt_particle_softness, pt_particle_brightness,
# whether any are traced, and their records' index in world.comp's
# triangles[], as uint bits; then pt_beam_softness (see EffectSettings and
# WorldTracer.effect_record_offset)
EFFECTS_ROW = CAMERA_ROW + 1 + 4 * MAX_CAMERAS
# Q2RTX's fog volumes, four rows each (see fog.FogVolume.rows), their
# colours scaled by pt_fog_brightness
FOG_ROW = EFFECTS_ROW + 2
# Q2RTX's blue noise (blue_noise.py): its texels' offset in the atlas and
# whether there is any, as uint bits
NOISE_ROW = FOG_ROW + MAX_FOG_VOLUMES * FOG_VOLUME_ROWS
# The instances' motion (see instance_motion): where its rows start in
# world.comp's surface_clusters[] and how many instances have one, as uint
# bits
MOTION_ROW = NOISE_ROW + 1
# Q2RTX's light_counts_history: where the last frame's light list lengths
# start in world.comp's cluster_offsets[], as uint bits
# its rows: the lengths' start, then the static lists' offsets' start, the
# size of a frame's shadowing statistics (0 with pt_light_stats off) and
# this frame's statistics (of LIGHT_STATS_REGIONS)
LIGHT_COUNTS_ROW = MOTION_ROW + 1
# Q2RTX's light_stats buffers (world.comp's LightStats binding): two counts
# for each of six orientations per static list entry, in three regions
LIGHT_STATS_BINDING = 16
LIGHT_STATS_REGIONS = 3
LIGHT_STATS_PER_ENTRY = 12
# Q2RTX's pt_nearest, the walls' and skins' texture filter (see
# TextureFilter), and pt_projection (see Projection)
VIEW_ROW = LIGHT_COUNTS_ROW + 1
# Q2RTX's switches for taking the lighting apart, two rows (see
# LightingSwitches)
LIGHTING_ROW = VIEW_ROW + 1
# Q2RTX's depth of field (see DepthOfField)
DOF_ROW = LIGHTING_ROW + 2
FRAME_ROWS = DOF_ROW + 1
# the tone curve's words: the histogram, the curve, the adapted EV and the
# histogram's tallest bin
TONE_BUFFER_WORDS = 128 + 129 + 1 + 1
# a host-visible word the tone pass writes the adapted EV to, for tm_debug
TONE_FEEDBACK_BINDING = 17
FRAME_BYTES = FRAME_ROWS * 16
ADAPTED_EXPOSURE_OFFSET = DISPLAY_ROW * 16 + 4
HISTORY_LIMIT = 64
SURFACE_VECTORS = SURFACE_ROWS
HISTORY_BYTES_PER_PIXEL = 64
REFLECTION_BYTES_PER_PIXEL = 16
UPSCALE_HISTORY_BYTES_PER_PIXEL = 16
# With the denoiser, each traced frame keeps seventeen vec4 rows per pixel
# (see asvgf.comp), then one vec4 per 3x3 gradient stratum.
DENOISE_FRAME_BYTES_PER_PIXEL = 17 * 16
# The TAA's output, PQ encoded as half floats, by output pixel: two
# buffers, the frame's and the previous one (asvgf.comp's TaaHistory)
TAA_HISTORY_BYTES_PER_PIXEL = 8
DENOISE_STRATUM_BYTES = 16
# The denoiser's own images: four vec4 rows per pixel and five per stratum.
DENOISE_SCRATCH_BYTES_PER_PIXEL = 4 * 16
DENOISE_SCRATCH_BYTES_PER_STRATUM = 5 * 16
GRADIENT_DOWNSCALE = 3
def _halton(base: int, index: int) -> float:
    fraction, result = 1.0, 0.0
    while index > 0:
        fraction /= base
        result += fraction * (index % base)
        index //= base
    return result


# Q2RTX's TAA jitter: the Halton (2, 3) sequence about the pixel's centre,
# 128 offsets, one a frame.
TAA_JITTER = tuple((_halton(2, index + 1) - 0.5, _halton(3, index + 1) - 0.5)
                   for index in range(128))
SUBPIXEL_JITTER = (
    (-3 / 8, -1 / 8), (1 / 8, 3 / 8), (3 / 8, -3 / 8), (-1 / 8, 1 / 8),
    (3 / 8, 1 / 8), (-1 / 8, -3 / 8), (-3 / 8, 3 / 8), (1 / 8, -1 / 8),
)
# The instance masks: the opaque world and models, and Q2RTX's transparent
# surfaces (AS_FLAG_TRANSPARENT), which only the camera's rays and the
# reflected or refracted rays see.
OPAQUE_MASK = 0x03
TRANSPARENT_MASK = 0x04
# Borrow the reserved geometry index for hits without material records.
BOUNCE_SKY_MASK = 0x40
SKY_INSTANCE = 4
SKY_LIGHT_INSTANCE = 8
SKY_LIGHT_INDEX_SHIFT = 4
# Q2RTX's water normal map (main.c's water_normal_texture).
WATER_NORMAL_TEXTURE = "textures/water_n.tga"
ALIAS_SURFACE_BYTES = 4 * 1024 * 1024
ALIAS_TEXTURE_BYTES = 4 * 1024 * 1024

type TextureDescriptor = tuple[int, int, int]
# What _update_model_lights compares to know whether the lists changed: each
# instanced light's cluster, skin, material and style.
type ModelLightKey = tuple[int, bytes, tuple[float, ...], float]


def atlas_texels(pixels: np.ndarray, srgb: bool = False) -> np.ndarray:
    """A texture's texels as the atlas holds them: RGBA packed in little
    endian words, rows top first, each mipmap after the last down to 1x1
    (world.comp finds the levels from the width and height). Colour textures
    (srgb) have their mipmaps averaged as linear light."""
    if pixels.shape[2] == 3:
        pixels = np.dstack((pixels, np.full(pixels.shape[:2], 255, dtype=pixels.dtype)))
    rgba = np.ascontiguousarray(pixels, dtype=np.uint8)
    height, width = rgba.shape[:2]
    levels = mip_chain(rgba, mip_levels(width, height), srgb)
    return np.concatenate([np.ascontiguousarray(level).view("<u4").ravel() for level in levels])


def normalized_normal_map(pixels: np.ndarray) -> np.ndarray:
    """A material's normal map as Q2RTX uploads it (normalize_normal_map.comp,
    before its mipmaps are made): each texel's normal, X and Y biased to
    [0, 1] and Z unsigned, brought to unit length, and a zero one made
    straight up. The alpha (the metalness) is kept."""
    if pixels.shape[2] == 3:
        pixels = np.dstack((pixels, np.full(pixels.shape[:2], 255, dtype=pixels.dtype)))
    normals = pixels[..., :3].astype(np.float32) / 255.0
    normals[..., :2] = normals[..., :2] * 2.0 - 1.0
    length = np.linalg.norm(normals, axis=-1, keepdims=True)
    normals = np.where(length > 0.0, normals / np.where(length > 0.0, length, 1.0),
                       np.array([0.0, 0.0, 1.0], dtype=np.float32))
    normals[..., :2] = normals[..., :2] * 0.5 + 0.5
    result = np.array(pixels, dtype=np.uint8)
    result[..., :3] = np.clip(np.rint(normals * 255.0), 0, 255)
    return result


# A picture's RGBA pixels by name, loaded as a model skin or a sprite.
type SkinLoader = Callable[[str, ImageType], np.ndarray | None]


def trace_size(width: int, height: int, percent: float | None) -> tuple[int, int]:
    """Scale both axes of the view by the same percentage."""
    scale = max(25.0, min(100.0, 50.0 if percent is None else percent)) / 100.0
    return max(1, math.floor(width * scale + 0.5)), max(1, math.floor(height * scale + 0.5))


def _emissive_light_stats(
    pixels: np.ndarray | None,
) -> tuple[tuple[float, float, float], bool, float]:
    """Q2RTX's per-image emissive statistics (``textures.c``), computed from a
    skin's emissive map when the skin is loaded.

    Returns the mean sRGB-decoded colour of the non-zero texels normalised by
    their bounding-box area, whether every texel is emissive, and the bounding
    box's texture-coordinate area — the three values ``extract_model_lights``
    bakes into model light polygons.
    """
    if pixels is None:
        return (0.0, 0.0, 0.0), False, 0.0
    rgb = pixels[..., :3].astype(np.float32) / 255.0
    linear = srgb_to_linear(rgb)
    nonzero = linear.sum(axis=2) > 0.0
    if not nonzero.any():
        return (0.0, 0.0, 0.0), False, 0.0
    height, width = nonzero.shape
    ys, xs = np.nonzero(nonzero)
    box_width = int(xs.max() - xs.min() + 1)
    box_height = int(ys.max() - ys.min() + 1)
    light_color = tuple(float(v) for v in linear[nonzero].sum(axis=0) / (box_width * box_height))
    entire = bool(
        xs.min() == 0 and ys.min() == 0
        and xs.max() == width - 1 and ys.max() == height - 1
    )
    texcoord_area = box_width / width * box_height / height
    return light_color, entire, texcoord_area


@dataclass(slots=True)
class PreviewCamera:
    """Quake coordinates and degrees, independent of the window system."""

    origin: tuple[float, float, float]
    angles: tuple[float, float, float]
    fov_x: float = 90.0
    fov_y: float | None = None


@dataclass(frozen=True, slots=True)
class StaticSky:
    """Q2RTX's static environment, the sky box it shows with the physical
    sky off (env_map's ENVIRONMENT_STATIC): its linear colour desaturated by
    pt_envmap_desaturate, then times scale, pt_envmap_brightness times
    pt_env_scale. The default leaves the sky box as it is."""

    scale: float = 1.0
    desaturate: float = 0.0

    def write(self, frame: np.ndarray) -> None:
        frame[VIEW_ROW, 2:] = self.scale, self.desaturate


@dataclass(frozen=True, slots=True)
class SunLight:
    """A distant disk, with linear RGB irradiance and angular diameter in degrees."""

    azimuth: float
    elevation: float
    diameter: float
    color: tuple[float, float, float]
    bounce: float = 1.0
    # Seen from orbit the sun never sets (Q2RTX's physical_sky_space)
    orbit: bool = False

    @property
    def direction(self) -> tuple[float, float, float]:
        elevation, azimuth = math.radians(self.elevation), math.radians(self.azimuth)
        horizontal = math.cos(elevation)
        return horizontal * math.cos(azimuth), horizontal * math.sin(azimuth), math.sin(elevation)

    def write(self, frame: np.ndarray, axis: Sequence[float] | np.ndarray = (0.0, 0.0, 1.0),
              angle: float = 0.0) -> None:
        """Write the sun's rows; it turns with the sky by angle (radians)
        about axis, as Q2RTX's sky matrix carries it into the world. A sun
        below the horizon, or without light, keeps its direction, which
        the sky's sun clip still uses (Q2RTX's sun_direction_envmap), but no
        disc (radius cosine 0) and no colour."""
        direction = self.direction
        radius = math.radians(max(1.0, min(10.0, self.diameter))) * 0.5
        below = direction[2] < -math.sin(radius) and not self.orbit
        if angle:
            d, a = np.asarray(direction), np.asarray(axis)
            c, s = math.cos(angle), math.sin(angle)
            direction = tuple(d * c + np.cross(a, d) * s + a * (a @ d) * (1 - c))
        if below or not any(self.color):
            frame[SUN_ROW] = (*direction, 0.0)
            return
        frame[SUN_ROW] = (*direction, math.cos(radius))
        frame[SUN_ROW + 1] = (*self.color, self.bounce)


@dataclass(frozen=True, slots=True)
class Bloom:
    """Blend strength and Gaussian sigma as a fraction of render height."""

    intensity: float
    sigma: float

    @property
    def enabled(self) -> bool:
        return self.intensity > 0.0 and self.sigma > 0.0


@dataclass(slots=True)
class BloomTransition:
    """Q2RTX uses the wet intensity immediately and fades it out on resurfacing."""

    previous_time: float | None = None
    wet_fraction: float = 0.0

    def sample(self, dry: Bloom, wet: Bloom, time: float, underwater: bool) -> Bloom:
        elapsed = 0.0 if self.previous_time is None else max(0.0, time - self.previous_time)
        self.previous_time = time
        if underwater:
            self.wet_fraction = min(1.0, self.wet_fraction + 3.0 * elapsed)
            return Bloom(wet.intensity, dry.sigma)
        self.wet_fraction = max(0.0, self.wet_fraction - 3.0 * elapsed)
        wet_amount = self.wet_fraction
        return Bloom(dry.intensity + wet_amount * (wet.intensity - dry.intensity),
                     dry.sigma + wet_amount * (wet.sigma - dry.sigma))


@dataclass(slots=True)
class MenuBloom:
    """Q2RTX's blur of the view behind a menu that pauses the game
    (vkpt_bloom_update's menu mode): the bloom alone, at full strength, its
    sigma growing to 0.03 of the height over 150 ms. It runs on the real
    clock, as the game's stands still then."""

    start: float | None = None

    def sample(self, menu: bool, now: float) -> Bloom | None:
        """The menu's bloom at ``now`` (seconds), or None out of the menu."""
        if not menu:
            self.start = None
            return None
        if self.start is None:
            self.start = now
        phase = min(max((now - self.start) / 0.150, 0.0), 1.0)
        return Bloom(1.0, phase**0.25 * 0.03)


@dataclass(frozen=True, slots=True)
class ToneCurve:
    """Q2RTX's SDR curve controls, in photographic stops where applicable."""

    display_range: float = 7.0
    noise_floor: float = -12.0
    slope_sigma: float = 12.0
    bias: float = -1.0
    knee: float = 0.6
    white_point: float = 10.0
    reinhard_mix: float = 0.5
    speed_up: float = 2.0
    speed_down: float = 1.0
    noise_blend: float = 0.5
    # Q2RTX's full-screen blend (the refdef's damage, pickup and underwater
    # colour), mixed into the HDR before the curve as tone_mapping_apply.comp
    # does: brought to the adapted luminance, at most blend_max_alpha
    # opaque, and fading from blend_center at the screen's centre to
    # blend_border at its edge (tm_blend_*).
    blend: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    blend_border: float = 1.0
    blend_center: float = 0.0
    blend_fade: float = 4.0
    blend_distance: float = 1.2
    blend_max_alpha: float = 0.2
    # Under the IR goggles (RDF_IRGOGGLES), Q2RTX tints the picture red at
    # 0.8 strength (main.c's fs_colorize), keeping each pixel's luminance.
    ir_goggles: bool = False
    # tm_min_luminance and tm_max_luminance: the scene's metered luminance
    # is held between them before the eye adapts to it. Set equal, they
    # fix the exposure.
    min_luminance: float = 0.0002
    max_luminance: float = 1.0
    # tm_enable 0 leaves the picture unmapped (Q2RTX skips its tone mapping
    # passes): its HDR image, the linear light times 128, clipped at 1, with
    # none of the blend or the goggles' tint, which tone mapping applies.
    enabled: bool = True

    def write(self, frame: np.ndarray, elapsed: float) -> None:
        frame[TONE_ROW] = (max(0.01, min(32.0, self.display_range)), self.noise_floor,
                           max(0.0, self.slope_sigma), elapsed)
        frame[TONE_ROW + 1] = (self.bias, max(0.0, min(0.999, self.knee)),
                               max(1.001, self.white_point), max(0.0, min(1.0, self.reinhard_mix)))
        frame[TONE_ROW + 2] = (max(0.0, self.speed_up), max(0.0, self.speed_down),
                               max(0.0, min(1.0, self.noise_blend)),
                               IR_GOGGLES_COLORIZE if self.ir_goggles else 0.0)
        red, green, blue, alpha = self.blend
        frame[BLEND_ROW] = (red, green, blue, max(0.0, min(alpha, self.blend_max_alpha)))
        frame[BLEND_ROW + 1] = (self.blend_border, self.blend_center, self.blend_fade,
                                max(0.1, self.blend_distance))
        # in stops; a maximum below the minimum is taken as the minimum
        lowest = math.log2(max(self.min_luminance, 1e-10))
        frame[LUMINANCE_ROW, :3] = (
            lowest, max(lowest, math.log2(max(self.max_luminance, 1e-10))), float(self.enabled),
        )


# Q2RTX shades every dlight as a sphere, of the radius the client gives it
# (scene.DynamicLight.radius: 10 from V_AddLight, the explosions' from
# their light curves). The engine's dlight intensity field is Yamagi's
# dl->radius, which Q2RTX's add_dlights turns into a colour scale:
# VectorScale(color, intensity / 25, color).
DLIGHT_COLOR_SCALE = 1.0 / 25.0


def _frame_data(
    camera: PreviewCamera,
    width: int,
    height: int,
    lights: Sequence[DynamicLight],
    preview_lamp: bool = True,
) -> np.ndarray:
    frame = np.zeros((FRAME_ROWS, 4), dtype="<f4")
    LightingSwitches().write(frame)
    frame[0, :3] = camera.origin
    frame[0, 3], frame[1, 3] = width, height
    forward, right, up = [0.0] * 3, [0.0] * 3, [0.0] * 3
    angle_vectors(camera.angles, forward, right, up)
    frame[1:4, :3] = (forward, right, up)
    horizontal = math.tan(math.radians(camera.fov_x) * 0.5)
    vertical = (
        horizontal * height / width
        if camera.fov_y is None
        else math.tan(math.radians(camera.fov_y) * 0.5)
    )
    frame[2, :3] *= horizontal
    frame[3, :3] *= vertical
    frame[2, 3] = min(len(lights), MAX_DLIGHTS)
    frame[3, 3] = preview_lamp
    for i, light in enumerate(lights[:MAX_DLIGHTS]):
        frame[4 + 2 * i, :3] = light.origin
        frame[4 + 2 * i, 3] = light.radius
        frame[5 + 2 * i, :3] = light.color * (light.intensity * DLIGHT_COLOR_SCALE)
    return frame


def _world_data(
    read: Callable[[str], bytes],
    bsp: Bsp,
    meshes: Sequence[WorldMesh],
    overrides: RtxMaterials | None = None,
    surface_lights: SurfaceLights = DEFAULT_SURFACE_LIGHTS,
) -> tuple[np.ndarray, np.ndarray]:
    """The meshes' surface records and the texel atlas."""
    surfaces = _world_surfaces(read, bsp, meshes, overrides, surface_lights)
    return surfaces.triangles, surfaces.texels


class SurfaceTraits(IntFlag):
    """An opaque surface's traits, in its record's vertex normals' spare
    float (world.comp's TRAIT_*)."""

    # Q2RTX's perturb_tex_coord: the texture scrolls (MATERIAL_FLAG_FLOWING)
    FLOWING = 1
    # and turbulates, as lava does (MATERIAL_FLAG_WARP)
    WARP = 2
    # Q2RTX's lava takes no indirect light (indirect_lighting.rgen): it
    # glows, and its own bounce light upsets the denoiser
    LAVA = 4
    # Q2RTX's MATERIAL_FLAG_LIGHT: the glow is sampled from the light
    # polygons, so a bounce ray that hits the surface leaves it out
    # (indirect_lighting.rgen's is_analytic_light); any other glow, as
    # lava's, reaches the scene only through the bounce rays
    LIGHT = 8


def surface_traits(flags: int, kind: MaterialKind, light: bool = False) -> SurfaceTraits:
    """An opaque surface's traits from its texinfo's flags, its resolved
    material kind (materials.surface_kind) and whether its material is a
    light."""
    traits = SurfaceTraits.LIGHT if light else SurfaceTraits(0)
    if flags & SurfaceFlags.FLOWING:
        traits |= SurfaceTraits.FLOWING
    if flags & SurfaceFlags.WARP:
        traits |= SurfaceTraits.WARP
    if kind is MaterialKind.LAVA:
        traits |= SurfaceTraits.LAVA
    return traits


@dataclass(slots=True)
class SurfaceMaterials:
    """What each texinfo puts in a surface record: its texture layout (rows 3
    to 6), its texture axes over the texture's size (rows 1 and 2), its
    radiance, whether its light follows a light style, and its
    SurfaceTraits."""

    layouts: np.ndarray
    axes: np.ndarray
    radiance: np.ndarray
    uses_styles: np.ndarray
    traits: np.ndarray
    # whether each texinfo's material is a light (Q2RTX's MATERIAL_FLAG_LIGHT:
    # is_light in its .mat, or a BSP light surface's synthesized material);
    # None: all are
    is_light: np.ndarray | None = None
    # each texinfo's material emissive_factor, which Q2RTX's lava light
    # polygons take alone; None: 1
    emissive_factor: np.ndarray | None = None

    def light_texinfos(self, bsp: Bsp) -> np.ndarray:
        """Whether each texinfo makes light polygons: Q2RTX's
        collect_light_polys takes a surface whose material is a light in any
        frame of its animation."""
        if self.is_light is None:
            return np.ones(len(self.radiance), dtype=bool)
        return np.array([self.is_light[texture_chain(bsp, index)].any()
                         for index in range(len(self.radiance))], dtype=bool)

    def rows(
        self,
        material_indices: np.ndarray,
        normals: np.ndarray,
        light_styles: np.ndarray,
        codes: np.ndarray,
    ) -> np.ndarray:
        """The surface records of triangles with these texinfos, normals,
        light styles and Transparency codes."""
        triangles = np.zeros((len(material_indices), SURFACE_VECTORS, 4), dtype="<f4")
        triangles[:, 0, :3] = normals
        triangles[:, 0, 3] = self.radiance[material_indices]
        triangles[:, 1:3, :] = self.axes[material_indices]
        triangles[:, 3:7, :] = self.layouts[material_indices]
        styled = self.uses_styles[material_indices] & (triangles[:, 0, 3] > 0.0)
        triangles[styled, 4, 3] = light_styles[styled]
        triangles[:, NORMAL_ROW, 3] = self.traits[material_indices]
        # A transparent surface keeps its Transparency code, negated, where an
        # opaque one keeps its radiance: Q2RTX's transparent surfaces are no
        # lights. Their radiance moves to the vertex normals' spare float, in
        # place of the traits, for the glow a path passing through them still
        # sees.
        transparent = codes != Transparency.NONE
        triangles[transparent, NORMAL_ROW, 3] = triangles[transparent, 0, 3]
        triangles[transparent, 0, 3] = -codes[transparent].astype("<f4")
        return triangles


@dataclass(slots=True)
class WorldSurfaces:
    """The world's surface records, the texel atlas, and what is needed to
    write a record again for another frame of an animated texture."""

    triangles: np.ndarray
    texels: np.ndarray
    materials: SurfaceMaterials
    material_indices: np.ndarray
    light_styles: np.ndarray
    codes: np.ndarray


def assign_cameras(surfaces: np.ndarray, faces: np.ndarray, count: int) -> None:
    """Give each CAMERA monitor's records the camera its face shows, in the
    mirror slot (materials.Mirror) as CAMERA + 1 + the camera's number. In a
    map without cameras they keep CAMERA, and the shader takes them for
    screens, as Q2RTX does."""
    monitors = surfaces[:, RECORD_SPECULAR_ROW, 3] == Mirror.CAMERA
    if count == 0 or not np.any(monitors):
        return
    picks = face_cameras(faces, count)
    surfaces[monitors, RECORD_SPECULAR_ROW, 3] = Mirror.CAMERA + 1 + picks[monitors]


def write_cameras(frame: np.ndarray, cameras: Sequence[SecurityCamera]) -> None:
    """The cameras shown this frame: their count, then their frustums."""
    frame[CAMERA_ROW] = (len(cameras), 0.0, 0.0, 0.0)
    for index, camera in enumerate(cameras):
        start = CAMERA_ROW + 1 + 4 * index
        frame[start : start + 4] = camera.frustum()


def texture_chain(bsp: Bsp, index: int) -> list[int]:
    """The texinfos of an animated texture, from index along next_texinfo
    back to it (Yamagi's Mod_LoadTexinfo counts its frames so). A texinfo
    without a next is one frame; a chain that doesn't come back ends where
    it would repeat."""
    chain = [index]
    following = int(bsp.texinfo[index]["next_texinfo"])
    while 0 <= following < len(bsp.texinfo) and following not in chain:
        chain.append(following)
        following = int(bsp.texinfo[following]["next_texinfo"])
    return chain


def texture_chains(bsp: Bsp, indices: np.ndarray) -> list[int]:
    """The texinfos of these, and every frame their animations reach."""
    reached: dict[int, None] = {}
    for index in indices:
        reached.update(dict.fromkeys(texture_chain(bsp, int(index))))
    return list(reached)


def _world_surfaces(
    read: Callable[[str], bytes],
    bsp: Bsp,
    meshes: Sequence[WorldMesh],
    overrides: RtxMaterials | None = None,
    surface_lights: SurfaceLights = DEFAULT_SURFACE_LIGHTS,
) -> WorldSurfaces:
    try:
        palette = load_palette(read("pics/colormap.pcx"))
    except FileNotFoundError:
        palette = None
    texels = [np.array([0xFF888888], dtype="<u4")]
    next_offset = 1

    def store(pixels: np.ndarray | None, srgb: bool = True) -> TextureDescriptor:
        nonlocal next_offset
        if pixels is None:
            return 0, 0, 0
        height, width = pixels.shape[:2]
        packed = atlas_texels(pixels, srgb)
        texels.append(packed)
        descriptor = (next_offset, width, height)
        next_offset += len(packed)
        return descriptor

    material_indices = np.concatenate([mesh.material_indices for mesh in meshes])
    loaded: dict[
        str,
        tuple[Material, TextureDescriptor, TextureDescriptor, TextureDescriptor, tuple[int, int]],
    ] = {}
    layouts = np.zeros((len(bsp.texinfo), 4, 4), dtype="<f4")
    uv_dimensions = np.ones((len(bsp.texinfo), 2), dtype="<f4")
    radiance = np.zeros(len(bsp.texinfo), dtype="<f4")
    uses_styles = np.ones(len(bsp.texinfo), dtype=bool)
    is_light = np.zeros(len(bsp.texinfo), dtype=bool)
    emissive_factor = np.ones(len(bsp.texinfo), dtype="<f4")
    traits = np.zeros(len(bsp.texinfo), dtype="<f4")
    light_textures = surface_light_textures(
        bsp, overrides.definitions if overrides is not None else {}, surface_lights
    )
    for index in texture_chains(bsp, np.unique(material_indices)):
        record = bsp.texinfo[index]
        name = record["texture"].decode("latin-1")
        if name not in loaded:
            try:
                texture = load_wal(read(f"textures/{name}.wal"))
            except FileNotFoundError:
                texture = None
            material, replacement, light, normals = (
                overrides.get(name) if overrides is not None else (Material(), None, None, None)
            )
            base = replacement
            if base is None and texture is not None and palette is not None:
                base = palette[texture.pixels]
            if f"textures/{name}".lower() in light_textures:
                if light is None and base is not None:
                    # Q2RTX's MAT_SynthesizeEmissive for a BSP light with no
                    # emissive map
                    light = surface_lights.emissive_map(base, material)
                material = as_surface_light(material)
            size = (texture.width, texture.height) if texture else (1, 1)
            if texture is None and base is not None:
                size = (base.shape[1], base.shape[0])
            if normals is not None:
                normals = normalized_normal_map(normals)
            loaded[name] = (material, store(base), store(light), store(normals, srgb=False), size)
        material, base_desc, light_desc, normal_desc, size = loaded[name]
        uv_dimensions[index] = size
        uses_styles[index] = material.light_styles
        is_light[index] = material.is_light
        emissive_factor[index] = material.emissive_factor
        flags = int(record["flags"])
        traits[index] = surface_traits(
            flags, surface_kind(material.kind, bool(flags & SurfaceFlags.LIGHT), flags),
            material.is_light)
        layout = layouts[index]
        layout.view("<u4")[0, :3] = base_desc if base_desc[1] else (0, 1, 1)
        layout.view("<u4")[1, :3] = light_desc
        layout.view("<u4")[2, :3] = normal_desc
        layout[0, 3] = material.base_factor
        layout[2, 3] = material.bump_scale
        # Q2RTX's get_material gives every surface a dielectric highlight
        # (its specular_factor, roughness 1 without a normal map).
        layout[3] = (
            material.specular_factor,
            material.metalness_factor,
            material.roughness_override,
            material.mirror,
        )
        # Q2RTX's compute_emissive: a LIGHT surface's light value times
        # pt_bsp_radiance_scale, unclipped; only an emissive map glows, so a
        # surface without one gives no light.
        if not light_desc[1]:
            radiance[index] = 0.0
        elif record["flags"] & SurfaceFlags.LIGHT and material.bsp_radiance:
            radiance[index] = float(record["value"]) * surface_lights.bsp_radiance_scale
        else:
            radiance[index] = material.default_radiance
        radiance[index] *= material.emissive_factor

    materials = SurfaceMaterials(
        layouts, bsp.texinfo["vecs"] / uv_dimensions[:, :, None], radiance, uses_styles, traits,
        is_light, emissive_factor,
    )
    light_styles = np.concatenate([mesh.light_styles for mesh in meshes])
    codes = np.concatenate([
        mesh.transparency if len(mesh.transparency) == len(mesh.indices)
        else np.zeros(len(mesh.indices), dtype=np.uint8)
        for mesh in meshes
    ])
    normals = np.concatenate([mesh.normals for mesh in meshes])
    triangles = materials.rows(material_indices, normals, light_styles, codes)
    return WorldSurfaces(
        triangles, np.concatenate(texels), materials, material_indices, light_styles, codes
    )


def _water_normal_map(overrides: RtxMaterials | None) -> np.ndarray | None:
    """The water normal map's RGBA pixels, when the media pack has one;
    without it the water is flat."""
    if overrides is None:
        return None
    try:
        return load_picture(overrides.read(WATER_NORMAL_TEXTURE)).pixels
    except (FileNotFoundError, FormatError):
        return None


class Medium(IntEnum):
    """What a ray travels through (Q2RTX's MEDIUM_*): its extinction."""

    NONE = 0
    WATER = 1
    SLIME = 2
    LAVA = 3


class TextureFilter(IntEnum):
    """Q2RTX's pt_nearest: how the walls' and models' textures are
    filtered. The other pictures (sprites, the water's normal map) are
    always linear, as Q2RTX's other samplers are."""

    ANISOTROPIC = 0
    # nearest when magnified, anisotropic when minified
    MIXED = 1
    # nearest in the top mipmap: Q2RTX's nearest sampler has no mipmaps
    NEAREST = 2

    @classmethod
    def from_cvar(cls, value: float) -> "TextureFilter":
        """pt_nearest's filter, as Q2RTX reads its integer: 1 mixed, 2 or
        more nearest, anything else anisotropic."""
        mode = int(value)
        if mode >= 2:
            return cls.NEAREST
        return cls.MIXED if mode == 1 else cls.ANISOTROPIC


class Projection(IntEnum):
    """Q2RTX's pt_projection: how the camera's rays leave the screen
    (world.comp's PROJECTION_*, after Q2RTX's projection.glsl). The others
    keep the view's vertical field of view."""

    RECTILINEAR = 0
    PANINI = 1
    STEREOGRAPHIC = 2
    CYLINDRICAL = 3
    EQUIRECTANGULAR = 4
    MERCATOR = 5

    @classmethod
    def from_cvar(cls, value: float) -> "Projection":
        """pt_projection's projection: Q2RTX's switch takes any other
        integer for rectilinear."""
        mode = int(value)
        return cls(mode) if mode in cls._value2member_map_ else cls.RECTILINEAR


def camera_medium(bsp: Bsp, origin: Sequence[float]) -> Medium:
    """The medium of the camera's leaf, as Q2RTX's main.c finds it."""
    contents = int(bsp.leafs["contents"][point_leaf(bsp, np.asarray(origin, dtype=np.float64))])
    if contents & CONTENTS_WATER:
        return Medium.WATER
    if contents & CONTENTS_SLIME:
        return Medium.SLIME
    if contents & CONTENTS_LAVA:
        return Medium.LAVA
    return Medium.NONE


@dataclass(frozen=True, slots=True)
class Refraction:
    """Q2RTX's reflection and refraction settings: pt_reflect_refract, the
    reflection or refraction bounces (0 to 10, as Q2RTX's main.c clamps
    them), pt_water_density, the scale of the extinction in water, slime
    and lava, pt_caustics, whether the direct light is focused and
    coloured by the water and glass it comes through, and thick_glass,
    whether the glass refracts as a solid (Q2RTX's pt_thick_glass, see
    thick_glass_enabled) rather than as a thin sheet."""

    bounces: int = 2
    water_density: float = 0.5
    caustics: bool = True
    thick_glass: bool = False

    def write(self, frame: np.ndarray, time: float, medium: Medium) -> None:
        frame[REFRACT_ROW] = (max(0, min(MAX_REFLECT_REFRACT, self.bounces)), time, medium,
                              self.water_density)
        # world.comp's water_normal_map.w and transparent_world.w
        frame[TRANSPARENT_ROW, 3:] = np.asarray([int(self.thick_glass)], "<u4").view("<f4")
        frame[TRANSPARENT_ROW + 1, 3:] = np.asarray([int(self.caustics)], "<u4").view("<f4")


def thick_glass_enabled(thick_glass: float, filtered: bool) -> bool:
    """Q2RTX's pt_thick_glass: 2 always, 1 without the denoiser (its photo
    mode's, or flt_enable 0)."""
    return thick_glass == 2 or (thick_glass == 1 and not filtered)


@dataclass(frozen=True, slots=True)
class Bounces:
    """Q2RTX's indirect lighting settings: pt_num_bounce_rays and
    pt_sun_bounce_range.

    rays is 0 (no bounce light, and no specular bounce ray), 0.5 (the
    diffuse bounce on every other row, Q2RTX's "low"), 1 (one diffuse or
    specular bounce) or 2 (with a second diffuse bounce, lit by the sun and
    the emitters that aren't polygon lights). The sun's bounce light
    fades out towards sun_range."""

    rays: float = 1.0
    sun_range: float = 2000.0

    def write(self, frame: np.ndarray) -> None:
        frame[BOUNCE_ROW, :2] = bounce_rays(self.rays), max(1e-3, self.sun_range)


@dataclass(frozen=True, slots=True)
class Specular:
    """Q2RTX's specular sampling settings, from direct_lighting.rgen,
    indirect_lighting.rgen and asvgf_atrous.comp.

    - direct_threshold (pt_direct_roughness_threshold): above this
      roughness the lights' highlights are sampled from the lights, below
      it only the reflected ray sees them; the two blend over 0.04.
    - fake_threshold (pt_fake_roughness_threshold): above this roughness
      the reflected ray fades out over 0.1, and the denoiser derives the
      specular from the indirect diffuse spherical harmonics instead.
    - anti_flicker (pt_specular_anti_flicker): fades rough reflections of
      far surfaces.
    - sun (pt_sun_specular): the scale of the sun's direct highlight.
    - mis (pt_specular_mis): whether a sky light's highlight is shared
      between the light's sample and the reflected ray by multiple
      importance sampling, or left to the light's sample.
    - ndf_trim (pt_ndf_trim): how much of GGX's visible normals the
      reflected ray samples (0 to 1); less cuts off the long tail, which
      is noise more than highlight.
    - toksvig (pt_toksvig): Toksvig's roughness correction. A normal map's
      filtered mipmaps average its normals to less than unit length, and
      the shorter they are the rougher the surface is made, so bumps too
      small to see blur the highlight instead of sparkling."""

    direct_threshold: float = 0.18
    fake_threshold: float = 0.20
    anti_flicker: float = 2.0
    sun: float = 1.0
    mis: bool = True
    ndf_trim: float = 0.9
    toksvig: float = 1.0

    def write(self, frame: np.ndarray) -> None:
        frame[SPECULAR_ROW] = (
            max(0.02, min(1.0, self.direct_threshold)),
            max(0.0, self.fake_threshold),
            max(0.0, self.anti_flicker),
            max(0.0, self.sun),
        )
        frame[SPECULAR_ROW + 1, :3] = (
            float(self.mis), max(1e-3, min(1.0, self.ndf_trim)), max(0.0, self.toksvig),
        )


@dataclass(frozen=True, slots=True)
class DepthOfField:
    """Q2RTX's depth of field (primary_rays.rgen's get_primary_ray): each
    camera ray starts at a point of the aperture, pt_aperture across in
    world units (0 for none), and passes through its pixel's point on the
    focal plane, pt_focus ahead. The aperture is a disk, or with
    pt_aperture_type 3 or more a polygon of as many sides, turned by
    pt_aperture_angle of a side."""

    aperture: float = 0.0
    focus: float = 200.0
    aperture_type: float = 0.0
    aperture_angle: float = 0.0

    def write(self, frame: np.ndarray) -> None:
        # Q2RTX rounds the polygon's sides
        frame[DOF_ROW] = (max(0.0, self.aperture), self.focus,
                          float(math.floor(self.aperture_type + 0.5)), self.aperture_angle)


@dataclass(frozen=True, slots=True)
class DebugViews:
    """Q2RTX's debug views of the post-processing.

    - bloom (bloom_debug): 1, 2 or 3 shows the bloom's quarter-size image
      in place of the view, stretched over it: after the downscale, after
      the horizontal blur, or after the vertical one. The bloom is then not
      blended in, and the tone mapping maps that image.
    - tone_mapping (tm_debug): 1 overlays the luminance histogram as a bar
      chart at the bottom left, 2 the tone curve.
    """

    bloom: int = 0
    tone_mapping: int = 0

    def write(self, frame: np.ndarray) -> None:
        frame[DEBUG_ROW, :2] = (self.bloom if 1 <= self.bloom <= 3 else 0,
                                self.tone_mapping if 1 <= self.tone_mapping <= 2 else 0)


@dataclass(frozen=True, slots=True)
class LightingSwitches:
    """Q2RTX's switches for taking the lighting apart (global_ubo.h), so
    that each part can be compared with Q2RTX's on its own.

    - direct_polygon_lights (pt_direct_polygon_lights) and
      indirect_polygon_lights (pt_indirect_polygon_lights): the light
      polygons and sky openings, sampled at the primary hit, and at the
      hits of the rays that bounce off it. Above 0 they are sampled; 0
      drops them; below 0 the bounce rays see them instead, as they see
      any other bright surface.
    - direct_dynamic_lights (pt_direct_dyn_lights) and
      indirect_dynamic_lights (pt_indirect_dyn_lights): the same for the
      dynamic lights, on above 0.
    - direct_sun (pt_direct_sun_light): the sun's light and highlight at
      the primary hit, on when not 0.
    - roughness_override (pt_roughness_override) and metallic_override
      (pt_metallic_override): when not negative, every material's.
    - bump_scale (pt_bump_scale): scales every normal map's bumps."""

    direct_polygon_lights: float = 1.0
    direct_dynamic_lights: float = 1.0
    direct_sun: float = 1.0
    indirect_polygon_lights: float = 1.0
    indirect_dynamic_lights: float = 1.0
    roughness_override: float = -1.0
    metallic_override: float = -1.0
    bump_scale: float = 1.0

    def write(self, frame: np.ndarray) -> None:
        frame[LIGHTING_ROW] = (
            self.direct_polygon_lights,
            float(self.direct_dynamic_lights > 0.0),
            float(self.direct_sun != 0.0),
            max(0.0, self.bump_scale),
        )
        frame[LIGHTING_ROW + 1] = (
            self.indirect_polygon_lights,
            float(self.indirect_dynamic_lights > 0.0),
            min(1.0, self.roughness_override),
            min(1.0, self.metallic_override),
        )


@dataclass(frozen=True, slots=True)
class GodRays:
    """Q2RTX's volumetric sunlight (god_rays.c): gr_enable, gr_intensity and
    gr_eccentricity, the Henyey-Greenstein phase function's forward bias."""

    enabled: bool = True
    intensity: float = 2.0
    eccentricity: float = 0.75

    def write(self, frame: np.ndarray, bounds: np.ndarray) -> None:
        """bounds are the world's box, its minimum and maximum corners."""
        intensity = max(0.0, self.intensity) if self.enabled else 0.0
        frame[GOD_RAYS_ROW] = (*(bounds[0] + bounds[1]) * 0.5, intensity)
        frame[GOD_RAYS_ROW + 1] = (*np.maximum((bounds[1] - bounds[0]) * 0.5, 1.0),
                                   max(-0.99, min(0.99, self.eccentricity)))


def bounce_rays(value: float) -> float:
    """pt_num_bounce_rays as Q2RTX reads it: 0.5 stays, anything else is
    rounded (halves away from zero, as C's round) into 0 to 2."""
    if value == 0.5:
        return 0.5
    return float(max(0, min(2, math.floor(value + 0.5))))


@dataclass(frozen=True, slots=True)
class Denoiser:
    """Q2RTX's A-SVGF settings: its flt_* cvars, with Q2RTX's defaults.
    asvgf.comp reads them in this order."""

    antilag_hf: float = 1.0
    antilag_lf: float = 0.2
    antilag_spec: float = 2.0
    antilag_spec_motion: float = 0.004
    atrous_depth: float = 0.5
    atrous_deflicker_lf: float = 2.0
    atrous_hf: float = 4.0
    atrous_lf: float = 4.0
    atrous_spec: float = 3.0
    atrous_lum_hf: float = 16.0
    atrous_normal_hf: float = 64.0
    atrous_normal_lf: float = 8.0
    atrous_normal_spec: float = 1.0
    min_alpha_color_hf: float = 0.02
    min_alpha_color_lf: float = 0.01
    min_alpha_color_spec: float = 0.01
    min_alpha_moments_hf: float = 0.01
    scale_hf: float = 1.0
    scale_lf: float = 1.0
    scale_spec: float = 1.0
    temporal_hf: float = 1.0
    temporal_lf: float = 1.0
    temporal_spec: float = 1.0
    show_gradients: float = 0.0
    fixed_albedo: float = 0.0
    # The temporal anti-aliasing after the filter: 0 off, 1 Q2RTX's TAA (at
    # the traced size, no jitter), 2 its TAAU (jittered, and upscaling below
    # the window's size: see choose_scaling)
    taa: float = 2.0
    taa_anti_sparkle: float = 0.25
    taa_variance: float = 1.0
    # how much of the view weapon's specular gradient is kept: it moves a
    # lot, and Q2RTX prefers slow lighting there to noise
    grad_weapon: float = 0.25
    # the transparent layer's scale (the particles and god rays) as it is
    # composited over the filtered lighting, as Q2RTX's composite_color
    scale_overlay: float = 1.0

    def write(self, frame: np.ndarray) -> None:
        values = astuple(self)
        frame[FILTER_ROW:FILTER_ROW + FILTER_ROWS].reshape(-1)[:len(values)] = values

    def temporal(self) -> tuple[float, float, float]:
        """The settings whose change invalidates the history, as Q2RTX's
        temporal_cvar_changed."""
        return self.temporal_hf, self.temporal_lf, self.temporal_spec


@dataclass(frozen=True, slots=True)
class DenoisePass:
    """One denoiser dispatch: its asvgf.comp specialization (or world.comp's
    gradient shading when None) and whether it runs over 3x3 strata."""

    variant: int | None
    low_resolution: bool


# Q2RTX's order (vkpt_asvgf_gradient_reproject, the lighting passes, then
# vkpt_asvgf_filter): the gradient samples, their shading, the gradient image
# and its seven a-trous iterations, the temporal filter, the LF downsample,
# then the LF and HF a-trous iterations in turn. The last HF one composites,
# checkerboard_interleave puts the two fields back on the screen, and the
# TAA (asvgf_taau) blends it with the previous frames.
DENOISE_PASSES = (
    DenoisePass(0, True),
    DenoisePass(None, True),
    DenoisePass(1, True),
    *(DenoisePass(2 + iteration, True) for iteration in range(7)),
    DenoisePass(9, False),
    DenoisePass(10, True),
    *(
        stage
        for iteration in range(4)
        for stage in (DenoisePass(11 + iteration, True), DenoisePass(15 + iteration, False))
    ),
    DenoisePass(19, False),
    DenoisePass(20, False),
    DenoisePass(21, False),
)


# The TAA's pass: it runs at the output's size with TAAU.
TAA_VARIANT = 20
# Q2RTX's flt_enable 0 composites the traced fields without the filter
# (compositing.comp), then interleaves them; the TAA pass then only
# passes on what Q2RTX's photo mode accumulates. The indices
# in DENOISE_PASSES of each mode's passes, in order:
UNFILTERED_VARIANTS = (21, 19, TAA_VARIANT)
FILTERED_PASSES = tuple(
    index for index, stage in enumerate(DENOISE_PASSES)
    if stage.variant != UNFILTERED_VARIANTS[0]
)
UNFILTERED_PASSES = tuple(
    next(index for index, stage in enumerate(DENOISE_PASSES) if stage.variant == variant)
    for variant in UNFILTERED_VARIANTS
)


class Upscaler(Enum):
    """What brings the traced image to the output's size."""

    TEMPORAL = "temporal"  # upscale.comp, the rtx preview's rtx_upscale
    TAAU = "taau"  # the denoiser's TAA at the output's size (Q2RTX's flt_taa 2)
    FSR = "fsr"  # FSR 1.0's EASU, on the tone-mapped image


@dataclass(frozen=True, slots=True)
class Fsr:
    """Q2RTX's FSR 1.0 cvars (fsr.c): flt_fsr_enable (0 off, 1 only when
    tracing below the window's size, 2 always), flt_fsr_easu and
    flt_fsr_rcas (its upscaling and sharpening passes) and
    flt_fsr_sharpness (RCAS's, in stops below the sharpest)."""

    enable: int = 0
    easu: bool = True
    rcas: bool = True
    sharpness: float = 0.2


@dataclass(frozen=True, slots=True)
class Scaling:
    """How the traced image becomes the output: its size (None for the
    traced size, which the window shows stretched), what upscales it and
    whether FSR's RCAS sharpens it."""

    output_size: tuple[int, int] | None = None
    upscaler: Upscaler = Upscaler.TEMPORAL
    sharpen: bool = False


def choose_scaling(
    trace_size: tuple[int, int], window_size: tuple[int, int], *, denoise: bool, taa: int,
    fsr: Fsr,
) -> Scaling:
    """Q2RTX's evaluate_taa_settings and vkpt_fsr_is_enabled. FSR runs
    with flt_fsr_enable 2, or 1 below the window's size: EASU upscales the
    TAA's output, at the traced size, and RCAS sharpens it. Without EASU,
    RCAS needs an upscaled image, so the TAA upscales (TAAU) whatever
    flt_taa says. Otherwise flt_taa 2 is TAAU when tracing below the
    window's size; the denoiser's TAA, as Q2RTX's, needs the denoiser."""
    below = trace_size[0] < window_size[0] and trace_size[1] < window_size[1]
    fsr_enabled = (fsr.enable == 2 or (fsr.enable == 1 and below)) and (fsr.easu or fsr.rcas)
    if fsr_enabled and fsr.easu:
        return Scaling(window_size, Upscaler.FSR, fsr.rcas)
    above = trace_size[0] > window_size[0] or trace_size[1] > window_size[1]
    if not denoise or above or not (taa == 2 or fsr_enabled):
        return Scaling()
    if not fsr_enabled and trace_size == window_size:
        return Scaling()
    return Scaling(window_size, Upscaler.TAAU, fsr_enabled)


def checker_to_flat(x: int, y: int, width: int, swap: int) -> tuple[int, int]:
    """A position in the fields' frame and its screen pixel (as world.comp
    and asvgf.comp map it)."""
    half_width = width // 2
    right_half = x >= half_width
    even = right_half == bool(swap)
    field_x = x - half_width if right_half else x
    parity = y & 1
    return 2 * field_x + (parity if even else 1 - parity), y


def flat_to_checker(x: int, y: int, width: int, swap: int) -> tuple[int, int]:
    """A screen pixel's position in the fields' frame."""
    even = (x & 1) == (y & 1)
    left = even != bool(swap)
    return x // 2 + (0 if left else width // 2), y


def _denoise_history_valid(frame: np.ndarray, previous: np.ndarray) -> bool:
    """Whether the denoiser may reproject the previous frame. Q2RTX keeps
    its history through lighting changes, which its gradients detect, and
    rejects disoccluded surfaces pixel by pixel. Toggling reflections changes
    what the history holds, and camera cuts start afresh as for the other
    modes."""
    if frame[MATERIAL_ROW, 1] != previous[MATERIAL_ROW, 1]:
        return False
    delta = frame[0, :3] - previous[0, :3]
    return bool(np.dot(delta, delta) <= 64**2 and np.dot(frame[1, :3], previous[1, :3]) >= 0.85)


class HistoryMode(IntEnum):
    """Match the history mode read by the world compute shader."""

    RESET = 0
    STATIC = 1
    REPROJECT = 2


def _history_mode(
    frame: np.ndarray,
    previous: np.ndarray,
    denoise: bool,
    *,
    instances_changed: bool = False,
) -> HistoryMode:
    if (frame[MATERIAL_ROW, 1] != previous[MATERIAL_ROW, 1]
            or not np.array_equal(frame[SKY_ROW:DISPLAY_ROW], previous[SKY_ROW:DISPLAY_ROW])
            or not np.array_equal(frame[STYLE_ROW:PREVIOUS_STYLE_ROW],
                                  previous[STYLE_ROW:PREVIOUS_STYLE_ROW])):
        return HistoryMode.RESET
    if frame[2, 3] != previous[2, 3] or not np.array_equal(
        frame[4:HISTORY_ROW],
        previous[4:HISTORY_ROW],
    ):
        return HistoryMode.RESET
    if np.array_equal(frame[:4], previous[:4]):
        if not instances_changed:
            return HistoryMode.STATIC
        return HistoryMode.REPROJECT if denoise else HistoryMode.RESET
    # Camera cuts, teleports and abrupt turns start with fresh lighting.
    delta = frame[0, :3] - previous[0, :3]
    if not denoise or np.dot(delta, delta) > 64**2 or np.dot(frame[1, :3], previous[1, :3]) < 0.85:
        return HistoryMode.RESET
    return HistoryMode.REPROJECT


# An instance's key for finding it in the last frame (Q2RTX's entity hash:
# a model's AliasShadow.motion_key, a brush model's name; None for none),
# and the affine (3x4) that places its vertices in the world.
Placement = tuple[Hashable | None, np.ndarray]
IDENTITY_PLACEMENT = np.eye(3, 4)
# an instance's motion rows: a 3x4 affine of float32, then where its
# triangles' corners were in the last frame (alias_animate.comp writes
# them, from the last frame's blend: Q2RTX's motion vectors move an
# animated model's points with its vertices), as an int
# index in world.comp's surface_clusters[] (-1 for none)
MOTION_BYTES = 4 * 16
# the room for the models' last corners, in floats
CORNER_CAPACITY = 1 << 20


def alias_key(pose: AliasShadow) -> Hashable:
    """What a pose's acceleration structure holds, to share it by: its mesh,
    where it is between the mesh's frames, and its own placement."""
    placement = b"" if pose.placement is None else pose.placement.astype("<f4").tobytes()
    return id(pose.mesh), pose.blend.key(), placement


def instance_motion(
    placements: Sequence[Placement], previous: Mapping[Hashable, np.ndarray],
) -> np.ndarray:
    """Each instance's motion (n, 3, 4 float32): the affine that takes a
    point on it in this frame to where that point was in the last, as
    Q2RTX's motion vectors find it from each instance's transform_prev. An
    instance the last frame hadn't stays put. A model's animation moves its
    vertices too (see MOTION_BYTES)."""
    motion = np.tile(IDENTITY_PLACEMENT, (len(placements), 1, 1))
    for index, (key, placement) in enumerate(placements):
        before = previous.get(key) if key is not None else None
        if before is None:
            continue
        linear = before[:, :3] @ np.linalg.inv(placement[:, :3])
        motion[index, :, :3] = linear
        motion[index, :, 3] = before[:, 3] - linear @ placement[:, 3]
    return motion.astype("<f4")


@dataclass(slots=True)
class BrushInstance:
    """Inline BSP model name, its Vulkan row-major transform, its entity's
    frame, which picks its animated textures' frames, and its alpha: below
    1 (RF_TRANSLUCENT) it is traced as Q2RTX's translucent models are, with
    the transparent surfaces, the camera's path split at it."""

    name: str
    transform: list[list[float]]
    frame: int = 0
    alpha: float = 1.0

    @property
    def translucent(self) -> bool:
        return self.alpha < 1.0


@dataclass(slots=True)
class AnimatedSurfaces:
    """The triangles of one model that show one animated texture: its frames'
    texinfos (the triangles' own first) and what else their records keep.
    The world ("*0") animates with time, a brush model with its entity's
    frame, as Yamagi's GL3_TextureAnimation."""

    model: str
    triangles: np.ndarray
    chain: np.ndarray
    normals: np.ndarray
    light_styles: np.ndarray
    codes: np.ndarray
    step: int = 0

    def rows(self, step: int, materials: SurfaceMaterials) -> np.ndarray:
        """The triangles' records showing the chain's frame step."""
        indices = np.full(len(self.triangles), self.chain[step])
        return materials.rows(indices, self.normals, self.light_styles, self.codes)


def texture_animations(
    bsp: Bsp, surfaces: WorldSurfaces, parts: Sequence[tuple[str, int, int]]
) -> list[AnimatedSurfaces]:
    """The animated textures of each model's triangles; parts gives each
    model's name and the start and count of its triangles."""
    animations = []
    for name, start, count in parts:
        indices = surfaces.material_indices[start:start + count]
        for texinfo in np.unique(indices):
            chain = texture_chain(bsp, int(texinfo))
            if len(chain) < 2:
                continue
            triangles = start + np.flatnonzero(indices == texinfo)
            animations.append(AnimatedSurfaces(
                name, triangles, np.asarray(chain),
                surfaces.triangles[triangles, 0, :3],
                surfaces.light_styles[triangles], surfaces.codes[triangles],
            ))
    return animations


@dataclass(slots=True)
class AnimatedLights:
    """The world's textured lights on one animated texture, recoloured as
    it steps (Q2RTX's animate_light_polys).

    triangles are the lit world triangles, regions the glowing region of
    each across every frame (union_region), and colors each one's light in
    each frame of the chain: the frame's emissive colour times its radiance,
    or black for a frame without an emissive map. polygons and sources are
    filled once the lists are built: the light polygons cut from these
    triangles, and which triangle (an index into triangles) each came from.
    """

    animation: AnimatedSurfaces
    triangles: np.ndarray
    regions: list[EmissiveRegion | None]
    colors: np.ndarray
    polygons: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    sources: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))

    def link(self, polygons: np.ndarray, surface_stride: int) -> None:
        """Find this texture's light polygons by their emitter rows."""
        emitted = polygons[:, 3, 0].astype(np.int64) // surface_stride
        emitted[polygons[:, 3, 0] < 0] = -1
        mine = np.isin(emitted, self.triangles)
        self.polygons = np.flatnonzero(mine)
        self.sources = np.searchsorted(self.triangles, emitted[mine])

    def recolor(self, polygons: np.ndarray) -> None:
        """Give this texture's light polygons its current frame's colour,
        and their luminance."""
        colors = self.colors[self.animation.step][self.sources]
        polygons[self.polygons, :3, 3] = colors
        polygons[self.polygons, 3, 1] = colors @ np.array([0.2126, 0.7152, 0.0722])


def lava_colors(
    materials: SurfaceMaterials,
    texels: np.ndarray,
    regions: dict[int, EmissiveRegion | None],
) -> dict[int, np.ndarray]:
    """The light colour of each LAVA texinfo with an emissive map: its glow's
    average colour times the material's emissive factor, as Q2RTX uploads a
    lava light polygon. ``regions`` caches the emissive regions by texel
    offset, shared with the surface lights."""
    colors: dict[int, np.ndarray] = {}
    lava = (materials.traits.astype(np.int64) & SurfaceTraits.LAVA) != 0
    for index in np.flatnonzero(lava):
        offset, width, height = map(int, materials.layouts[index, 1, :3].view("<u4"))
        if not width:
            continue
        if offset not in regions:
            pixels = texels[offset:offset + width * height].view(np.uint8)
            regions[offset] = emissive_region(pixels.reshape(height, width, 4))
        region = regions[offset]
        if region is None:
            continue
        factors = materials.emissive_factor
        colors[int(index)] = region.color * (1.0 if factors is None else float(factors[index]))
    return colors


def animated_lights(
    animation: AnimatedSurfaces,
    light_materials: np.ndarray,
    materials: SurfaceMaterials,
    texels: np.ndarray,
    regions: dict[int, EmissiveRegion | None],
) -> AnimatedLights | None:
    """The textured lights among an animated texture's world triangles, and
    their colour in each frame. light_materials says which world triangles
    are of a light material (SurfaceMaterials.light_texinfos). As Q2RTX's
    collect_light_polys, a triangle is a light where any frame of its
    animation glows, the first or a later one. regions caches
    emissive_region by atlas offset."""
    frames = [animation.rows(step, materials) for step in range(len(animation.chain))]
    radiance = np.array([frame[:, 0, 3] for frame in frames])
    emissive = np.array([frame[:, 4, 1].view("<u4") != 0 for frame in frames])
    lit = np.flatnonzero(light_materials[animation.triangles]
                         & ((radiance > 0) & emissive).any(axis=0))
    if not len(lit):
        return None

    def region_at(row: np.ndarray) -> EmissiveRegion | None:
        offset, width, height = map(int, row[:3].view("<u4"))
        if not width:
            return None
        if offset not in regions:
            pixels = texels[offset:offset + width * height].view(np.uint8)
            regions[offset] = emissive_region(pixels.reshape(height, width, 4))
        return regions[offset]

    triangles = animation.triangles[lit]
    colors = np.zeros((len(frames), len(triangles), 3), dtype="<f4")
    unions = []
    for index, row in enumerate(lit):
        frame_regions = [region_at(frame[row, 4]) for frame in frames]
        unions.append(union_region(frame_regions))
        for step, (frame, region) in enumerate(zip(frames, frame_regions, strict=True)):
            if region is not None:
                colors[step, index] = region.color * max(float(frame[row, 0, 3]), 0.0)
    return AnimatedLights(animation, triangles, unions, colors)


def brush_light_polys(
    mesh: WorldMesh, records: np.ndarray, texels: np.ndarray, first: int, stride: int,
    light_materials: np.ndarray | None = None,
    animated: Mapping[int, EmissiveRegion | None] | None = None,
) -> list[LightPoly]:
    """A brush model's light polygons in model space, which move with its
    entity (Q2RTX's collect_light_polys for a model, instanced each frame by
    process_bsp_entity). records are the model's surface records, from
    surface first. A light is clipped to its emissive texture's glowing
    region and takes its colour times the surface's radiance, as the
    world's do (only a surface with an emissive texture has radiance).
    animated gives the triangles of an animated light (by their index in
    the surface buffer) the region of all their frames (animated_lights),
    and makes them lights though their first frame is dark; their colour
    is the frame's (WorldTracer._brush_light_polys)."""
    lights: list[LightPoly] = []
    off_centers = cluster_points(mesh.positions, mesh.indices)
    regions: dict[int, EmissiveRegion | None] = {}

    def pixels(row: np.ndarray) -> np.ndarray | None:
        offset, width, height = map(int, row[:3].view("<u4"))
        if not width:
            return None
        return texels[offset:offset + width * height].view(np.uint8).reshape(height, width, 4)

    animated = animated or {}
    lit = records[:, 0, 3] > 0
    if animated:
        lit[[index - first for index in animated if 0 <= index - first < len(lit)]] = True
    if light_materials is not None:
        # only a light material's surfaces (SurfaceMaterials.light_texinfos)
        lit &= light_materials
    for index in np.flatnonzero(lit):
        record = records[index]
        radiance = float(record[0, 3])
        corners = mesh.positions[mesh.indices[index]].astype("<f4")
        if first + int(index) in animated:
            region = animated[first + int(index)]
        else:
            emissive = pixels(record[4])
            if emissive is None:
                continue
            offset = int(record[4, :3].view("<u4")[0])
            if offset not in regions:
                regions[offset] = emissive_region(emissive)
            region = regions[offset]
        if region is None or not np.any(region.color):
            continue
        pieces = clipped_light_triangles(corners, record[1:3], region)
        color = region.color * radiance
        for piece in pieces:
            lights.append(LightPoly(
                np.ascontiguousarray(piece, dtype="<f4"),
                np.ascontiguousarray(off_centers[index], dtype="<f4"),
                (float(color[0]), float(color[1]), float(color[2])),
                emitter=(first + int(index)) * stride,
            ))
    return lights


def animation_frames(time: float, brushes: Sequence[BrushInstance]) -> dict[str, int]:
    """Each model's animation frame: Quake II steps the world's textures
    twice a second (Yamagi's R_DrawWorld sets its entity's frame to time *
    2), and a brush model's by its entity's frame."""
    frames = {"*0": int(time * 2)}
    frames.update((brush.name, brush.frame) for brush in brushes)
    return frames


class WorldTracer:
    """Trace a BSP scene with reusable geometry and movable brush instances."""

    def __init__(
        self,
        device: ComputeDevice,
        lifetime: ExitStack,
        read: Callable[[str], bytes],
        bsp: Bsp,
        width: int,
        height: int,
        *,
        overrides: RtxMaterials | None = None,
        load_skin: SkinLoader | None = None,
        drop_nodraw: bool = False,
        sky_clusters: tuple[int, ...] | None = None,
        all_lava: bool = False,
        bsp_sky_lights: int = 0,
        custom_sky: np.ndarray | None = None,
        trace_transparent: bool = False,
        cameras: tuple[SecurityCamera, ...] = (),
        patched_pvs: np.ndarray | None = None,
        blue_noise: np.ndarray | None = None,
        surface_lights: SurfaceLights = DEFAULT_SURFACE_LIGHTS,
    ) -> None:
        """With trace_transparent, the tracer draws Q2RTX's transparent
        surfaces (water, slime, glass and the TRANS33 and TRANS66 walls) by
        reflecting and refracting through them; otherwise it leaves them out
        for the raster drawing. The CAMERA monitors show the cameras' views.
        The light lists follow patched_pvs, the map's Q2RTX patched PVS
        (load_patched_pvs), or without one the BSP's joined across those
        see-through surfaces, as Q2RTX joins it. blue_noise is Q2RTX's
        (load_blue_noise), which the tracer samples with; without it, it
        hashes its random numbers. sky_clusters and all_lava are the map's
        sky file (sky_lights.load_sky_file)."""
        self.device = device
        self.width = self.height = 0
        self.output_size = (0, 0)
        self.upscale_groups: tuple[int, int, int] | None = None
        # upscale.comp, EASU and RCAS run, and the post-processing's size
        self.scaling_passes: tuple[bool, bool, bool, tuple[int, int]] = (
            False, False, False, (0, 0))
        self.upscaler = Upscaler.TEMPORAL
        self.sharpen = False
        self.post_groups = self.output_groups = (0, 0, 1)
        self.bloom_groups: tuple[int, int, int] | None = None
        self.tone_enabled = False
        self.denoise_passes: list[tuple[tuple[Any, Any, Any], ...]] = []
        self.low_groups = (1, 1, 1)
        self.previous_denoiser: Denoiser | None = None
        self.previous_filtered = True
        self.previous_jitter = (0.0, 0.0)
        self.previous_frame: bytes | None = None
        self.history_count = 0
        self.history_buffer = 0
        self.sample_index = 0
        # The depth fill uses the same checkerboard layout as the traced frame.
        self.field_swap: int | None = None
        self.frame_resources = ExitStack()
        self.bsp = bsp
        definitions = with_surface_lights(
            bsp, overrides.definitions if overrides is not None else {}, surface_lights
        )
        mesh = world_mesh(bsp, drop_nodraw=drop_nodraw, materials=definitions)
        if not len(mesh.indices):
            raise FormatError("BSP has no triangles to trace")
        meshes = {
            f"*{index}": world_mesh(bsp, index, drop_nodraw=drop_nodraw, materials=definitions)
            for index in range(1, len(bsp.models))
        }
        meshes = {name: submodel for name, submodel in meshes.items() if len(submodel.indices)}
        transparent_meshes: dict[str, WorldMesh] = {}
        if trace_transparent:
            transparent_meshes = {
                f"*{index}": world_mesh(bsp, index, drop_nodraw=drop_nodraw,
                                        materials=definitions, transparent=True)
                for index in range(len(bsp.models))
            }
            transparent_meshes = {
                name: submodel for name, submodel in transparent_meshes.items()
                if len(submodel.indices)
            }
        self.traces_transparent = trace_transparent
        all_meshes = [mesh, *meshes.values(), *transparent_meshes.values()]
        world_surfaces = _world_surfaces(read, bsp, all_meshes, overrides, surface_lights)
        surfaces, texels = world_surfaces.triangles, world_surfaces.texels
        self.cameras = cameras[:MAX_CAMERAS]
        assign_cameras(surfaces, np.concatenate([part.faces for part in all_meshes]),
                       len(self.cameras))
        self.surface_materials = world_surfaces.materials
        self.water_normal_map = (0, 0, 0)
        water_codes = (Transparency.WATER, Transparency.SLIME,
                       Transparency.WATER + TRANSPARENCY_FLOWING,
                       Transparency.SLIME + TRANSPARENCY_FLOWING)
        if np.any(np.isin(-surfaces[:, 0, 3], water_codes)):
            water = _water_normal_map(overrides)
            if water is not None:
                self.water_normal_map = (len(texels), water.shape[1], water.shape[0])
                texels = np.concatenate((texels, atlas_texels(water)))
        self.blue_noise = (0, 0)
        if blue_noise is not None:
            self.blue_noise = (len(texels), 1)
            texels = np.concatenate((texels, blue_noise))
        self.light_style_ids = tuple(
            int(style) for style in np.unique(surfaces[:, 4, 3]) if style > 0
        )
        self.has_normal_maps = bool(np.any(surfaces[:, 5, 1].view("<u4")))
        # The transparent surfaces' reflections and see-through surfaces
        # use the reflection rows too.
        self.has_specular = bool(transparent_meshes) or bool(
            np.any(
                surfaces[:, 6, 0]
                + surfaces[:, 6, 3]
                + surfaces[:, 6, 1] * (surfaces[:, 5, 1].view("<u4") != 0)
            )
        )
        # The stock shader's records leave out the specular row.
        if not self.has_specular:
            surfaces = stock_rows(surfaces)
        world = bytes(FRAME_BYTES) + surfaces.tobytes()
        self.surface_stride = surfaces.shape[1]
        self.static_surface_count = len(surfaces)
        self.static_world_bytes = len(world)
        # Q2RTX samples the emissive polygons from the cluster the hit surface
        # belongs to; instances keep the level-wide run the lists end with. The
        # map's sky openings join those lists as lights of their own.
        ordinary_sky, portals = bounce_sky_geometry(
            bsp, sky_clusters, bsp_sky_lights=bsp_sky_lights, custom=custom_sky
        )
        # Q2RTX makes light polygons only from light materials (is_light);
        # the others still glow where they are seen
        light_triangles = world_surfaces.materials.light_texinfos(bsp)[
            world_surfaces.material_indices]
        world_count = len(mesh.indices)
        light_radiance = np.where(light_triangles[:world_count],
                                  surfaces[:world_count, 0, 3], 0.0).astype("<f4")
        textured_lights: dict[int, tuple[np.ndarray, EmissiveRegion | None]] = {}
        regions: dict[int, EmissiveRegion | None] = {}
        for index in np.flatnonzero(light_radiance > 0):
            surface = surfaces[index]
            offset, texture_width, texture_height = map(int, surface[4, :3].view("<u4"))
            if texture_width:
                if offset not in regions:
                    end = offset + texture_width * texture_height
                    pixels = texels[offset:end].view(np.uint8)
                    regions[offset] = emissive_region(
                        pixels.reshape(texture_height, texture_width, 4)
                    )
                textured_lights[int(index)] = (surface[1:3], regions[offset])
        # An animated texture's lights cover what any of its frames lights,
        # and take each frame's colour as it steps.
        world_animations = texture_animations(
            bsp, world_surfaces, [("*0", 0, len(mesh.indices))]
        )
        self.animated_lights: list[AnimatedLights] = []
        for animation in world_animations:
            lights = animated_lights(
                animation, light_triangles[:world_count], world_surfaces.materials,
                texels, regions,
            )
            if lights is None:
                continue
            self.animated_lights.append(lights)
            for triangle, region in zip(lights.triangles, lights.regions, strict=True):
                textured_lights[int(triangle)] = (surfaces[triangle, 1:3], region)
            # a light dark in the first frame still makes its polygons; they
            # take the frame's colour below
            dark = lights.triangles[light_radiance[lights.triangles] <= 0]
            light_radiance[dark] = 1.0
        pvs = patched_pvs
        if pvs is None and bsp.visibility.num_clusters:
            pvs = pvs_matrix(bsp, bsp.visibility.num_clusters)
            see_through = transparent_meshes.get("*0") or world_mesh(
                bsp, drop_nodraw=drop_nodraw, materials=definitions, transparent=True
            )
            if len(see_through.indices):
                join_pvs(pvs, see_through_pairs(bsp, see_through.positions, see_through.indices))
        lists = build_light_lists(
            bsp, mesh.positions, mesh.indices,
            light_radiance, self.surface_stride, portals=portals,
            textured_lights=textured_lights, pvs=pvs,
            lava=lava_lights(
                bsp, sky_clusters,
                lava_colors(world_surfaces.materials, texels, regions), all_lava=all_lava,
            ),
        )
        self.polygon_count = len(lists.polygons)
        self.static_polygons = lists.polygons
        for lights in self.animated_lights:
            lights.link(lists.polygons, self.surface_stride)
            lights.recolor(lists.polygons)
        self.num_clusters = lists.num_clusters
        self.pvs = lists.pvs
        # Q2RTX rewrites the whole interaction buffer every frame, merging this
        # frame's model lights into the static lists; keep the static lists in
        # hand so the merged copies can be rebuilt whenever they change.
        self.static_cluster_offsets = lists.offsets[: lists.num_clusters + 1].copy()
        self.static_light_offsets = lists.offsets
        self.static_light_list = lists.lights
        self.model_light_cache: dict[tuple[int, str], list[LightPoly]] = {}
        self.previous_model_lights: tuple[ModelLightKey, ...] | None = None
        polygon_bytes = lists.polygons.tobytes() or bytes(16)
        offset_bytes = lists.offsets.tobytes()
        list_bytes = lists.lights.tobytes() or bytes(4)
        cluster_bytes = struct.pack("<i", len(lists.surface_clusters)) + (
            lists.surface_clusters.astype("<i4", copy=False).tobytes()
        )
        # The world's opaque and transparent instances, one per entity, and
        # more for an MD3's parts and a brush model's transparent faces;
        # and the particles', the sprites' and the beams'.
        instance_capacity = 3 * MAX_ENTITIES + 7
        self.instance_cluster_offset = len(cluster_bytes)
        # The world's transparent triangles keep their own clusters after
        # the instances': a window is lit by its own room's lights.
        cluster_bytes += bytes(4 * instance_capacity)
        transparent_world = transparent_meshes.get("*0")
        self.transparent_cluster_start = (len(cluster_bytes) - 4) // 4
        if transparent_world is not None:
            cluster_bytes += triangle_clusters(
                bsp, transparent_world.positions, transparent_world.indices
            ).astype("<i4").tobytes()
        # then each instance's motion, three rows of floats
        self.instance_motion_start = (len(cluster_bytes) - 4) // 4
        cluster_bytes += bytes(MOTION_BYTES * instance_capacity)
        # and the models' corners in the last frame (MOTION_BYTES)
        self.corner_start = (len(cluster_bytes) - 4) // 4
        cluster_bytes += bytes(4 * CORNER_CAPACITY)
        cluster_capacity = len(cluster_bytes)
        self.properties = device.vk.vkGetPhysicalDeviceProperties(device.physical)
        if (
            max(len(world), texels.nbytes, len(polygon_bytes), len(offset_bytes),
                len(list_bytes), cluster_capacity)
            > self.properties.limits.maxStorageBufferRange
        ):
            raise ValueError("BSP exceeds Vulkan device buffer limits")

        builds: list[AccelerationBuild] = []
        # each brush model's instances: its geometry, surface offset and mask
        self.brush_models: dict[str, list[tuple[int, int, int]]] = {}
        offset = 0
        parts = [(name, submodel, OPAQUE_MASK)
                 for name, submodel in (("*0", mesh), *meshes.items())]
        parts += [(name, submodel, TRANSPARENT_MASK)
                  for name, submodel in transparent_meshes.items()]
        part_ranges = []
        # each brush model's bounds, whose centre (or a corner) picks the
        # cluster its surfaces take their lights from
        self.brush_bounds: dict[str, np.ndarray] = {}
        # Q2RTX's world_aabb: the world model's opaque and transparent
        # triangles, and a unit's margin
        world_points = np.concatenate([
            submodel.positions[submodel.indices.reshape(-1)]
            for name, submodel, _ in parts if name == "*0"
        ])
        self.world_bounds = np.stack((world_points.min(axis=0) - 1, world_points.max(axis=0) + 1))
        for name, submodel, mask in parts:
            part_ranges.append((name, offset, len(submodel.indices)))
            used = submodel.positions[submodel.indices.reshape(-1)]
            bounds = np.stack((used.min(axis=0), used.max(axis=0)))
            if name in self.brush_bounds:
                bounds = np.stack((np.minimum(bounds[0], self.brush_bounds[name][0]),
                                   np.maximum(bounds[1], self.brush_bounds[name][1])))
            self.brush_bounds[name] = bounds
            if offset >= SHADOW_ONLY_INSTANCE:
                raise ValueError(
                    "BSP model surface offset exceeds the Vulkan instance index range"
                )
            indices = submodel.indices
            positions = submodel.positions
            if name != "*0":
                # Each brush uses only a small subset of the shared BSP vertex lump.
                vertices, remapped = np.unique(indices.reshape(-1), return_inverse=True)
                indices = remapped.astype("<u4")
                positions = positions[vertices]
            build = prepare_triangle_geometry(
                device,
                lifetime,
                positions.tobytes(),
                indices.tobytes(),
            )
            builds.append(build)
            self.brush_models.setdefault(name, []).append(
                (acceleration_address(device, build.handle), offset, mask)
            )
            offset += len(submodel.indices)
        brush_animations = texture_animations(bsp, world_surfaces, part_ranges[1:])
        self.texture_animations = world_animations + brush_animations
        # The brush models' animated lights, recoloured as their entity's
        # frame steps (Q2RTX's animate_light_polys over its models).
        self.brush_animated_lights: dict[str, list[AnimatedLights]] = {}
        animated_regions: dict[int, EmissiveRegion | None] = {}
        for animation in brush_animations:
            lights = animated_lights(
                animation, light_triangles, world_surfaces.materials, texels, regions)
            if lights is None:
                continue
            self.brush_animated_lights.setdefault(animation.model, []).append(lights)
            animated_regions.update(zip(lights.triangles.tolist(), lights.regions, strict=True))
        # The brush models' lights, moved with their entities each frame.
        self.brush_lights = {
            name: brush_light_polys(
                meshes[name], surfaces[start:start + count], texels, start, self.surface_stride,
                light_triangles[start:start + count], animated_regions,
            )
            for name, start, count in part_ranges[1:len(meshes) + 1]
        }
        self.brush_lights = {name: lights for name, lights in self.brush_lights.items() if lights}
        identity = [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0]]
        world_parts = self.brush_models.pop("*0")
        static_instances = [
            TriangleInstance(address, surface_offset, identity, mask)
            for address, surface_offset, mask in world_parts
        ]
        # The portals are the tail of the static light table, in BLAS primitive order.
        first_portal = self.polygon_count - len(portals.vertices)
        sky_parts = (
            (ordinary_sky, SKY_INSTANCE),
            (portals.vertices, SKY_LIGHT_INSTANCE | (first_portal << SKY_LIGHT_INDEX_SHIFT)),
        )
        for vertices, flags in sky_parts:
            if len(vertices):
                indices = np.arange(len(vertices) * 3, dtype="<u4")
                build = prepare_triangle_geometry(
                    device, lifetime, vertices.tobytes(), indices.tobytes()
                )
                builds.append(build)
                static_instances.append(TriangleInstance(
                    acceleration_address(device, build.handle), SHADOW_ONLY_INSTANCE, identity,
                    BOUNCE_SKY_MASK, flags,
                ))
        self.static_instances = b"".join(instance_data(device, part) for part in static_instances)
        self.static_clusters = [-1] * len(static_instances)
        # world.comp's TRANSPARENT_ROW: the world's transparent instance (its
        # surface offset) and where its triangles' clusters start.
        self.transparent_world = next(
            ((surface_offset, self.transparent_cluster_start, 1)
             for _, surface_offset, mask in world_parts if mask == TRANSPARENT_MASK),
            (0, 0, 0),
        )
        self.instance_bytes = len(self.static_instances) // len(static_instances)
        self.alias_geometry: dict[Hashable, AliasGeometry] = {}
        self.retired_aliases: list[AliasGeometry] = []
        # each model mesh's frames on the GPU (keeping the mesh, so its id
        # isn't taken by another), and this frame's animation records
        self.mesh_buffers: dict[int, tuple[TracedMesh, MeshBuffer]] = {}
        self.animation_records = lifetime.enter_context(allocate_buffer(
            device, ANIMATION_RECORD_ROWS * 16 * instance_capacity,
            device.vk.VK_BUFFER_USAGE_STORAGE_BUFFER_BIT, host_visible=True,
        ))
        self.animation_count = 0
        # With asynchronous, trace() returns once its work is submitted, so
        # the frame's trace runs on the GPU while the CPU builds the next
        # one; whatever writes or frees what the trace reads waits for it
        # first (device.finish). Q2RTX's frames overlap the same way.
        self.asynchronous = False
        lifetime.callback(self._close_alias_geometry)
        # The world's own instance plus one per entity, and an MD3's one per
        # part, so the entity count alone is not the whole bound. _update_
        # instances still refuses a scene that needs more than this.
        self.instance_buffer, self.top = prepare_instance_buffer(
            device, lifetime, instance_capacity
        )
        self.builds: tuple[tuple[AccelerationBuild, ...], AccelerationBuild] | None = (
            tuple(builds),
            self.top,
        )
        self.scene = self.top.handle
        self.previous_brushes: tuple[tuple[str, bytes], ...] | None = None
        self.brush_data = self.static_instances
        self.brush_clusters = list(self.static_clusters)
        self.previous_instances: bytes | None = None
        self.previous_instance_clusters = b""
        # the instances' placements (instance_motion) in the last frame and
        # their motion rows in this one
        self.previous_placements: dict[Hashable, np.ndarray] = {}
        # each model pose's mesh, blend and world placement in the last frame
        self.previous_poses: dict[Hashable, tuple[TracedMesh, PoseBlend, np.ndarray]] = {}
        self.instance_motion_rows = b""
        self.motion_count = 0
        self.load_skin = load_skin
        self.overrides = overrides
        self.skin_layouts: dict[str, AliasTexture | None] = {}
        self.sky_offset = texels.nbytes
        has_sky = np.any(bsp.texinfo["flags"] & SurfaceFlags.SKY)
        self.sky_capacity = SKY_TEXTURE_BYTES if has_sky else 0
        self.texture_end = texels.nbytes + self.sky_capacity
        self.sky_data = np.zeros((7, 4), dtype="<f4")
        self.sky_speed = 0.0
        self.sky_light_mass = 0.0
        self.sun_clip = 0.0
        self.static_sky = StaticSky()
        # where each model's surface records are (its material key and
        # offset), which alias_animate.comp writes again only when moved
        self.alias_surface_layout: tuple[tuple[Hashable, int], ...] = ()
        self.primary_aliases: set[int] = set()
        # The effects' records take the buffer's last bytes, after the
        # models' records.
        self.world = self._upload(
            lifetime, world, (ALIAS_SURFACE_BYTES if load_skin else 0) + EFFECT_RECORD_BYTES
        )
        self.effect_record_offset = (self.world.size - EFFECT_RECORD_BYTES) & ~15
        # The particles', the sprites' and the beams' structures; their
        # instances' custom index tells world.comp which kind was hit (0, 1
        # and 2), and their records' sizes where each kind's start.
        self.effect_geometry = (
            EffectGeometry(device, lifetime, PARTICLE_CAPACITY),
            EffectGeometry(device, lifetime, SPRITE_CAPACITY),
            EffectGeometry(device, lifetime, BEAM_CAPACITY, boxes=True),
        )
        self.effect_record_bytes = (16, 16, BEAM_RECORD_ROWS * 16)
        self.effect_instances = b"".join(
            instance_data(device, TriangleInstance(geometry.address, kind, identity,
                                                   EFFECTS_MASK))
            for kind, geometry in enumerate(self.effect_geometry)
        )
        # each kind's count; None until its first build, which the scene needs
        self.effect_counts: list[int | None] = [None, None, None]
        # whether this frame traces an explosion or flash model, which the
        # effects rays see
        self.traced_explosions = False
        self.sprite_textures: dict[str, TextureDescriptor | None] = {}
        self.texture_resources = lifetime.enter_context(ExitStack())
        self.retired_textures = lifetime.enter_context(ExitStack())
        # the atlas is copied on the GPU when it grows (_grow_texture_atlas)
        self.textures = self._upload(
            self.texture_resources, texels.tobytes(),
            self.sky_capacity + (ALIAS_TEXTURE_BYTES if load_skin else 0),
            device.vk.VK_BUFFER_USAGE_TRANSFER_SRC_BIT,
        )
        self.bound_textures: Buffer | None = None
        # The polygon rows carry headroom for the model lights the frame
        # injects after them; the index lists carry Q2RTX's node budget.
        self.light_polygons = self._upload(
            lifetime, polygon_bytes, MAX_MODEL_LIGHTS * LIGHT_POLY_VEC4S * 16
        )
        # then the last frame's list lengths (Q2RTX's light_counts_history):
        # the denoiser's gradient samples replay the last frame's choice of
        # light, which its lengths set
        self.light_count_start = len(lists.offsets)
        self.list_lengths = np.diff(lists.offsets).astype("<i4")
        # and the static lists' offsets, which index the shadowing
        # statistics (Q2RTX's pt_light_stats): a cluster's static lights
        # lead its list, the injected model lights follow
        self.static_offset_start = self.light_count_start + len(self.list_lengths)
        self.cluster_offsets = self._upload(
            lifetime, offset_bytes + self.list_lengths.tobytes() + offset_bytes)
        self.written_lengths = self.list_lengths
        # Q2RTX's light_stats buffers: for each static list entry and each of
        # six orientations of the surface, the rays to the light that reached
        # it and those that were shadowed; three of them, a frame's each
        self.light_stats_size = max(1, int(lists.offsets[-1])) * LIGHT_STATS_PER_ENTRY
        self.light_stats = lifetime.enter_context(allocate_buffer(
            device, 4 * LIGHT_STATS_REGIONS * self.light_stats_size,
            device.vk.VK_BUFFER_USAGE_STORAGE_BUFFER_BIT
            | device.vk.VK_BUFFER_USAGE_TRANSFER_DST_BIT,
        ))
        self.light_stats_cleared = False
        # the GPU's time for a trace's work, for Q2RTX's dynamic resolution
        # (its profiler's frame time): two timestamps
        self.timestamps: Any = None
        self.timestamp_period = 0.0  # nanoseconds a tick
        self.timestamps_written = False
        limits = self.properties.limits
        if limits.timestampComputeAndGraphics and limits.timestampPeriod > 0:
            vk = device.vk
            self.timestamps = vk.vkCreateQueryPool(device.handle, vk.VkQueryPoolCreateInfo(
                queryType=vk.VK_QUERY_TYPE_TIMESTAMP, queryCount=2), None)
            lifetime.callback(vk.vkDestroyQueryPool, device.handle, self.timestamps, None)
            self.timestamp_period = float(limits.timestampPeriod)
        # the last trace's GPU time, in milliseconds (None until known)
        self.gpu_milliseconds: float | None = None
        # the adapted EV, read back for tm_debug's text (Q2RTX's feedback)
        self.tone_feedback = lifetime.enter_context(allocate_buffer(
            device, 16, device.vk.VK_BUFFER_USAGE_STORAGE_BUFFER_BIT, host_visible=True,
        ))
        self.light_list = self._upload(lifetime, list_bytes, MAX_LIGHT_LIST_NODES * 4)
        self.surface_clusters = self._upload(lifetime, cluster_bytes)
        shaders = Path(__file__).parent / "shaders"
        self.animate_pass = create_query_pipelines(
            device, lifetime, self.scene, ((shaders / "alias_animate.spv").read_bytes(),),
            ((self.animation_records, self.world, self.surface_clusters),),
        )[0][0]
        self.trace_shader = (shaders / "world.spv").read_bytes()
        self.resolve_shader = (shaders / "resolve.spv").read_bytes()
        self.asvgf_shader = (shaders / "asvgf.spv").read_bytes()
        self.bloom_shader = shaders / "bloom.spv"
        self.tone_shader = shaders / "tone_curve.spv"
        self.exposure_shader = (shaders / "exposure.spv").read_bytes()
        self.upscale_shader = shaders / "upscale.spv"
        self.fsr_shader = shaders / "fsr.spv"
        # Frame descriptors reference map buffers and must be released first.
        lifetime.callback(self.frame_resources.close)
        self.resize(width, height)

    def set_sky(
        self, faces: tuple[np.ndarray, ...] | None, speed: float,
        axis: Sequence[float], *, hdr: bool = False, sky_light_mass: float = 0.0,
        sun_clip: float = 0.0,
    ) -> None:
        """Fill the reserved atlas region and invalidate lighting from the old
        sky. sky_light_mass, where it's positive, weighs the sky lights
        against the other polygon lights when one is picked to sample, as
        Q2RTX's physical sky does with its luminance; otherwise each counts
        as a light of luminance 1, as Q2RTX's sky box. sun_clip, where
        it's positive, is Q2RTX's physical sky's remove_sun (200 times
        pt_env_scale): the light samples and indirect rays see the sky
        held under it times one minus the cosine to the sun."""
        self.device.finish()
        self.previous_frame = None
        self.sample_index = 0
        self.sky_light_mass = sky_light_mass
        self.sun_clip = sun_clip
        self.sky_data.fill(0)
        self.sky_speed = 0.0
        if faces is None or not self.sky_capacity:
            return
        total = sum(face.nbytes for face in faces)
        if total > self.sky_capacity or self.sky_offset + total > self.textures.size:
            return
        offset = self.sky_offset
        descriptors = self.sky_data[1:].view("<u4")
        with vulkan_errors(self.device.vk), self.textures.mapped() as mapped:
            for index, face in enumerate(faces):
                height, width = face.shape[:2]
                end = offset + face.nbytes
                mapped[offset:end] = face.tobytes()
                descriptors[index] = offset // 4, width, height, int(hdr)
                offset = end
        norm = math.sqrt(sum(value * value for value in axis))
        if norm > 0.0:
            self.sky_data[0, :3] = np.asarray(axis) / norm
            self.sky_speed = speed

    def resize(
        self, width: int, height: int, *, output_size: tuple[int, int] | None = None,
        upscaler: Upscaler = Upscaler.TEMPORAL,
        sharpen: bool = False,
        bloom: bool = False,
        tone_curve: bool = False,
        denoise: bool = True,
    ) -> None:
        """Replace per-pixel buffers while keeping the static scene. The
        upscaler brings the traced image to output_size (see Scaling); with
        sharpen, FSR's RCAS sharpens EASU's or TAAU's output."""
        if denoise:
            # Q2RTX's checkerboard splits each row into two fields of half
            # the width, so the denoiser traces an even width.
            width += width & 1
        output_size = output_size or (width, height)
        if upscaler is Upscaler.TAAU and not denoise:
            raise ValueError("TAAU is the denoiser's TAA")
        # what runs after the tone curve, on the image at post_size
        temporal = upscaler is Upscaler.TEMPORAL and output_size != (width, height)
        easu = upscaler is Upscaler.FSR
        rcas = sharpen and upscaler in (Upscaler.FSR, Upscaler.TAAU)
        post_size = output_size if upscaler is Upscaler.TAAU else (width, height)
        if post_size != output_size and not (temporal or easu):
            raise ValueError("Nothing upscales the traced image")
        if ((width, height) == (self.width, self.height) and output_size == self.output_size
                and (temporal, easu, rcas, post_size) == self.scaling_passes
                and bloom == (self.bloom_groups is not None)
                and tone_curve == self.tone_enabled and denoise == bool(self.denoise_passes)
                and self.bound_textures is self.textures):
            return
        if min(width, height, *output_size) <= 0:
            raise ValueError("Trace width and height must be positive")
        # the buffers replaced may be in use by a frame still tracing
        self.device.finish()
        device = self.device
        vk = device.vk
        history_stride = HISTORY_BYTES_PER_PIXEL
        if self.has_specular:
            history_stride += REFLECTION_BYTES_PER_PIXEL
        groups = (math.ceil(width / 8), math.ceil(height / 8), 1)
        grad_width = math.ceil(width / GRADIENT_DOWNSCALE)
        grad_height = math.ceil(height / GRADIENT_DOWNSCALE)
        strata = grad_width * grad_height
        low_groups = (math.ceil(grad_width / 8), math.ceil(grad_height / 8), 1)
        history_size = width * height * history_stride
        scratch_size = 0
        post_pixels = post_size[0] * post_size[1]
        if denoise:
            history_size = width * height * DENOISE_FRAME_BYTES_PER_PIXEL
            history_size += strata * DENOISE_STRATUM_BYTES
            scratch_size = width * height * DENOISE_SCRATCH_BYTES_PER_PIXEL
            scratch_size += strata * DENOISE_SCRATCH_BYTES_PER_STRATUM
        output_pixels = output_size[0] * output_size[1]
        # The post-processing buffer, at post_size: the display pixels, the
        # upscaler's plane guides, the HDR image, the bloom's quarter-size
        # images and the tone curve's words.
        size = post_pixels * 4
        quarter_width, quarter_height = math.ceil(post_size[0] / 4), math.ceil(post_size[1] / 4)
        quarter_pixels = quarter_width * quarter_height
        bloom_groups = (math.ceil(quarter_width / 8), math.ceil(quarter_height / 8), 1)
        post_groups = (math.ceil(post_size[0] / 8), math.ceil(post_size[1] / 8), 1)
        low_size = size * 2 if temporal else size
        if bloom or tone_curve:
            low_size = size * 4 + 24 * quarter_pixels
        if tone_curve:
            low_size += 4 * TONE_BUFFER_WORDS
        upscale_size = output_pixels * UPSCALE_HISTORY_BYTES_PER_PIXEL if temporal else 0
        taa_size = post_pixels * TAA_HISTORY_BYTES_PER_PIXEL if denoise else 0
        output_groups = (math.ceil(output_size[0] / 8), math.ceil(output_size[1] / 8), 1)
        largest_buffer = max(history_size, upscale_size, low_size, scratch_size, taa_size)
        if largest_buffer > self.properties.limits.maxStorageBufferRange or any(
            max(groups[axis], output_groups[axis], post_groups[axis])
            > self.properties.limits.maxComputeWorkGroupCount[axis]
            for axis in range(3)
        ):
            raise ValueError("Trace resolution exceeds Vulkan device buffer or dispatch limits")

        usage = vk.VK_BUFFER_USAGE_STORAGE_BUFFER_BIT
        hand_on = temporal or easu or rcas
        with vulkan_errors(vk), ExitStack() as resources:
            # read back by the preview, copied into a texture by the native renderer
            output = resources.enter_context(
                allocate_buffer(
                    device, output_pixels * 4,
                    usage | vk.VK_BUFFER_USAGE_TRANSFER_SRC_BIT,
                    host_visible=True,
                ),
            )
            history = [
                resources.enter_context(allocate_buffer(device, history_size, usage))
                for _ in range(2)
            ]
            low = (
                resources.enter_context(allocate_buffer(device, low_size, usage))
                if hand_on or bloom or tone_curve else output
            )
            storage = (
                low, self.world, self.textures, self.light_polygons,
                self.cluster_offsets, self.surface_clusters, self.light_list,
            )
            shaders: tuple[bytes, ...] = (
                self.trace_shader, self.resolve_shader, self.exposure_shader,
            )
            sets: tuple[tuple[Buffer, ...], ...] = (
                (*storage, history[0], history[1]), (*storage, history[1], history[0]),
            )
            denoise_passes = []
            if denoise:
                # Nothing needs clearing: a new size starts without history,
                # and each frame writes every row the next one reads.
                scratch = resources.enter_context(allocate_buffer(device, scratch_size, usage))
                taa = [
                    resources.enter_context(allocate_buffer(device, taa_size, usage))
                    for _ in range(2)
                ]
                # Binding 10 holds the denoiser's images in its sets and the
                # display output in the later postprocess sets; 11 and 12
                # the TAA's output and the previous one.
                denoise_passes = create_query_pipelines(
                    device,
                    resources,
                    self.scene,
                    tuple(
                        self.trace_shader if stage.variant is None else self.asvgf_shader
                        for stage in DENOISE_PASSES
                    ),
                    (
                        (*sets[0], scratch, taa[0], taa[1]),
                        (*sets[1], scratch, taa[1], taa[0]),
                    ),
                    reflections=self.has_specular,
                    variants={
                        index: 1 if stage.variant is None else stage.variant
                        for index, stage in enumerate(DENOISE_PASSES)
                    },
                    fixed=((LIGHT_STATS_BINDING, self.light_stats),),
                )
            # The postprocess sets: binding 10 is the output, 11 and 12
            # upscale.comp's history, or 11 EASU's output for RCAS.
            variants: dict[int, int] = {}
            if temporal:
                display = [
                    resources.enter_context(allocate_buffer(device, upscale_size, usage))
                    for _ in range(2)
                ]
                shaders += (self.upscale_shader.read_bytes(),)
                sets = (
                    (*sets[0], output, display[0], display[1]),
                    (*sets[1], output, display[1], display[0]),
                )
            elif easu or rcas:
                upscaled = resources.enter_context(
                    allocate_buffer(device, output_pixels * 4, usage)
                )
                variants.update({len(shaders): 0, len(shaders) + 1: 1})
                shaders += (self.fsr_shader.read_bytes(),) * 2
                sets = tuple((*storage_set, output, upscaled) for storage_set in sets)
            else:
                sets = tuple((*storage_set, output) for storage_set in sets)
            for enabled, shader in ((bloom, self.bloom_shader), (tone_curve, self.tone_shader)):
                if enabled:
                    variants.update({len(shaders) + stage: stage for stage in range(4)})
                    shaders += (shader.read_bytes(),) * 4
            # The shaders share the two descriptor sets that swap current and old history.
            passes = create_query_pipelines(
                device,
                resources,
                self.scene,
                shaders,
                sets,
                reflections=self.has_specular,
                variants=variants,
                fixed=((LIGHT_STATS_BINDING, self.light_stats),
                       (TONE_FEEDBACK_BINDING, self.tone_feedback)),
            )
            self.frame_resources.close()
            self.retired_textures.close()
            self.frame_resources.enter_context(resources.pop_all())
        self.bound_textures = self.textures
        self.output = output
        self.history = history
        self.passes = passes
        self.denoise_passes = denoise_passes
        self.groups = groups
        self.low_groups = low_groups
        self.post_groups = post_groups
        self.output_groups = output_groups
        self.scaling_passes = (temporal, easu, rcas, post_size)
        self.upscaler, self.sharpen = upscaler, sharpen
        self.upscale_groups = output_groups if temporal else None
        self.bloom_groups = bloom_groups if bloom else None
        self.tone_enabled = tone_curve
        self.previous_tone_time: float | None = None
        self.output_size = output_size
        self.width, self.height = width, height
        self.previous_frame = None
        self.history_count = 0
        self.history_buffer = 0
        self.sample_index = 0
        self.previous_jitter = (0.0, 0.0)
        self.auto_exposure_active = False

    def _upload(self, lifetime: ExitStack, data: bytes, reserve: int = 0,
                usage: int = 0) -> Buffer:
        buffer = lifetime.enter_context(
            allocate_buffer(
                self.device,
                min(len(data) + reserve, self.properties.limits.maxStorageBufferRange),
                self.device.vk.VK_BUFFER_USAGE_STORAGE_BUFFER_BIT | usage,
                host_visible=True,
            )
        )
        with buffer.mapped() as mapped:
            mapped[: len(data)] = data
        return buffer

    def _store_alias_texture(
        self, pixels: np.ndarray | None, srgb: bool = True,
    ) -> TextureDescriptor | None:
        """Pack skin pixels into the atlas tail and return their descriptor."""
        if pixels is None:
            return None
        self.device.finish()
        packed = atlas_texels(pixels, srgb)
        height, width = pixels.shape[:2]
        end = self.texture_end + packed.nbytes
        if end > self.textures.size and not self._grow_texture_atlas(end):
            return None
        with self.textures.mapped() as mapped:
            mapped[self.texture_end : end] = packed.tobytes()
        descriptor = self.texture_end // 4, width, height
        self.texture_end = end
        return descriptor

    def _grow_texture_atlas(self, required: int) -> bool:
        """Keep atlas offsets stable as new model skins appear."""
        limit = self.properties.limits.maxStorageBufferRange
        if required > limit:
            return False
        atlas = self.textures
        size = min(limit, max(required, atlas.size * 2))
        vk = self.device.vk
        with ExitStack() as resources:
            replacement = resources.enter_context(allocate_buffer(
                self.device, size,
                vk.VK_BUFFER_USAGE_STORAGE_BUFFER_BIT | vk.VK_BUFFER_USAGE_TRANSFER_SRC_BIT
                | vk.VK_BUFFER_USAGE_TRANSFER_DST_BIT,
                host_visible=True,
            ))
            # copied on the GPU: the host reads mapped memory slowly (it is
            # not cached), a second for a few hundred MB
            if self.texture_end:
                with self.device.commands() as command:
                    vk.vkCmdCopyBuffer(command, atlas.handle, replacement.handle, 1, [
                        vk.VkBufferCopy(srcOffset=0, dstOffset=0, size=self.texture_end)])
                    # before the traces read it and the host writes after it
                    vk.vkCmdPipelineBarrier(
                        command, vk.VK_PIPELINE_STAGE_TRANSFER_BIT,
                        vk.VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT | vk.VK_PIPELINE_STAGE_HOST_BIT,
                        0, 1, [vk.VkMemoryBarrier(
                            srcAccessMask=vk.VK_ACCESS_TRANSFER_WRITE_BIT,
                            dstAccessMask=vk.VK_ACCESS_SHADER_READ_BIT
                            | vk.VK_ACCESS_HOST_READ_BIT | vk.VK_ACCESS_HOST_WRITE_BIT)],
                        0, None, 0, None,
                    )
            self.retired_textures.enter_context(self.texture_resources.pop_all())
            self.texture_resources.enter_context(resources.pop_all())
        self.textures = replacement
        return True

    def _alias_texture(self, name: str) -> AliasTexture | None:
        if not name or self.load_skin is None:
            return None
        if name not in self.skin_layouts:
            self.skin_layouts[name] = None
            pixels = self.load_skin(name, ImageType.SKIN)
            if pixels is None:
                # Q2RTX's material has no base image, so its texture index
                # is 0: the invalid texture, a magenta texel
                pixels = INVALID_TEXTURE
            base = self._store_alias_texture(pixels)
            if base is not None:
                material = Material()
                emissive: TextureDescriptor = (0, 0, 0)
                normal: TextureDescriptor = (0, 0, 0)
                light_color = (0.0, 0.0, 0.0)
                entire = False
                texcoord_area = 0.0
                if self.overrides is not None:
                    model = name.rpartition(".")[0] or name
                    material, emissive_pixels, normal_pixels = self.overrides.get_model(model)
                    emissive = self._store_alias_texture(emissive_pixels) or (0, 0, 0)
                    if normal_pixels is not None:
                        normal_pixels = normalized_normal_map(normal_pixels)
                    normal = self._store_alias_texture(normal_pixels, srgb=False) or (0, 0, 0)
                    light_color, entire, texcoord_area = _emissive_light_stats(emissive_pixels)
                self.skin_layouts[name] = AliasTexture(
                    base, emissive, normal, material,
                    light_color, entire, texcoord_area,
                )
        return self.skin_layouts[name]

    def _model_lights(
        self, aliases: Sequence[AliasShadow], brushes: Sequence[BrushInstance] = ()
    ) -> list[LightPoly]:
        """This frame's instanced model lights (Q2RTX's model draw loop): the
        brush models' first, as Q2RTX's process_bsp_entity adds them, then
        the models'.

        A model skin only lights the scene when its material carries Q2RTX's
        ``is_light`` flag and its emissive map is not empty. The light polygons
        are extracted once per model (``extract_model_lights``, which refuses
        multi-frame and skeletal models the way Q2RTX does) and mapped into
        world space per entity (``instance_model_lights``), capped at
        ``MAX_MODEL_LIGHTS`` as Q2RTX breaks on overflow.
        """
        lights: list[LightPoly] = []
        for brush in brushes:
            polys = self._brush_light_polys(brush.name)
            if polys:
                transform = np.asarray(brush.transform, dtype="<f4")
                lights.extend(instance_model_lights(polys, transform, self.bsp))
        for pose in aliases:
            texture = self._alias_texture(pose.skin)
            if texture is None or not texture.material.is_light or texture.emissive == (0, 0, 0):
                continue
            key = (id(pose.mesh), pose.skin)
            extracted = self.model_light_cache.get(key)
            if extracted is None:
                positions = pose_points(pose)
                extracted = extract_model_lights(
                    [ModelMesh(
                        positions=positions,
                        indices=pose.mesh.indices,
                        is_light=True,
                        has_emissive=True,
                        light_color=texture.light_color,
                        entire_texture_emissive=texture.entire_texture_emissive,
                        light_texcoord_area=texture.light_texcoord_area,
                    )],
                    pose.num_frames,
                    False,  # Q2 models have no skeletal animation
                    pose.skin,
                    printing.printf,
                )
                self.model_light_cache[key] = extracted
            lights.extend(instance_model_lights(extracted, np.array(pose.transform), self.bsp))
            if len(lights) >= MAX_MODEL_LIGHTS:
                break
        return lights[:MAX_MODEL_LIGHTS]

    def _brush_light_polys(self, name: str) -> list[LightPoly] | None:
        """A brush model's light polygons, those of its animated textures in
        their current frame's colour."""
        polys = self.brush_lights.get(name)
        animated = self.brush_animated_lights.get(name)
        if not polys or not animated:
            return polys
        colors: dict[int, np.ndarray] = {}
        for lights in animated:
            step_colors = lights.colors[lights.animation.step]
            for triangle, color in zip(lights.triangles.tolist(), step_colors, strict=True):
                colors[triangle * self.surface_stride] = color
        return [
            replace(poly, color=(float(color[0]), float(color[1]), float(color[2])))
            if (color := colors.get(poly.emitter)) is not None else poly
            for poly in polys
        ]

    def _update_model_lights(
        self,
        aliases: Sequence[AliasShadow],
        brushes: Sequence[BrushInstance] = (),
        beam_lights: Sequence[LightPoly] = (),
    ) -> bool:
        """Merge this frame's model lights into the interaction lists.

        Q2RTX rewrites the whole light buffer every frame; this port rebuilds
        only when the instanced lights change, and falls back to the static
        lists when the merged lists would not fit (Q2RTX's ``copy_bsp_lights``).
        Returns whether the lists changed, so the caller can reset the history.
        """
        # Q2RTX appends the beams' lights to the models'.
        lights = [*self._model_lights(aliases, brushes), *beam_lights][:MAX_MODEL_LIGHTS]
        key = tuple(
            (light.cluster, light.positions.tobytes(), light.color, light.emissive_factor,
             light.emitter, light.adapted)
            for light in lights
        )
        if key == self.previous_model_lights:
            return False
        self.previous_model_lights = key
        result = inject_model_lights(
            self.pvs, self.num_clusters, self.static_cluster_offsets,
            self.static_light_list,
            np.fromiter((light.cluster for light in lights), dtype=np.int32,
                        count=len(lights)),
            self.polygon_count,
            warn=printing.printf,
        )
        if result is None:
            offsets, list_data = self.static_light_offsets, self.static_light_list
        else:
            offsets, list_data = result
        self.list_lengths = np.diff(offsets).astype("<i4")
        with self.cluster_offsets.mapped() as mapped:
            mapped[: offsets.nbytes] = offsets.tobytes()
        with self.light_list.mapped() as mapped:
            mapped[: list_data.nbytes] = list_data.tobytes()
        # Append the model lights' polygon rows after the static ones; their
        # indices run from polygon_count, as inject_model_lights assumed.
        if lights:
            rows = np.zeros((len(lights), LIGHT_POLY_VEC4S, 4), dtype="<f4")
            for index, light in enumerate(lights):
                # Q2RTX's copy_light: the colour carries the emissive factor,
                # one component per vertex's .w slot, and the tail row marks a
                # model light with emitter -1 and its radiance. A brush model's
                # light names its surface, with a baked colour, so it follows
                # the surface's light style as the world's lights do.
                color = np.asarray(light.color, dtype="<f4") * light.emissive_factor
                rows[index, :3, :3] = light.positions
                rows[index, :3, 3] = color
                rows[index, 3, 0] = light.emitter
                rows[index, 3, 1] = float(np.dot(color, (0.2126, 0.7152, 0.0722)))
                rows[index, 3, 2] = light.emitter >= 0
                rows[index, 3, 3] = light.adapted
            start = self.polygon_count * LIGHT_POLY_VEC4S * 16
            with self.light_polygons.mapped() as mapped:
                mapped[start : start + rows.nbytes] = rows.tobytes()
        return True

    def _write_last_lengths(self, lengths: np.ndarray) -> None:
        """Keep the last frame's light list lengths after the offsets."""
        if np.array_equal(lengths, self.written_lengths):
            return
        start = 4 * self.light_count_start
        with self.cluster_offsets.mapped() as mapped:
            mapped[start:start + lengths.nbytes] = lengths.tobytes()
        self.written_lengths = lengths

    def _close_alias_geometry(self) -> None:
        self.device.finish()
        for geometry in (*self.alias_geometry.values(), *self.retired_aliases):
            geometry.resources.close()
        for _, frames in self.mesh_buffers.values():
            frames.resources.close()
        self.alias_geometry.clear()
        self.retired_aliases.clear()
        self.mesh_buffers.clear()

    def _mesh_buffer(self, mesh: TracedMesh) -> MeshBuffer:
        """A mesh's frames on the GPU, uploaded on first use."""
        cached = self.mesh_buffers.get(id(mesh))
        if cached is None:
            cached = mesh, load_mesh_buffer(self.device, mesh)
            self.mesh_buffers[id(mesh)] = cached
        return cached[1]

    def _alias_data(
        self,
        aliases: Sequence[AliasShadow],
    ) -> tuple[bytes, tuple[AccelerationBuild, ...], list[int], list[AliasShadow],
               list[dict[str, Any]]]:
        """The models' instances, the builds that changed, and each
        instance's cluster, pose and animation work (animation_record's
        targets; empty for none)."""
        self.primary_aliases.clear()
        self.traced_explosions = False
        if not aliases:
            self.alias_surface_layout = ()
            return b"", (), [], [], []
        keys = [alias_key(pose) for pose in aliases]
        requested = set(keys)
        available: dict[int, list[Hashable]] = {}
        for key in self.alias_geometry.keys() - requested:
            available.setdefault(id(self.alias_geometry[key].mesh), []).append(key)

        instances = []
        clusters: list[int] = []
        # the models whose light cluster is looked up, all at once: their
        # places in clusters, and their origins
        lit: list[int] = []
        origins: list[np.ndarray] = []
        instance_poses: list[AliasShadow] = []
        work: list[dict[str, Any]] = []
        changed = []
        previous_layout = set(self.alias_surface_layout)
        layout: list[tuple[Hashable, int]] = []
        surface_offsets: dict[Hashable, int] = {}
        surface_count = self.static_surface_count
        for key, pose in zip(keys, aliases, strict=True):
            jobs: dict[str, Any] = {}
            geometry = self.alias_geometry.get(key)
            if geometry is None:
                # Identical poses share a BLAS regardless of entity order or
                # transform; another pose of the mesh is refitted.
                spare = available.get(id(pose.mesh))
                if spare:
                    geometry = self.alias_geometry.pop(spare.pop())
                    geometry.refit(self.device)
                else:
                    geometry = load_alias_geometry(self.device, pose)
                    if geometry is None:
                        continue
                self.alias_geometry[key] = geometry
                changed.append(geometry.build)
                jobs["vertex_address"] = geometry.vertex_address
            instance_poses.append(pose)
            work.append(jobs)
            if not pose.skin:
                instances.append(geometry.instance(self.device, pose))
                clusters.append(-1)
                continue
            # The radiance is part of the surface record, so an explosion's
            # fading alpha rewrites it like a change of skin does.
            material_key = key, pose.skin, pose.radiance, pose.transparency
            if material_key not in surface_offsets:
                texture = self._alias_texture(pose.skin)
                count = len(pose.mesh.indices) if texture is not None else 0
                end = surface_count + count
                if (
                    texture is not None
                    and end <= SHADOW_ONLY_INSTANCE
                    and FRAME_BYTES + end * self.surface_stride * 16
                    <= self.effect_record_offset
                ):
                    surface_offsets[material_key] = surface_count
                    # the records stay where the last frame wrote them
                    if (material_key, surface_count) not in previous_layout:
                        jobs["surface_row"] = (
                            FRAME_BYTES // 16 + surface_count * self.surface_stride)
                        jobs["texture"] = texture
                        jobs["stride"] = self.surface_stride
                    layout.append((material_key, surface_count))
                    surface_count = end
                else:
                    surface_offsets[material_key] = SHADOW_ONLY_INSTANCE
            offset = surface_offsets[material_key]
            if pose.primary and offset != SHADOW_ONLY_INSTANCE:
                self.primary_aliases.add(pose.entity_id)
                # seen by the effects rays only (alias.py's instance_mask)
                self.traced_explosions |= pose.radiance is not None
            instances.append(geometry.instance(self.device, pose, offset))
            clusters.append(-1)
            if offset != SHADOW_ONLY_INSTANCE:
                lit.append(len(clusters) - 1)
                origins.append(pose.world_placement()[:, 3])
        # Q2RTX's fill_model_instance: a model is lit from its origin's cluster
        if origins:
            found = point_clusters(self.bsp, np.array(origins, dtype=np.float64))
            for index, cluster in zip(lit, found.tolist(), strict=True):
                clusters[index] = cluster

        # Retain unused poses for reuse, with a map-wide bound on their storage.
        excess = len(self.alias_geometry) - MAX_ENTITIES
        if excess > 0:
            retired = [key for key in self.alias_geometry if key not in requested]
            for key in retired[:excess]:
                self.retired_aliases.append(self.alias_geometry.pop(key))
        self.alias_surface_layout = tuple(layout)
        return b"".join(instances), tuple(changed), clusters, instance_poses, work

    def _animate_textures(self, time: float, brushes: Sequence[BrushInstance]) -> None:
        """Write the records of the animated textures whose frame changed:
        Q2RTX's animate_materials.comp steps them on the GPU, here their
        rows are written again."""
        frames = animation_frames(time, brushes)
        writes = []
        stepped: set[int] = set()
        for animation in self.texture_animations:
            frame = frames.get(animation.model)
            if frame is None:
                continue
            step = frame % len(animation.chain)
            if step == animation.step:
                continue
            animation.step = step
            stepped.add(id(animation))
            rows = animation.rows(step, self.surface_materials)
            if self.surface_stride < SURFACE_ROWS:
                rows = stock_rows(rows)
            writes.append((animation.triangles, rows))
        if not writes:
            return
        self._recolor_animated_lights(stepped)
        record_bytes = self.surface_stride * 16
        with self.world.mapped() as mapped:
            for triangles, rows in writes:
                # one write per run of consecutive triangles
                breaks = np.flatnonzero(np.diff(triangles) != 1) + 1
                runs = zip(np.split(triangles, breaks), np.split(rows, breaks), strict=True)
                for run, run_rows in runs:
                    start = FRAME_BYTES + int(run[0]) * record_bytes
                    data = run_rows.tobytes()
                    mapped[start:start + len(data)] = data

    def _recolor_animated_lights(self, stepped: set[int]) -> None:
        """Give the lights of the animated textures that stepped their new
        frame's colour, in the polygon rows and their luminance."""
        if not self.animated_lights:
            return
        polygons = self.static_polygons
        changed = []
        for lights in self.animated_lights:
            if id(lights.animation) not in stepped or not len(lights.polygons):
                continue
            lights.recolor(polygons)
            changed.append(lights.polygons)
        if not changed:
            return
        indices = np.unique(np.concatenate(changed))
        row_bytes = LIGHT_POLY_VEC4S * 16
        with self.light_polygons.mapped() as mapped:
            breaks = np.flatnonzero(np.diff(indices) != 1) + 1
            for run in np.split(indices, breaks):
                start = int(run[0]) * row_bytes
                data = polygons[run[0]:run[-1] + 1].tobytes()
                mapped[start:start + len(data)] = data

    def _brush_data(self, brushes: Sequence[BrushInstance]) -> bytes:
        key = tuple(
            (
                brush.name,
                struct.pack("<12f", *brush.transform[0], *brush.transform[1], *brush.transform[2]),
                brush.alpha,
            )
            for brush in brushes
        )
        if key != self.previous_brushes:
            instances = [self.static_instances]
            clusters = list(self.static_clusters)
            for brush in brushes:
                # Q2RTX's process_bsp_entity: the cluster of the model's
                # centre, or of a corner when the centre is in no leaf (a
                # door slid into a wall).
                bounds = self.brush_bounds.get(brush.name)
                cluster = -1 if bounds is None else model_light_cluster(
                    self.bsp, bounds, np.asarray(brush.transform, dtype=np.float64)
                )
                # Q2RTX's process_bsp_entity: a translucent model is all
                # transparent (AS_FLAG_TRANSPARENT), its alpha in its
                # instance; it casts no shadow
                flags = translucent_flags(brush.alpha) if brush.translucent else 0
                for address, offset, mask in self.brush_models.get(brush.name, ()):
                    if brush.translucent:
                        mask = TRANSPARENT_MASK
                    instances.append(
                        instance_data(
                            self.device,
                            TriangleInstance(address, offset, brush.transform, mask, flags),
                        )
                    )
                    clusters.append(cluster)
            self.brush_data = b"".join(instances)
            self.brush_clusters = clusters
            self.previous_brushes = key
        return self.brush_data

    def _update_motion(
        self,
        brushes: Sequence[BrushInstance],
        alias_poses: Sequence[AliasShadow],
        work: Sequence[dict[str, Any]],
    ) -> None:
        """Write each instance's motion since the last frame, in the order
        of the instances: the world's, the brush models' and the models';
        and give the models whose blend changed their last corners' work."""
        placements: list[Placement] = [(None, IDENTITY_PLACEMENT)] * len(self.static_clusters)
        for brush in brushes:
            placement = np.asarray(brush.transform, dtype=np.float64)
            placements += [(brush.name, placement)] * len(self.brush_models.get(brush.name, ()))
        first_alias = len(placements)
        alias_placements = [pose.world_placement() for pose in alias_poses]
        placements += [(pose.motion_key, placement)
                       for pose, placement in zip(alias_poses, alias_placements, strict=True)]
        rows = np.zeros((len(placements), 4, 4), dtype="<f4")
        rows[:, :3] = instance_motion(placements, self.previous_placements)
        corner_rows = rows[:, 3, 0].view("<i4")
        corner_rows[:] = -1
        self.previous_placements = {key: placement for key, placement in placements
                                    if key is not None}
        used = 0
        poses: dict[Hashable, tuple[TracedMesh, PoseBlend, np.ndarray]] = {}
        for index, (pose, placement, jobs) in enumerate(
                zip(alias_poses, alias_placements, work, strict=True), start=first_alias):
            key = pose.motion_key
            if key is None:
                continue
            poses[key] = pose.mesh, pose.blend, placement
            # A pose whose blend is the last frame's moves only as its
            # instance does (instance_motion).
            before = self.previous_poses.get(key)
            if before is None or before[0] is not pose.mesh or (
                    before[1].key() == pose.blend.key()):
                continue
            count = 9 * len(pose.mesh.indices)
            if used + count > CORNER_CAPACITY:
                continue
            corner_rows[index] = self.corner_start + used
            # the clusters buffer's words start after its count
            jobs["corner_word"] = 1 + self.corner_start + used
            jobs["previous"] = before[1], before[2]
            used += count
        self.previous_poses = poses
        self.motion_count = len(placements)
        data = rows.tobytes()
        if data == self.instance_motion_rows:
            return
        with self.surface_clusters.mapped() as mapped:
            start = 4 + 4 * self.instance_motion_start
            mapped[start:start + len(data)] = data
        self.instance_motion_rows = data

    def _write_animation(
        self, alias_poses: Sequence[AliasShadow], work: Sequence[dict[str, Any]],
    ) -> None:
        """Write the animation records of the poses with work, for
        alias_animate.comp to run before the builds."""
        records = [animation_record(pose, self._mesh_buffer(pose.mesh), **jobs)
                   for pose, jobs in zip(alias_poses, work, strict=True) if jobs]
        self.animation_count = len(records)
        if records:
            data = np.concatenate(records).tobytes()
            with self.animation_records.mapped() as mapped:
                mapped[:len(data)] = data

    def _update_instances(
        self,
        brushes: Sequence[BrushInstance],
        aliases: Sequence[AliasShadow],
    ) -> bool:
        previous_layout = self.alias_surface_layout
        alias_data, changed, alias_clusters, alias_poses, work = self._alias_data(aliases)
        self._update_motion(brushes, alias_poses, work)
        self._write_animation(alias_poses, work)
        # The effects' instances go last: the instance ids before them
        # index the instances' clusters.
        data = self._brush_data(brushes) + alias_data + self.effect_instances
        if len(data) > self.instance_buffer.size:
            raise ValueError("Model instance count exceeds the Vulkan scene capacity")
        clusters = np.asarray(self.brush_clusters + alias_clusters, dtype="<i4").tobytes()
        lighting_changed = clusters != self.previous_instance_clusters
        if lighting_changed:
            start = self.instance_cluster_offset
            with self.surface_clusters.mapped() as mapped:
                mapped[start:start + len(clusters)] = clusters
            self.previous_instance_clusters = clusters
        if not changed and data == self.previous_instances:
            return lighting_changed or self.alias_surface_layout != previous_layout
        with self.instance_buffer.mapped() as mapped:
            mapped[: len(data)] = data
        self.top.primitive_count = len(data) // self.instance_bytes
        pending = () if self.builds is None else self.builds[0]
        self.builds = pending + changed, self.top
        self.previous_instances = data
        return True

    def sprite_texture(self, name: str) -> TextureDescriptor | None:
        """A sprite picture's place in the atlas, stored on first use; None
        when it can't be loaded."""
        if name not in self.sprite_textures:
            pixels = self.load_skin(name, ImageType.SPRITE) if self.load_skin else None
            # not sRGB, as Q2RTX's (see world.comp's sprite_color)
            self.sprite_textures[name] = self._store_alias_texture(pixels, srgb=False)
        return self.sprite_textures[name]

    def _update_effects(self, effects: Effects) -> bool:
        """Write this frame's effects' quads and records, and queue the
        builds of the kinds that changed and the scene's; false if there
        were none last frame either."""
        changed = False
        start = self.effect_record_offset
        kinds: tuple[Quads | Boxes, ...] = (effects.particles, effects.sprites, effects.beams)
        for kind, (geometry, items) in enumerate(zip(self.effect_geometry, kinds, strict=True)):
            count = min(len(items), geometry.capacity)
            if count or self.effect_counts[kind] != 0:
                build = geometry.update(items)
                records = np.ascontiguousarray(items.records[:count]).tobytes()
                with self.world.mapped() as mapped:
                    mapped[start : start + len(records)] = records
                self.effect_counts[kind] = count
                # The scene is built again over the kind's new structure.
                pending = () if self.builds is None else self.builds[0]
                self.builds = pending + (build,), self.top
                changed = True
            start += geometry.capacity * self.effect_record_bytes[kind]
        return changed

    def frame(
        self,
        camera: PreviewCamera,
        lights: Sequence[DynamicLight] = (),
        *,
        denoise: bool = True,
        reflections: bool = True,
        brushes: Sequence[BrushInstance] = (),
        aliases: Sequence[AliasShadow] = (),
    ) -> bytes:
        """Trace a camera view and return tightly packed RGBA bytes."""
        self.trace(camera, lights, denoise=denoise, reflections=reflections, brushes=brushes,
                   aliases=aliases)
        return self.read_output()

    @property
    def surface_history(self) -> Buffer:
        """The last trace's per-pixel samples (64 bytes each, at width x
        height): the hit's normal and distance are at bytes 16 to 32."""
        # each trace writes one and reads the other, then swaps them
        return self.history[1 - self.history_buffer]

    def _read_timestamps(self) -> None:
        """The last trace's GPU time into gpu_milliseconds, once its work is
        done (the next trace waits for it anyway)."""
        if not self.timestamps_written:
            return
        self.timestamps_written = False
        vk = self.device.vk
        self.device.finish()
        ticks = vk.ffi.new("uint64_t[2]")
        vk.vkGetQueryPoolResults(
            self.device.handle, self.timestamps, 0, 2, vk.ffi.sizeof(ticks), ticks, 8,
            vk.VK_QUERY_RESULT_64_BIT | vk.VK_QUERY_RESULT_WAIT_BIT)
        self.gpu_milliseconds = (ticks[1] - ticks[0]) * self.timestamp_period * 1e-6

    def adapted_ev(self) -> float | None:
        """The tone mapping's adapted luminance, in stops, as a recent frame
        left it (Q2RTX's feedback, read a frame or two late), or None
        without tone mapping."""
        if not self.tone_enabled:
            return None
        with vulkan_errors(self.device.vk), self.tone_feedback.mapped() as mapped:
            return float(np.frombuffer(bytes(mapped[:4]), "<f4")[0])

    def read_output(self) -> bytes:
        """The last traced frame's RGBA bytes."""
        self.device.finish()
        with vulkan_errors(self.device.vk), self.output.mapped() as mapped:
            return bytes(mapped[:])

    def trace(
        self,
        camera: PreviewCamera,
        lights: Sequence[DynamicLight] = (),
        *,
        denoise: bool = True,
        filtered: bool = True,
        accumulate: float = 0.0,
        depth_of_field: DepthOfField | None = None,
        debug_views: DebugViews | None = None,
        reflections: bool = True,
        brushes: Sequence[BrushInstance] = (),
        aliases: Sequence[AliasShadow] = (),
        sky_time: float = 0.0,
        sun: SunLight | None = None,
        exposure: float = 0.0,
        auto_exposure: bool = False,
        exposure_percentiles: tuple[float, float] = (70.0, 90.0),
        lightstyles: Sequence[LightStyle] | None = None,
        preview_lamp: bool = True,
        bloom: Bloom | None = None,
        tone_curve: ToneCurve | None = None,
        denoiser: Denoiser | None = None,
        refraction: Refraction | None = None,
        bounces: Bounces | None = None,
        specular: Specular | None = None,
        lighting: LightingSwitches | None = None,
        god_rays: GodRays | None = None,
        show_cameras: bool = True,
        effects: Effects | None = None,
        effect_settings: EffectSettings | None = None,
        light_stats: bool = True,
        sharpness: float = 0.2,
        texture_lod_bias: float = 0.0,
        texture_filter: TextureFilter = TextureFilter.ANISOTROPIC,
        projection: Projection = Projection.RECTILINEAR,
    ) -> None:
        """Trace a camera view into the output buffer (RGBA rows of
        output_size), finished when this returns unless the tracer is
        asynchronous. With denoise, denoiser
        gives the filter's settings (Q2RTX's defaults if None), and without
        filtered (Q2RTX's flt_enable 0) the traced fields are composited
        unfiltered, swapping each frame (denoiser.taa 0 then, as Q2RTX
        runs no TAA without its filter); accumulate, Q2RTX's photo mode's
        temporal_blend_factor, then averages them, this frame weighing it
        (1 starts again), each from a new subpixel offset. depth_of_field
        is Q2RTX's (none if None). refraction
        sets how the transparent surfaces are traced (Q2RTX's defaults if
        None), when the tracer traces them. bounces sets the indirect
        lighting, specular the specular sampling, lighting the switches
        that take the lighting apart and god_rays the sunlight in the air
        (Q2RTX's defaults if None). show_cameras is pt_cameras:
        without it the monitors are screens. effects are traced with
        effect_settings (Q2RTX's defaults if None). light_stats is
        pt_light_stats: the lights are chosen by how often they were seen.
        sharpness is flt_fsr_sharpness, where RCAS runs, and
        texture_lod_bias pt_texture_lod_bias. texture_filter is
        pt_nearest and projection pt_projection."""
        bloom_enabled = bloom is not None and bloom.enabled
        tone_enabled = tone_curve is not None
        if (bloom_enabled != (self.bloom_groups is not None) or tone_enabled != self.tone_enabled
                or denoise != bool(self.denoise_passes)):
            self.resize(self.width, self.height, output_size=self.output_size,
                        upscaler=self.upscaler, sharpen=self.sharpen,
                        bloom=bloom_enabled, tone_curve=tone_enabled, denoise=denoise)
        auto_exposure = auto_exposure and not tone_enabled
        # the last frame's trace reads the buffers this one writes, and the
        # models it retired
        self.device.finish()
        for geometry in self.retired_aliases:
            geometry.resources.close()
        self.retired_aliases.clear()
        with vulkan_errors(self.device.vk):
            previous_brushes = self.previous_brushes
            instances_changed = self._update_instances(brushes, aliases)
            effects = effects or Effects()
            last_lengths = self.list_lengths
            lighting_changed = self._update_model_lights(aliases, brushes, effects.lights)
            self._write_last_lengths(last_lengths)
            lighting_changed |= self.previous_brushes != previous_brushes
            effect_settings = effect_settings or EffectSettings()
            effects_changed = self._update_effects(effects)
        if self.bound_textures is not self.textures:
            self.resize(self.width, self.height, output_size=self.output_size,
                        upscaler=self.upscaler, sharpen=self.sharpen,
                        bloom=bloom_enabled, tone_curve=tone_enabled, denoise=denoise)
        self._animate_textures(sky_time, brushes)
        frame = _frame_data(camera, self.width, self.height, lights, preview_lamp)
        frame[HISTORY_ROW, 1] = denoise
        frame[MATERIAL_ROW, 0] = self.has_normal_maps
        frame[MATERIAL_ROW, 1] = self.has_specular and reflections
        if self.upscale_groups is not None:
            frame[MATERIAL_ROW, 2:4] = self.output_size
        temporal, easu, rcas, post_size = self.scaling_passes
        frame[SCALE_ROW] = (*post_size, *self.output_size)
        if (easu or self.upscaler is Upscaler.TAAU) and filtered:
            # Q2RTX's: the textures' level of detail follows the output's
            # pixels, a mip down for each halving of the traced size (with
            # the denoiser only)
            texture_lod_bias += math.log2(
                max(0.1, min(1.0, self.height / self.output_size[1])))
        # RCAS's sharpness is in stops below the sharpest (FsrRcasCon)
        frame[SCALE_ROW + 1] = (
            temporal or easu or rcas, 2.0 ** -sharpness if rcas else 0.0, easu,
            2.0 ** texture_lod_bias,
        )
        frame[SKY_ROW:SUN_ROW] = self.sky_data
        frame[SKY_ROW, 3] = math.radians((self.sky_speed * sky_time) % 360.0)
        frame[BOUNCE_ROW, 2:4] = self.sky_light_mass, self.sun_clip
        if sun is not None:
            sun.write(frame, self.sky_data[0, :3], frame[SKY_ROW, 3])
        frame[DISPLAY_ROW, 0] = exposure
        frame[DISPLAY_ROW, 2] = auto_exposure
        if bloom_enabled and bloom is not None:
            frame[POST_ROW, :2] = bloom.intensity, bloom.sigma
        if auto_exposure or tone_enabled:
            lower = max(0.0, min(99.0, exposure_percentiles[0]))
            upper = max(lower + 1.0, min(100.0, exposure_percentiles[1]))
            frame[POST_ROW, 2:] = lower, upper
        if tone_curve is not None:
            tone_curve.write(frame, 0.0)
        (bounces or Bounces()).write(frame)
        (specular or Specular()).write(frame)
        if denoise and not filtered:
            # Q2RTX turns its fake specular off without the denoiser, which
            # it would leave too dark
            frame[SPECULAR_ROW, 1] = 1.0
        (lighting or LightingSwitches()).write(frame)
        (depth_of_field or DepthOfField()).write(frame)
        (debug_views or DebugViews()).write(frame)
        if not bloom_enabled:
            # as Q2RTX's, it shows only when the bloom passes run
            frame[DEBUG_ROW, 0] = 0.0
        (god_rays or GodRays()).write(frame, self.world_bounds)
        write_cameras(frame, self.cameras if show_cameras else ())
        frame[EFFECTS_ROW, :3] = (
            effect_settings.softness, effect_settings.brightness,
            any(self.effect_counts) or self.traced_explosions,
        )
        frame[EFFECTS_ROW + 1, 0] = effect_settings.beam_softness
        if effect_settings.fog_volumes is not None:
            fog = frame[FOG_ROW : FOG_ROW + MAX_FOG_VOLUMES * FOG_VOLUME_ROWS]
            fog[:] = effect_settings.fog_volumes
            fog[2::FOG_VOLUME_ROWS, :3] *= effect_settings.fog_brightness
        frame[NOISE_ROW, :2] = np.asarray(self.blue_noise, "<u4").view("<f4")
        frame[MOTION_ROW, :2] = np.asarray(
            (self.instance_motion_start, self.motion_count), "<u4").view("<f4")
        region = self.sample_index % LIGHT_STATS_REGIONS
        frame[LIGHT_COUNTS_ROW] = np.asarray(
            (self.light_count_start, self.static_offset_start,
             self.light_stats_size if light_stats else 0, region), "<u4").view("<f4")
        frame[VIEW_ROW, :2] = texture_filter, projection
        self.static_sky.write(frame)
        # triangles[] starts after the frame rows
        frame[EFFECTS_ROW, 3:] = np.asarray(
            [(self.effect_record_offset - FRAME_BYTES) // 16], "<u4"
        ).view("<f4")
        # Both renderers trace mirrors through the optical path. Only the
        # native renderer traces liquid and glass geometry.
        optics = refraction or Refraction()
        if self.traces_transparent:
            optics.write(frame, sky_time, camera_medium(self.bsp, camera.origin))
            frame[TRANSPARENT_ROW : TRANSPARENT_ROW + 2, :3] = np.asarray(
                (self.water_normal_map, self.transparent_world), dtype="<u4"
            ).view("<f4")
        else:
            replace(optics, caustics=False).write(frame, sky_time, Medium.NONE)
        styles = frame[STYLE_ROW:PREVIOUS_STYLE_ROW].reshape(-1)
        for style in self.light_style_ids:
            white = (
                lightstyles[style].white if lightstyles is not None and style < len(lightstyles)
                else 1.0
            )
            styles[style] = min(2.0, max(0.0, white))
        previous = (
            np.frombuffer(self.previous_frame, dtype="<f4").reshape(-1, 4)
            if self.previous_frame is not None else None
        )
        denoise_history = False
        if denoise:
            denoiser = denoiser or Denoiser()
            if self.upscaler is Upscaler.TAAU and denoiser.taa != 2:
                # Q2RTX's: RCAS without EASU forces TAAU, whatever flt_taa says
                denoiser = replace(denoiser, taa=2.0)
            denoiser.write(frame)
            if not filtered:
                # Q2RTX's pt_swap_checkerboard, then flt_enable 0
                frame[FILTER_ROW + 7, 2:] = self.sample_index & 1, 1.0
                frame[FILTER_ROW + 8, 0] = max(0.0, min(1.0, accumulate))
            # The filter's history is only of filtered frames (Q2RTX's
            # temporal_frame_valid); the TAA's keeps on through a switch.
            denoise_history = (
                previous is not None and _denoise_history_valid(frame, previous)
                and (self.previous_denoiser is None
                     or denoiser.temporal() == self.previous_denoiser.temporal())
                and (self.previous_filtered or not filtered)
            )
        # Gradient samples choose lights by the previous frame's styles, as
        # Q2RTX's prev_lightstyles; without history, by the current ones.
        frame[PREVIOUS_STYLE_ROW:FILTER_ROW] = (
            previous[STYLE_ROW:PREVIOUS_STYLE_ROW] if previous is not None and denoise_history
            else frame[STYLE_ROW:PREVIOUS_STYLE_ROW]
        )
        frame_data = frame.tobytes()
        stationary = (
            not instances_changed and not lighting_changed and not effects_changed
            and frame_data == self.previous_frame
        )
        if not stationary or self.history_count < HISTORY_LIMIT:
            if previous is not None:
                # Moved brushes and model lights can invalidate the lighting
                # far beyond their silhouettes. Animated aliases alone can
                # reuse a short history through the surface-guide checks.
                # The denoiser's gradients find such changes themselves.
                if denoise:
                    mode = HistoryMode.REPROJECT if denoise_history else HistoryMode.RESET
                elif lighting_changed:
                    mode = HistoryMode.RESET
                else:
                    mode = _history_mode(
                        frame, previous, self.upscale_groups is not None,
                        instances_changed=instances_changed,
                    )
                if self.upscale_groups is not None and mode == HistoryMode.STATIC:
                    mode = HistoryMode.REPROJECT
                if instances_changed and denoise and not np.array_equal(frame[:4], previous[:4]):
                    frame[HISTORY_ROW, 3] = 1
                if mode != HistoryMode.RESET:
                    frame[HISTORY_ROW, 0] = mode
                    frame[HISTORY_ROW + 1 : HISTORY_ROW + 5] = previous[:4]
                    # The camera rows' spare components carry subpixel offsets.
                    frame[HISTORY_ROW + 1 : HISTORY_ROW + 5, 3] = 0.0
            # A history reset must not repeat the same stochastic rays.
            frame[HISTORY_ROW, 2] = self.sample_index
            self.field_swap = (0 if filtered else self.sample_index & 1) if denoise else None
            trace, resolve, meter, *display = self.passes[self.history_buffer]
            # upscale.comp, or EASU and RCAS, then the bloom's and the tone
            # curve's passes (see resize)
            fsr = easu or rcas
            scalers = int(temporal) or 2 * int(fsr)
            postprocess: tuple[ComputePass, ...] = ()
            if denoise:
                stage_passes = self.denoise_passes[self.history_buffer]
                postprocess = tuple(
                    (stage_passes[index],
                     self.low_groups if DENOISE_PASSES[index].low_resolution
                     else self.post_groups if DENOISE_PASSES[index].variant == TAA_VARIANT
                     else self.groups)
                    for index in (FILTERED_PASSES if filtered else UNFILTERED_PASSES)
                )
                resolve = None
            if self.bloom_groups is not None:
                downsample, horizontal, vertical, composite = display[scalers:scalers + 4]
                postprocess += (
                    (downsample, self.bloom_groups), (horizontal, self.bloom_groups),
                    (vertical, self.bloom_groups), (composite, self.post_groups),
                )
            if tone_enabled:
                clear, histogram, solve, apply = display[-4:]
                postprocess += ((clear, (1, 1, 1)), (histogram, self.post_groups),
                                (solve, (1, 1, 1)), (apply, self.post_groups))
                elapsed = -1.0
                if self.previous_tone_time is not None:
                    elapsed = max(1 / 240, min(0.25, sky_time - self.previous_tone_time))
                frame[TONE_ROW, 3] = elapsed
            # FSR takes the tone-mapped image, as fsr.c says it must
            if temporal:
                postprocess += ((display[0], self.output_groups),)
            if easu:
                postprocess += ((display[0], self.output_groups),)
            if rcas:
                postprocess += ((display[1], self.output_groups),)
            jitter = None
            if self.upscale_groups is not None:
                jitter = SUBPIXEL_JITTER[self.sample_index % len(SUBPIXEL_JITTER)]
            elif denoise and denoiser is not None and denoiser.taa == 2:
                # Q2RTX jitters the camera for its TAAU (flt_taa 2, at any
                # size), a new offset each frame; flt_taa 1's TAA isn't
                jitter = TAA_JITTER[self.sample_index % len(TAA_JITTER)]
            elif denoise and not filtered and accumulate > 0.0:
                # the photo mode's average: each frame from another point
                # in the pixel, as Q2RTX's random offsets
                jitter = (_halton(2, self.sample_index + 1) - 0.5,
                          _halton(3, self.sample_index + 1) - 0.5)
            if jitter is not None:
                frame[HISTORY_ROW + 1 : HISTORY_ROW + 3, 3] = jitter
                frame[HISTORY_ROW + 3 : HISTORY_ROW + 5, 3] = self.previous_jitter
            with vulkan_errors(self.device.vk):
                with self.world.mapped() as mapped:
                    if auto_exposure and self.auto_exposure_active:
                        frame[DISPLAY_ROW, 3] = 1
                        packed = frame.tobytes()
                        offset = ADAPTED_EXPOSURE_OFFSET
                        # The meter keeps its previous EV in this word between dispatches.
                        mapped[:offset] = packed[:offset]
                        mapped[offset + 4:FRAME_BYTES] = packed[offset + 4:]
                    else:
                        mapped[:FRAME_BYTES] = frame.tobytes()
                # this frame's statistics start from nothing; the first
                # frame clears them all
                stats_bytes = 4 * self.light_stats_size
                clear = (
                    (self.light_stats, region * stats_bytes, stats_bytes)
                    if self.light_stats_cleared
                    else (self.light_stats, 0, self.light_stats.size)
                )
                self.light_stats_cleared = True
                animate = ((self.animate_pass, (self.animation_count, 1, 1))
                           if self.animation_count else None)
                self._read_timestamps()
                dispatch_query(
                    self.device, trace, self.groups, self.builds, resolve,
                    exposure=meter if auto_exposure else None,
                    postprocess=postprocess, clear=clear, animate=animate,
                    timestamps=self.timestamps, wait=not self.asynchronous,
                )
                self.timestamps_written = self.timestamps is not None
                self.animation_count = 0
            self.auto_exposure_active = auto_exposure
            if tone_enabled:
                self.previous_tone_time = sky_time
            self.previous_jitter = jitter if jitter is not None else (0.0, 0.0)
            self.builds = None
            self.previous_frame = frame_data
            self.previous_denoiser = denoiser
            self.previous_filtered = filtered
            self.history_count = self.history_count + 1 if stationary else 1
            self.history_buffer = 1 - self.history_buffer
            self.sample_index = (self.sample_index + 1) % 65536
