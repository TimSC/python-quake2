"""Quake II sky box faces in ray direction order."""

from collections.abc import Callable

import numpy as np
from PIL import Image

from q2data.pcx import load_pcx
from q2data.pictures import load_picture
from quake2.client.renderer.warp import SKY_SUFFIXES, SKY_TEXTURE_ORDER

SKY_EDGE = 256
SKY_TEXTURE_BYTES = 6 * SKY_EDGE * SKY_EDGE * 4


def load_sky(read: Callable[[str], bytes], name: str) -> tuple[np.ndarray, ...] | None:
    """Prefer the TGA in the mounted game data and fall back to an indexed sky."""
    faces = []
    for index in SKY_TEXTURE_ORDER:
        path = f"env/{name}{SKY_SUFFIXES[index]}"
        for extension, decode in (("tga", load_picture), ("pcx", load_pcx)):
            try:
                pixels = decode(read(f"{path}.{extension}")).to_rgba()
            except (FileNotFoundError, ValueError):
                continue
            break
        else:
            return None
        if max(pixels.shape[:2]) > SKY_EDGE:
            picture = Image.fromarray(pixels)
            picture.thumbnail((SKY_EDGE, SKY_EDGE), Image.Resampling.LANCZOS)
            pixels = np.asarray(picture)
        faces.append(np.ascontiguousarray(pixels, dtype=np.uint8))
    return tuple(faces)
