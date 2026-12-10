"""Q2RTX's blue noise (textures.c's load_blue_noise): the random numbers its
path tracer samples with, read from the game's ``blue_noise`` directory
(Q2RTX's ``blue_noise.pkz``).

Q2RTX loads 128 16-bit RGBA images of 256 by 256 and splits their channels
into 512 layers; world.comp's ``sample_random`` reads one layer for each
random number, as its ``get_rng``. The port takes the 8-bit (``LDR``)
copies of the same images, four layers to a texel as the texture atlas
packs its pixels, and spreads each value over its 1/256 step with a hash:
half the memory, and still uniform.
"""

from collections.abc import Callable

import numpy as np

from q2data import FormatError, load_picture

# Q2RTX's BLUE_NOISE_RES and NUM_BLUE_NOISE_TEX (constants.h): the images'
# size and the layers, four to an image.
BLUE_NOISE_SIZE = 256
BLUE_NOISE_IMAGES = 128
BLUE_NOISE_LAYERS = BLUE_NOISE_IMAGES * 4
BLUE_NOISE_PATH = "blue_noise/256_256/LDR_RGBA_{:04d}.png"


def load_blue_noise(read: Callable[[str], bytes]) -> np.ndarray | None:
    """The blue noise as atlas texels: each image's 256 by 256 pixels in
    rows, RGBA packed little-endian into one uint32, image after image.

    None when an image is missing or isn't 256 by 256 RGBA, as the files
    are optional: the tracer then hashes its random numbers."""
    images = []
    for index in range(BLUE_NOISE_IMAGES):
        try:
            picture = load_picture(read(BLUE_NOISE_PATH.format(index)))
        except (FileNotFoundError, FormatError):
            return None
        pixels = np.asarray(picture.pixels)
        if pixels.shape != (BLUE_NOISE_SIZE, BLUE_NOISE_SIZE, 4):
            return None
        images.append(np.ascontiguousarray(pixels, dtype=np.uint8).reshape(-1, 4))
    return np.concatenate(images).view("<u4").reshape(-1)
