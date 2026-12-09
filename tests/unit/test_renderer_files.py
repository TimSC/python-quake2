"""The file loading both renderers share (client/refresh/files), on files
built in code."""

import io
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

import quake2.platform.system  # noqa: F401  (the engine imports it first)
from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer.files import images, models, pcx, pvs, surf
from quake2.shared.collision import Plane
from q2data import pcx as q2pcx
from q2data import wal as q2wal
from q2data import md2, sp2
from tests.q2data.builders import cube_model, gradient_palette, pattern

PALETTE = [(i, 255 - i, i // 2, 0 if i == 255 else 255) for i in range(256)]


class Files(dict):
    """The game's files, as a dict the test fills, with the file system's
    load_file for the loaders."""

    def load_file(self, name):
        data = self.get(name)
        return (-1, None) if data is None else (len(data), bytearray(data))


@pytest.fixture
def files():
    return Files()


def record_pic(name, pixels, width, real_width, height, real_height, size, kind, bits):
    return SimpleNamespace(name=name, pixels=pixels, width=width, real_width=real_width,
                           height=height, real_height=real_height, kind=kind, bits=bits)


# ------------------------------------------------------------------ pcx


def test_a_pcx_and_its_palette(files):
    files["pics/colormap.pcx"] = q2pcx.write_pcx(pattern(8, 4), gradient_palette())
    picture = pcx.load_pcx(files.load_file, "pics/colormap")  # the extension is added
    assert (picture.width, picture.height) == (8, 4)
    assert bytes(picture.pixels) == pattern(8, 4).tobytes()
    assert pcx.pcx_size(files.load_file, "pics/colormap.pcx") == (8, 4)
    palette = pcx.load_palette(files.load_file)
    assert palette[1] == (1, 254, 0, 255)
    assert palette[255] == (255, 0, 127, 0)  # transparent
    assert pcx.load_pcx(files.load_file, "pics/missing") is None and pcx.pcx_size(files.load_file, "pics/missing.pcx") is None


def test_only_the_baseq2_quit_screen_is_fixed(files):
    files["pics/quit.pcx"] = q2pcx.write_pcx(np.zeros((240, 320), np.uint8),
                                                gradient_palette())
    picture = pcx.load_pcx(files.load_file, "pics/quit.pcx")
    assert not any(picture.pixels)  # another file: its checksum differs


def test_extensions():
    assert pcx.with_extension("pics/a", "pcx") == "pics/a.pcx"
    assert pcx.with_extension("pics/a.pcx", "pcx") == "pics/a.pcx"


# --------------------------------------------------------------- images


def png(width: int, height: int, color: tuple[int, int, int, int], kind: str = "PNG") -> bytes:
    out = io.BytesIO()
    Image.new("RGBA", (width, height), color).save(out, kind)
    return out.getvalue()


def wal(width: int, height: int) -> bytes:
    return q2wal.write_wal(q2wal.Wal("w", width, height, "", 0, 0, 0,
                                           [np.full((height, width), 7, np.uint8)]))


def test_load_image_by_format(files):
    files["pics/p.pcx"] = q2pcx.write_pcx(pattern(4, 2), gradient_palette())
    files["textures/w.wal"] = wal(16, 8)
    files["pics/t.png"] = png(3, 5, (1, 2, 3, 4))
    kind = ref_shared.ImageType.PIC
    p = images.load_image(files.load_file, "pics/p.pcx", "pics/p", "pcx", kind, 0, record_pic)
    assert (p.width, p.height, p.bits) == (4, 2, 8)
    w = images.load_image(files.load_file, "textures/w.wal", "textures/w", "wal", kind, 0, record_pic)
    assert (w.width, w.real_width, w.bits, w.pixels[0]) == (16, 0, 8, 7)
    t = images.load_image(files.load_file, "pics/t.png", "pics/t", "png", kind, 0, record_pic)
    assert (t.width, t.height, t.bits, bytes(t.pixels[:4])) == (3, 5, 32, b"\x01\x02\x03\x04")
    assert images.load_image(files.load_file, "pics/none.pcx", "pics/none", "pcx", kind, 0, record_pic) is None


def test_a_missing_image_is_found_in_another_format(files):
    # Q2RTX's MD3 skins name a .pcx that only exists as a .tga; PNG comes
    # before TGA, and the image keeps the name it was asked by.
    kind = ref_shared.ImageType.SKIN
    files["models/a/skin.tga"] = png(2, 2, (5, 6, 7, 255), "TGA")
    image = images.load_image_any_format(
        files.load_file, "models/a/skin.pcx", "models/a/skin", "pcx", kind, 0, record_pic)
    assert (image.name, image.bits, bytes(image.pixels[:4])) == ("models/a/skin.pcx", 32,
                                                                 b"\x05\x06\x07\xff")
    files["models/a/skin.png"] = png(2, 2, (1, 1, 1, 255))
    image = images.load_image_any_format(
        files.load_file, "models/a/skin.pcx", "models/a/skin", "pcx", kind, 0, record_pic)
    assert bytes(image.pixels[:4]) == b"\x01\x01\x01\xff"
    # a file that is there is loaded as itself, not replaced
    files["models/a/skin.pcx"] = q2pcx.write_pcx(pattern(4, 2), gradient_palette())
    image = images.load_image_any_format(
        files.load_file, "models/a/skin.pcx", "models/a/skin", "pcx", kind, 0, record_pic)
    assert image.bits == 8
    assert images.load_image_any_format(
        files.load_file, "models/b.pcx", "models/b", "pcx", kind, 0, record_pic) is None


def test_retexturing_takes_a_big_enough_replacement(files):
    files["textures/w.wal"] = wal(16, 8)
    files["textures/w.png"] = png(64, 32, (9, 9, 9, 255))
    kind = ref_shared.ImageType.WALL
    image = images.load_image(files.load_file, "textures/w.wal", "textures/w", "wal", kind, 1, record_pic)
    # drawn at the original's size
    assert (image.width, image.real_width, image.height, image.real_height) == (64, 16, 32, 8)
    files["textures/w.png"] = png(8, 8, (9, 9, 9, 255))  # smaller: the original stays
    image = images.load_image(files.load_file, "textures/w.wal", "textures/w", "wal", kind, 1, record_pic)
    assert image.bits == 8


def test_the_names_looked_for():
    asked = []

    def find(name, kind):
        asked.append(name)
        return None

    assert images.find_pic("conchars", find) is None
    assert images.sky_image("unit1_", "rt", 0, find) is None
    assert images.wall_texture("e1u1/floor", find) is None
    assert asked == ["pics/conchars.pcx", "pics/misc/conchars.m32", "pics/misc/conchars.m8",
                     "env/unit1_rt.tga", "pics/Skies/unit1_rt.m32", "pics/Skies/unit1_rt.m8",
                     "textures/e1u1/floor.wal", "textures/e1u1/floor.m32",
                     "textures/e1u1/floor.m8"]
    asked.clear()
    images.find_pic("/pics/x.pcx", find)
    images.sky_image("s", "up", 1, find)
    assert asked == ["pics/x.pcx", "env/sup.pcx", "env/sup.tga", "pics/Skies/sup.m32",
                     "pics/Skies/sup.m8"]


def test_transparent_pixels_take_a_neighbours_colour():
    pixels = bytes([1, 255, 2, 255])  # 2x2
    rgba = images.palette_to_rgba(pixels, 2, 2, PALETTE)
    assert rgba[0:4] == bytes(PALETTE[1])
    # nothing above it and transparent below: it takes the colour on its left
    assert rgba[4:8] == bytes((*PALETTE[1][:3], 0))
    assert images.palette_to_rgba(b"", 0, 0, PALETTE) is None


def test_flood_fill_skin():
    skin = bytearray([5, 5, 5,
                      5, 9, 5,
                      5, 5, 5])
    images.flood_fill_skin(skin, 3, 3, PALETTE)
    assert skin[4] == 9 and 5 not in skin  # the background took a neighbour's colour


def test_scale2x_and_scale3x():
    src = bytes([1, 2,
                 2, 1])
    out = bytearray(16)
    images.scale2x(src, out, 2, 2)
    # each pixel's corner by its two like neighbours takes their colour
    assert bytes(out) == bytes([1, 1, 2, 2,
                                1, 2, 1, 2,
                                2, 1, 2, 1,
                                2, 2, 1, 1])
    flat = bytearray(9)
    images.scale3x(bytes([4]), flat, 1, 1)
    assert bytes(flat) == bytes([4] * 9)


def test_smoothing_blends_close_colours():
    row = np.array([0x10101010] * 16 + [0x14141414] * 16, np.uint32)
    pixels = bytearray(row.tobytes())
    images.smooth_color_image(pixels, 32, 4)
    smoothed = np.frombuffer(pixels, np.uint32)
    assert smoothed[11] == 0x10101010 and smoothed[-1] == 0x14141414
    assert 0x10101010 < smoothed[14] < 0x14141414  # a gradient between the two
    far = np.array([0x10101010] * 16 + [0x40404040] * 16, np.uint32)  # too far apart
    pixels = bytearray(far.tobytes())
    images.smooth_color_image(pixels, 32, 4)
    assert bytes(pixels) == far.tobytes()


def test_resize():
    out = bytearray(4 * 4 * 4)
    assert images.resize(bytes([200, 100, 50, 255]) * 4, 2, 2, out, 4, 4)
    assert out[:4] == bytes([200, 100, 50, 255])


# --------------------------------------------------------------- models


def find_image(name, kind):
    return (name, kind)


def test_an_md2():
    skins = [None] * 32
    model = models.load_md2("models/cube/tris.md2", md2.write_md2(cube_model()), skins,
                            find_image)
    assert (model.num_frames, model.num_xyz, model.num_skins) == (2, 8, 1)
    assert skins[0] == ("models/test/skin.pcx", ref_shared.ImageType.SKIN)
    assert model.glcmds[-1] == 0 and len(model.glcmds_xyz) == sum(map(abs, model.glcmds_counts))
    assert model.frames[0].verts.shape == (8, 4)
    assert models.reload_skins(skins, find_image, model) == 2


def test_a_broken_md2_is_refused():
    cube = cube_model()
    cube.frames = []
    assert models.load_md2("m.md2", md2.write_md2(cube), [None] * 32, find_image) is None
    assert models.load_md2("m.md2", b"IDP2", [None] * 32, find_image) is None


def test_an_sp2():
    data = sp2.write_sp2(sp2.Sp2([sp2.Sp2Frame(32, 16, 8, 4, "sprites/s_a.pcx"),
                                     sp2.Sp2Frame(32, 16, 8, 4, "sprites/s_b.pcx")]))
    skins = [None] * 32
    sprite = models.load_sp2("sprites/s.sp2", data, skins, find_image)
    assert sprite.num_frames == 2 and sprite.frames[1].name == "sprites/s_b.pcx"
    assert skins[1] == ("sprites/s_b.pcx", ref_shared.ImageType.SPRITE)
    assert models.reload_skins(skins, find_image, sprite) == 2
    assert models.reload_skins(skins, find_image, object()) == 0


# ------------------------------------------------------------ pvs, surf


def test_decompress_vis():
    assert pvs.decompress_vis(None, 3) == b"\xff\xff\xff"
    # 0x81, then five zero bytes, then 0x02
    assert pvs.decompress_vis(bytes([0x81, 0, 5, 0x02]), 7) == bytes([0x81, 0, 0, 0, 0, 0, 2])


def test_radius_from_bounds():
    assert pvs.radius_from_bounds((-3, -1, 0), (1, 4, 0)) == 5.0


def plane(normal, dist):
    p = Plane()
    p.normal[:] = normal
    p.dist = dist
    p.type = 5
    p.signbits = sum(1 << j for j in range(3) if normal[j] < 0)
    return p


def leaf(area):
    return SimpleNamespace(contents=0, area=area)


def test_texture_animation():
    a = SimpleNamespace(image="a", num_frames=3)
    b = SimpleNamespace(image="b", num_frames=3)
    c = SimpleNamespace(image="c", num_frames=3)
    a.next, b.next, c.next = b, c, a
    assert surf.texture_animation(SimpleNamespace(frame=4), a) == "b"
    assert surf.texture_animation(None, a) == "a"


def test_area_visible():
    assert surf.area_visible(None, leaf(9))
    assert surf.area_visible(bytes([0, 2]), leaf(9))
    assert not surf.area_visible(bytes([0, 1]), leaf(9))


def test_cull_box():
    # four planes facing +x: a box behind them all is culled
    frustum = [plane((1, 0, 0), 0) for _ in range(4)]
    assert surf.cull_box([-10, -1, -1], [-5, 1, 1], frustum)
    assert not surf.cull_box([-10, -1, -1], [5, 1, 1], frustum)


def test_mark_lights_reaches_the_nodes_in_range():
    node_leafs = [SimpleNamespace(contents=0), SimpleNamespace(contents=0)]
    near = SimpleNamespace(contents=-1, plane=plane((1, 0, 0), 0), children=node_leafs)
    far = SimpleNamespace(contents=-1, plane=plane((1, 0, 0), 1000), children=[near, near])
    marked = []
    light = SimpleNamespace(origin=np.zeros(3, np.float32), intensity=200)
    surf.mark_lights(light, 4, far, 7, lambda light, bit, node, frame: marked.append(node))
    assert marked == [near]  # the far node's plane is out of reach
