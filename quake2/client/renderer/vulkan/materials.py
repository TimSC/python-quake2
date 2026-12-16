"""Read diffuse, emissive and normal texture overrides from an optional Q2RTX pack."""

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from enum import IntEnum, StrEnum
from pathlib import PurePosixPath

import numpy as np
from PIL import Image

from q2data.archives import ZipArchive
from q2data.bsp import Bsp, SurfaceFlags
from q2data.pictures import load_picture

# Bound the packed storage-buffer atlas while retaining more detail than WALs.
MAX_TEXTURE_EDGE = 512

# Q2RTX's pt_surface_lights_threshold default: a synth_emissive texture without
# its own emissive_threshold glows above this 8-bit brightness (material.c).
DEFAULT_EMISSIVE_THRESHOLD = 215



# The kind names material.c's materialKinds[] table parses from a material
# file. The rest (TRANSPARENT, EXPLOSION, the model kinds) are derived at
# runtime, never named, so a file asking for one keeps the REGULAR default.
_MAT_KIND_NAMES = frozenset({
    "REGULAR", "CHROME", "GLASS", "WATER", "LAVA", "SKY", "SLIME",
    "INVISIBLE", "SCREEN", "CAMERA",
})

_TRANS_MASK = SurfaceFlags.TRANS33 | SurfaceFlags.TRANS66


class MaterialKind(StrEnum):
    """The kinds a Q2RTX material file names (material.c's), plus the
    TRANSPARENT kind Q2RTX derives per surface instead of naming."""

    REGULAR = "REGULAR"
    CHROME = "CHROME"
    GLASS = "GLASS"
    WATER = "WATER"
    LAVA = "LAVA"
    SKY = "SKY"
    SLIME = "SLIME"
    INVISIBLE = "INVISIBLE"
    SCREEN = "SCREEN"
    CAMERA = "CAMERA"
    TRANSPARENT = "TRANSPARENT"


# The kinds Q2RTX draws in its transparent pass instead of tracing opaque
# (filter_static_transparent, bsp_mesh.c).
TRANSPARENT_KINDS = frozenset({
    MaterialKind.WATER, MaterialKind.SLIME, MaterialKind.GLASS, MaterialKind.TRANSPARENT,
})


def surface_kind(kind: MaterialKind, is_light: bool, flags: int) -> MaterialKind:
    """Resolve a surface's kind the way Q2RTX does before meshing it.

    A material names a texture's look, but the surface flags decide how it
    is drawn: Q2RTX demotes a kind when the surface lacks the effect it
    needs, so a water texture on a non-warping surface is an ordinary wall
    (bsp_mesh.c's collect_surfaces). ``flags`` are the surface's draw flags
    and texinfo flags combined, as Q2RTX does.
    """
    if kind in (MaterialKind.WATER, MaterialKind.SLIME) and not flags & SurfaceFlags.WARP:
        return MaterialKind.REGULAR
    if kind is MaterialKind.GLASS and not flags & _TRANS_MASK:
        return MaterialKind.REGULAR
    if flags & SurfaceFlags.SKY:
        return MaterialKind.SKY
    if kind is MaterialKind.REGULAR and flags & _TRANS_MASK:
        return MaterialKind.REGULAR if is_light else MaterialKind.TRANSPARENT
    if kind is MaterialKind.SCREEN and flags & _TRANS_MASK:
        return MaterialKind.GLASS
    return kind


class Mirror(IntEnum):
    """How a material reflects where it is smoother than Q2RTX's
    MAX_MIRROR_ROUGHNESS (0.02): CHROME as a metal mirror tinted by its base
    colour, SCREEN as a "black mirror" (a Fresnel reflection and its
    emission, with no diffuse light). CAMERA is a monitor showing a security
    camera's view (cameras.py), or a screen in a map without cameras. The
    shader reads the value; a monitor's record holds CAMERA + 1 + its
    camera's number instead."""

    NONE = 0
    CHROME = 1
    SCREEN = 2
    CAMERA = 3


