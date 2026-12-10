"""The native Vulkan renderer's raster drawing over the traced view, without a
GPU: its projection against the traced depth, and what it draws for a refdef."""

import math
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from q2data.md2 import write_md2
from q2data.md3 import write_md3
from quake2.client.renderer import mesh
from quake2.client.renderer.files.models import load_md2, load_md3
from quake2.client.renderer.shared import Model, ModelType, SURF_DRAWTURB
from quake2.client.renderer.vulkan import scene
from quake2.client.scene import Entity, RefDef
from quake2.shared import vectors
from quake2.shared.contents import SURF_TRANS66
from quake2.shared.effects import RF_DEPTHHACK, RF_SHELL_RED, RF_TRANSLUCENT, RF_WEAPONMODEL
from quake2.client.renderer.vulkan.materials import MaterialKind
from tests.q2data.builders import cube_model, md3_model

ORIGIN = (100.0, -20.0, 40.0)
ANGLES = (10.0, 30.0, 0.0)
TAN_X, TAN_Y = math.tan(math.radians(45)), math.tan(math.radians(36))


def _clip(point: np.ndarray, mirror: bool = False) -> np.ndarray:
    projection = scene.view_projection(ORIGIN, ANGLES, TAN_X, TAN_Y, mirror)
    clip = projection @ np.append(point, 1.0)
    return clip[:3] / clip[3]


def _ray_point(x: float, y: float, distance: float) -> np.ndarray:
    """Where the tracer's ray for the screen position (x right, y down, -1 to 1) hits."""
    forward, right, up = (np.zeros(3, dtype=np.float32) for _ in range(3))
    vectors.angle_vectors(ANGLES, forward, right, up)
    direction = forward + right * TAN_X * x - up * TAN_Y * y
    return np.array(ORIGIN) + direction / np.linalg.norm(direction) * distance


def _filled_depth(x: float, y: float, distance: float) -> float:
    """depthfill.frag's depth for a traced distance."""
    screen = np.array((x * TAN_X, y * TAN_Y))
    forward = max(distance / math.sqrt(1 + screen @ screen), scene.NEAR)
    return scene.FAR * (forward - scene.NEAR) / (forward * (scene.FAR - scene.NEAR))


@pytest.mark.parametrize(("x", "y", "distance"),
                         [(0, 0, 100), (0.5, -0.25, 300), (-0.9, 0.8, 2000), (0.2, 0.9, 8)])
def test_the_projection_puts_a_traced_hit_where_and_as_deep_as_the_fill(
        x: float, y: float, distance: float) -> None:
    clip = _clip(_ray_point(x, y, distance))

    assert clip[:2] == pytest.approx((x, y), abs=1e-5)
    assert clip[2] == pytest.approx(_filled_depth(x, y, distance), abs=1e-6)


def test_the_left_hand_mirrors_the_view() -> None:
    point = _ray_point(0.5, 0.25, 50)
    assert _clip(point, mirror=True)[0] == pytest.approx(-_clip(point)[0])


def _model() -> Model:
    header = load_md2("*test", write_md2(cube_model()), [None], lambda *_: None)
    skin = SimpleNamespace(name="skin")
    return Model(name="*test", type=ModelType.ALIAS, extra_data=header, skins=[skin])


def _context(**changes: Any) -> scene.SceneContext:
    white, particle, skin = object(), object(), object()
    values: dict[str, Any] = dict(
        texture=lambda image: skin, white=white, particle=particle,
        palette=[(i, i, i, 255) for i in range(256)],
        light=lambda entity: np.full(3, 0.5, dtype=np.float32), notexture=None,
        intensity=1.5, gun_fov=80.0, hand=0.0, traced=set(),
    )
    values.update(changes)
    return scene.SceneContext(**values)


def _refdef(*entities: Entity) -> RefDef:
    return RefDef(x=0, y=0, width=640, height=400, fov_x=90, fov_y=73.7,
                  vieworg=np.array(ORIGIN, dtype=np.float32),
                  viewangles=np.array(ANGLES, dtype=np.float32),
                  entities=list(entities), num_entities=len(entities))


