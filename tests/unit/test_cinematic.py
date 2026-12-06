"""Cinematics and still pictures: loading a picture, and where it goes on the screen."""

import io

import numpy as np
from PIL import Image

# imported the way the game imports the client (through the platform layer)
import quake2.platform.system  # noqa: F401
from tests.unit.shared_engine import engine
from quake2.client import cinematic, main
from q2data import pcx

from tests.q2data.builders import gradient_palette, pattern


def files(monkeypatch, contents):
    monkeypatch.setattr(engine.filesystem, "load_file",
                        lambda name: (len(contents[name]), contents[name]) if name in contents
                        else (-1, None))


def test_load_still_pcx_keeps_its_palette(monkeypatch):
    pixels = pattern(8, 4)
    palette = gradient_palette()
    files(monkeypatch, {"pics/a.pcx": pcx.write_pcx(pixels, palette)})
    still = cinematic.load_still(engine.filesystem, "pics/a.pcx")
    assert (still.width, still.height, still.bits) == (8, 4, 8)
    assert still.pixels == pixels.tobytes() and still.palette == palette.tobytes()


def test_load_still_png_is_rgba(monkeypatch):
    out = io.BytesIO()
    Image.new("RGB", (2, 2), (10, 20, 30)).save(out, "PNG")
    files(monkeypatch, {"pics/a.png": out.getvalue()})
    still = cinematic.load_still(engine.filesystem, "pics/a.png")
    assert (still.width, still.height, still.bits, still.palette) == (2, 2, 32, None)
    assert still.pixels[:4] == bytes((10, 20, 30, 255))


def test_load_still_missing_or_tiny(monkeypatch):
    files(monkeypatch, {"pics/tiny.pcx": b"abc"})
    assert cinematic.load_still(engine.filesystem, "pics/none.pcx") is None
    assert cinematic.load_still(engine.filesystem, "pics/tiny.pcx") is None


def test_letterbox_keeps_the_aspect():
    # a 4:3 picture on a 16:9 screen: bars at the sides, the width a multiple of 4
    assert cinematic.letterbox(1920, 1080, 320, 240) == (240, 0, 1440, 1080)
    # a wide picture on a 4:3 screen: bars above and below
    assert cinematic.letterbox(640, 480, 320, 160) == (0, 80, 640, 320)


def test_darkest_color(monkeypatch):
    palette = np.full((256, 3), 200, dtype=np.uint8)
    palette[7] = (1, 2, 3)
    palette[9] = (1, 2, 3)  # the first of equals wins
    palette[255] = 0  # the last isn't looked at
    monkeypatch.setattr(engine.client.level, "cinematic_palette", palette.tobytes())
    assert cinematic.Cinematic(engine.client)._darkest_color() == 7
