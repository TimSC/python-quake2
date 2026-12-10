"""The client's temporary entities: parsing them, explosions, beams and their angles."""

import numpy as np
import pytest

# imported the way the game imports the client (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.client import main, temp_entities
from tests.unit.shared_engine import engine
from quake2.shared.effects import TempEvent
from quake2.engine.messages import SizeBuffer

ExplosionType = temp_entities.ExplosionType


def test_every_temp_entity_but_the_unused_ones_has_a_handler():
    unused = {TempEvent.RAILTRAIL2, TempEvent.FLAME}
    assert set(temp_entities.TEMP_ENTITIES) == {kind.value for kind in TempEvent} - unused


@pytest.mark.parametrize(("direction", "expected"), [
    ((0, 0, 1), (90, 0)),
    ((0, 0, -1), (270, 0)),
    ((1, 0, 0), (0, 0)),
    ((0, 1, 0), (0, 90)),
    ((0, -1, 0), (0, 270)),
    ((-1, -1, 0), (0, 225)),
    ((1, 0, 1), (315, 0)),  # up is a negative pitch, wrapped
])
def test_pitch_yaw(direction, expected):
    pitch, yaw = temp_entities.pitch_yaw(np.array(direction, dtype=np.float32))
    assert (pitch, yaw) == pytest.approx(expected)


def test_impact_angles_face_out_of_the_wall():
    assert temp_entities.impact_angles(np.array([0, 0, 1.0])) == pytest.approx((0, 0))
    assert temp_entities.impact_angles(np.array([0, -1.0, 0])) == pytest.approx((90, 270))
    assert temp_entities.impact_angles(np.array([-1.0, 0, 0])) == pytest.approx((90, 180))


def test_beam_segments():
    assert temp_entities.beam_segments(100.0, 30.0) == (4, pytest.approx(70 / 3))
    assert temp_entities.beam_segments(10.0, 30.0) == (1, 0.0)  # one model, no step


def test_alloc_explosion_takes_a_free_one_then_the_oldest(monkeypatch):
    monkeypatch.setattr(engine.client.level, "time", 5000)
    tents = temp_entities.TempEntities(engine.client)
    for i, ex in enumerate(tents.explosions):
        ex.type = ExplosionType.MISC
        ex.start = 1000 + i
    tents.explosions[7].start = 10
    ex = tents.alloc_explosion()
    assert ex is tents.explosions[7] and ex.type == ExplosionType.FREE and ex.start == 0
    tents.explosions[3].type = ExplosionType.FREE
    assert tents.alloc_explosion() is tents.explosions[3]


def message(*writes) -> SizeBuffer:
    buf = SizeBuffer()
    buf.init(1024)
    for write, value in writes:
        write(buf, value)
    buf.begin_reading()
    return buf


def test_parse_reads_a_puff(monkeypatch):
    puffs = []
    effect = lambda *args: puffs.append(args)  # noqa: E731
    monkeypatch.setitem(temp_entities.PUFFS, TempEvent.BLOOD,
                        (effect, 0xE8, 60, None))
    monkeypatch.setattr(engine, "net_message", message(
        (SizeBuffer.write_byte, TempEvent.BLOOD),
        (SizeBuffer.write_pos, np.array([8, -16, 32.5], dtype=np.float32)),
        (SizeBuffer.write_dir, np.array([0, 0, 1], dtype=np.float32)),
    ))
    temp_entities.TempEntities(engine.client).parse()
    _particles, pos, direction, color, count = puffs[0]
    assert pos.tolist() == [8, -16, 32.5] and direction.tolist() == [0, 0, 1]
    assert (color, count) == (0xE8, 60)
    assert engine.net_message.readcount == engine.net_message.cursize


def test_parse_lightning_replaces_the_beam_between_the_same_entities(monkeypatch):
    monkeypatch.setattr(engine.client.level, "time", 1000)
    monkeypatch.setattr(engine.client.sound, "start_sound", lambda *args: None)
    tents = temp_entities.TempEntities(engine.client)
    tents.models["lightning"] = model = object()

    def lightning(src, dest, x):
        return message(
            (SizeBuffer.write_byte, TempEvent.LIGHTNING),
            (SizeBuffer.write_short, src), (SizeBuffer.write_short, dest),
            (SizeBuffer.write_pos, np.zeros(3, dtype=np.float32)),
            (SizeBuffer.write_pos, np.array([x, 0, 0], dtype=np.float32)))

    for src, dest, x in ((1, 2, 64), (1, 3, 128), (1, 2, 256)):
        monkeypatch.setattr(engine, "net_message", lightning(src, dest, x))
        tents.parse()
    used = [b for b in tents.beams if b.model is model]
    assert [(b.entity, b.dest_entity, b.end[0]) for b in used] == [(1, 2, 256), (1, 3, 128)]
    assert used[0].endtime == 1200


