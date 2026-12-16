"""Q2RTX material fields, map overrides and original BSP texture coordinates."""

import io

import numpy as np
import pytest
from PIL import Image

from q2data.archives import ZipArchive, write_zip
from q2data.bsp import SurfaceFlags
from quake2.client.renderer.vulkan.materials import (
    DEFAULT_SURFACE_LIGHTS,
    Material,
    MaterialKind,
    Mirror,
    RtxMaterials,
    parse_materials,
    surface_kind,
    synthesize_emissive,
)
from tests.unit.media_pack import bright_pack


def test_grouped_materials_and_comments() -> None:
    materials = parse_materials(
        b"textures/one,\ntextures/two:\n\ttexture_base overrides/*.tga # replacement\n"
        b"base_factor 2.5\nroughness_override 0.5\ntextures/three:\nemissive_factor 0.25\n",
    )

    assert materials["textures/one"] == materials["textures/two"]
    assert materials["textures/one"].texture_base == "overrides/*.tga"
    assert materials["textures/two"].base_factor == 2.5
    assert materials["textures/two"].roughness_override == 0.5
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
        assert base is not None and base.shape == (4, 8, 4)
        np.testing.assert_array_equal(base, emissive)
        assert normal is None
        assert library.get("missing")[1:] == (None, None, None)
        mounted = RtxMaterials(archive.read, "base1")
        assert mounted.get("stone")[0] == material
        np.testing.assert_array_equal(mounted.get("stone")[1], base)


def test_model_material_lookup_reads_explicit_overrides() -> None:
    image = io.BytesIO()
    Image.new("RGBA", (8, 8), (9, 90, 30, 255)).save(image, format="TGA")
    with ZipArchive(
        write_zip(
            {
                "materials/baseq2.mat": (
                    "models/items/ammo/cell/cell:\n"
                    "texture_base models/items/ammo/cell/cell.tga\n"
                    "texture_normals models/items/ammo/cell/cell_n.tga\n"
                    "base_factor 1.5\n"
                ),
                "models/items/ammo/cell/cell_n.tga": image.getvalue(),
            }
        )
    ) as archive:
        library = RtxMaterials(archive, "base1")
        material, emissive, normal = library.get_model("models/items/ammo/cell/cell")
        assert material.base_factor == 1.5
        assert emissive is None
        assert normal is not None and normal.shape == (8, 8, 4)
        material, emissive, normal = library.get_model("models/unknown/model")
        assert material == Material() and emissive is None and normal is None


def test_reparented_media_archive_survives_the_loading_scope() -> None:
    """_load_world reparents the media archive into the map's resource stack, so
    model materials can still read their emissive and normal maps while tracing,
    after the scope that built the tracer has returned. An archive that closed
    with that scope would make every traced model read fail."""
    from contextlib import ExitStack

    normal = io.BytesIO()
    Image.new("RGBA", (4, 4), (128, 128, 255, 255)).save(normal, format="TGA")
    pack = write_zip(
        {
            "materials/baseq2.mat": "models/weapon:\ntexture_normals models/weapon_n.tga\n",
            "models/weapon_n.tga": normal.getvalue(),
        }
    )

    map_resources = ExitStack()
    try:
        with ExitStack() as attempt:
            archive = attempt.enter_context(ZipArchive(pack))
            materials = RtxMaterials(archive, "base1")
            # _load_world reparents the attempt stack into the map's resources.
            map_resources.enter_context(attempt.pop_all())
        # The loading scope above has now exited, but the archive was reparented,
        # so it is still open and a trace-time model read succeeds.
        material, emissive, normal_pixels = materials.get_model("models/weapon")
        assert material.bump_scale == 1.0
        assert emissive is None
        assert normal_pixels is not None
        assert normal_pixels.shape == (4, 4, 4)
    finally:
        map_resources.close()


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
    # each after the last and its mipmaps (128 + 32 + 8 + 2 + 1 texels)
    np.testing.assert_array_equal(triangles[0, 4, :3].view("<u4"), [172, 16, 8])
    assert triangles[0, 3, 3] == 2 and triangles[0, 0, 3] == 2
    np.testing.assert_array_equal(triangles[0, 5, :3].view("<u4"), [343, 16, 8])
    assert triangles[0, 5, 3] == 0.25
    assert texels.size == 1 + 3 * 171