def test_traced_models_are_left_to_the_tracer_and_the_rest_are_drawn_solid_first() -> None:
    model = _model()
    traced = Entity(model=model)
    glass = Entity(model=model, flags=RF_TRANSLUCENT, alpha=0.5)
    shell = Entity(model=model, flags=RF_TRANSLUCENT | RF_SHELL_RED, alpha=0.3)
    solid = Entity(model=model)
    context = _context(traced={id(traced)})

    view = scene.build_view(_refdef(glass, traced, shell, solid), context, None, True)

    assert [draw.blended for draw in view.draws] == [False, True, True]
    solid_draw, glass_draw, shell_draw = view.draws
    assert len(solid_draw.vertices) % 3 == 0 and len(solid_draw.vertices)
    assert glass_draw.vertices["color"][0, 3] == pytest.approx(0.5 * 0.666)
    assert shell_draw.texture is context.white and shell_draw.intensity == 1.0
    assert solid_draw.color_limit == scene.MODEL_LIGHT_LIMIT


def test_the_players_own_model_is_never_drawn() -> None:
    from quake2.shared.effects import RF_VIEWERMODEL

    # the client hands it over for the tracer's shadows and reflections only
    model = _model()
    player = Entity(model=model, flags=RF_VIEWERMODEL)
    see_through = Entity(model=model, flags=RF_VIEWERMODEL | RF_TRANSLUCENT, alpha=0.5)
    assert not scene.build_view(_refdef(player, see_through), _context(), None, True).draws


def test_the_weapon_has_its_own_depth_range_and_can_be_hidden() -> None:
    weapon = Entity(model=_model(), flags=RF_WEAPONMODEL | RF_DEPTHHACK)

    view = scene.build_view(_refdef(weapon), _context(), None, True)
    assert [draw.max_depth for draw in view.draws] == [scene.WEAPON_DEPTH]
    assert not scene.build_view(_refdef(weapon), _context(hand=2.0), None, True).draws
    assert not scene.build_view(_refdef(weapon), _context(), None, False).draws


def test_a_beam_is_a_six_sided_tube_and_a_point_beam_is_not_drawn() -> None:
    beam = Entity(origin=np.zeros(3, dtype=np.float32), frame=4, alpha=0.3,
                  oldorigin=np.array((0, 0, 100), dtype=np.float32))
    vertices = scene.beam_vertices(beam, (255, 0, 0))

    assert vertices is not None and len(vertices) == scene.BEAM_SEGMENTS * 6
    assert np.allclose(np.hypot(vertices["position"][:, 0], vertices["position"][:, 1]), 2)
    assert vertices["color"][0].tolist() == pytest.approx([1, 0, 0, 0.3])
    beam.oldorigin = beam.origin.copy()
    assert scene.beam_vertices(beam, (255, 0, 0)) is None


def test_particles_are_round_quads_facing_the_view() -> None:
    texels = scene.particle_texels(16)
    assert texels[8, 8, 3] == 255 and texels[0, 0, 3] == 0
    up, right = np.array((0, 0, 1.0)), np.array((0, -1.0, 0))
    refdef = RefDef(particles=[SimpleNamespace(origin=np.zeros(3), color=7, alpha=0.5)],
                    num_particles=1)

    vertices = scene.particle_vertices(refdef, [(i, i, i, 255) for i in range(256)], up,
                                       right, 1.0)
    assert len(vertices) == 6
    assert np.allclose(vertices["position"][:, 0], 0)  # in the plane facing the view
    assert vertices["color"][0].tolist() == pytest.approx([7 / 255] * 3 + [0.5])
    assert not len(scene.particle_vertices(RefDef(), [], up, right, 1.0))


def test_traced_effects_are_left_to_the_tracer() -> None:
    refdef = _refdef()
    refdef.particles = [SimpleNamespace(origin=np.array(ORIGIN) + (64.0, 0.0, 0.0), color=7,
                                        alpha=0.5)]
    refdef.num_particles = 1
    context = _context()

    drawn = scene.build_view(refdef, context, None, True).draws
    assert [draw.texture for draw in drawn] == [context.particle]
    assert not scene.build_view(refdef, _context(traced_effects=True), None, True).draws


