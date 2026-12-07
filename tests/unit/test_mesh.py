"""What gl1 and gl3 share for alias models: the light, the skin, the frames
and the box culling."""

from types import SimpleNamespace

import numpy as np

from quake2.client.renderer import mesh
from quake2.shared.effects import RF_FULLBRIGHT, RF_MINLIGHT, RF_SHELL_HALF_DAM, RF_SHELL_RED, RF_WEAPONMODEL


def entity(**kwargs):
    fields = dict(flags=0, frame=0, oldframe=0, skin=None, skinnum=0,
                  angles=np.zeros(3, dtype=np.float32), origin=np.zeros(3, dtype=np.float32),
                  oldorigin=np.zeros(3, dtype=np.float32))
    fields.update(kwargs)
    return SimpleNamespace(**fields)


SCENE = SimpleNamespace(time=0.0, rdflags=0)


def test_shell_colours_and_full_light():
    level = SimpleNamespace(value=0)
    red_half = entity(flags=RF_SHELL_HALF_DAM | RF_SHELL_RED)
    light = mesh.shade_light(red_half, None, SCENE, level, 0)
    assert light.tolist() == np.array([1.0, 0.59, 0.45], dtype=np.float32).tolist()
    full = mesh.shade_light(entity(flags=RF_FULLBRIGHT), None, SCENE, level, 2.0)
    assert full.tolist() == [2.0, 2.0, 2.0]  # times gl1's overbright


def test_weapon_sets_the_light_level_and_minlight():
    level = SimpleNamespace(value=0)
    dark = lambda ent, point: np.array([0.05, 0.08, 0.02], dtype=np.float32)  # noqa: E731
    weapon = entity(flags=RF_WEAPONMODEL | RF_MINLIGHT)
    light = mesh.shade_light(weapon, dark, SCENE, level, 0)
    assert abs(level.value - 150 * 0.08) < 1e-4
    assert light.tolist() == np.full(3, 0.1, dtype=np.float32).tolist()


def test_skins_and_bad_frames():
    model = SimpleNamespace(name="m", skins=["first", None] + [None] * 30,
                            extra_data=SimpleNamespace(num_frames=3))
    assert mesh.select_skin(entity(skinnum=1), model, "none") == "first"
    assert mesh.select_skin(entity(skinnum=99), model, "none") == "first"
    assert mesh.select_skin(entity(skin="own"), model, "none") == "own"
    bad = entity(frame=2, oldframe=7)
    mesh.check_frames(bad, model)
    assert (bad.frame, bad.oldframe) == (0, 0)


def test_frame_lerp_at_the_ends():
    frame = SimpleNamespace(translate=np.array([1, 2, 3], dtype=np.float32),
                            scale=np.array([2, 2, 2], dtype=np.float32))
    old = SimpleNamespace(translate=np.zeros(3, dtype=np.float32),
                          scale=np.ones(3, dtype=np.float32))
    move, front, back = mesh.frame_lerp(entity(), frame, old, 0.0)
    assert move.tolist() == [1, 2, 3] and front.tolist() == [2, 2, 2] and back.tolist() == [0] * 3


def test_cull_box_behind_a_plane():
    frame = SimpleNamespace(translate=np.full(3, -8, dtype=np.float32),
                            scale=np.full(3, 16 / 255, dtype=np.float32))
    model = SimpleNamespace(name="m", extra_data=SimpleNamespace(num_frames=1, frames=[frame]))
    plane = SimpleNamespace(normal=np.array([1, 0, 0], dtype=np.float32), dist=0.0)
    planes = [plane] * 4
    seen = entity(origin=np.array([100, 0, 0], dtype=np.float32))
    behind = entity(origin=np.array([-100, 0, 0], dtype=np.float32))
    assert not mesh.cull_alias_model(model, seen, planes)[0]
    culled, box = mesh.cull_alias_model(model, behind, planes)
    assert culled and box.shape == (8, 3)


def test_any_normal_is_lit_as_the_md2_normals_are():
    from quake2.engine.messages import VERTEX_NORMALS

    normals = np.array(VERTEX_NORMALS[:162], dtype=np.float32)
    for yaw in range(0, 360, 15):
        tilted = entity(angles=np.array([0, yaw, 0], dtype=np.float32))
        table = mesh.shade_dots(tilted)[:162]
        assert np.abs(mesh.shade_normals(tilted, normals) - table).max() < 0.006


def test_an_md3_meshs_skin():
    skins = ["first", None, "third"]
    assert mesh.select_part_skin(entity(skinnum=2), skins, "none") == "third"
    assert mesh.select_part_skin(entity(skinnum=1), skins, "none") == "first"
    assert mesh.select_part_skin(entity(skinnum=7), skins, "none") == "first"
    assert mesh.select_part_skin(entity(skin="own"), skins, "none") == "own"
    assert mesh.select_part_skin(entity(), [None], "none") == "none"