def test_normal_map_downsampling_keeps_rgb_when_metalness_is_zero() -> None:
    image = io.BytesIO()
    Image.new("RGBA", (1024, 16), (64, 128, 255, 0)).save(image, format="TGA")
    with ZipArchive(write_zip({"textures/stone_n.tga": image.getvalue()})) as archive:
        _, _, _, normals = RtxMaterials(archive, "base1").get("stone")
    assert normals is not None and normals.shape == (8, 512, 4)
    np.testing.assert_array_equal(normals[0, 0], [64, 128, 255, 0])


def test_specular_fields_keep_roughness_sentinel_and_chrome_kind() -> None:
    materials = parse_materials(
        b"textures/ordinary:\nroughness_override -1\nspecular_factor 0.25\n"
        b"textures/shiny:\nkind CHROME\nmetalness_factor 0.6\nroughness_override 0.15\n",
    )
    ordinary = materials["textures/ordinary"]
    assert ordinary.roughness_override == -1
    assert ordinary.specular_factor == 0.25 and not ordinary.chrome
    shiny = materials["textures/shiny"]
    assert shiny.chrome and shiny.metalness_factor == 0.6
    assert shiny.roughness_override == 0.15
    assert ordinary.kind is MaterialKind.REGULAR and shiny.kind is MaterialKind.CHROME


def test_mirrors_are_chrome_and_screens() -> None:
    materials = parse_materials(
        b"textures/plain:\nbase_factor 2\ntextures/shiny:\nkind CHROME\n"
        b"textures/model:\nkind CHROME_MODEL\ntextures/monitor:\nkind SCREEN\n"
        b"textures/camera:\nkind CAMERA\n"
    )
    names = ("plain", "shiny", "model", "monitor", "camera")
    assert [materials[f"textures/{name}"].mirror for name in names] \
        == [Mirror.NONE, Mirror.CHROME, Mirror.CHROME, Mirror.SCREEN, Mirror.CAMERA]


def test_perfect_mirrors_follow_the_optical_path_instead_of_gi() -> None:
    from pathlib import Path

    from quake2.client.renderer.vulkan import materials

    source = (Path(materials.__file__).parent / "shaders/world.comp").read_text()
    optical_path = source[source.index("while (surface >= 0)"):source.index("int moving_instance")]
    assert "optical_mirror(" in optical_path
    assert "mirror_throughput(" in optical_path and "reflect(" in optical_path
    assert "bounce_settings" not in optical_path
    assert "mirror_path" not in source


def test_the_kinds_of_model_skins() -> None:
    materials = parse_materials(b"models/flash:\n\tkind invisible\nmodels/odd:\n\tkind NOSUCH\n")
    assert materials["models/flash"].kind is MaterialKind.INVISIBLE
    assert materials["models/odd"].kind is MaterialKind.REGULAR


def test_is_light_parses_as_a_bool_attribute() -> None:
    materials = parse_materials(
        b"textures/glow:\n\tis_light 1\n"
        b"textures/plain:\n\tis_light 0\n"
        b"textures/default:\n\tbase_factor 2\n",
    )
    assert materials["textures/glow"].is_light
    assert not materials["textures/plain"].is_light
    # Unset defaults to False, as Q2RTX's MATERIAL_FLAG_LIGHT starts clear.
    assert not materials["textures/default"].is_light


def test_packed_atlas_retains_roughness_and_metalness() -> None:
    from quake2.client.renderer.vulkan.mesh import world_mesh
    from quake2.client.renderer.vulkan.world import _world_data
    from tests.q2data.builders import TEXTURE, box_room

    def picture(rgba: tuple[int, int, int, int]) -> bytes:
        stream = io.BytesIO()
        Image.new("RGBA", (4, 4), rgba).save(stream, format="TGA")
        return stream.getvalue()

    name = f"textures/{TEXTURE}"
    bsp = box_room()
    with (
        ZipArchive(write_zip({})) as stock,
        ZipArchive(
            write_zip(
                {
                    f"{name}.tga": picture((255, 255, 255, 32)),
                    f"{name}_n.tga": picture((128, 128, 255, 192)),
                    "materials/baseq2.mat": f"{name}:\nroughness_override 0.25\nmetalness_factor 0.5\n".encode(),
                }
            )
        ) as overrides,
    ):
        surfaces, texels = _world_data(
            stock.read,
            bsp,
            [world_mesh(bsp)],
            RtxMaterials(overrides, "base1"),
        )
    base, normals = (surfaces[0, index, :3].view("<u4") for index in (3, 5))
    assert texels[base[0]] >> 24 == 32
    assert texels[normals[0]] >> 24 == 192
    np.testing.assert_array_equal(surfaces[0, 6], [1.0, 0.5, 0.25, 0.0])