def test_flowing_surfaces_scroll_as_gl3s() -> None:
    assert scene.scroll(10.0, False) == pytest.approx(-64.0 * 0.25)
    assert scene.scroll(1.5, True) == pytest.approx(-64.0 * 0.75)
    assert scene.scroll(0.0, True) == -64.0  # never 0, as GL3_DrawGLFlowingPoly


def _quad_brush() -> Any:
    """A brush model with one 64x64 horizontal quad, for ``surface_mesh``."""
    positions = ((0, 0, 0), (64, 0, 0), (64, 64, 0), (0, 64, 0))
    return SimpleNamespace(
        vertexes=[SimpleNamespace(position=np.array(p, dtype=np.float32)) for p in positions],
        edges=[None, SimpleNamespace(v=(0, 1)), SimpleNamespace(v=(1, 2)),
               SimpleNamespace(v=(2, 3)), SimpleNamespace(v=(3, 0))],
        surfedges=[1, 2, 3, 4],
    )


def _face(surface_flags: int, texinfo_flags: int) -> Any:
    return SimpleNamespace(
        flags=surface_flags, num_edges=4, first_edge=0,
        texture_mins=[0, 0], light_s=0, light_t=0,
        texinfo=SimpleNamespace(
            vecs=np.array(((1.0, 0, 0, 0), (0, 1.0, 0, 0)), dtype=np.float32),
            image=SimpleNamespace(width=64, height=64),
            flags=texinfo_flags, name="textures/e1u1/bluwter.wal",
        ),
    )


def test_water_surfaces_draw_with_texel_coordinates_and_their_own_alpha() -> None:
    brush = _quad_brush()

    # q2dm1's water: the texinfo's warp flag becomes DRAWTURB on the
    # renderer's surface, but its texinfo carries no transparency flag, so
    # the water draws opaque (alpha 1), as GL3 draws water.
    water = scene.surface_mesh(brush, _face(SURF_DRAWTURB, 0))
    assert water.water
    assert not water.flowing
    assert water.alpha == 1.0
    # GL3's water works in texels: the quad's 64 texels stay 64, not 0..1.
    assert water.vertices["texcoord"].max() == pytest.approx(64.0)

    # A solid surface keeps normalised (0..1) texture coordinates.
    solid = scene.surface_mesh(brush, _face(0, 0))
    assert not solid.water
    assert solid.vertices["texcoord"].max() == pytest.approx(1.0)

    # A transparency flag gives the water GL3's alpha.
    trans = scene.surface_mesh(brush, _face(SURF_DRAWTURB, SURF_TRANS66))
    assert trans.alpha == pytest.approx(0.666)


def test_faces_outside_the_view_are_culled_by_their_bounding_spheres() -> None:
    projection = scene.view_projection(ORIGIN, ANGLES, TAN_X, TAN_Y)
    planes = scene.frustum_planes(projection)
    ahead, behind = _ray_point(0, 0, 200), _ray_point(0, 0, -200)
    beside = _ray_point(3.0, 0, 200)  # three times the view's width to the right
    centres = np.array([ahead, behind, beside, beside])
    radii = np.array([1.0, 1.0, 1.0, 1000.0])  # the last reaches into the view

    assert scene.visible_spheres(planes, centres, radii).tolist() == [True, False, False, True]


def test_an_entity_without_a_model_is_gl3s_double_pyramid_in_its_light() -> None:
    vertices = scene.null_vertices(np.array((0.5, 1.2, 0.0)), fullbright=False)

    assert len(vertices) == 2 * 4 * 3  # two fans of four triangles
    assert sorted({float(z) for z in vertices["position"][:, 2]}) == [-16, 0, 16]
    # the colour is kept in bytes, as GL3's: light over 1 wraps (306 & 255)
    assert vertices["color"][0].tolist() == pytest.approx([127 / 255, 50 / 255, 0, 1])
    bright = scene.null_vertices(np.zeros(3), fullbright=True)
    assert bright["color"][0].tolist() == pytest.approx([1, 1, 1, 1])

    nothing = Entity(origin=np.array(ORIGIN, dtype=np.float32) + (100, 0, 0))
    context = _context(light_point=lambda entity: np.full(3, 0.25, dtype=np.float32))
    (draw,) = scene.build_view(_refdef(nothing), context, None, True).draws
    assert draw.texture is context.white and not draw.blended
    assert draw.vertices["color"][0, 0] == pytest.approx(63 / 255)
    # Q2RTX draws none: vkpt's view leaves them out
    assert not scene.build_view(_refdef(nothing), _context(null_models=False), None, True).draws


