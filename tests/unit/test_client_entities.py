"""Putting entities into the view: animation frames, shells and the field of view."""

import math

import numpy as np
import pytest

# imported the way the game imports the client (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.client import entities
from quake2.shared.effects import EF_ANIM01, EF_ANIM23, EF_ANIM_ALL, EF_ANIM_ALLFAST, EF_COLOR_SHELL, EF_PENT, EF_QUAD, RF_SHELL_BLUE, RF_SHELL_DOUBLE, RF_SHELL_GREEN, RF_SHELL_HALF_DAM, RF_SHELL_RED, RF_TRANSLUCENT


@pytest.mark.parametrize(("effects", "time", "expected"), [
    (EF_ANIM01, 1500, 1),  # two frames a second
    (EF_ANIM23, 1500, 3),
    (EF_ANIM_ALL, 1500, 3),
    (EF_ANIM_ALLFAST, 1550, 15),  # ten frames a second
    (0, 1500, 7),  # its own frame
])
def test_animation_frame(effects, time, expected):
    assert entities.animation_frame(effects, 7, time) == expected


def test_powerups_become_shells():
    effects, renderfx = entities.powerup_shells(EF_QUAD | EF_PENT | 1, 0)
    assert effects == EF_COLOR_SHELL | 1
    assert renderfx == RF_SHELL_RED | RF_SHELL_BLUE


@pytest.mark.parametrize(("shells", "expected"), [
    (RF_SHELL_HALF_DAM | RF_SHELL_RED, RF_SHELL_RED),
    (RF_SHELL_HALF_DAM, RF_SHELL_HALF_DAM),
    (RF_SHELL_DOUBLE, RF_SHELL_DOUBLE),
    # double gives way, and red becomes purple
    (RF_SHELL_DOUBLE | RF_SHELL_RED, RF_SHELL_RED | RF_SHELL_BLUE),
    # blue becomes cyan
    (RF_SHELL_DOUBLE | RF_SHELL_BLUE, RF_SHELL_BLUE | RF_SHELL_GREEN),
    # blue and green: green
    (RF_SHELL_DOUBLE | RF_SHELL_BLUE | RF_SHELL_GREEN,
     RF_SHELL_GREEN),
])
def test_rogue_shell_colors(shells, expected):
    assert entities.rogue_shell_colors(shells) == expected


def test_adapt_fov_keeps_4_3_and_widens_16_9():
    assert entities.adapt_fov(90, 640, 480) == pytest.approx(90)
    expected = math.degrees(2 * math.atan(16 / 9 * 0.75))
    assert entities.adapt_fov(90, 1920, 1080) == pytest.approx(expected)
    assert entities.adapt_fov(90, 0, 480) == 90


def test_the_players_model_stands_behind_the_eye_for_a_path_tracer():
    from quake2.client.scene import Entity

    # Q2RTX's client: upright, and 15 units back along the yaw
    ent = Entity()
    ent.origin[:] = (100, 50, 20)
    ent.oldorigin[:] = (90, 50, 20)
    ent.angles[:] = (30, 90, 5)
    entities._stand_behind_the_eye(ent)
    assert ent.angles.tolist() == [0, 90, 5]
    np.testing.assert_allclose(ent.origin, (100, 35, 20), atol=1e-5)
    np.testing.assert_allclose(ent.oldorigin, (90, 35, 20), atol=1e-5)


def _shelled_entities(monkeypatch, path_traced: bool) -> list:
    """The entities a quad-damage monster with a linked model puts in the view."""
    from types import SimpleNamespace

    from quake2.client import state
    from quake2.client.vid import vid
    from quake2.shared.game_api import EntityState
    from tests.unit.shared_engine import engine

    client = engine.client
    level = state.ClientState()
    level.player_number = 0
    level.model_draw[1] = SimpleNamespace(name="monster")
    level.model_draw[2] = SimpleNamespace(name="gun")
    level.frame = state.Frame(valid=True, server_frame=5, num_entities=1)
    monkeypatch.setattr(client, "level", level)
    parse = list(client.parse_entities)
    parse[0] = EntityState(number=2, modelindex=1, modelindex2=2, effects=EF_QUAD)
    monkeypatch.setattr(client, "parse_entities", parse)
    monkeypatch.setattr(client, "entities", [state.ClientEntity() for _ in range(3)])
    added = []
    monkeypatch.setattr(client.scene, "add_entity", lambda ent: added.append(
        (ent.model.name, ent.flags, ent.alpha)))
    monkeypatch.setattr(vid.video, "renderer", SimpleNamespace(path_traced=path_traced))
    client.frame_entities.add_packet_entities(level.frame)
    return added


def test_a_shell_is_a_second_entity_for_the_rasterizers(monkeypatch):
    added = _shelled_entities(monkeypatch, path_traced=False)
    assert [(name, flags) for name, flags, _ in added] == [
        ("monster", 0), ("monster", RF_SHELL_BLUE | RF_TRANSLUCENT), ("gun", 0)]
    assert added[1][2] == pytest.approx(0.30)


def test_a_path_tracer_gets_the_shell_on_the_model(monkeypatch):
    # Q2RTX's client: the model and its linked weapon carry the shell, which
    # the path tracer makes glow
    added = _shelled_entities(monkeypatch, path_traced=True)
    assert [(name, flags) for name, flags, _ in added] == [
        ("monster", RF_SHELL_BLUE), ("gun", RF_SHELL_BLUE)]


@pytest.mark.parametrize(("path_traced", "light"), [
    (False, (200, 0.0, 1.0, 0.0, 10.0)),
    # Q2RTX's client: half as bright, yellow-green, a sphere of radius 20
    (True, (100, 0.2716, 0.5795, 0.04615, 20.0)),
])
def test_the_flying_bfg_ball_lights_as_its_renderer_expects(monkeypatch, path_traced, light):
    from types import SimpleNamespace

    from quake2.client import state
    from quake2.client.vid import vid
    from quake2.shared.effects import EF_BFG
    from quake2.shared.game_api import EntityState
    from tests.unit.shared_engine import engine

    client = engine.client
    level = state.ClientState()
    level.player_number = 0
    level.model_draw[1] = SimpleNamespace(name="sprites/s_bfg1.sp2")
    level.frame = state.Frame(valid=True, server_frame=5, num_entities=1)
    monkeypatch.setattr(client, "level", level)
    parse = list(client.parse_entities)
    parse[0] = EntityState(number=2, modelindex=1, effects=EF_BFG | EF_ANIM_ALLFAST)
    monkeypatch.setattr(client, "parse_entities", parse)
    monkeypatch.setattr(client, "entities", [state.ClientEntity() for _ in range(3)])
    monkeypatch.setattr(client.scene, "add_entity", lambda ent: None)
    monkeypatch.setattr(client.entity_effects, "bfg_particles", lambda ent: None)
    lights = []
    monkeypatch.setattr(client.scene, "add_light", lambda origin, intensity, r, g, b,
                        radius=10.0: lights.append((intensity, r, g, b, radius)))
    monkeypatch.setattr(vid.video, "renderer", SimpleNamespace(path_traced=path_traced))
    client.frame_entities.add_packet_entities(level.frame)
    assert lights == [pytest.approx(light)]