def test_the_atlas_holds_each_texture_with_its_mipmaps() -> None:
    from quake2.client.renderer.vulkan.world import atlas_texels

    rgb = np.zeros((2, 4, 3), dtype=np.uint8)
    rgb[:, :2] = (200, 100, 0)
    packed = atlas_texels(rgb)

    assert len(packed) == 8 + 2 + 1  # 4x2, 2x1, 1x1
    assert packed[0] == 0xFF000000 | 100 << 8 | 200  # RGBA bytes, opaque
    assert packed[8] == packed[0] and packed[9] == 0xFF000000  # halves averaged
    assert packed[10] == 0xFF000000 | 50 << 8 | 100


def test_emissive_surfaces_pack_the_first_animated_lightstyle() -> None:
    from q2data.bsp import SurfaceFlags
    from quake2.client.renderer.vulkan.mesh import world_mesh
    from quake2.client.renderer.vulkan.world import _world_data
    from tests.q2data.builders import TEXTURE, box_room

    bsp = box_room()
    bsp.texinfo[0]["flags"] = SurfaceFlags.LIGHT
    bsp.texinfo[0]["value"] = 1000
    bsp.faces[0]["styles"] = (0, 5, 7, 255)

    def missing(name: str) -> bytes:
        raise FileNotFoundError(name)

    mesh = world_mesh(bsp)
    surfaces, _ = _world_data(missing, bsp, [mesh], bright_pack(TEXTURE))
    np.testing.assert_array_equal(surfaces[:2, 4, 3], [5, 5])
    assert np.all(surfaces[2:, 4, 3] == 0)

    # a light whose material turns its styles off
    pack = bright_pack(TEXTURE, "\tlight_styles 0\n\tsynth_emissive 1")
    disabled, _ = _world_data(missing, bsp, [mesh], pack)
    assert disabled[:2, 0, 3].max() > 0
    assert np.all(disabled[:, 4, 3] == 0)


@pytest.mark.parametrize(
    ("flags", "material", "glows"),
    [
        (1, "", True),  # LIGHT: synthesized from the texture
        (1 | 8, "", False),  # LIGHT and WARP: Q2RTX leaves warped lights dark
        (1, "\tbase_factor 2", False),  # named in a material file: no synthesis
        (0, "", False),  # not a light
    ],
)
def test_bsp_lights_glow_only_from_an_emissive_map(
    flags: int, material: str, glows: bool,
) -> None:
    from quake2.client.renderer.vulkan.mesh import world_mesh
    from quake2.client.renderer.vulkan.world import _world_data
    from tests.q2data.builders import TEXTURE, box_room

    bsp = box_room()
    bsp.texinfo[0]["flags"] = flags
    bsp.texinfo[0]["value"] = 2000

    def missing(name: str) -> bytes:
        raise FileNotFoundError(name)

    surfaces, _ = _world_data(missing, bsp, [world_mesh(bsp)], bright_pack(TEXTURE, material))
    radiance = surfaces[:, 0, 3]
    emissive_width = surfaces[:, 4, :3].view("<u4")[:, 1]
    if glows:
        assert radiance.max() == pytest.approx(2.0)
        assert emissive_width.max() > 0
    else:
        assert radiance.max() == 0.0


def test_a_light_without_a_texture_gives_no_light() -> None:
    from quake2.client.renderer.vulkan.mesh import world_mesh
    from quake2.client.renderer.vulkan.world import _world_data
    from tests.q2data.builders import box_room

    bsp = box_room()
    bsp.texinfo[0]["flags"] = 1
    bsp.texinfo[0]["value"] = 1000

    def missing(name: str) -> bytes:
        raise FileNotFoundError(name)

    surfaces, _ = _world_data(missing, bsp, [world_mesh(bsp)])
    assert surfaces[:, 0, 3].max() == 0.0


def test_synth_emissive_and_threshold_parse_as_attributes() -> None:
    materials = parse_materials(
        b"textures/glow:\n\tis_light 1\n\tsynth_emissive 1\n"
        b"textures/custom:\n\tsynth_emissive 1\n\temissive_threshold 90\n"
        b"textures/plain:\n\tbase_factor 2\n",
    )
    glow = materials["textures/glow"]
    assert glow.is_light and glow.synth_emissive
    # Unset, the threshold is pt_surface_lights_threshold's (SurfaceLights).
    assert glow.emissive_threshold is None
    custom = materials["textures/custom"]
    assert custom.synth_emissive and custom.emissive_threshold == 90
    plain = materials["textures/plain"]
    assert not plain.synth_emissive and plain.emissive_threshold is None


