"""The client's view: the scene the renderer draws, the sky axis and the field of view."""

import math

import numpy as np
import pytest

# imported the way the game imports the client (through the platform layer)
import backends.unix.system  # noqa: F401
from client import cl_view, ref


def test_scene_keeps_copies_and_drops_what_is_past_full(monkeypatch):
    monkeypatch.setattr(ref, "MAX_ENTITIES", 2)
    scene = cl_view.Scene()
    ent = ref.entity_t()
    for frame in range(3):
        ent.frame = frame
        scene.add_entity(ent)
    assert scene.num_entities == 2
    assert [e.frame for e in scene.entities[:2]] == [0, 1]  # copies, not the one entity


def test_scene_light_and_style():
    scene = cl_view.Scene()
    scene.add_light(np.array([1, 2, 3], dtype=np.float32), 200, 1, 0.5, 0)
    light = scene.lights[0]
    assert (scene.num_lights, light.intensity) == (1, 200)
    assert light.origin.tolist() == [1, 2, 3] and light.color.tolist() == [1, 0.5, 0]
    scene.add_light_style(3, 0.5, 0.5, 0.5)
    assert scene.light_styles[3].white == 1.5
    scene.clear()
    assert scene.num_lights == 0


def test_sort_entities_groups_by_model_then_skin():
    scene = cl_view.Scene()
    models = [object(), object()]
    skins = [object(), object()]
    for model, skin in [(0, 1), (1, 0), (0, 0), (1, 1), (0, 1)]:
        ent = ref.entity_t()
        ent.model, ent.skin = models[model], skins[skin]
        scene.add_entity(ent)
    scene.sort_entities()
    pairs = [(e.model, e.skin) for e in scene.entities[:scene.num_entities]]
    assert pairs == sorted(pairs, key=lambda pair: (id(pair[0]), id(pair[1])))


def test_sky_axis_stops_at_the_first_bad_number():
    assert cl_view.sky_axis("0 1 0").tolist() == [0, 1, 0]
    assert cl_view.sky_axis("1 x 1").tolist() == [1, 0, 0]
    assert cl_view.sky_axis("").tolist() == [0, 0, 0]


def test_calc_fov():
    assert cl_view.calc_fov(90, 640, 480) == pytest.approx(math.degrees(2 * math.atan(0.75)))