def test_steam_without_a_free_slot_still_reads_its_message(monkeypatch):
    monkeypatch.setattr(engine.client.level, "time", 0)
    tents = temp_entities.TempEntities(engine.client)
    for s in tents.sustains:
        s.id = 1
    monkeypatch.setattr(engine, "net_message", message(
        (SizeBuffer.write_byte, TempEvent.STEAM), (SizeBuffer.write_short, 7),
        (SizeBuffer.write_byte, 10), (SizeBuffer.write_pos, np.zeros(3, dtype=np.float32)),
        (SizeBuffer.write_dir, np.array([0, 0, 1], dtype=np.float32)),
        (SizeBuffer.write_byte, 0xE0), (SizeBuffer.write_short, 50),
        (SizeBuffer.write_long, 1000)))
    tents.parse()
    assert engine.net_message.readcount == engine.net_message.cursize
    assert all(s.id == 1 for s in tents.sustains)


def test_explosions_fade_and_are_freed(monkeypatch):
    added = []
    scene = engine.client.scene
    monkeypatch.setattr(scene, "add_entity", lambda ent: added.append(ent.frame))
    monkeypatch.setattr(scene, "add_light", lambda *args: None)
    monkeypatch.setattr(engine.client.level, "lerpfrac", 0.0)
    tents = temp_entities.TempEntities(engine.client)
    ex = tents.alloc_explosion()
    ex.type, ex.frames, ex.start = ExplosionType.MISC, 4, 0
    for time in (50, 150, 250, 350):
        monkeypatch.setattr(engine.client.level, "time", time)
        tents._add_explosions()
    assert added == [1, 2, 3] and ex.type == ExplosionType.FREE


def _rocket(monkeypatch, tents) -> temp_entities.Explosion:
    monkeypatch.setattr(engine.client.level.frame, "server_time", 1000)
    monkeypatch.setattr(engine.client.sound, "start_sound", lambda *args: None)
    monkeypatch.setattr(engine.client.effects, "explosion_particles", lambda pos: None)
    monkeypatch.setattr(engine, "net_message", message(
        (SizeBuffer.write_byte, TempEvent.ROCKET_EXPLOSION),
        (SizeBuffer.write_pos, np.zeros(3, dtype=np.float32))))
    tents.parse()
    return next(ex for ex in tents.explosions if ex.type == ExplosionType.POLY)


def test_rocket_explosions_are_q2rtxs_sprites_when_there_are_any(monkeypatch):
    from types import SimpleNamespace

    from quake2.shared import rand

    tents = temp_entities.TempEntities(engine.client)
    tents.models["explo4"] = fireball = object()
    sprites = [SimpleNamespace(extra_data=SimpleNamespace(num_frames=60)) for _ in range(4)]
    tents.explosion_sprites = sprites
    tents.sprite_cvars = (SimpleNamespace(value=1.0), SimpleNamespace(value=20.0))

    before = rand.generator().index
    ex = _rocket(monkeypatch, tents)
    # the yaw picks the sprite: no random number of its own, only Yamagi's two
    # (the yaw and the frame set)
    assert (rand.generator().index - before) % rand.QSIZE == 2
    assert ex.ent.model is sprites[int(ex.ent.angles[1]) % 4]
    assert (ex.frames, ex.baseframe, ex.frametime) == (60, 0, 20)

    tents.sprite_cvars[0].value = 0.0
    tents.explosions[:] = [temp_entities.Explosion() for _ in tents.explosions]
    ex = _rocket(monkeypatch, tents)
    assert ex.ent.model is fireball and ex.frames == 15 and ex.frametime == 0