def test_surface_light_settings_follow_q2rtxs_cvars() -> None:
    from q2data.bsp import SurfaceFlags

    from quake2.client.renderer.vulkan.materials import (
        Material,
        SurfaceLights,
        synthesizes_surface_light,
    )

    light, warp = int(SurfaceFlags.LIGHT), int(SurfaceFlags.LIGHT | SurfaceFlags.WARP)
    custom, defined = Material(), Material(defined=True)
    # pt_enable_surface_lights: 0 none, 1 textures no material file names, 2 all
    assert synthesizes_surface_light(custom, light, 300)
    assert not synthesizes_surface_light(defined, light, 300)
    assert synthesizes_surface_light(defined, light, 300, SurfaceLights(enable=2))
    assert not synthesizes_surface_light(custom, light, 300, SurfaceLights(enable=0))
    # pt_enable_surface_lights_warp
    assert not synthesizes_surface_light(custom, warp, 300)
    assert synthesizes_surface_light(custom, warp, 300, SurfaceLights(warp=1))

    # pt_surface_lights_fake_emissive_algo: the diffuse, its bright pixels, or none
    base = np.zeros((4, 4, 4), np.uint8)
    base[1, 1] = (250, 250, 250, 255)
    base[2, 2] = (180, 180, 180, 255)
    assert SurfaceLights(fake_emissive=0).emissive_map(base, custom) is base
    assert SurfaceLights(fake_emissive=2).emissive_map(base, custom) is None
    # pt_surface_lights_threshold, unless the material sets its own
    high = SurfaceLights().emissive_map(base, custom)
    low = SurfaceLights(threshold=100).emissive_map(base, custom)
    own = SurfaceLights().emissive_map(base, Material(emissive_threshold=100))
    assert high is not None and low is not None and own is not None
    assert low.sum() > high.sum()
    assert np.array_equal(own, low)


def test_synthesize_emissive_grows_bright_pixels_into_a_glow() -> None:
    # A 1x1 texture has nothing to blur; Q2RTX returns it unchanged.
    one = np.full((1, 1, 4), 9, np.uint8)
    np.testing.assert_array_equal(synthesize_emissive(one), one)

    base = np.zeros((4, 4, 4), np.uint8)
    base[..., 3] = 255
    base[1, 2, :3] = 255  # a single bright texel
    glow = synthesize_emissive(base, 215)
    assert glow.shape == (8, 8, 4)  # doubled in size
    assert (glow[..., 3] == 255).all()
    # The glow peaks at the bright texel's doubled position and fades out from there.
    peak = np.unravel_index(glow[..., :3].max(axis=2).argmax(), glow.shape[:2])
    assert peak[0] in (2, 3) and peak[1] in (4, 5)
    # A texture with nothing bright enough has no emissive at all.
    dark = np.full((4, 4, 4), 40, np.uint8)
    dark[..., 3] = 255
    assert synthesize_emissive(dark, 215)[..., :3].max() == 0


def test_get_synthesizes_emissive_only_when_synthetic_and_no_map_exists() -> None:
    def picture(rgba: tuple[int, int, int, int]) -> bytes:
        stream = io.BytesIO()
        Image.new("RGBA", (4, 4), rgba).save(stream, format="TGA")
        return stream.getvalue()

    with ZipArchive(
        write_zip(
            {
                "textures/glow.tga": picture((255, 250, 240, 255)),
                "textures/plain.tga": picture((200, 100, 50, 255)),
                "overrides/real_light.tga": picture((1, 2, 3, 255)),
                "materials/baseq2.mat": (
                    "textures/glow:\n\tsynth_emissive 1\n"
                    "textures/real:\n\tsynth_emissive 1\n"
                    "\ttexture_emissive overrides/real_light.tga\n"
                    "textures/plain:\n\tbase_factor 2\n"
                ).encode(),
            }
        )
    ) as archive:
        library = RtxMaterials(archive, "base1")
        material, base, emissive, _ = library.get("glow")
        assert material.synth_emissive and base is not None
        # No emissive map of its own, so the bright diffuse is synthesized into a 2x glow.
        assert emissive is not None and emissive.shape == (8, 8, 4)
        assert emissive[..., :3].max() > 0

        _, _, real_emissive, _ = library.get("real")
        # An explicit emissive map wins over synthesis and keeps its own size.
        assert real_emissive is not None and real_emissive.shape == (4, 4, 4)
        np.testing.assert_array_equal(real_emissive[0, 0], [1, 2, 3, 255])

        # A texture that is not synthetic never gets one, even with a diffuse.
        _, _, plain_emissive, _ = library.get("plain")
        assert plain_emissive is None