def test_an_md3_is_drawn_mesh_by_mesh_in_its_skins_and_materials() -> None:
    header = load_md3("*test", write_md3(md3_model()),
                      lambda name, _kind: SimpleNamespace(name=name))
    assert header is not None
    model = Model(name="*test", type=ModelType.ALIAS, extra_data=header)
    entity = Entity(model=model, skinnum=1, frame=1, oldframe=1,
                    origin=np.array(ORIGIN, dtype=np.float32) + (100, 0, 0))
    textures: dict[str, object] = {}
    context = _context(texture=lambda image: textures.setdefault(image.name, object()))

    top, bottom = scene.build_view(_refdef(entity), context, None, True).draws
    assert top.texture is textures["models/test/top.tga"]
    assert bottom.texture is textures["models/test/b.tga"]  # skin 1 of the second mesh
    assert len(top.vertices) == 6 and len(bottom.vertices) == 3
    assert top.vertices["position"][1].tolist() == [17.0, 17.0, 1.0]  # frame 1, translated
    assert top.vertices["texcoord"][1].tolist() == [1.0, 1.0]
    # lit as the MD2 normals are, from the meshes' own normals
    level = mesh.shade_normals(entity, np.array([(0, 0, 1.0)], dtype=np.float32))[0]
    assert top.vertices["color"][0, 0] == pytest.approx(level * 0.5 * scene.OVERBRIGHT)

    kinds = {"models/test/top.tga": MaterialKind.INVISIBLE, "models/test/b.tga": MaterialKind.GLASS}
    context.material_kind = lambda image: kinds.get(image.name, MaterialKind.REGULAR)
    (glass,) = scene.build_view(_refdef(entity), context, None, True).draws
    assert glass.blended and glass.vertices["color"][0, 3] == pytest.approx(scene.GLASS_ALPHA)


def test_a_models_skin_alpha_never_cuts_holes_in_it() -> None:
    # GL3's alias shader has no alpha test. Q2RTX's MD3 skins keep roughness
    # in their alpha, so it is ignored for them; an MD2's skin keeps GL3's.
    view = scene.build_view(_refdef(Entity(model=_model())), _context(), None, True)
    assert [(draw.alpha_cutoff, draw.texture_alpha) for draw in view.draws] == [(-1.0, True)]


def test_the_translucent_surfaces_the_tracer_draws_are_not_drawn_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # vkpt traces the water, glass and TRANS walls of the world and of the
    # brush entities it traces; the others stay with the raster drawing.
    monkeypatch.setattr(scene.files_surf, "texture_animation", lambda entity, texinfo: None)
    face = scene.surface_mesh(_quad_brush(), _face(SURF_DRAWTURB, SURF_TRANS66))
    asked: list[Any] = []

    def translucent_surfaces(model: Model, whole: bool) -> scene.SurfaceSet:
        asked.append(model)
        return scene.SurfaceSet.of([face])

    world = Model(name="*0", type=ModelType.BRUSH)
    door = Model(name="*1", type=ModelType.BRUSH)
    traced, untraced = Entity(model=door), Entity(model=door)
    for traced_translucent, drawn in ((False, [world, door, door]), (True, [door])):
        asked.clear()
        context = _context(traced={id(traced)}, world_model=world,
                           translucent_surfaces=translucent_surfaces,
                           traced_translucent=traced_translucent)
        view = scene.build_view(_refdef(traced, untraced), context, None, True)
        assert asked == drawn
        assert view.draws
