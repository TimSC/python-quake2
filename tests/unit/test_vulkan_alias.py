"""The RTX shadow pose uses the model's existing GL3 interpolation."""

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from q2data.md2 import write_md2
from q2data.md3 import write_md3
from quake2.client.renderer.files.models import MeshModel, load_md2, load_md3
from quake2.client.renderer.gl3.entities import entity_matrix
from quake2.client.renderer.gl3.mesh import fan_strip_triangles
from quake2.client.renderer.mesh import frame_lerp, lerp_vertices
from quake2.client.renderer.vulkan.acceleration import InstanceFlags
from quake2.client.renderer.vulkan.alias import (
    AliasShadow,
    AliasTexture,
    TracedMesh,
    alias_mesh,
    alias_shadow,
    alias_surfaces,
    part_shadows,
    pose_normals,
    pose_points,
    still_pose,
    view_weapon_pose,
)
from quake2.client.renderer.vulkan.materials import Material, MaterialKind
from quake2.client.scene import Entity, RefDef
from tests.q2data.builders import cube_model, md3_model


def test_alias_shadow_matches_gl3_pose_and_rotation() -> None:
    model = load_md2("*test", write_md2(cube_model()), [None], lambda *_: None)
    assert model is not None
    entity = Entity(
        angles=np.array([20, 35, 10], dtype=np.float32),
        origin=np.array([40, 5, 2], dtype=np.float32),
        oldorigin=np.array([38, 0, 1], dtype=np.float32),
        frame=1,
        oldframe=0,
        backlerp=0.4,
    )
    expected = np.zeros((model.num_xyz, 4), dtype=np.float32)
    current, previous = model.frames[1], model.frames[0]
    lerp_vertices(
        False,
        model.num_xyz,
        current,
        previous,
        expected,
        *frame_lerp(entity, current, previous, entity.backlerp),
    )
    pose = alias_shadow(entity, model)
    np.testing.assert_array_equal(
        pose_points(pose), expected[:, :3]
    )
    raster = entity.copy()
    raster.angles[0] *= -1
    np.testing.assert_array_equal(pose.transform, entity_matrix(raster).T[:3])


def test_bad_frame_uses_gl3_fallback_without_mutating_entity() -> None:
    model = load_md2("*test", write_md2(cube_model()), [None], lambda *_: None)
    assert model is not None
    entity = Entity(frame=999, oldframe=1, backlerp=0.5)
    reference = Entity(frame=0, oldframe=0, backlerp=0.5)

    np.testing.assert_array_equal(pose_points(alias_shadow(entity, model)),
                                  pose_points(alias_shadow(reference, model)))
    assert (entity.frame, entity.oldframe) == (999, 1)


def test_traced_alias_surfaces_keep_command_uvs_and_texture_layout() -> None:
    model = load_md2("*test", write_md2(cube_model()), [None], lambda *_: None)
    assert model is not None
    pose = alias_shadow(Entity(), model)
    triangles = np.asarray(fan_strip_triangles(model.glcmds_counts)).reshape(-1, 3)
    positions = pose_points(pose)
    points = positions[model.glcmds_xyz[triangles]]
    material = Material(base_factor=2.0, bump_scale=2.5, emissive_factor=0.2)
    texture = AliasTexture((87, 16, 32), (200, 16, 8), (300, 16, 8), material)
    for stride in (8, 9):
        records = np.frombuffer(alias_surfaces(pose, texture, stride), "<f4")
        records = records.reshape(-1, stride, 4)
        uv = np.einsum("ijk,ilk->ijl", points, records[:, 1:3, :3])
        uv += records[:, None, 1:3, 3]
        np.testing.assert_allclose(uv, model.glcmds_st[triangles], atol=1e-6)
        np.testing.assert_array_equal(
            records[:, 3, :3].view("<u4"), np.tile([87, 16, 32], (len(records), 1))
        )
        np.testing.assert_allclose(records[:, 3, 3], 2.0)
        np.testing.assert_allclose(records[:, 0, 3], 0.2)
        np.testing.assert_array_equal(
            records[:, 4, :3].view("<u4"), np.tile([200, 16, 8], (len(records), 1))
        )
        np.testing.assert_array_equal(
            records[:, 5, :3].view("<u4"), np.tile([300, 16, 8], (len(records), 1))
        )
        np.testing.assert_allclose(records[:, 5, 3], material.bump_scale)
        np.testing.assert_allclose(np.linalg.norm(records[:, 0, :3], axis=1), 1)
        # the cube's vertices have normals of their own: each corner's is set
        assert np.all(records[:, stride - 2, :3].view("<u4") != 0)
        if stride == 9:
            np.testing.assert_allclose(records[:, 6, 0], material.specular_factor)
            np.testing.assert_allclose(records[:, 6, 1], material.metalness_factor)
            np.testing.assert_allclose(records[:, 6, 2], material.roughness_override)
            np.testing.assert_allclose(records[:, 6, 3], 0.0)
    # a glass mesh keeps its transparency code, negated, in place of radiance
    pose.transparency = 3
    records = np.frombuffer(alias_surfaces(pose, texture, 9), "<f4").reshape(-1, 9, 4)
    np.testing.assert_array_equal(records[:, 0, 3], -3)


