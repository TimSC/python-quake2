"""The shared model cache, with stand-in renderer hooks."""

import pytest

from quake2.client.renderer import model_cache, shared
import numpy as np

from q2data import bsp, md2, md3, sp2
from quake2.client.renderer.files.models import AliasModel, MeshModel
from quake2.client.renderer.vulkan import effects
from quake2.client.scene import Entity, RefDef
from tests.q2data.builders import box_room, cube_model, md3_model


class Image:
    def __init__(self, name: str) -> None:
        self.name = name
        self.registration_sequence = 0


class Renderer:
    """Records what the cache asked the renderer to do."""

    def __init__(self, files: dict[str, bytes], md3: bool = False) -> None:
        self.files = files
        self.events: list[str] = []
        self.cache = model_cache.ModelCache(model_cache.ModelHooks(
            find_image=lambda name, kind: Image(name),
            notexture=lambda: Image("notexture"),
            subdivide_surface=lambda mod, surface: self.events.append("subdivide"),
            fix_surface_sky=lambda: True,
            begin_lightmaps=lambda mod: self.events.append("begin"),
            create_surface_lightmap=lambda surface: self.events.append("lightmap"),
            build_polygon=lambda mod, surface: self.events.append("polygon"),
            end_lightmaps=lambda: self.events.append("end"),
            load_file=self.load, free_file=lambda buf: None,
            cvar_get=lambda name, value, flags: type("Cvar", (), {"value": 0})(), md3=md3))
        self.cache.init()

    def load(self, name: str):
        data = self.files.get(name)
        return (-1, None) if data is None else (len(data), bytearray(data))


@pytest.fixture
def renderer() -> Renderer:
    return Renderer({"maps/box.bsp": bsp.write_bsp(box_room()),
                     "models/cube/tris.md2": md2.write_md2(cube_model())})


def test_world_loads(renderer):
    world = renderer.cache.begin_registration("box")
    assert world is renderer.cache.known[0]
    assert world.type == shared.ModelType.BRUSH
    assert (world.num_surfaces, world.num_leafs, world.num_nodes, world.num_submodels) == (6, 7, 6, 1)
    assert renderer.events == ["begin"] + ["lightmap", "polygon"] * 6 + ["end"]
    surface = world.surfaces[0]
    assert surface.texinfo.image.name == "textures/e1u1/floor1_1.wal"
    assert surface.extents == [256, 256]
    assert world.leafs[6].num_mark_surfaces == 6  # the room's empty leaf sees its six walls


def test_world_is_kept_for_the_same_map(renderer):
    first = renderer.cache.begin_registration("box")
    assert renderer.cache.begin_registration("box") is first


def test_models_and_inline_models(renderer):
    world = renderer.cache.begin_registration("box")
    cube = renderer.cache.register("models/cube/tris.md2", world)
    assert cube.type == shared.ModelType.ALIAS
    assert cube.registration_sequence == renderer.cache.registration_sequence
    assert renderer.cache.register("models/cube/tris.md2", world) is cube  # cached
    assert renderer.cache.register("models/missing.md2", world) is None
    with pytest.raises(Exception, match="bad inline model number"):
        renderer.cache.for_name("*5", world, True)


def test_registering_a_long_sprite_keeps_its_last_frame() -> None:
    name = "sprites/explosion.sp2"
    frames = [sp2.Sp2Frame(32, 16, 16, 8, f"sprites/frame_{i}.pcx") for i in range(60)]
    renderer = Renderer({name: sp2.write_sp2(sp2.Sp2(frames))})
    model = renderer.cache.register(name, None)
    assert model.type is shared.ModelType.SPRITE and model.num_frames == len(frames)
    assert [image.name for image in model.skins] == [frame.name for frame in frames]

    # Re-registering a cached model still looks up its last frame's image.
    old_image = model.skins[-1]
    assert renderer.cache.register(name, None) is model
    assert model.skins[-1] is not old_image and model.skins[-1].name == frames[-1].name

    entities = [Entity(model=model, frame=len(frames) - 1)]
    sprites = effects.refdef_sprites(
        RefDef(entities=entities, num_entities=1), {frames[-1].name: (10, 32, 16)}.get,
    )
    assert sprites.records[:, :3].tolist() == [[10, 32, 16]]


def test_pvs_without_vis_sees_everything(renderer):
    world = renderer.cache.begin_registration("box")
    assert renderer.cache.cluster_pvs(-1, world)[0] == 0xFF


def test_modellist(renderer, monkeypatch):
    from quake2.engine import printing

    printed: list[str] = []
    monkeypatch.setattr(printing, "printf", lambda fmt, *args: printed.append(fmt % args))
    world = renderer.cache.begin_registration("box")
    renderer.cache.register("models/cube/tris.md2", world)
    renderer.cache.list_command()
    assert printed[0] == "Loaded models:\n"
    assert any(line.endswith(" : models/cube/tris.md2 *\n") for line in printed)
    assert printed[-2].startswith("Total resident: ")
    # as Yamagi, the world isn't counted: only registering marks a model in use
    assert printed[-1] == "Used 1 of 1 models, has free space.\n"


@pytest.mark.parametrize("md3_wanted", [False, True])
def test_an_md2s_md3_is_loaded_in_its_place_only_for_vkpt(md3_wanted):
    renderer = Renderer({"models/cube/tris.md2": md2.write_md2(cube_model()),
                         "models/cube/tris.md3": md3.write_md3(md3_model(frames=3))},
                        md3=md3_wanted)
    model = renderer.cache.register("models/cube/tris.md2", None)

    assert model.name == "models/cube/tris.md2" and model.type == shared.ModelType.ALIAS
    if not md3_wanted:
        assert isinstance(model.extra_data, AliasModel)
        return
    mesh_model = model.extra_data
    assert isinstance(mesh_model, MeshModel) and model.num_frames == 3
    top, bottom = mesh_model.parts
    assert [image.name for image in bottom.skins] == ["models/test/a.tga", "models/test/b.tga"]
    assert top.points.shape == (3, 4, 3) and top.points[1, 2].tolist() == [16.5 * 64] * 2 + [32]
    assert np.allclose(bottom.normals[0], (0, 0, -1), atol=1e-6)
    assert mesh_model.frames[1].scale.tolist() == [1 / 64] * 3


def test_an_md3_named_file_holding_an_md2_is_loaded_as_one():
    renderer = Renderer({"models/cube/tris.md3": md2.write_md2(cube_model())}, md3=True)
    model = renderer.cache.register("models/cube/tris.md2", None)
    assert isinstance(model.extra_data, AliasModel)