@dataclass(slots=True)
class Material:
    """The subset of Q2RTX material attributes consumed by the preview."""

    texture_base: str = ""
    texture_emissive: str = ""
    texture_normals: str = ""
    bump_scale: float = 1.0
    base_factor: float = 1.0
    emissive_factor: float = 1.0
    default_radiance: float = 1.0
    bsp_radiance: bool = True
    light_styles: bool = True
    is_light: bool = False
    roughness_override: float = -1.0
    metalness_factor: float = 1.0
    specular_factor: float = 1.0
    chrome: bool = False
    kind: MaterialKind = MaterialKind.REGULAR
    synth_emissive: bool = False
    # None: pt_surface_lights_threshold's (SurfaceLights.threshold)
    emissive_threshold: int | None = None
    # named in a material file (Q2RTX's source_matfile)
    defined: bool = False

    @property
    def mirror(self) -> Mirror:
        if self.chrome:
            return Mirror.CHROME
        if self.kind is MaterialKind.CAMERA:
            return Mirror.CAMERA
        return Mirror.SCREEN if self.kind is MaterialKind.SCREEN else Mirror.NONE


def parse_materials(data: bytes) -> dict[str, Material]:
    """Read the Q2RTX groups of comma-separated names followed by attributes."""
    definitions: dict[str, Material] = {}
    names: list[str] = []
    current = Material()
    for line in data.decode("latin-1").splitlines():
        line = line.partition("#")[0].strip()
        if not line:
            continue
        if line.endswith((",", ":")):
            if not names:
                current = Material(defined=True)
            names.append(line[:-1].strip().lower())
            if line.endswith(":"):
                definitions.update((name, current) for name in names)
                names.clear()
            continue
        fields = line.split()
        if len(fields) != 2:
            continue
        key, value = fields
        if key in {"texture_base", "texture_emissive", "texture_normals"}:
            setattr(current, key, value)
        elif key in {
            "base_factor",
            "emissive_factor",
            "default_radiance",
            "bump_scale",
            "roughness_override",
            "metalness_factor",
            "specular_factor",
        }:
            try:
                factor = float(value)
            except ValueError:
                continue
            if math.isfinite(factor):
                if key == "roughness_override":
                    factor = max(-1.0, min(factor, 1.0))
                else:
                    factor = max(0.0, min(factor, 32.0))
                setattr(current, key, factor)
        elif key == "kind":
            current.chrome = value.upper() in {"CHROME", "CHROME_MODEL"}
            if value.upper() in _MAT_KIND_NAMES:
                current.kind = MaterialKind(value.upper())
        elif (
            key in {"bsp_radiance", "light_styles", "is_light", "synth_emissive"}
            and value in {"0", "1"}
        ):
            setattr(current, key, value == "1")
        elif key == "emissive_threshold":
            try:
                current.emissive_threshold = int(value)
            except ValueError:
                pass
    return definitions


# Q2RTX's fake-emissive kernels and luminance weights (textures.c's
# apply_fake_emissive_threshold and color.h's LUMINANCE).
_EMISSIVE_BLUR = (
    0.0093, 0.028002, 0.065984, 0.121703, 0.175713, 0.198596,
    0.175713, 0.121703, 0.065984, 0.028002, 0.0093,
)
_EMISSIVE_SMOOTH = (0.157731, 0.684538, 0.157731)
LUMINANCE = np.array((0.2126, 0.7152, 0.0722), dtype=np.float32)


def _decode_srgb(rgb: np.ndarray) -> np.ndarray:
    """color.h's decode_srgb, over float components already scaled to [0, 1]."""
    return np.where(rgb < 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)


def _encode_srgb(linear: np.ndarray) -> np.ndarray:
    """color.h's encode_srgb, back to 8-bit sRGB."""
    scaled = np.where(
        linear <= 0.0031308,
        linear * 12.92,
        1.055 * np.power(linear, 1.0 / 2.4) - 0.055,
    )
    return np.clip(np.floor(np.clip(scaled, 0.0, 1.0) * 255.0 + 0.5), 0, 255).astype(np.uint8)


def _blur(image: np.ndarray, kernel: tuple[float, ...]) -> np.ndarray:
    """A separable blur with wrap-around edges (textures.c's filter_float_image)."""
    weights = np.asarray(kernel, dtype=np.float32)
    pad = len(kernel) // 2
    result = np.asarray(image, dtype=np.float32)
    for axis in (1, 0):  # Q2RTX filters horizontally, then vertically.
        moved = np.moveaxis(result, axis, 0)
        blurred = np.zeros_like(moved)
        for index, weight in enumerate(weights):
            blurred += weight * np.roll(moved, pad - index, axis=0)
        result = np.moveaxis(blurred, 0, axis)
    return result