def test_alias_texture_loads_model_overrides_into_atlas() -> None:
    import io
    from contextlib import contextmanager

    from PIL import Image

    from q2data.archives import ZipArchive, write_zip
    from quake2.client.renderer.vulkan.alias import AliasTexture
    from quake2.client.renderer.vulkan.materials import RtxMaterials
    from quake2.client.renderer.vulkan.world import WorldTracer, atlas_texels

    def stock_skin(name: str, _kind: object = None) -> np.ndarray:
        return np.full((8, 8, 4), 200, dtype=np.uint8)

    class Memory:
        def __init__(self, size: int) -> None:
            self.size = size
            self.data = bytearray(size)

        @contextmanager
        def mapped(self):
            yield memoryview(self.data)

    class FakeTracer(WorldTracer):
        """A WorldTracer carrying only the state _alias_texture touches, no GPU."""

        def __init__(self) -> None:
            self.load_skin = stock_skin
            self.overrides = None
            self.textures = Memory(1 << 20)
            self.texture_end = 0
            self.skin_layouts = {}
            self.device = SimpleNamespace(finish=lambda: None)

    normal = io.BytesIO()
    Image.new("RGBA", (4, 4), (128, 128, 255, 255)).save(normal, format="TGA")
    with ZipArchive(
        write_zip(
            {
                "materials/baseq2.mat": (
                    "models/weapon:\ntexture_normals models/weapon_n.tga\nbase_factor 2\n"
                ),
                "models/weapon_n.tga": normal.getvalue(),
            }
        )
    ) as archive:
        tracer = FakeTracer()
        tracer.overrides = RtxMaterials(archive, "base1")
        texture = tracer._alias_texture("models/weapon.tga")

    base = atlas_texels(stock_skin("models/weapon.tga"))
    assert isinstance(texture, AliasTexture)
    assert texture.base == (0, 8, 8)
    assert texture.emissive == (0, 0, 0)
    # the normal map packs straight after the base, the model material's factors apply
    assert texture.normal == (len(base), 4, 4)
    assert texture.material.base_factor == 2
    # no emissive map: the light statistics stay empty
    assert texture.light_color == (0.0, 0.0, 0.0)
    assert not texture.entire_texture_emissive
    assert texture.light_texcoord_area == 0.0


def test_alias_atlas_grows_without_moving_existing_texels(monkeypatch) -> None:
    from contextlib import ExitStack, contextmanager

    from quake2.client.renderer.vulkan import world

    class Memory:
        def __init__(self, size: int) -> None:
            self.size = size
            self.data = bytearray(size)

        @property
        def handle(self):
            return self

        @contextmanager
        def mapped(self):
            yield memoryview(self.data)

    @contextmanager
    def allocate(_device, size, _usage, *, host_visible):
        assert host_visible
        yield Memory(size)

    class Vulkan:
        """The copy the atlas grows by, done at once; flags are 0."""

        def __getattr__(self, name):
            return 0

        def vkCmdCopyBuffer(self, _command, source, destination, _count, regions):  # noqa: N802 (Vulkan's name)
            for region in regions:
                start, end = region.srcOffset, region.srcOffset + region.size
                destination.data[region.dstOffset:region.dstOffset + region.size] = (
                    source.data[start:end])

        VkBufferCopy = SimpleNamespace
        VkMemoryBarrier = SimpleNamespace

        def vkCmdPipelineBarrier(self, *_args):  # noqa: N802 (Vulkan's name)
            pass

    @contextmanager
    def commands():
        yield None

    monkeypatch.setattr(world, "allocate_buffer", allocate)
    tracer = object.__new__(world.WorldTracer)
    tracer.device = SimpleNamespace(vk=Vulkan(), finish=lambda: None, commands=commands)
    tracer.properties = SimpleNamespace(limits=SimpleNamespace(maxStorageBufferRange=256))
    tracer.textures = Memory(16)
    tracer.textures.data[:8] = b"old data"
    tracer.texture_end = 8
    with ExitStack() as lifetime:
        tracer.texture_resources = lifetime.enter_context(ExitStack())
        tracer.retired_textures = lifetime.enter_context(ExitStack())
        assert tracer._store_alias_texture(np.zeros((4, 4, 4), dtype=np.uint8)) == (2, 4, 4)
        assert tracer.textures.data[:8] == b"old data"


def test_alias_texture_computes_emissive_light_statistics() -> None:
    import io
    from contextlib import contextmanager

    from PIL import Image

    from q2data.archives import ZipArchive, write_zip
    from quake2.client.renderer.vulkan.materials import RtxMaterials
    from quake2.client.renderer.vulkan.world import (
        WorldTracer,
    )

    def stock_skin(name: str, _kind: object = None) -> np.ndarray:
        return np.full((8, 8, 4), 200, dtype=np.uint8)

    class Memory:
        def __init__(self, size: int) -> None:
            self.size = size
            self.data = bytearray(size)

        @contextmanager
        def mapped(self):
            yield memoryview(self.data)

    class FakeTracer(WorldTracer):
        """A WorldTracer carrying only the state _alias_texture touches, no GPU."""

        def __init__(self) -> None:
            self.load_skin = stock_skin
            self.overrides = None
            self.textures = Memory(1 << 20)
            self.texture_end = 0
            self.skin_layouts = {}
            self.device = SimpleNamespace(finish=lambda: None)

    # A 4x4 emissive map whose non-zero texels fill the top-left 2x2 block.
    emissive = np.zeros((4, 4, 4), dtype=np.uint8)
    emissive[0:2, 0:2, :3] = (255, 0, 0)
    emissive[..., 3] = 255
    light = io.BytesIO()
    Image.fromarray(emissive).save(light, format="TGA")
    with ZipArchive(
        write_zip(
            {
                "materials/baseq2.mat": (
                    "models/light:\ntexture_emissive models/light_e.tga\nis_light 1\n"
                ),
                "models/light_e.tga": light.getvalue(),
            }
        )
    ) as archive:
        tracer = FakeTracer()
        tracer.overrides = RtxMaterials(archive, "base1")
        texture = tracer._alias_texture("models/light.tga")

    assert texture is not None
    assert texture.material.is_light
    # Q2RTX's statistics: the mean decoded colour over the bounding box (the
    # red texels decode to 1.0 and the box is 2x2), not every texel is emissive,
    # and the box covers a quarter of the texture.
    np.testing.assert_allclose(texture.light_color, (1.0, 0.0, 0.0), atol=1e-6)
    assert not texture.entire_texture_emissive
    assert texture.light_texcoord_area == 0.25


