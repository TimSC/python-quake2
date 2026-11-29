"""The client's effects: trail step counts, muzzle flash tables and a few effects."""

from types import SimpleNamespace

import numpy as np
import pytest

# imported the way the game imports the client (through the platform layer)
import backends.unix.system  # noqa: F401
from client import cl_effects, cl_lights, cl_main, cl_particles
from common import movemsg, netchan
from common.header import common as common_h
from common.header import shared
from common.sizebuf import SizeBuffer


def passes(length, step, whole):
    return sum(1 for _ in cl_effects._countdown(np.float32(length), step, whole=whole))


@pytest.mark.parametrize(("length", "step", "whole", "expected"), [
    (10.5, 5, True, 2),  # the C's int len: 10, 5, 0
    (10.5, 5, False, 3),  # a float length: 10.5, 5.5, 0.5
    (10.0, 0.75, True, 10),  # an int len loses 1 a step, however small the step
    (10.0, 0.75, False, 14),
    (0.9, 0.5, True, 0),
    (0.0, 5, False, 0),
])
def test_countdown_counts_as_the_c_does(length, step, whole, expected):
    assert passes(length, step, whole) == expected


def test_normal_vectors_are_orthonormal():
    forward = np.array([1, 2, 3], dtype=np.float32)
    forward /= np.linalg.norm(forward)
    right, up = cl_effects.normal_vectors(forward)
    for v in (right, up):
        assert np.linalg.norm(v) == pytest.approx(1, abs=1e-6)
        assert np.dot(v, forward) == pytest.approx(0, abs=1e-6)
    assert np.dot(right, up) == pytest.approx(0, abs=1e-6)


def test_every_monster_flash_name_is_a_flash_number():
    numbers = set(cl_effects.MONSTER_FLASHES)
    assert len(numbers) == 203
    assert max(numbers) <= cl_effects.MAX_MONSTER_FLASH
    assert cl_effects.MONSTER_FLASHES[shared.MZ2_TANK_ROCKET_1].color == (1, 0.5, 0.2)


def test_player_flashes_cover_the_weapons():
    unused = {shared.MZ_ITEMRESPAWN, shared.MZ_UNUSED}
    weapons = {value for name, value in vars(shared).items()
               if name.startswith("MZ_") and name != "MZ_SILENCED"}
    assert set(cl_effects.PLAYER_FLASHES) == weapons - unused


def flash_message(entity: int, number: int) -> SizeBuffer:
    buf = SizeBuffer()
    buf.init(64)
    movemsg.MSG_WriteShort(buf, entity)
    movemsg.MSG_WriteByte(buf, number)
    movemsg.MSG_BeginReading(buf)
    return buf


@pytest.fixture
def world(monkeypatch):
    """A client with a fresh light and particle pool, recording sounds."""
    sounds = []
    monkeypatch.setattr(cl_effects.sound_c, "S_RegisterSound", lambda name: name)
    monkeypatch.setattr(cl_effects.sound_c, "S_StartSound",
                        lambda origin, ent, channel, sfx, volume, attn, ofs:
                        sounds.append((ent, channel, sfx, volume, ofs)))
    monkeypatch.setattr(cl_lights, "dynamic_lights", cl_lights.DynamicLights())
    monkeypatch.setattr(cl_particles, "particles", cl_particles.ParticleSystem())
    monkeypatch.setattr(cl_main.cl, "time", 1000)
    entity = SimpleNamespace(current=shared.entity_state_t())
    monkeypatch.setattr(cl_main.client, "alloc_entity", lambda number: entity)
    return SimpleNamespace(sounds=sounds, entity=entity)


def test_silenced_shotgun_flash(world, monkeypatch):
    monkeypatch.setattr(netchan, "net_message",
                        flash_message(3, shared.MZ_SHOTGUN | shared.MZ_SILENCED))
    cl_effects.add_muzzle_flash()
    light = cl_lights.dynamic_lights.lights[0]
    assert light.key == 3 and light.color.tolist() == [1, 1, 0]
    assert 100 <= light.radius < 132 and light.die == 1000
    assert world.sounds == [(3, shared.CHAN_WEAPON, "weapons/shotgf1b.wav", 0.2, 0),
                            (3, shared.CHAN_AUTO, "weapons/shotgr1b.wav", 0.2, 0.1)]


def test_login_flash_is_loud_and_makes_particles(world, monkeypatch):
    monkeypatch.setattr(netchan, "net_message",
                        flash_message(2, shared.MZ_LOGIN | shared.MZ_SILENCED))
    cl_effects.add_muzzle_flash()
    assert world.sounds[0][3] == 1  # full volume, though silenced
    assert len(cl_particles.particles.active) == 500
    assert cl_lights.dynamic_lights.lights[0].die == 1001


def test_monster_flash_with_a_random_sound(world, monkeypatch):
    monkeypatch.setattr(cl_effects.cl_tempentities.temp_entities, "smoke_and_flash",
                        lambda origin: None)
    monkeypatch.setattr(netchan, "net_message",
                        flash_message(5, shared.MZ2_TANK_MACHINEGUN_1))
    cl_effects.add_monster_muzzle_flash()
    (_, _, sound, _, _), = world.sounds
    assert sound[:-5] == "tank/tnkatk2" and sound[-5] in "abcde"
    assert len(cl_particles.particles.active) == 40  # the puff


def test_bad_monster_flash_is_ignored(world, monkeypatch):
    monkeypatch.setattr(netchan, "net_message", flash_message(5, 211))
    cl_effects.add_monster_muzzle_flash()
    assert world.sounds == [] and not cl_lights.dynamic_lights.lights[0].radius


def test_rail_trail_core_follows_the_c(world):
    start = np.zeros(3, dtype=np.float32)
    end = np.array([100, 0, 0], dtype=np.float32)
    cl_effects.rail_trail(start, end)
    # 100 spiral particles, and a core of 100 (the C's int length), not 100 / 0.75
    assert len(cl_particles.particles.active) == 200
