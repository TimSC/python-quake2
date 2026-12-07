"""Read diffuse, emissive and normal texture overrides from an optional Q2RTX pack."""

import math
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import PurePosixPath

import numpy as np
from PIL import Image

from q2data.archives import ZipArchive
from q2data.pictures import load_picture

# Bound the packed storage-buffer atlas while retaining more detail than WALs.
MAX_TEXTURE_EDGE = 512


class MaterialKind(StrEnum):
    """The kinds a Q2RTX material file names (material.c's)."""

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
                current = Material()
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
            if value.upper() in MaterialKind:
                current.kind = MaterialKind(value.upper())
        elif key in {"bsp_radiance", "light_styles", "is_light"} and value in {"0", "1"}:
            setattr(current, key, value == "1")
    return definitions


class RtxMaterials:
    """A renderer-only asset source. Other engine files keep their search path."""

    def __init__(self, source: ZipArchive | Callable[[str], bytes], map_name: str) -> None:
        self.read = source.read if isinstance(source, ZipArchive) else source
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
        return (
            material,
            self._image(name, material.texture_base, ".tga"),
            self._image(name, material.texture_emissive, "_light.tga"),
            self._image(name, material.texture_normals, "_n.tga"),
        )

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