def test_emissive_light_stats_empty_maps_stay_empty() -> None:
    from quake2.client.renderer.vulkan.world import _emissive_light_stats

    assert _emissive_light_stats(None) == ((0.0, 0.0, 0.0), False, 0.0)
    zeros = np.zeros((4, 4, 4), dtype=np.uint8)
    assert _emissive_light_stats(zeros) == ((0.0, 0.0, 0.0), False, 0.0)
    # A fully emissive map covers the whole texture.
    full = np.full((4, 4, 3), 255, dtype=np.uint8)
    color, entire, area = _emissive_light_stats(full)
    np.testing.assert_allclose(color, (1.0, 1.0, 1.0), atol=1e-6)
    assert entire
    assert area == 1.0


def test_alias_shadow_selection_keeps_first_person_and_special_draws_on_gl3() -> None:
    from quake2.client.renderer.shared import Model, ModelType
    from quake2.client.renderer.vulkan.traced import TracedWorld
    from quake2.client.scene import RefDef
    from quake2.shared.effects import (
        RF_BEAM,
        RF_DEPTHHACK,
        RF_FULLBRIGHT,
        RF_NOSHADOW,
        RF_SHELL_RED,
        RF_TRANSLUCENT,
        RF_VIEWERMODEL,
        RF_WEAPONMODEL,
    )

    header = load_md2("*test", write_md2(cube_model()), [None], lambda *_: None)
    model = Model(type=ModelType.ALIAS, extra_data=header)
    flags = (
        0,
        RF_BEAM,
        RF_DEPTHHACK,
        RF_NOSHADOW,
        RF_TRANSLUCENT,
        RF_VIEWERMODEL,
        RF_WEAPONMODEL,
        RF_SHELL_RED,
    )
    refdef = RefDef(
        entities=[Entity(model=model, flags=value) for value in flags], num_entities=len(flags)
    )
    settings = SimpleNamespace(
        alias_shadows=SimpleNamespace(value=1),
        cvars=SimpleNamespace(r_drawentities=SimpleNamespace(value=1)),
        notexture=None,
    )

    # the plain model, and the player's own (RF_VIEWERMODEL) for the
    # shadows and reflections only
    poses = TracedWorld._alias_shadows(settings, refdef, 0)
    assert len(poses) == 2 and all(pose.mesh is alias_mesh(header) for pose in poses)
    assert [pose.viewer for pose in poses] == [False, True]
    settings.alias_shadows.value = 0
    assert not TracedWorld._alias_shadows(settings, refdef, 0)
    model.skins[0] = SimpleNamespace(name="models/test/skin.pcx", has_alpha=True)
    poses = TracedWorld._alias_shadows(settings, refdef, 1)
    assert len(poses) == 2 and all(pose.skin == "models/test/skin.pcx" for pose in poses)
    assert not any(pose.primary for pose in poses)
    poses = TracedWorld._alias_shadows(settings, refdef, 2)
    assert [(pose.primary, pose.viewer) for pose in poses] == [(True, False), (False, True)]
    assert poses[0].entity_id == id(refdef.entities[0])
    assert not TracedWorld._alias_shadows(settings, RefDef(), 2)
    # a see-through player model stays out: the tracer has no see-through
    # models yet (Q2RTX traces it with its alpha)
    refdef.entities[5].flags = RF_VIEWERMODEL | RF_TRANSLUCENT
    assert not any(pose.viewer for pose in TracedWorld._alias_shadows(settings, refdef, 2))
    refdef.entities[5].flags = RF_VIEWERMODEL

    # the bright models: GL3 draws them over the preview; vkpt traces them all
    refdef.entities[0].flags = RF_FULLBRIGHT
    assert not TracedWorld._alias_shadows(settings, refdef, 2)[0].primary
    assert TracedWorld._alias_shadows(settings, refdef, 2, all_primary=True)[0].primary


def test_vkpt_traces_see_through_shelled_and_ir_models_as_q2rtx() -> None:
    from quake2.client.renderer.shared import Model, ModelType
    from quake2.client.renderer.vulkan import alias
    from quake2.client.renderer.vulkan.traced import TracedWorld
    from quake2.shared.effects import (
        RDF_IRGOGGLES,
        RF_IR_VISIBLE,
        RF_SHELL_BLUE,
        RF_SHELL_RED,
        RF_TRANSLUCENT,
        RF_VIEWERMODEL,
    )

    header = load_md2("*test", write_md2(cube_model()), [None], lambda *_: None)
    model = Model(type=ModelType.ALIAS, extra_data=header)
    model.skins[0] = SimpleNamespace(name="models/test/skin.pcx", has_alpha=True)
    refdef = RefDef(entities=[
        Entity(model=model, flags=RF_TRANSLUCENT, alpha=0.3),
        Entity(model=model, flags=RF_SHELL_RED | RF_SHELL_BLUE),
        Entity(model=model, flags=RF_VIEWERMODEL | RF_SHELL_BLUE),
        Entity(model=model, flags=RF_IR_VISIBLE | RF_SHELL_BLUE),
    ], num_entities=4)
    settings = SimpleNamespace(
        alias_shadows=SimpleNamespace(value=0),
        cvars=SimpleNamespace(r_drawentities=SimpleNamespace(value=1)),
        notexture=None,
    )

    poses = TracedWorld._alias_shadows(settings, refdef, 2, all_primary=True)
    assert [(pose.primary, pose.viewer, pose.alpha, pose.shell) for pose in poses] == [
        (True, False, 0.3, 0),
        (True, False, 1.0, alias.SHELL_RED | alias.SHELL_BLUE),
        (False, True, 1.0, alias.SHELL_BLUE),
        (True, False, 1.0, alias.SHELL_BLUE),
    ]
    # under the IR goggles a warm model glows red, whatever its shell
    refdef.rdflags = RDF_IRGOGGLES
    poses = TracedWorld._alias_shadows(settings, refdef, 2, all_primary=True)
    assert all(pose.primary for pose in poses if not pose.viewer)
    assert poses[3].shell == alias.SHELL_RED
    # the preview leaves them all to the raster (but the player's shadow)
    refdef.rdflags = 0
    assert not TracedWorld._alias_shadows(settings, refdef, 2)