def test_explosion_sprites_step_at_their_frame_time_and_fade_smoothly(monkeypatch):
    frames = []
    scene = engine.client.scene
    monkeypatch.setattr(scene, "add_entity", lambda ent: frames.append((ent.frame, ent.alpha)))
    monkeypatch.setattr(scene, "add_light", lambda *args: None)
    monkeypatch.setattr(engine.client.level, "lerpfrac", 0.0)
    tents = temp_entities.TempEntities(engine.client)
    ex = tents.alloc_explosion()
    ex.type, ex.frames, ex.frametime, ex.start = ExplosionType.POLY, 60, 20, 0
    monkeypatch.setattr(engine.client.level, "time", 610)  # frame 30 of 60
    tents._add_explosions()
    assert frames == [(31, pytest.approx(0.5))]  # smoothstep(0.5)
    monkeypatch.setattr(engine.client.level, "time", 1180)  # the last frame
    tents._add_explosions()
    assert ex.type == ExplosionType.FREE


def test_path_traced_fireballs_are_lit_along_q2rtxs_curve(monkeypatch):
    from types import SimpleNamespace

    from quake2.client.vid import vid

    lights = []
    scene = engine.client.scene
    monkeypatch.setattr(scene, "add_entity", lambda ent: None)
    monkeypatch.setattr(scene, "add_light", lambda *args: lights.append(args))
    monkeypatch.setattr(engine.client.level, "lerpfrac", 0.0)
    monkeypatch.setattr(vid.video, "renderer", SimpleNamespace(path_traced=True))
    tents = temp_entities.TempEntities(engine.client)
    fireball = tents.alloc_explosion()
    fireball.type, fireball.frames, fireball.start, fireball.light = ExplosionType.POLY, 15, 0, 350
    flash = tents.alloc_explosion()
    flash.type, flash.frames, flash.start, flash.light = ExplosionType.MISC, 4, 0, 150
    # halfway through the fireball's life: the curve's middle step, 7 of 14
    monkeypatch.setattr(engine.client.level, "time", 700)
    tents._add_explosions()
    assert len(lights) == 1  # the other explosion gives no light then
    origin, intensity, red, green, blue, radius = lights[0]
    assert origin.tolist() == pytest.approx([0.0, 0.0, 40.43], abs=1e-3)
    assert intensity == 500.0
    assert (red, green, blue, radius) == pytest.approx((0.126563, 0.063281, 0.006328, 27.5))


@pytest.mark.parametrize("path_traced", [False, True])
def test_blaster_impacts_are_q2rtxs_when_path_traced(monkeypatch, path_traced):
    from types import SimpleNamespace

    from quake2.client.vid import vid

    lights = []
    scene = engine.client.scene
    monkeypatch.setattr(scene, "add_entity", lambda ent: None)
    monkeypatch.setattr(scene, "add_light", lambda *args: lights.append(args))
    monkeypatch.setattr(engine.client.level, "lerpfrac", 0.0)
    monkeypatch.setattr(engine.client.level.frame, "server_time", 1100)
    monkeypatch.setattr(engine.client.sound, "start_sound", lambda *args: None)
    monkeypatch.setattr(engine.client.effects, "blaster_particles", lambda *args: None)
    monkeypatch.setattr(vid.video, "renderer", SimpleNamespace(path_traced=path_traced))
    monkeypatch.setattr(engine, "net_message", message(
        (SizeBuffer.write_byte, TempEvent.BLASTER),
        (SizeBuffer.write_pos, np.zeros(3, dtype=np.float32)),
        (SizeBuffer.write_dir, np.array([0, 0, 1], dtype=np.float32))))
    tents = temp_entities.TempEntities(engine.client)
    tents.parse()
    ex = next(ex for ex in tents.explosions if ex.type == ExplosionType.BLASTER)
    # halfway through its three frames: the curve's middle step
    monkeypatch.setattr(engine.client.level, "time", 1150)
    tents._add_explosions()
    assert ex.ent.alpha == pytest.approx(0.5)
    origin, intensity, *rest = lights[0]
    if not path_traced:
        # Yamagi's: solid, with its yellow light fading with it
        assert ex.ent.flags == 0
        assert (intensity, *rest) == pytest.approx((75, 1, 1, 0))
        return
    assert ex.ent.flags == temp_entities.RF_FULLBRIGHT | temp_entities.RF_TRANSLUCENT
    assert origin.tolist() == pytest.approx([0.0, 0.0, 15.0])
    assert (intensity, *rest) == pytest.approx((500, 0.2, 0.15, 0.01, 15.0))