def test_synth_emissive_texture_is_packed_at_double_size() -> None:
    from quake2.client.renderer.vulkan.mesh import world_mesh
    from quake2.client.renderer.vulkan.world import _world_data
    from tests.q2data.builders import TEXTURE, box_room

    pixels = np.zeros((4, 8, 4), np.uint8)  # 4 high, 8 wide
    pixels[..., 3] = 255
    pixels[1, 2, :3] = 255
    stream = io.BytesIO()
    Image.fromarray(pixels).save(stream, format="TGA")
    name = f"textures/{TEXTURE}"
    bsp = box_room()
    with ZipArchive(write_zip({})) as stock, ZipArchive(
        write_zip(
            {
                f"{name}.tga": stream.getvalue(),
                "materials/baseq2.mat": f"{name}:\n\tsynth_emissive 1\n".encode(),
            }
        )
    ) as overrides:
        surfaces, _ = _world_data(
            stock.read, bsp, [world_mesh(bsp)], RtxMaterials(overrides, "base1")
        )
    base_desc, light_desc = (surfaces[0, index, :3].view("<u4") for index in (3, 4))
    # The emissive descriptor records the doubled dimensions the shader samples with.
    np.testing.assert_array_equal(light_desc[1:], base_desc[1:] * 2)


def test_surface_kind_demotes_kinds_a_surface_cannot_draw() -> None:
    # Q2RTX's collect_surfaces: the same texture is used with different
    # effects, so a kind the surface's flags can't draw demotes to REGULAR,
    # and a plain transparent surface becomes TRANSPARENT unless it lights.
    warp = SurfaceFlags.WARP
    trans = SurfaceFlags.TRANS33 | SurfaceFlags.TRANS66
    assert surface_kind(MaterialKind.WATER, False, warp) is MaterialKind.WATER
    assert surface_kind(MaterialKind.WATER, False, 0) is MaterialKind.REGULAR
    assert surface_kind(MaterialKind.SLIME, False, warp) is MaterialKind.SLIME
    assert surface_kind(MaterialKind.SLIME, False, 0) is MaterialKind.REGULAR
    assert surface_kind(MaterialKind.GLASS, False, trans) is MaterialKind.GLASS
    assert surface_kind(MaterialKind.GLASS, False, 0) is MaterialKind.REGULAR
    assert surface_kind(MaterialKind.REGULAR, False, trans) is MaterialKind.TRANSPARENT
    assert surface_kind(MaterialKind.REGULAR, True, trans) is MaterialKind.REGULAR
    assert surface_kind(MaterialKind.REGULAR, False, 0) is MaterialKind.REGULAR
    assert surface_kind(MaterialKind.SCREEN, False, trans) is MaterialKind.GLASS
    assert surface_kind(MaterialKind.SCREEN, False, 0) is MaterialKind.SCREEN
    # The sky flag wins over every kind, as in Q2RTX's rule order.
    assert surface_kind(MaterialKind.WATER, False, warp | SurfaceFlags.SKY) is MaterialKind.SKY


def test_kind_parse_ignores_the_kinds_only_q2rtx_derives() -> None:
    # material.c's materialKinds[] table names the file-settable kinds;
    # TRANSPARENT is derived per surface, so naming it keeps the default.
    materials = parse_materials(
        b"textures/water:\n\tkind water\n"
        b"textures/clear:\n\tkind transparent\n"
        b"textures/blast:\n\tkind explosion\n",
    )
    assert materials["textures/water"].kind is MaterialKind.WATER
    assert materials["textures/clear"].kind is MaterialKind.REGULAR
    assert materials["textures/blast"].kind is MaterialKind.REGULAR