def test_a_see_through_or_shelled_pose_carries_its_alpha_and_shell() -> None:
    from quake2.client.renderer.vulkan import alias

    pose = SimpleNamespace(weapon=False, primary=True, transparency=0, viewer=False,
                           alpha=0.3, shell=alias.SHELL_GREEN, radiance=None)
    flags = alias.pose_flags(pose)
    assert flags & alias.INSTANCE_TRANSLUCENT and (flags >> 8) & 255 == round(0.3 * 255)
    assert flags >> alias.SHELL_SHIFT == alias.SHELL_GREEN
    assert flags < 1 << 24  # the instance's 24-bit shader binding table offset
    # seen as Q2RTX's transparent geometry, casting no shadow
    assert alias.instance_mask(pose, 12) == alias.TRANSPARENT_MASK
    assert alias.instance_mask(pose, alias.SHADOW_ONLY_INSTANCE) == 0
    pose.alpha = 1.0
    assert alias.pose_flags(pose) == alias.SHELL_GREEN << alias.SHELL_SHIFT
    assert alias.instance_mask(pose, 12) == 0x03
    pose.weapon = True
    assert alias.pose_flags(pose) & alias.INSTANCE_WEAPON
    assert alias.instance_mask(pose, 12) == alias.WEAPON_MASK


def test_shell_bits_are_q2rtxs_and_the_shaders() -> None:
    from quake2.client.renderer.vulkan import alias
    from quake2.shared.effects import (
        RF_IR_VISIBLE,
        RF_SHELL_DOUBLE,
        RF_SHELL_GREEN,
        RF_SHELL_HALF_DAM,
    )

    assert alias.shell_bits(RF_SHELL_DOUBLE | RF_SHELL_HALF_DAM, False) == (
        alias.SHELL_DOUBLE | alias.SHELL_HALF_DAM)
    assert alias.shell_bits(RF_IR_VISIBLE | RF_SHELL_GREEN, False) == alias.SHELL_GREEN
    assert alias.shell_bits(RF_IR_VISIBLE | RF_SHELL_GREEN, True) == alias.SHELL_RED
    assert alias.shell_bits(RF_SHELL_GREEN, True) == alias.SHELL_GREEN
    shader = (Path(alias.__file__).parent / "shaders/world.comp").read_text()
    for name in ("SHELL_RED", "SHELL_GREEN", "SHELL_BLUE", "SHELL_HALF_DAM", "SHELL_DOUBLE"):
        assert f"const uint {name} = {getattr(alias, name):#04x}u;" in shader
    assert f"const uint SHELL_SHIFT = {alias.SHELL_SHIFT}u;" in shader


