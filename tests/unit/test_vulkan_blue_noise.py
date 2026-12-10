"""Q2RTX's blue noise, as the tracer's random numbers read it."""

import io
import re
from collections.abc import Callable
from pathlib import Path

import numpy as np
from PIL import Image

from quake2.client.renderer.vulkan import blue_noise
from quake2.client.renderer.vulkan.blue_noise import (
    BLUE_NOISE_IMAGES,
    BLUE_NOISE_LAYERS,
    BLUE_NOISE_PATH,
    BLUE_NOISE_SIZE,
    load_blue_noise,
)


def _png(pixels: np.ndarray) -> bytes:
    out = io.BytesIO()
    Image.fromarray(pixels, "RGBA").save(out, "PNG")
    return out.getvalue()


def _images(size: int = BLUE_NOISE_SIZE) -> dict[str, bytes]:
    files = {}
    for index in range(BLUE_NOISE_IMAGES):
        pixels = np.zeros((size, size, 4), np.uint8)
        # each channel names its layer, at a pixel that names the image
        pixels[1, 2] = [4 * index % 256, (4 * index + 1) % 256,
                        (4 * index + 2) % 256, (4 * index + 3) % 256]
        files[BLUE_NOISE_PATH.format(index)] = _png(pixels)
    return files


def _reader(files: dict[str, bytes]) -> Callable[[str], bytes]:
    def read(name: str) -> bytes:
        try:
            return files[name]
        except KeyError:
            raise FileNotFoundError(name) from None
    return read


def test_the_layers_are_the_images_channels_in_order() -> None:
    texels = load_blue_noise(_reader(_images()))
    assert texels is not None and texels.dtype == np.dtype("<u4")
    assert len(texels) == BLUE_NOISE_IMAGES * BLUE_NOISE_SIZE * BLUE_NOISE_SIZE
    # world.comp's blue_noise_at: layer L is image L / 4, byte L % 4
    for layer in (0, 1, 2, 3, 4, 7, 301, BLUE_NOISE_LAYERS - 1):
        word = texels[(layer >> 2) * BLUE_NOISE_SIZE * BLUE_NOISE_SIZE
                      + 1 * BLUE_NOISE_SIZE + 2]
        assert (int(word) >> (8 * (layer & 3))) & 255 == layer % 256


def test_without_every_image_there_is_no_noise() -> None:
    files = _images()
    del files[BLUE_NOISE_PATH.format(77)]
    assert load_blue_noise(_reader(files)) is None


def test_an_image_of_another_size_is_no_noise() -> None:
    assert load_blue_noise(_reader(_images(64))) is None


def test_the_shader_reads_the_same_layout() -> None:
    shader = (Path(blue_noise.__file__).parent / "shaders/world.comp").read_text()
    assert f"const uint BLUE_NOISE_SIZE = {BLUE_NOISE_SIZE}u;" in shader
    assert f"const uint BLUE_NOISE_LAYERS = {BLUE_NOISE_LAYERS}u;" in shader
    # a seed's pixel takes its two low bytes, its layer the rest
    assert re.search(r"uvec2\(seed & 255u, \(seed >> 8u\) & 255u\), layer\)", shader)
    assert "seed += 1u << 16u;" in shader


def test_the_denoiser_finds_the_noise_where_the_tracer_does() -> None:
    # asvgf.comp's World block is world.comp's up to the view row (its rows
    # may be named for the denoiser, but they are as many)
    shaders = Path(blue_noise.__file__).parent / "shaders"

    def rows(name: str) -> list[tuple[str, int]]:
        shader = (shaders / name).read_text()
        start = shader.index("buffer World {")
        block = shader[start:shader.index("};", start)]
        declared = re.findall(r"^\s*u?vec4 (\w+)(?:\[(\d+)\])?;", block, re.MULTILINE)
        return [(field, int(count or 1)) for field, count in declared]

    traced, denoised = rows("world.comp"), rows("asvgf.comp")
    assert denoised[-1] == ("view_settings", 1)

    def offset(declared: list[tuple[str, int]], name: str) -> int:
        names = [field for field, _ in declared]
        return sum(count for _, count in declared[:names.index(name)])

    for name in ("blue_noise", "view_settings"):
        assert offset(denoised, name) == offset(traced, name)
