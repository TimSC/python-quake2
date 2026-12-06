"""The client's temporary entities: parsing them, explosions, beams and their angles."""

import numpy as np
import pytest

# imported the way the game imports the client (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.client import main, temp_entities
from quake2.engine.engine import engine
from quake2.shared import shared
from quake2.engine.messages import SizeBuffer

ExplosionType = temp_entities.ExplosionType


def test_every_temp_entity_but_the_unused_ones_has_a_handler():
    unused = {shared.TempEvent.RAILTRAIL2, shared.TempEvent.FLAME}
    assert set(temp_entities.TEMP_ENTITIES) == {kind.value for kind in shared.TempEvent} - unused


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
    monkeypatch.setattr(main.client.level, "time", 5000)
    tents = temp_entities.TempEntities(main.client)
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
    monkeypatch.setitem(temp_entities.PUFFS, shared.TempEvent.BLOOD,
                        (effect, 0xE8, 60, None))
    monkeypatch.setattr(engine, "net_message", message(
        (SizeBuffer.write_byte, shared.TempEvent.BLOOD),
        (SizeBuffer.write_pos, np.array([8, -16, 32.5], dtype=np.float32)),
        (SizeBuffer.write_dir, np.array([0, 0, 1], dtype=np.float32)),
    ))
    temp_entities.TempEntities(main.client).parse()
    _particles, pos, direction, color, count = puffs[0]
    assert pos.tolist() == [8, -16, 32.5] and direction.tolist() == [0, 0, 1]
    assert (color, count) == (0xE8, 60)
    assert engine.net_message.readcount == engine.net_message.cursize


def test_parse_lightning_replaces_the_beam_between_the_same_entities(monkeypatch):
    monkeypatch.setattr(main.client.level, "time", 1000)
    monkeypatch.setattr(main.client.sound, "start_sound", lambda *args: None)
    tents = temp_entities.TempEntities(main.client)
    tents.models["lightning"] = model = object()

    def lightning(src, dest, x):
        return message(
            (SizeBuffer.write_byte, shared.TempEvent.LIGHTNING),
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
    monkeypatch.setattr(main.client.level, "time", 0)
    tents = temp_entities.TempEntities(main.client)
    for s in tents.sustains:
        s.id = 1
    monkeypatch.setattr(engine, "net_message", message(
        (SizeBuffer.write_byte, shared.TempEvent.STEAM), (SizeBuffer.write_short, 7),
        (SizeBuffer.write_byte, 10), (SizeBuffer.write_pos, np.zeros(3, dtype=np.float32)),
        (SizeBuffer.write_dir, np.array([0, 0, 1], dtype=np.float32)),
        (SizeBuffer.write_byte, 0xE0), (SizeBuffer.write_short, 50),
        (SizeBuffer.write_long, 1000)))
    tents.parse()
    assert engine.net_message.readcount == engine.net_message.cursize
    assert all(s.id == 1 for s in tents.sustains)


def test_explosions_fade_and_are_freed(monkeypatch):
    added = []
    scene = main.client.scene
    monkeypatch.setattr(scene, "add_entity", lambda ent: added.append(ent.frame))
    monkeypatch.setattr(scene, "add_light", lambda *args: None)
    monkeypatch.setattr(main.client.level, "lerpfrac", 0.0)
    tents = temp_entities.TempEntities(main.client)
    ex = tents.alloc_explosion()
    ex.type, ex.frames, ex.start = ExplosionType.MISC, 4, 0
    for time in (50, 150, 250, 350):
        monkeypatch.setattr(main.client.level, "time", time)
        tents._add_explosions()
    assert added == [1, 2, 3] and ex.type == ExplosionType.FREE