def test_traced_alias_depth_precedes_rasterized_opaque_entities(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from quake2.client.renderer.vulkan import main

    raster, traced = Entity(), Entity()
    renderer = object.__new__(main.PreviewRenderer)
    renderer.traced_frame = True
    renderer.tracer = SimpleNamespace(primary_aliases={id(traced)})
    events = []
    monkeypatch.setattr(main.GL, "glColorMask", lambda *mask: events.append(mask))
    monkeypatch.setattr(renderer, "draw_alias_model", lambda entity: events.append(id(entity)))
    monkeypatch.setattr(renderer, "_draw_entity", lambda entity: events.append(id(entity)))

    renderer.draw_opaque_entities([raster, traced])

    assert events == [(False,) * 4, id(traced), (True,) * 4, id(raster)]


def _mesh_model() -> MeshModel:
    images = {}

    def find_image(name: str, _kind: object) -> object:
        return images.setdefault(name, SimpleNamespace(name=name))

    model = load_md3("*test", write_md3(md3_model(frames=2)), find_image)
    assert model is not None
    return model


def test_an_md3s_meshes_are_posed_as_an_md2_is() -> None:
    model = _mesh_model()
    entity = Entity(angles=np.array([20, 35, 10], dtype=np.float32),
                    origin=np.array([40, 5, 2], dtype=np.float32),
                    oldorigin=np.array([38, 0, 1], dtype=np.float32),
                    frame=1, oldframe=0, backlerp=0.25)
    top, bottom = part_shadows(entity, model)

    move, front, back = frame_lerp(entity, model.frames[1], model.frames[0], 0.25)
    part = model.parts[0]
    expected = move + part.points[0] * back + part.points[1] * front
    np.testing.assert_allclose(pose_points(top), expected)
    assert top.transform == alias_shadow(entity, load_md2(
        "*test", write_md2(cube_model()), [None], lambda *_: None)).transform
    assert bottom.mesh.indices.tolist() == [[0, 2, 1]]
    np.testing.assert_array_equal(bottom.mesh.texcoords[0], part_texcoords(model, 1, (0, 2, 1)))

    # one frame shows: its positions, unlerped
    still = pose_points(part_shadows(Entity(frame=1, oldframe=1), model)[0])
    np.testing.assert_allclose(still[2], (16.5 + 0.5,) * 2 + (0.5 + 0.5,))


def part_texcoords(model: MeshModel, part: int, corners: tuple[int, ...]) -> np.ndarray:
    return model.parts[part].texcoords[list(corners)]


@pytest.mark.parametrize(("kinds", "traced", "primary"), [
    ({}, ["models/test/top.tga", "models/test/a.tga"], True),
    ({"models/test/a": MaterialKind.INVISIBLE}, ["models/test/top.tga"], True),
    # glass is traced as glass (Q2RTX's transparent geometry)
    ({"models/test/a": MaterialKind.GLASS}, ["models/test/top.tga", "models/test/a.tga"], True),
])
def test_an_md3s_meshes_are_traced_by_their_materials(
        kinds: dict[str, MaterialKind], traced: list[str], primary: bool) -> None:
    from quake2.client.renderer.shared import Model, ModelType
    from quake2.client.renderer.vulkan.traced import TracedWorld
    from quake2.client.scene import RefDef

    entity = Entity(model=Model(type=ModelType.ALIAS, extra_data=_mesh_model()))
    settings = SimpleNamespace(
        alias_shadows=SimpleNamespace(value=0),
        cvars=SimpleNamespace(r_drawentities=SimpleNamespace(value=1)),
        notexture=None,
        material_kind=lambda image: kinds.get(image.name[:-4], MaterialKind.REGULAR),
    )
    poses = TracedWorld._alias_shadows(settings, RefDef(entities=[entity], num_entities=1), 2)

    assert [pose.skin for pose in poses] == traced
    assert all(pose.primary is primary for pose in poses)
    glass = MaterialKind.GLASS in kinds.values()
    assert [pose.transparency for pose in poses][1:] == ([3] if glass else [0] * (len(poses) - 1))


def _weapon_pose(points: list[list[float]], origin: list[float]) -> AliasShadow:
    transform = [[1.0, 0.0, 0.0, origin[0]], [0.0, 1.0, 0.0, origin[1]],
                 [0.0, 0.0, 1.0, origin[2]]]
    mesh = TracedMesh(np.zeros((0, 3), "<u4"), np.zeros((0, 3, 2), "<f4"))
    return still_pose(mesh, np.asarray(points, "<f4"), transform)


def test_the_view_weapon_is_posed_with_its_own_field_of_view() -> None:
    # Looking along +x from (10, 20, 30); a model point 32 ahead, 8 left and 4
    # up, shrunk by Q2RTX's gun scale to 8 ahead, 2 left and 1 up.
    refdef = RefDef(width=100, height=100, fov_x=90.0, fov_y=90.0,
                    vieworg=np.array([10.0, 20.0, 30.0]))
    pose = _weapon_pose([[32.0, 8.0, 4.0]], [10.0, 20.0, 30.0])
    view_weapon_pose(pose, refdef, 90.0, mirror=False)
    world = pose_points(pose)
    np.testing.assert_allclose(world, [[18.0, 22.0, 31.0]], atol=1e-5)
    assert pose.weapon and not pose.mirrored and pose.transform[0] == [1.0, 0.0, 0.0, 0.0]

    # A narrower gun field of view draws it larger: the sideways and upward
    # offsets grow by tan(45) / tan(30), as Q2RTX's create_viewweapon_matrix.
    pose = _weapon_pose([[32.0, 8.0, 4.0]], [10.0, 20.0, 30.0])
    view_weapon_pose(pose, refdef, 60.0, mirror=False)
    world = pose_points(pose)
    grow = 1.0 / np.tan(np.radians(30.0))
    np.testing.assert_allclose(world, [[18.0, 20.0 + 2.0 * grow, 30.0 + grow]], atol=1e-4)

    # The left hand mirrors it across the view.
    pose = _weapon_pose([[32.0, 8.0, 4.0]], [10.0, 20.0, 30.0])
    view_weapon_pose(pose, refdef, -1.0, mirror=True)
    world = pose_points(pose)
    np.testing.assert_allclose(world, [[18.0, 18.0, 31.0]], atol=1e-5)
    # which turns its triangles round
    assert pose.mirrored


def test_the_view_weapon_shrinks_about_its_origin() -> None:
    # Q2RTX scales the gun about the entity's origin, not the eye: a gun
    # origin 1 unit right of the eye stays there, the model shrinks to it.
    refdef = RefDef(width=100, height=100, fov_x=90.0, fov_y=90.0,
                    vieworg=np.array([0.0, 0.0, 0.0]))
    pose = _weapon_pose([[0.0, 0.0, 0.0], [40.0, 0.0, 0.0]], [0.0, -1.0, 0.0])
    view_weapon_pose(pose, refdef, 90.0, mirror=False)
    world = pose_points(pose)
    np.testing.assert_allclose(world, [[0.0, -1.0, 0.0], [10.0, -1.0, 0.0]], atol=1e-5)


@pytest.mark.parametrize("mirror", [False, True])
def test_the_view_weapons_placement_takes_its_model_to_its_world_vertices(mirror: bool) -> None:
    # the motion vectors move the weapon by its placement's change
    refdef = RefDef(width=160, height=100, fov_x=100.0, fov_y=70.0,
                    vieworg=np.array([10.0, 20.0, 30.0]),
                    viewangles=np.array([15.0, 40.0, 5.0]))
    local = np.array([[32.0, 8.0, 4.0], [-3.0, 5.0, 12.0], [0.0, 0.0, 0.0]])
    pose = _weapon_pose(local, [12.0, 19.0, 31.0])
    assert np.array_equal(pose.world_placement(), np.asarray(pose.transform))
    view_weapon_pose(pose, refdef, 55.0, mirror=mirror)
    world = pose_points(pose)
    placed = local @ pose.world_placement()[:, :3].T + pose.world_placement()[:, 3]
    np.testing.assert_allclose(placed, world, atol=1e-4)


def _octahedral_decode(words: np.ndarray) -> np.ndarray:
    """world.comp's vertex_normal: unpackSnorm2x16, then the octahedron."""
    xy = np.stack([(words & 0xFFFF).astype(np.uint16).view(np.int16),
                   (words >> 16).astype(np.uint16).view(np.int16)], axis=-1) / 32767.0
    xy = np.clip(xy, -1.0, 1.0)
    z = 1.0 - np.abs(xy).sum(axis=-1)
    below = z < 0.0
    folded = (1.0 - np.abs(xy[..., ::-1])) * np.where(xy >= 0.0, 1.0, -1.0)
    xy = np.where(below[..., None], folded, xy)
    n = np.concatenate([xy, z[..., None]], axis=-1)
    return n / np.linalg.norm(n, axis=-1, keepdims=True)


def test_vertex_normals_ride_in_their_row() -> None:
    from quake2.client.renderer.vulkan.alias import octahedral

    directions = np.array([[0, 0, 1], [0, 0, -1], [1, 0, 0], [0.6, -0.8, 0],
                           [0.3, 0.4, -0.866]], np.float32)
    directions /= np.linalg.norm(directions, axis=1, keepdims=True)
    words = octahedral(directions)
    assert np.all(words != 0)  # 0 is no normal
    np.testing.assert_allclose(_octahedral_decode(words), directions, atol=1e-3)

    # An MD3's normals, by each triangle's corners: the top faces up.
    model = _mesh_model()
    top = part_shadows(Entity(), model)[0]
    normals = pose_normals(top)
    assert normals is not None
    material = Material()
    texture = AliasTexture((1, 16, 16), (0, 0, 0), (0, 0, 0), material)
    for stride in (8, 9):
        records = np.frombuffer(alias_surfaces(top, texture, stride), "<f4")
        corners = records.reshape(-1, stride, 4)[:, stride - 2, :3].view("<u4")
        np.testing.assert_allclose(_octahedral_decode(corners),
                                   normals[top.mesh.indices], atol=1e-3)
        np.testing.assert_allclose(_octahedral_decode(corners)[..., 2], 1.0, atol=1e-3)


# Q2RTX's model tangents (models.c's compute_missing_model_tangents)
def _quad(s_sign: float = 1.0) -> TracedMesh:
    """A unit square in z = 0 as two triangles, s along x (or mirrored)."""
    indices = np.array([[0, 1, 2], [0, 2, 3]], dtype="<u4")
    corners = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], dtype=np.float32)
    texcoords = corners[indices] * np.array([s_sign, 1.0], np.float32)
    return TracedMesh(indices, texcoords)