def test_a_material_naming_its_own_wal_leaves_it_to_the_palette() -> None:
    # Q2RTX's water materials name their textures' WALs as texture_base,
    # which the pack's image loader can't read: the WAL is loaded with the
    # palette instead.
    materials = b"textures/e1u1/water:\n\ttexture_base textures/e1u1/water.wal\n"
    with ZipArchive(write_zip({
        "materials/baseq2.mat": materials, "textures/e1u1/water.wal": b"not an image",
    })) as archive:
        material, base, _, _ = RtxMaterials(archive, "base1").get("e1u1/water")
    assert material.texture_base == "textures/e1u1/water.wal"
    assert base is None


def test_normal_maps_are_brought_to_unit_length_as_q2rtx_uploads_them() -> None:
    # Q2RTX's normalize_normal_map.comp: X and Y biased, Z unsigned; the
    # alpha (metalness) is kept.
    from quake2.client.renderer.vulkan.world import normalized_normal_map

    pixels = np.array([[[128, 128, 64, 7], [255, 128, 255, 200]],
                       [[128, 128, 0, 9], [128, 128, 255, 255]]], dtype=np.uint8)
    result = normalized_normal_map(pixels)

    normals = result[..., :3] / 255.0
    normals[..., :2] = normals[..., :2] * 2 - 1
    lengths = np.linalg.norm(normals, axis=-1)
    assert lengths[[0, 0, 1], [0, 1, 1]] == pytest.approx(1.0, abs=0.01)
    assert result[0, 0, 2] == 255  # (0, 0, 0.25) becomes straight up
    # No 8-bit X or Y is exactly 0 (128 is 0.0039), so a flat Z of 0 is no
    # zero normal: Q2RTX's shader turns it sideways, at unit length.
    assert result[1, 0, :3].tolist() == [218, 218, 0]
    assert result[0, 1, 0] == pytest.approx(255 * (0.5 + 0.5 / np.sqrt(2)), abs=1)
    assert result[..., 3].tolist() == [[7, 200], [9, 255]]


def test_a_bsp_lights_radiance_is_its_value_times_pt_bsp_radiance_scale() -> None:
    # Q2RTX's compute_emissive doesn't clip a bright light's value.
    from quake2.client.renderer.vulkan.materials import SurfaceLights
    from quake2.client.renderer.vulkan.mesh import world_mesh
    from quake2.client.renderer.vulkan.world import _world_data
    from tests.q2data.builders import TEXTURE, box_room

    bsp = box_room()
    bsp.texinfo[0]["flags"] = 1
    bsp.texinfo[0]["value"] = 50000

    def missing(name: str) -> bytes:
        raise FileNotFoundError(name)

    pack = bright_pack(TEXTURE, "")
    surfaces, _ = _world_data(missing, bsp, [world_mesh(bsp)], pack)
    assert surfaces[:, 0, 3].max() == pytest.approx(50.0)
    scaled, _ = _world_data(missing, bsp, [world_mesh(bsp)], pack,
                            SurfaceLights(bsp_radiance_scale=0.002))
    assert scaled[:, 0, 3].max() == pytest.approx(100.0)


def test_an_unreadable_media_pack_falls_back_to_the_mounted_materials(
        tmp_path, monkeypatch) -> None:
    # Q2RTX reads its materials from the game's files; a broken rtx_media
    # pack (an empty file) mustn't leave the world without them
    from contextlib import ExitStack
    from types import SimpleNamespace

    from quake2.client.renderer.vulkan import traced
    from tests.q2data.builders import box_room

    built: list[dict] = []
    monkeypatch.setattr(traced, "WorldTracer",
                        lambda *args, **kwargs: built.append(kwargs) or "tracer")
    empty = tmp_path / "media.pkz"
    empty.write_bytes(b"")
    world = traced.TracedWorld.__new__(traced.TracedWorld)
    world.media_pack = SimpleNamespace(string=str(empty))
    world.model_materials = {"textures/e1u1/window1": Material()}
    world.vid = SimpleNamespace(width=64, height=48)
    world.render_size = lambda width, height: (width, height)
    world.surface_lights = lambda: DEFAULT_SURFACE_LIGHTS
    world.traced_blue_noise = lambda: None
    world.nodraw = world.bsp_sky_lights = SimpleNamespace(value=0)
    world.trace_transparent = True

    def read(name: str) -> bytes:
        if name == "materials/baseq2.mat":
            return b"textures/e1u1/window1:\n\tkind GLASS\n"
        raise FileNotFoundError(name)

    world._read = read
    world._load_skin = None
    with ExitStack() as resources:
        tracer = world._load_world(None, resources, box_room(), "base1", True)
    assert tracer == "tracer"
    assert built[0].get("overrides") is not None