def _upscale_2x(image: np.ndarray) -> np.ndarray:
    """The 2x wrap interpolation of textures.c's bilerp: even rows and columns
    keep their sample, odd ones average it with the next (wrapping at the end)."""
    vertical = np.empty((2 * image.shape[0], *image.shape[1:]), dtype=np.float32)
    vertical[0::2] = image
    vertical[1::2] = (image + np.roll(image, -1, axis=0)) * 0.5
    scaled = np.empty(
        (vertical.shape[0], 2 * vertical.shape[1], *image.shape[2:]), dtype=np.float32
    )
    scaled[:, 0::2] = vertical
    scaled[:, 1::2] = (vertical + np.roll(vertical, -1, axis=1)) * 0.5
    return scaled


@dataclass(frozen=True, slots=True)
class SurfaceLights:
    """Q2RTX's settings for the lights it makes of BSP LIGHT surfaces,
    read when a map loads (its CVAR_FILES cvars reload the renderer's
    resources when they change; here they take effect at the next map).

    - enable (pt_enable_surface_lights): a LIGHT surface with no emissive
      map glows from a synthesized one: 0 never, 1 when no material file
      names its texture, 2 always.
    - warp (pt_enable_surface_lights_warp): nonzero takes the warped
      surfaces (water, slime) too.
    - fake_emissive (pt_surface_lights_fake_emissive_algo): the synthesized
      map is 0 the diffuse texture itself, 1 its bright pixels
      (synthesize_emissive), anything else none, so the surface gives no
      light.
    - threshold (pt_surface_lights_threshold): the brightness above which
      a pixel glows, where the material sets no emissive_threshold.
    - bsp_radiance_scale (pt_bsp_radiance_scale): a LIGHT surface's
      emissive factor per unit of its light value.
    """

    enable: int = 1
    warp: int = 0
    fake_emissive: int = 1
    threshold: int = DEFAULT_EMISSIVE_THRESHOLD
    bsp_radiance_scale: float = 0.001

    def emissive_map(self, base: np.ndarray, material: Material) -> np.ndarray | None:
        """Q2RTX's get_fake_emissive_image for a material's diffuse."""
        if self.fake_emissive == 0:
            return base
        if self.fake_emissive != 1:
            return None
        threshold = (material.emissive_threshold if material.emissive_threshold is not None
                     else self.threshold)
        return synthesize_emissive(base, threshold)


# Q2RTX's cvar defaults.
DEFAULT_SURFACE_LIGHTS = SurfaceLights()


def synthesizes_surface_light(
    material: Material, flags: int, value: int, settings: SurfaceLights = DEFAULT_SURFACE_LIGHTS,
) -> bool:
    """Whether Q2RTX gives a surface of these texinfo flags and light value a
    synthesized emissive map (bsp_mesh_register_textures): a LIGHT surface
    that isn't sky or NODRAW, with a light value, as settings allow."""
    if flags & (SurfaceFlags.LIGHT | SurfaceFlags.SKY | SurfaceFlags.NODRAW) != SurfaceFlags.LIGHT:
        return False
    if not value or not settings.enable:
        return False
    if material.defined and settings.enable < 2:
        return False
    return bool(settings.warp) or not flags & SurfaceFlags.WARP


def surface_light_textures(
    bsp: Bsp,
    definitions: Mapping[str, Material],
    settings: SurfaceLights = DEFAULT_SURFACE_LIGHTS,
) -> set[str]:
    """The keys (``textures/<name>``, lower case) of the textures Q2RTX turns
    into lights before it meshes the map (bsp_mesh_register_textures): those
    with any texinfo that ``synthesizes_surface_light``."""
    lights = set()
    for record in bsp.texinfo:
        key = f"textures/{record['texture'].decode('latin-1')}".lower()
        material = definitions.get(key, Material())
        if key not in lights and synthesizes_surface_light(
            material, int(record["flags"]), int(record["value"]), settings
        ):
            lights.add(key)
    return lights


def as_surface_light(material: Material) -> Material:
    """A material Q2RTX turned into a light for a BSP light surface: its glow
    comes from the surface's light value alone, so it has no default radiance."""
    return replace(material, is_light=True, default_radiance=0.0)


def with_surface_lights(
    bsp: Bsp,
    definitions: Mapping[str, Material],
    settings: SurfaceLights = DEFAULT_SURFACE_LIGHTS,
) -> dict[str, Material]:
    """``definitions`` with the textures Q2RTX turns into lights made lights.
    Q2RTX does this before meshing, so a translucent LIGHT surface stays
    opaque (surface_kind)."""
    lit = dict(definitions)
    for key in surface_light_textures(bsp, definitions, settings):
        lit[key] = as_surface_light(definitions.get(key, Material()))
    return lit