_SQUARE = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], dtype=np.float32)
_UP = np.array([0, 0, 1], dtype=np.float32)


def test_vertex_tangents_follow_the_skins_s_axis() -> None:
    from quake2.client.renderer.vulkan.alias import vertex_tangents

    mesh = _quad()
    points = _SQUARE[mesh.indices]
    tangents, handedness = vertex_tangents(mesh, points, np.broadcast_to(_UP, points.shape))
    np.testing.assert_allclose(tangents, np.broadcast_to([1, 0, 0], tangents.shape), atol=1e-6)
    assert handedness == 1.0
    # a mirrored skin: the tangent turns round, and normal x tangent points
    # against t, so the mesh is left-handed
    mesh = _quad(-1.0)
    tangents, handedness = vertex_tangents(mesh, points, np.broadcast_to(_UP, points.shape))
    np.testing.assert_allclose(tangents, np.broadcast_to([-1, 0, 0], tangents.shape), atol=1e-6)
    assert handedness == -1.0


def test_vertex_tangents_are_summed_over_a_vertexs_triangles() -> None:
    from quake2.client.renderer.vulkan.alias import corner_vertices, vertex_tangents

    # two triangles folded along the y axis, s running across the fold
    indices = np.array([[0, 1, 2], [0, 2, 3]], dtype="<u4")
    positions = np.array([[0, 0, 0], [0, 1, 0], [1, 1, 1], [-1, 0, 1]], dtype=np.float32)
    texcoords = np.array([[[0, 0], [0, 1], [1, 1]], [[0, 0], [1, 1], [-1, 0]]], np.float32)
    mesh = TracedMesh(indices, texcoords)
    points = positions[indices]
    normals = np.broadcast_to(_UP, points.shape)
    tangents, _ = vertex_tangents(mesh, points, normals)
    first = np.array([1, 0, 1]) / np.sqrt(2)  # dP/ds of the first triangle
    second = np.array([1, 0, -1]) / np.sqrt(2)
    np.testing.assert_allclose(tangents[0, 0], [1, 0, 0], atol=1e-6)  # shared: the sum
    np.testing.assert_allclose(tangents[0, 1], first, atol=1e-6)  # the first's alone
    np.testing.assert_allclose(tangents[1, 2], second, atol=1e-6)
    # a skin seam splits a vertex: same position, other coordinates
    texcoords[1, 0] = [5, 5]
    seam = TracedMesh(indices, texcoords)
    vertices = corner_vertices(seam)
    assert vertices[0, 0] != vertices[1, 0]  # split by the seam
    assert vertices[0, 2] == vertices[1, 1]  # still one vertex


def test_vertex_tangents_skip_collapsed_skin_coordinates() -> None:
    from quake2.client.renderer.vulkan.alias import vertex_tangents

    mesh = TracedMesh(np.array([[0, 1, 2]], dtype="<u4"), np.zeros((1, 3, 2), np.float32))
    points = _SQUARE[mesh.indices]
    tangents, handedness = vertex_tangents(mesh, points, np.broadcast_to(_UP, points.shape))
    assert not np.any(tangents) and handedness == 1.0


