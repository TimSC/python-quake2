"""The image bookkeeping both renderers share."""

from quake2.client.renderer import image_cache
from quake2.client.renderer.shared import ImageType


class Image:
    def __init__(self):
        self.name, self.texnum, self.registration_sequence, self.type = "", 0, 0, ImageType.SKIN


def loader(cache, kind=ImageType.WALL):
    loaded = []

    def load(name, base, ext):
        _, image = cache.free_slot("full")
        image.name, image.texnum, image.registration_sequence, image.type = name, 7, 1, kind
        loaded.append((name, base, ext))
        return image
    return load, loaded


def test_find_loads_once_and_marks_the_level():
    cache = image_cache.ImageCache(Image, 4)
    load, loaded = loader(cache)
    first = cache.find("textures\\e1u1\\floor.wal", ImageType.WALL, 1, load, False, "find")
    assert loaded == [("textures/e1u1/floor.wal", "textures/e1u1/floor", "wal")]
    assert cache.find("textures/e1u1/floor.wal", ImageType.WALL, 2, load, False, "f") is first
    assert first.registration_sequence == 2 and len(loaded) == 1
    assert cache.find("noext", ImageType.WALL, 2, load, False, "f") is None
    assert cache.find(None, ImageType.WALL, 2, load, False, "f") is None


def test_free_unused_keeps_pics_and_the_level():
    cache = image_cache.ImageCache(Image, 8)
    deleted = []
    for name, kind, sequence in (("a.wal", ImageType.WALL, 1), ("b.pcx", ImageType.PIC, 1),
                                 ("c.wal", ImageType.WALL, 2)):
        _, image = cache.free_slot("full")
        image.name, image.texnum, image.type, image.registration_sequence = name, 9, kind, sequence
    cache.free_unused(2, [], lambda image: deleted.append(image.name))
    assert deleted == ["a.wal"] and [i.name for i in cache.loaded()] == ["", "b.pcx", "c.wal"]
    index, image = cache.free_slot("full")
    assert index == 0 and image.name == ""  # the freed slot again
    assert cache.has_free_space(2) and cache.max_used == 1  # 3 slots + 1 used < 8


def test_filtering_and_sizes():
    assert image_cache.unfiltered("pics/a.pcx", ImageType.PIC, True, None, None)
    assert not image_cache.unfiltered("pics/a.pcx", ImageType.PIC, True, "pics/a.pcx", None)
    assert image_cache.unfiltered("w.wal", ImageType.WALL, True, None, "w.wal x.wal")
    assert not image_cache.unfiltered("w.wal", ImageType.WALL, False, None, None)
    assert [image_cache.is_npot(v) for v in (1, 64, 96, 0)] == [False, False, True, True]


def test_crosshairs_whitened():
    palette = [(i, i, i, 255) for i in range(256)]
    pic = bytearray([255, 3, 255, 9])
    image_cache.whiten_crosshair("pics/ch2.pcx", pic, 2, 2, palette)
    assert list(pic) == [255, 254, 255, 254]  # the brightest of the first 255
    other = bytearray([3])
    image_cache.whiten_crosshair("pics/ch4.pcx", other, 1, 1, palette)
    assert list(other) == [3]


def c_mip_map(pic, width, height):
    """gl1's R_MipMap, as the C loops."""
    width <<= 2
    height >>= 1
    at = out = 0
    for _ in range(height):
        for _ in range(0, width, 8):
            for k in range(4):
                pic[out + k] = (pic[at + k] + pic[at + 4 + k] + pic[at + width + k]
                                + pic[at + width + 4 + k]) >> 2
            out += 4
            at += 8
        at += width


def test_gl1_mipmaps_as_the_c():
    import random

    from quake2.client.renderer.gl1 import image as gl1_image

    rng = random.Random(3)
    # (1 texel wide levels read past the end, in the C too: not tested)
    for width, height in ((8, 4), (2, 2), (16, 2), (4, 8)):
        pic = bytearray(rng.randrange(256) for _ in range(width * height * 4))
        expected = bytearray(pic)
        c_mip_map(expected, width, height)
        gl1_image._mip_map(pic, width, height)
        done = (width // 2 or 1) * (height // 2) * 4
        assert pic[:done] == expected[:done]