def synthesize_emissive(
    base: np.ndarray,
    threshold: int = DEFAULT_EMISSIVE_THRESHOLD,
) -> np.ndarray:
    """Q2RTX's fake emissive map (apply_fake_emissive_threshold): the pixels
    brighter than ``threshold`` become a blurred glow, tinted by the diffuse and
    doubled in size so it reads less blocky. A 1x1 texture is returned unchanged,
    as Q2RTX does."""
    if base.shape[0] == 1 and base.shape[1] == 1:
        return base
    rgb = base[..., :3]
    linear = _decode_srgb(rgb.astype(np.float32) / 255.0)
    luminance = linear @ LUMINANCE
    bright = rgb.max(axis=2) >= min(max(threshold, 0), 255)
    mask = _blur(np.where(bright, luminance, 0.0), _EMISSIVE_BLUR)
    peak = float(luminance.max())
    blurred_peak = float(mask.max())
    # Q2RTX's "objectively weird" combine: the blurred mask times the squared,
    # source-normalised luminance keeps light pixels without bleeding neighbours.
    src_lum = luminance * (1.0 / peak if peak > 0.0 else 1.0)
    scale = mask * (src_lum * src_lum) * (1.0 / blurred_peak if blurred_peak > 0.0 else 1.0)
    glow = _blur(_upscale_2x(linear * scale[..., None]), _EMISSIVE_SMOOTH)
    alpha = np.full((*glow.shape[:2], 1), 255, dtype=np.uint8)
    return np.concatenate((_encode_srgb(glow), alpha), axis=2)


class RtxMaterials:
    """A renderer-only asset source. Other engine files keep their search path."""

    def __init__(
        self, source: ZipArchive | Callable[[str], bytes], map_name: str,
        surface_lights: SurfaceLights = DEFAULT_SURFACE_LIGHTS,
    ) -> None:
        self.read = source.read if isinstance(source, ZipArchive) else source
        self.surface_lights = surface_lights
        self.definitions: dict[str, Material] = {}
        for name in ("materials/baseq2.mat", f"maps/{map_name}.mat"):
            try:
                self.definitions.update(parse_materials(self.read(name)))
            except FileNotFoundError:
                continue

    def get(
        self,
        texture: str,
    ) -> tuple[Material, np.ndarray | None, np.ndarray | None, np.ndarray | None]:
        name = f"textures/{texture}"
        material = self.definitions.get(name.lower(), Material())
        base = self._image(name, material.texture_base, ".tga")
        emissive = self._image(name, material.texture_emissive, "_light.tga")
        if material.synth_emissive and emissive is None and base is not None:
            # Q2RTX's MAT_SynthesizeEmissive: a light texture with no emissive
            # map of its own glows from a fake one built out of its diffuse.
            emissive = self.surface_lights.emissive_map(base, material)
        normal = self._image(name, material.texture_normals, "_n.tga")
        return material, base, emissive, normal

    def get_model(
        self,
        model: str,
    ) -> tuple[Material, np.ndarray | None, np.ndarray | None]:
        """A model skin's material and its emissive and normal overrides. Model
        materials name their maps outright, so there is no default _light/_n
        suffix to fall back to the way world textures have."""
        material = self.definitions.get(model.lower())
        if material is None:
            return Material(), None, None
        emissive = None
        normal = None
        if material.texture_emissive:
            emissive = self._image(model, material.texture_emissive, "")
        if material.texture_normals:
            normal = self._image(model, material.texture_normals, "")
        return material, emissive, normal

    def _image(self, name: str, override: str, suffix: str) -> np.ndarray | None:
        if override == "0":
            return None
        path = override.replace("*", PurePosixPath(name).name) if override else name + suffix
        if path.lower().endswith(".wal"):
            # Some of Q2RTX's materials name their texture's own WAL (water
            # among them); the caller loads that with the palette.
            return None
        try:
            content = self.read(path)
        except FileNotFoundError:
            return None
        rgba = load_picture(content).pixels
        if max(rgba.shape[:2]) > MAX_TEXTURE_EDGE:
            # Filter material alpha independently of RGB so zero metalness
            # does not erase the normal vector.
            rgb = Image.fromarray(rgba[..., :3])
            alpha = Image.fromarray(rgba[..., 3])
            rgb.thumbnail((MAX_TEXTURE_EDGE, MAX_TEXTURE_EDGE), Image.Resampling.LANCZOS)
            alpha.thumbnail((MAX_TEXTURE_EDGE, MAX_TEXTURE_EDGE), Image.Resampling.LANCZOS)
            rgba = np.dstack((np.asarray(rgb), np.asarray(alpha)))
        return rgba