def test_alias_surfaces_carry_tangents_with_a_normal_map() -> None:
    from quake2.client.renderer.vulkan.alias import TANGENT_ROW

    mesh = _quad(-1.0)
    pose = still_pose(mesh, _SQUARE, [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]],
                      normals=np.broadcast_to(_UP, (4, 3)))
    plain = AliasTexture((1, 16, 16), (0, 0, 0), (0, 0, 0), Material())
    records = np.frombuffer(alias_surfaces(pose, plain, 9), "<f4").reshape(-1, 9, 4)
    assert not np.any(records[:, TANGENT_ROW])  # no normal map: no tangents
    mapped = AliasTexture((1, 16, 16), (0, 0, 0), (2, 16, 16), Material())
    records = np.frombuffer(alias_surfaces(pose, mapped, 9), "<f4").reshape(-1, 9, 4)
    words = records[:, TANGENT_ROW, :3].view("<u4")
    np.testing.assert_allclose(_octahedral_decode(words),
                               np.broadcast_to([-1, 0, 0], (2, 3, 3)), atol=1e-3)
    np.testing.assert_allclose(records[:, TANGENT_ROW, 3], -1.0)
    # the stock records keep the tangents last too
    stock = np.frombuffer(alias_surfaces(pose, mapped, 8), "<f4").reshape(-1, 8, 4)
    np.testing.assert_array_equal(stock[:, 7], records[:, TANGENT_ROW])


def test_the_players_model_is_traced_under_its_own_mask(monkeypatch: pytest.MonkeyPatch) -> None:
    from quake2.client.renderer.vulkan import alias

    made = []
    monkeypatch.setattr(alias, "instance_data", lambda device, instance: made.append(instance))
    geometry = SimpleNamespace(address=7)
    pose = SimpleNamespace(weapon=False, primary=False, transparency=0, viewer=True,
                           radiance=None, mirrored=False, transform=alias.IDENTITY_TRANSFORM,
                           alpha=1.0, shell=0, fire=False)
    alias.AliasGeometry.instance(geometry, None, pose, 12)
    alias.AliasGeometry.instance(geometry, None, pose)
    assert [instance.visibility_mask for instance in made] == [alias.VIEWER_MASK] * 2
    shader = (Path(alias.__file__).parent / "shaders/world.comp").read_text()
    assert f"const uint VIEWER_MASK = {alias.VIEWER_MASK:#04x}u;" in shader


@pytest.mark.parametrize(
    ("changes", "facing"),
    [
        # Q2RTX turns the files' triangles round; the port's instances do
        ({}, InstanceFlags.FRONT_COUNTERCLOCKWISE),
        ({"weapon": True}, InstanceFlags.FRONT_COUNTERCLOCKWISE),
        # the left hand's weapon is mirrored, which turns them back
        ({"weapon": True, "mirrored": True}, InstanceFlags(0)),
        # seen from both sides: the player's own model and the explosions
        ({"viewer": True}, InstanceFlags.CULL_DISABLE),
        ({"radiance": 2.0}, InstanceFlags.CULL_DISABLE),
    ],
)
def test_an_instance_says_how_its_triangles_face(
    monkeypatch: pytest.MonkeyPatch, changes: dict[str, object], facing: InstanceFlags,
) -> None:
    from quake2.client.renderer.vulkan import alias

    made = []
    monkeypatch.setattr(alias, "instance_data", lambda device, instance: made.append(instance))
    pose = SimpleNamespace(weapon=False, primary=True, transparency=0, viewer=False,
                           radiance=None, mirrored=False, transform=alias.IDENTITY_TRANSFORM,
                           alpha=1.0, shell=0, fire=False)
    for name, value in changes.items():
        setattr(pose, name, value)
    alias.AliasGeometry.instance(SimpleNamespace(address=7), None, pose, 12)
    assert made[0].facing == facing


def test_the_traced_rays_cull_back_faces() -> None:
    from quake2.client.renderer.vulkan import alias

    shader = (Path(alias.__file__).parent / "shaders/world.comp").read_text()
    trace = shader[shader.index("int trace(vec3 origin"):]
    trace = trace[:trace.index("rayQueryProceedEXT")]
    assert "gl_RayFlagsCullBackFacingTrianglesEXT" in trace


