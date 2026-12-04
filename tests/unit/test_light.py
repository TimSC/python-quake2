"""The lighting both renderers share: marking surfaces for dynamic lights,
and the light at a point."""

from types import SimpleNamespace

import numpy as np

from client.refresh import light, ref_shared


def plane(normal, dist):
    return SimpleNamespace(normal=np.array(normal, dtype=np.float32), dist=dist)


def surface(normal, flags=0):
    return ref_shared.Surface(plane=plane(normal, 0.0), flags=flags, dlight_frame=1,
                              dlight_bits=0b100)


def test_mark_surface_lights():
    lamp = SimpleNamespace(origin=np.array([0, 0, 10], dtype=np.float32))
    facing, behind = surface([0, 0, 1]), surface([0, 0, 1], ref_shared.SURF_PLANEBACK)
    node = SimpleNamespace(first_surface=0, num_surfaces=2)
    light.mark_surface_lights([facing, behind], lamp, 0b1, node, 2, reset_all=False)
    assert facing.dlight_bits == 0b1 and facing.dlight_frame == 2
    assert behind.dlight_bits == 0b100 and behind.dlight_frame == 1  # gl1: left alone
    behind.dlight_frame = 1
    light.mark_surface_lights([behind], lamp, 0b1, node, 3, reset_all=True)
    assert behind.dlight_bits == 0 and behind.dlight_frame == 3  # gl3: cleared anyway


def refdef(*dlights):
    return SimpleNamespace(lightstyles=[], dlights=list(dlights), num_dlights=len(dlights))


def test_full_light_without_light_data():
    world = SimpleNamespace(light_data=None)
    lighting = light.PointLighting()
    color = lighting.light_point(world, SimpleNamespace(), [0, 0, 0], refdef(), 2.0)
    assert color.tolist() == [1.0, 1.0, 1.0]


def test_dynamic_lights_near_the_entity():
    # a world whose ray hits nothing: only the dynamic light, times modulate
    leaf = SimpleNamespace(contents=0)
    world = SimpleNamespace(light_data=b"x", surfaces=[], nodes=[leaf])
    lamp = SimpleNamespace(origin=np.array([0, 0, 64], dtype=np.float32), intensity=128.0,
                           color=np.array([1.0, 0.5, 0.0], dtype=np.float32))
    entity = SimpleNamespace(origin=np.zeros(3, dtype=np.float32))
    color = light.PointLighting().light_point(world, entity, entity.origin, refdef(lamp), 2.0)
    # (128 - 64) / 256 = 0.25 of its colour, doubled
    assert color.tolist() == [0.5, 0.25, 0.0]


def test_no_dynamic_lights_list():
    # the menus' model view leaves dlights None, with none to draw
    scene = SimpleNamespace(dlights=None, num_dlights=0, lightstyles=None)
    assert light.dynamic_lights(scene) == []
    leaf = SimpleNamespace(contents=0)
    world = SimpleNamespace(light_data=b"x", surfaces=[], nodes=[leaf])
    entity = SimpleNamespace(origin=np.zeros(3, dtype=np.float32))
    color = light.PointLighting().light_point(world, entity, entity.origin, scene, 1.0)
    assert color.tolist() == [0.0, 0.0, 0.0]
