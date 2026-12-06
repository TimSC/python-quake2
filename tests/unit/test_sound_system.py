"""The sound system's logic, with a stand-in backend: the queue of started
sounds, the channels, registration and the samples' statistics."""

from types import SimpleNamespace

import numpy as np
import pytest

import quake2.platform.system  # noqa: F401  (the engine imports it first)
from tests.unit.shared_engine import engine
from quake2.client.sound import sound
from quake2.client.sound.sfx import SfxCache, WavInfo
from quake2.shared.limits import CS_PLAYERSKINS


class Backend:
    """Records what the sound system asks of it."""

    num_channels = 4

    def __init__(self) -> None:
        self.started: list[tuple[str, float, float]] = []
        self.stopped: list[str] = []

    def upload_sfx(self, sfx, info, data, volume, begin, end, attack, fade):
        sfx.cache = SfxCache(length=100, width=info.width)
        return sfx.cache

    def playsound_start(self, time_offset, volume, painted):
        return int(painted + time_offset * 1000), volume

    def start_channel(self, ch, volume, master):
        self.started.append((ch.sfx.name, volume, master))

    def stop_channel(self, ch):
        self.stopped.append(ch.sfx.name)

    def stop_all_channels(self):
        pass


def cvar(value):
    return SimpleNamespace(value=value, string=str(value))


@pytest.fixture
def system(monkeypatch):
    # a client with a few entities
    client = SimpleNamespace(entities=[SimpleNamespace(current=SimpleNamespace(modelindex=0),
                                                       lerp_origin=np.zeros(3, np.float32))
                                       for _ in range(8)],
                             max_clients=lambda: 1, engine=engine,
                             level=SimpleNamespace(player_number=0, model_clip=[None] * 4))
    system = sound.SoundSystem(client)
    system.backend = Backend()
    system.num_channels = Backend.num_channels
    system.active = True
    system.cvars = SimpleNamespace(volume=cvar(0.7), show=cvar(0), ambient=cvar(1),
                                   ps_sorting=cvar(1))
    system._game = cvar("")
    system.stop_all_sounds()
    wav = bytes(44) + bytes([128] * 200)
    monkeypatch.setattr(engine.filesystem, "load_file",
                        lambda name: (len(wav), bytearray(wav)) if name.endswith(".wav")
                        else (-1, None))
    monkeypatch.setattr(sound.music, "load_as_wav", lambda fs, name: (None, None))
    monkeypatch.setattr(sound, "read_wav_info",
                        lambda name, data, size: WavInfo(rate=11025, width=1, channels=1,
                                                         loop_start=-1, samples=200,
                                                         data_offset=44))
    return system


def test_nothing_without_a_backend():
    system = sound.SoundSystem(SimpleNamespace(engine=engine))
    assert system.register("misc/talk.wav") is None
    system.start_local_sound("misc/talk.wav")  # nothing to do, no error


def test_register_and_load(system):
    sfx = system.register("misc/talk.wav")
    assert sfx.name == "misc/talk.wav" and sfx.cache.length == 100
    assert system.register("misc/talk.wav") is sfx
    system.begin_registration()
    later = system.register("misc/other.wav")
    assert later.cache is None  # loaded at the end of the registration
    system.end_registration()
    assert later.cache is not None


def test_started_sounds_wait_for_their_time(system):
    sfx = system.register("misc/talk.wav")
    system.start_sound(None, 1, 1, sfx, 1.0, 1.0, 0.05)
    system.start_sound(None, 2, 1, sfx, 0.5, 1.0, 0.0)
    assert [ps.begin for ps in system.pending_plays] == [0, 50]  # sorted by start time
    system.issue(system.pending_plays[0])
    assert system.backend.started == [("misc/talk.wav", 0.5, 0.7)]
    assert [ps.begin for ps in system.pending_plays] == [50]
    channel = next(ch for ch in system.channels if ch.sfx)
    assert (channel.entity, channel.end, channel.dist_mult) == (2, 100, 0.0005)


def test_unsorted_sounds_go_before_the_last(system):
    system.cvars.ps_sorting = cvar(0)
    sfx = system.register("misc/talk.wav")
    for offset in (0.03, 0.01, 0.02):
        system.start_sound(None, 1, 0, sfx, 1.0, 1.0, offset)
    assert [ps.begin for ps in system.pending_plays] == [10, 20, 30]


def test_an_entity_channel_replaces_its_sound(system):
    sfx = system.register("misc/talk.wav")
    first = system.pick_channel(3, 2)
    first.sfx, first.entity, first.entity_channel, first.end = sfx, 3, 2, 500
    again = system.pick_channel(3, 2)
    assert again is first and first.sfx is None
    assert system.backend.stopped == ["misc/talk.wav"]


def test_monsters_dont_override_the_player(system):
    sfx = system.register("misc/talk.wav")
    for ch in system.channels[:system.num_channels]:
        ch.sfx, ch.entity, ch.end = sfx, 1, 0  # all the player's
    assert system.pick_channel(5, 1) is None
    assert system.pick_channel(1, 1) is not None


def test_stop_all_sounds(system):
    sfx = system.register("misc/talk.wav")
    system.start_sound(None, 1, 0, sfx, 1.0, 1.0, 0.1)
    system.stop_all_sounds()
    assert not system.pending_plays and len(system.free_plays) == sound.MAX_PLAYSOUNDS


def test_a_player_sound_falls_back_to_male(system, monkeypatch):
    monkeypatch.setattr(engine.filesystem, "file_exists", lambda name: False)
    monkeypatch.setattr(system.client.level, "configstrings",
                        {CS_PLAYERSKINS: "bob\\female/athena"}, raising=False)
    sfx = system._register_sexed(1, "*jump1.wav")
    assert (sfx.name, sfx.true_name) == ("#players/female/jump1.wav",
                                         "player/male/jump1.wav")


def test_silence():
    info = WavInfo(rate=11025, width=2, channels=1, samples=1000)
    assert sound.is_short_silence(info, np.zeros(1000, "<i2").tobytes())
    assert not sound.is_short_silence(info, np.full(1000, 50, "<i2").tobytes())
    assert sound.is_silenced_muzzle_flash(info, bytes(2000), "sound/weapons/blastf1a.wav")
    assert not sound.is_silenced_muzzle_flash(info, bytes(2000), "sound/weapons/other.wav")


def test_statistics_of_a_swell():
    # quiet, a loud middle, quiet again
    samples = np.array([0] * 10 + [10000] * 20 + [0] * 10, "<i2")
    data = samples.tobytes()
    volume = sound.sound_volume(data, len(samples), 2)
    assert volume == pytest.approx(np.sqrt(20 * 10000 ** 2 / 40), rel=1e-6)
    begin, end, attack, fade = sound.sound_statistics(data, len(samples), 2, 1, volume)
    # Yamagi's do-while loops step one past the sample that stops them
    assert (begin, end, attack, fade) == (11, 11, 1, 1)
