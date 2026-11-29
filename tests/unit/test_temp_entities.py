"""The client's temporary entities: parsing them, explosions, beams and their angles."""

import numpy as np
import pytest

# imported the way the game imports the client (through the platform layer)
import backends.unix.system  # noqa: F401
from client import cl_main, cl_tempentities
from common import movemsg, netchan
from common.header import common as common_h
from common.header import shared
from common.sizebuf import SizeBuffer

TE = shared.temp_event_t
ExplosionType = cl_tempentities.ExplosionType


def test_every_temp_entity_but_the_unused_ones_has_a_handler():
    unused = {TE.TE_RAILTRAIL2.value, TE.TE_FLAME.value}
    assert set(cl_tempentities.TEMP_ENTITIES) == {kind.value for kind in TE} - unused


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
    pitch, yaw = cl_tempentities.pitch_yaw(np.array(direction, dtype=np.float32))
    assert (pitch, yaw) == pytest.approx(expected)


def test_impact_angles_face_out_of_the_wall():
    assert cl_tempentities.impact_angles(np.array([0, 0, 1.0])) == pytest.approx((0, 0))
    assert cl_tempentities.impact_angles(np.array([0, -1.0, 0])) == pytest.approx((90, 270))
    assert cl_tempentities.impact_angles(np.array([-1.0, 0, 0])) == pytest.approx((90, 180))


def test_beam_segments():
    assert cl_tempentities.beam_segments(100.0, 30.0) == (4, pytest.approx(70 / 3))
    assert cl_tempentities.beam_segments(10.0, 30.0) == (1, 0.0)  # one model, no step


def test_alloc_explosion_takes_a_free_one_then_the_oldest(monkeypatch):
    monkeypatch.setattr(cl_main.cl, "time", 5000)
    tents = cl_tempentities.TempEntities()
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
    movemsg.MSG_BeginReading(buf)
    return buf


def test_parse_reads_a_puff(monkeypatch):
    puffs = []
    effect = lambda *args: puffs.append(args)  # noqa: E731
    monkeypatch.setitem(cl_tempentities.PUFFS, TE.TE_BLOOD.value,
                        (effect, 0xE8, 60, None))
    monkeypatch.setattr(netchan, "net_message", message(
        (movemsg.MSG_WriteByte, TE.TE_BLOOD.value),
        (movemsg.MSG_WritePos, np.array([8, -16, 32.5], dtype=np.float32)),
        (movemsg.MSG_WriteDir, np.array([0, 0, 1], dtype=np.float32)),
    ))
    cl_tempentities.TempEntities().parse()
    pos, direction, color, count = puffs[0]
    assert pos.tolist() == [8, -16, 32.5] and direction.tolist() == [0, 0, 1]
    assert (color, count) == (0xE8, 60)
    assert netchan.net_message.readcount == netchan.net_message.cursize


def test_parse_lightning_replaces_the_beam_between_the_same_entities(monkeypatch):
    monkeypatch.setattr(cl_main.cl, "time", 1000)
    monkeypatch.setattr(cl_tempentities.sound_c, "S_StartSound", lambda *args: None)
    tents = cl_tempentities.TempEntities()
    tents.models["lightning"] = model = object()

    def lightning(src, dest, x):
        return message(
            (movemsg.MSG_WriteByte, TE.TE_LIGHTNING.value),
            (movemsg.MSG_WriteShort, src), (movemsg.MSG_WriteShort, dest),
            (movemsg.MSG_WritePos, np.zeros(3, dtype=np.float32)),
            (movemsg.MSG_WritePos, np.array([x, 0, 0], dtype=np.float32)))

    for src, dest, x in ((1, 2, 64), (1, 3, 128), (1, 2, 256)):
        monkeypatch.setattr(netchan, "net_message", lightning(src, dest, x))
        tents.parse()
    used = [b for b in tents.beams if b.model is model]
    assert [(b.entity, b.dest_entity, b.end[0]) for b in used] == [(1, 2, 256), (1, 3, 128)]
    assert used[0].endtime == 1200


def test_steam_without_a_free_slot_still_reads_its_message(monkeypatch):
    monkeypatch.setattr(cl_main.cl, "time", 0)
    tents = cl_tempentities.TempEntities()
    for s in tents.sustains:
        s.id = 1
    monkeypatch.setattr(netchan, "net_message", message(
        (movemsg.MSG_WriteByte, TE.TE_STEAM.value), (movemsg.MSG_WriteShort, 7),
        (movemsg.MSG_WriteByte, 10), (movemsg.MSG_WritePos, np.zeros(3, dtype=np.float32)),
        (movemsg.MSG_WriteDir, np.array([0, 0, 1], dtype=np.float32)),
        (movemsg.MSG_WriteByte, 0xE0), (movemsg.MSG_WriteShort, 50),
        (movemsg.MSG_WriteLong, 1000)))
    tents.parse()
    assert netchan.net_message.readcount == netchan.net_message.cursize
    assert all(s.id == 1 for s in tents.sustains)


def test_explosions_fade_and_are_freed(monkeypatch):
    added = []
    scene = cl_tempentities.cl_view.scene
    monkeypatch.setattr(scene, "add_entity", lambda ent: added.append(ent.frame))
    monkeypatch.setattr(scene, "add_light", lambda *args: None)
    monkeypatch.setattr(cl_main.cl, "lerpfrac", 0.0)
    tents = cl_tempentities.TempEntities()
    ex = tents.alloc_explosion()
    ex.type, ex.frames, ex.start = ExplosionType.MISC, 4, 0
    for time in (50, 150, 250, 350):
        monkeypatch.setattr(cl_main.cl, "time", time)
        tents._add_explosions()
    assert added == [1, 2, 3] and ex.type == ExplosionType.FREE