def test_the_animation_records_are_laid_out_as_the_shader_reads_them() -> None:
    from quake2.client.renderer.vulkan import alias

    shader = (Path(alias.__file__).parent / "shaders/alias_animate.comp").read_text()
    for line in (f"const uint RECORD_ROWS = {alias.ANIMATION_RECORD_ROWS}u;",
                 "const uint NO_TARGET = 0xFFFFFFFFu;",
                 f"const uint ANIMATE_PLACED = {alias.ANIMATE_PLACED}u;",
                 f"const uint ANIMATE_NORMAL_MAP = {alias.ANIMATE_NORMAL_MAP}u;",
                 f"const uint SPECULAR_STRIDE = {alias.SURFACE_ROWS}u;",
                 "const float COLLAPSED_SINE = 1e-5;"):
        assert line in shader
    assert alias.COLLAPSED_SINE == 1e-5

    # a mesh of two frames, its points first, then its normals, tangents,
    # indices, corner vertices and skin coordinates
    mesh = _quad()
    points = np.stack((_SQUARE, _SQUARE * 2.0))
    mesh.frames = alias.mesh_frames(mesh, points, points, np.broadcast_to(_UP, (2, 4, 3)))
    data, layout = alias.frame_data(mesh)
    words = np.frombuffer(data, "<u4")
    floats = words.view("<f4")
    assert (layout.vertices, layout.triangles, layout.corner_vertices) == (4, 2, 4)
    np.testing.assert_array_equal(floats[:24].reshape(2, 4, 3), points)
    np.testing.assert_array_equal(floats[layout.normals:layout.normals + 24].reshape(2, 4, 3),
                                  np.broadcast_to(_UP, (2, 4, 3)))
    np.testing.assert_array_equal(
        floats[layout.tangents:layout.tangents + 24].reshape(2, 4, 3), mesh.frames.tangents)
    np.testing.assert_array_equal(words[layout.indices:layout.indices + 6], mesh.indices.ravel())
    np.testing.assert_array_equal(words[layout.corners:layout.corners + 6],
                                  alias.corner_vertices(mesh).ravel())
    np.testing.assert_array_equal(floats[layout.texcoords:], mesh.texcoords.ravel())
    # flat normals leave theirs out
    mesh.frames.normals = None
    assert alias.frame_data(mesh)[1].normals == alias.NO_TARGET

    pose = AliasShadow(mesh, alias.PoseBlend(1, 0, normal_lerp=0.25),
                       alias.IDENTITY_TRANSFORM)
    pose.placement = np.array([[0.0, -1.0, 0.0, 5.0], [2.0, 0.0, 0.0, 6.0],
                               [0.0, 0.0, 1.0, 7.0]])
    buffer = alias.MeshBuffer(None, (3 << 32) | 8, layout)  # type: ignore[arg-type]
    texture = AliasTexture((1, 16, 16), (0, 0, 0), (2, 16, 16), Material())
    record = alias.animation_record(pose, buffer, vertex_address=(5 << 32) | 16,
                                    surface_row=40, texture=texture, stride=8)
    assert record.shape == (alias.ANIMATION_RECORD_ROWS, 4)
    assert record[0].tolist() == [8, 3, 4, 2]
    assert record[2, 2:].tolist() == [1, 0]
    assert record[3].tolist() == [16, 5, 40, alias.NO_TARGET]
    assert record[17].tolist() == [0, 0, 8, alias.ANIMATE_PLACED | alias.ANIMATE_NORMAL_MAP]
    floats = record.view("<f4")
    assert floats[4, 3] == 0.25
    np.testing.assert_array_equal(floats[7:10], pose.placement)
    np.testing.assert_allclose(floats[10:13, :3], alias.normal_matrix(pose.placement))


def test_missing_skin_is_traced_in_the_invalid_texture() -> None:
    # Q2RTX's material for a skin with no picture has texture index 0, the
    # magenta invalid texture, and keeps the model's material file
    from contextlib import contextmanager

    from quake2.client.renderer.vulkan.world import WorldTracer, atlas_texels

    class Memory:
        def __init__(self, size: int) -> None:
            self.size = size
            self.data = bytearray(size)

        @contextmanager
        def mapped(self):
            yield memoryview(self.data)

    class FakeTracer(WorldTracer):
        def __init__(self) -> None:
            self.load_skin = lambda _name, _kind=None: None
            self.overrides = None
            self.textures = Memory(1 << 10)
            self.texture_end = 0
            self.skin_layouts = {}
            self.device = SimpleNamespace(finish=lambda: None)

    tracer = FakeTracer()
    texture = tracer._alias_texture("models/missing/skin.pcx")
    assert texture is not None and texture.base == (0, 1, 1)
    magenta = atlas_texels(np.array([[[255, 0, 255, 255]]], dtype=np.uint8))
    assert bytes(tracer.textures.data[: magenta.nbytes]) == magenta.tobytes()


@pytest.mark.parametrize(("skinnum", "expected"), [(0, "models/a.pcx"), (1, "models/b.pcx"),
                                                   (5, "models/a.pcx")])
def test_missing_skin_keeps_its_material_name(skinnum: int, expected: str) -> None:
    from quake2.client.renderer.shared import Model, ModelType
    from quake2.client.renderer.vulkan.traced import TracedWorld

    header = load_md2("*test", write_md2(cube_model(skins=("models/a.pcx", "models/b.pcx"))),
                      [None, None], lambda *_: None)
    model = Model(type=ModelType.ALIAS, extra_data=header)
    refdef = RefDef(entities=[Entity(model=model, skinnum=skinnum)], num_entities=1)
    settings = SimpleNamespace(
        alias_shadows=SimpleNamespace(value=0),
        cvars=SimpleNamespace(r_drawentities=SimpleNamespace(value=1)),
        notexture=None,
    )
    (pose,) = TracedWorld._alias_shadows(settings, refdef, 2)
    assert pose.skin == expected and pose.primary


@pytest.mark.parametrize(("fire", "bits"), [(True, 4 | 8), (False, 4)])
def test_explosions_are_seen_by_the_effects_rays_only(fire: bool, bits: int) -> None:
    # Q2RTX's explosions are in its effects TLAS, under the explosion any-hit
    from quake2.client.renderer.vulkan import alias
    from quake2.client.renderer.vulkan.effects import EFFECTS_MASK

    pose = SimpleNamespace(weapon=False, primary=True, transparency=0, viewer=False,
                           alpha=0.5, shell=0, radiance=2.0, fire=fire)
    flags = alias.pose_flags(pose)
    assert flags & (alias.INSTANCE_EXPLOSION | alias.INSTANCE_FIRE) == bits
    assert (flags >> 8) & 255 == round(0.5 * 255)
    assert alias.instance_mask(pose, 12) == EFFECTS_MASK
    assert alias.instance_mask(pose, alias.SHADOW_ONLY_INSTANCE) == 0


def test_the_effects_rays_take_the_explosion_any_hit() -> None:
    from quake2.client.renderer.vulkan import alias

    shader = (Path(alias.__file__).parent / "shaders/world.comp").read_text()
    assert f"const uint INSTANCE_EXPLOSION = {alias.INSTANCE_EXPLOSION}u;" in shader
    assert f"const uint INSTANCE_FIRE = {alias.INSTANCE_FIRE}u;" in shader
    effects = shader[shader.index("vec4 trace_effects("):]
    assert "explosion_color(query, flags, direction, t, adapted)" in effects
