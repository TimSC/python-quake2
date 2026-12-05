"""Pictures in the formats Pillow reads: TGA, PNG, JPG and BMP (the
retexturing packs' and the screenshots' formats), as RGBA."""

from __future__ import annotations

import io

import numpy as np
from PIL import Image as PILImage

from q2data.errors import FormatError
from q2data.image import Image

__all__ = ["load_picture", "picture_size"]


def load_picture(data: bytes) -> Image:
    """Decode a TGA, PNG, JPG or BMP file into RGBA."""
    try:
        with PILImage.open(io.BytesIO(data)) as im:
            rgba = np.asarray(im.convert("RGBA"), dtype=np.uint8).copy()
    except (OSError, ValueError, SyntaxError) as err:
        raise FormatError(str(err)) from None
    height, width = rgba.shape[:2]
    return Image(width, height, rgba)


def picture_size(data: bytes) -> tuple[int, int]:
    """The width and height of a TGA, PNG, JPG or BMP file, without decoding it."""
    try:
        with PILImage.open(io.BytesIO(data)) as im:
            return im.size
    except (OSError, ValueError, SyntaxError) as err:
        raise FormatError(str(err)) from None
