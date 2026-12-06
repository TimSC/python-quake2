"""Q2RTX material fields, map overrides and original BSP texture coordinates."""

import io

import numpy as np
from PIL import Image

from q2data.archives import ZipArchive, write_zip
from quake2.client.renderer.vulkan.materials import RtxMaterials, parse_materials


def test_grouped_materials_and_comments() -> None:
    materials = parse_materials(
        b"textures/one,\ntextures/two:\n\ttexture_base overrides/*.tga # replacement\n"
        b"base_factor 2.5\nroughness_override 0.5\ntextures/three:\nemissive_factor 0.25\n",
    )

    assert materials["textures/one"] == materials["textures/two"]
    assert materials["textures/one"].texture_base == "overrides/*.tga"
    assert materials["textures/two"].base_factor == 2.5
    assert materials["textures/three"].base_factor == 1.0
    assert materials["textures/three"].emissive_factor == 0.25


def test_map_overrides_and_pack_lookup() -> None:
    image = io.BytesIO()
    Image.new("RGBA", (8, 4), (5, 50, 200, 255)).save(image, format="TGA")
    with ZipArchive(
        write_zip(
            {
                "materials/baseq2.mat": b"textures/stone:\nbase_factor 2\n",
                "maps/base1.mat": b"textures/stone:\ntexture_base overrides/*.tga\nbase_factor 3\n",
                "overrides/stone.tga": image.getvalue(),
                "textures/stone_light.tga": image.getvalue(),
            }
        )
    ) as archive:
        library = RtxMaterials(archive, "base1")
        material, base, emissive, normal = library.get("stone")
        assert material.base_factor == 3
        assert base is not None and base.shape == (4, 8, 3)
        np.testing.assert_array_equal(base, emissive)
        assert normal is None
        assert library.get("missing")[1:] == (None, None, None)


def test_override_uses_stock_wal_dimensions_for_texture_coordinates() -> None:
    from q2data.wal import Wal, write_wal
    from quake2.client.renderer.vulkan.mesh import world_mesh
    from quake2.client.renderer.vulkan.world import _world_data
    from tests.q2data.builders import TEXTURE, box_room

    bsp = box_room()
    rgba = io.BytesIO()
    Image.new("RGBA", (16, 8), (5, 50, 200, 255)).save(rgba, format="TGA")
    name = f"textures/{TEXTURE}"
    stock = write_wal(Wal(TEXTURE, 4, 4, "", 0, 0, 0, [np.zeros((4, 4), np.uint8)]))
    with (
        ZipArchive(write_zip({f"{name}.wal": stock})) as game,
        ZipArchive(
            write_zip(
                {
                    f"{name}.tga": rgba.getvalue(),
                    f"{name}_light.tga": rgba.getvalue(),
                    f"{name}_n.tga": rgba.getvalue(),
                    "materials/baseq2.mat": (
                        f"{name}:\nbase_factor 2\nbsp_radiance 0\ndefault_radiance 4\nemissive_factor 0.5\nbump_scale 0.25\n"
                    ).encode(),
                }
            )
        ) as archive,
    ):
        triangles, texels = _world_data(
            game.read,
            bsp,
            [world_mesh(bsp)],
            RtxMaterials(archive, "base1"),
        )
    np.testing.assert_array_equal(triangles[0, 1:3], bsp.texinfo["vecs"][0] / 4)
    np.testing.assert_array_equal(triangles[0, 3, :3].view("<u4"), [1, 16, 8])
    np.testing.assert_array_equal(triangles[0, 4, :3].view("<u4"), [129, 16, 8])
    assert triangles[0, 3, 3] == 2 and triangles[0, 0, 3] == 2
    np.testing.assert_array_equal(triangles[0, 5, :3].view("<u4"), [257, 16, 8])
    assert triangles[0, 5, 3] == 0.25
    assert texels.size == 385


def test_normal_map_downsampling_keeps_rgb_when_metalness_is_zero() -> None:
    image = io.BytesIO()
    Image.new("RGBA", (1024, 16), (64, 128, 255, 0)).save(image, format="TGA")
    with ZipArchive(write_zip({"textures/stone_n.tga": image.getvalue()})) as archive:
        _, _, _, normals = RtxMaterials(archive, "base1").get("stone")
    assert normals is not None and normals.shape == (8, 512, 3)
    np.testing.assert_array_equal(normals[0, 0], [64, 128, 255])
