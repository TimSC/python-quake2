"""The client's particle pool, light styles and dynamic lights."""

import numpy as np

# imported the way the game imports the client (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.client import lights as cl_lights, particles, scene, view
from quake2.client import main
from tests.unit.shared_engine import engine


def capture(monkeypatch, name):
    calls = []
    monkeypatch.setattr(engine.client.scene, name, lambda *args: calls.append(args))
    return calls


def fresh_scene(monkeypatch):
    """An empty scene in the client's place, to see what reaches the view."""
    shown = view.Scene()
    monkeypatch.setattr(engine.client, "scene", shown)
    return shown


def shown_particles(shown):
    return shown.particles[:shown.num_particles]


def test_particle_pool_runs_out_and_is_freed_when_faded(monkeypatch):
    shown = fresh_scene(monkeypatch)
    system = particles.ParticleSystem(engine.client, count=3)
    made = [system.new() for _ in range(3)]
    assert system.full() and system.new() is None
    for i, p in enumerate(made):
        p.time, p.alpha, p.alphavel, p.color = 0, 1.0, -1.0 / (i + 1), i
    system.add_to_view(1500)  # the first has faded out
    # newest first, as the C's list
    assert [p.color for p in shown_particles(shown)] == [2, 1]
    assert system.active == made[1:] and system.free == [made[0]]
    assert system.new() is made[0]


def test_particle_moves_with_its_velocity_and_acceleration(monkeypatch):
    shown = fresh_scene(monkeypatch)
    system = particles.ParticleSystem(engine.client, count=1)
    p = system.new()
    p.time, p.alpha, p.alphavel = 1000, 2.0, -0.5
    p.org[:] = (1, 2, 3)
    p.vel[:] = (10, 0, 0)
    p.accel[:] = (0, 0, -40)
    system.add_to_view(3000)  # two seconds on
    (particle,) = shown_particles(shown)
    assert particle.origin.tolist() == [21, 2, -157]
    assert particle.alpha == 1.0  # clamped
    assert particle.glow == scene.ParticleGlow.NORMAL


def test_q2rtx_glows_are_set_by_the_effects_and_reset_on_reuse(monkeypatch):
    system = particles.ParticleSystem(engine.client, count=1)
    monkeypatch.setattr(engine.client, "particles", system)
    engine.client.effects.explosion_particles(np.zeros(3, dtype=np.float32))
    assert system.active[0].glow == scene.ParticleGlow.EMISSIVE
    system.clear()
    system.particle_effect(np.zeros(3, dtype=np.float32), np.zeros(3, dtype=np.float32), 0, 1)
    assert system.active[0].glow == scene.ParticleGlow.DIM
    system.clear()
    system.particle_effect2(np.zeros(3, dtype=np.float32), np.zeros(3, dtype=np.float32), 0, 1)
    assert system.active[0].glow == scene.ParticleGlow.NORMAL


def test_instant_particle_is_drawn_once(monkeypatch):
    shown = fresh_scene(monkeypatch)
    system = particles.ParticleSystem(engine.client, count=1)
    p = system.new()
    p.alpha, p.alphavel = 1.0, particles.INSTANT
    system.add_to_view(0)
    assert len(shown_particles(shown)) == 1
    shown.clear()
    system.add_to_view(10)
    assert not shown_particles(shown) and system.free == [p]


def test_a_full_view_drops_the_particles_past_it():
    shown = view.Scene()
    shown.num_particles = scene.MAX_PARTICLES - 1
    origins = np.array([[1, 2, 3], [4, 5, 6]], dtype=np.float32)
    shown.add_particles(origins, [7, 8], [0.5, 0.25], [scene.ParticleGlow.DIM] * 2)
    assert shown.num_particles == scene.MAX_PARTICLES
    last = shown.particles[-1]
    assert (last.origin.tolist(), last.color, last.alpha) == ([1, 2, 3], 7, 0.5)


def test_clear_frees_every_particle_in_order():
    system = particles.ParticleSystem(engine.client, count=4)
    for _ in range(4):
        system.new()
    system.clear()
    assert system.active == [] and system.new() is system.pool[0]


def test_light_style_brightness():
    assert cl_lights.style_brightness("amz").tolist() == [0.0, 1.0, np.float32(25 / 12)]


def test_light_styles_step_ten_times_a_second():
    styles = cl_lights.LightStyles(engine.client)
    styles.clear()
    styles.set(0, "am")
    styles.run(0)
    assert styles.styles[0].value == 0.0 and styles.styles[1].value == 1.0
    styles.run(150)
    assert styles.styles[0].value == 1.0
    styles.set(0, "a")
    styles.run(199)  # the same tick: unchanged
    assert styles.styles[0].value == 1.0


def test_dynamic_light_alloc_prefers_its_key_then_an_expired_light():
    lights = cl_lights.DynamicLights(engine.client, count=3)
    first = lights.alloc(5, time=0)
    first.die = 100
    assert lights.alloc(5, time=50) is first
    second = lights.alloc(6, time=50)
    assert second is not first and second.key == 6
    for light in lights.lights:
        light.die = 1000
    assert lights.alloc(7, time=50) is lights.lights[0]  # none free: the first


def test_dynamic_lights_decay_and_go_out(monkeypatch):
    added = capture(monkeypatch, "add_light")
    lights = cl_lights.DynamicLights(engine.client, count=2)
    light = lights.alloc(1, time=0)
    light.radius, light.decay, light.die = 100.0, 200.0, 1000
    lights.run(time=500, frametime=0.1)
    assert light.radius == 80.0
    lights.run(time=500, frametime=1.0)
    assert light.radius == 0
    light.radius = 50.0
    lights.run(time=1033, frametime=0.0)  # kept 32 ms past its time
    assert light.radius == 0
    lights.add_to_view()
    assert added == []
