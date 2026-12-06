"""Pictures in the formats Pillow reads: TGA, PNG, JPG and BMP (the
retexturing packs' and the screenshots' formats), as RGBA."""

import io
from collections.abc import Iterator
from contextlib import contextmanager

import numpy as np
from PIL import Image as PILImage

from q2data.errors import FormatError
from q2data.image import Image

__all__ = ["load_picture", "picture_size"]


@contextmanager
def _opened(data: bytes) -> Iterator[PILImage.Image]:
    """The picture opened by Pillow; its errors become FormatError."""
    try:
        with PILImage.open(io.BytesIO(data)) as im:
            yield im
    except (OSError, ValueError, SyntaxError) as err:
        raise FormatError(str(err)) from None


def load_picture(data: bytes) -> Image:
    """Decode a TGA, PNG, JPG or BMP file into RGBA."""
    with _opened(data) as im:
        rgba = np.asarray(im.convert("RGBA"), dtype=np.uint8).copy()
    height, width = rgba.shape[:2]
    return Image(width, height, rgba)


def picture_size(data: bytes) -> tuple[int, int]:
    """The width and height of a TGA, PNG, JPG or BMP file, without decoding it."""
    with _opened(data) as im:
        width, height = im.size
    return width, height
