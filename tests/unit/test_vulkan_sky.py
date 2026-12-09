from io import BytesIO

import numpy as np
from PIL import Image

from q2data.pcx import write_pcx
from quake2.client.renderer.vulkan.sky import load_sky


def test_sky_loads_faces_in_ray_order_and_prefers_png_then_tga() -> None:
    suffixes = ("rt", "lf", "bk", "ft", "up", "dn")
    assets = {}
    palette = np.zeros((256, 3), dtype=np.uint8)
    for value, suffix in enumerate(suffixes, start=1):
        palette[value] = (value, 0, 0)
        assets[f"env/test{suffix}.pcx"] = write_pcx(
            np.full((2, 3), value, dtype=np.uint8), palette,
        )
    tga = BytesIO()
    Image.new("RGBA", (3, 2), (20, 0, 0, 255)).save(tga, format="TGA")
    assets["env/testrt.tga"] = tga.getvalue()

    def read(name: str) -> bytes:
        if name not in assets:
            raise FileNotFoundError(name)
        return assets[name]

    faces = load_sky(read, "test")
    assert faces is not None
    assert [int(face[0, 0, 0]) for face in faces] == [20, 2, 3, 4, 5, 6]
    # a PNG (as the RTX media pack's) replaces the TGA, as in Q2RTX
    png = BytesIO()
    Image.new("RGBA", (3, 2), (30, 0, 0, 255)).save(png, format="PNG")
    assets["env/testrt.png"] = png.getvalue()
    faces = load_sky(read, "test")
    assert faces is not None and int(faces[0][0, 0, 0]) == 30
    assert all(face.shape == (2, 3, 4) for face in faces)

    del assets["env/testup.pcx"]
    assert load_sky(read, "test") is None


def test_a_square_sky_box_is_turned_as_q2rtx_shows_it() -> None:
    # Q2RTX's cube: ft, bk, up, dn, rt, lf as +X to -Z, looked up with the
    # world's y and z swapped, so ft faces +X, rt +Y and up +Z
    suffixes = ("ft", "bk", "up", "dn", "rt", "lf")
    assets = {}
    for value, suffix in enumerate(suffixes, start=1):
        png = BytesIO()
        Image.new("RGBA", (2, 2), (value, 0, 0, 255)).save(png, format="PNG")
        assets[f"env/cube{suffix}.png"] = png.getvalue()
    faces = load_sky(assets.__getitem__, "cube")
    assert faces is not None
    assert [int(face[0, 0, 0]) for face in faces] == [1, 2, 5, 6, 3, 4]
    assert all(face.shape == (2, 2, 4) for face in faces)
