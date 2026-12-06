"""Exercise the installed object API without hardware, a window or game data."""

import os
import subprocess
import sys
import textwrap

import pytest


@pytest.mark.parametrize("scenario", [
    """
    # Restart must recreate usable effects as well as playback resources.
    for attempt in range(2):
        backend = OpenALBackend.start(engine.client.sound)
        assert backend is not None
        context, device = backend.context, backend.device
        assert isinstance(backend.stream_source, al.Source)
        assert context.distance_model == al.DistanceModel.LINEAR_CLAMPED
        assert context.doppler_factor == 2.0
        assert backend.num_channels == 31
        assert isinstance(backend.audio, al.AudioEngine)
        backend.raw_samples(100, 22050, 2, 1, bytes(200), 0.5)
        buffer = next(iter(backend.buffers))
        assert buffer.size == 200
        assert backend.active_buffers == 1
        backend._stream_update()
        assert backend.stream_source.gain == 0.5
        backend.unqueue_raw_samples()
        assert buffer.closed
        assert backend.active_buffers == 0
        asset = backend.audio.sound_from_pcm(bytes(200), format=al.AudioFormat.MONO16,
                                             sample_rate=22050)
        voice = backend.audio.play(asset, looping=True)
        backend._update_underwater_cvars()
        backend.underwater()
        assert voice.source.direct_filter is backend.underwater_filter
        backend.overwater()
        assert voice.source.direct_filter is None
        backend.set_reverb(3)
        assert abs(backend.reverb_effect.parameters['decay_time'] - 1.49) < 0.001
        backend.shutdown()
        backend.shutdown()
        assert device.closed and context.closed
    """,
    """
    backend = OpenALBackend.start(engine.client.sound)
    try:
        sfx = Sfx()
        sfx.name = 'generated'
        info = WavInfo()
        info.samples, info.width, info.channels, info.rate = 100, 2, 1, 22050
        info.loop_start = -1
        cache = backend.upload_sfx(sfx, info, bytes(200), 255, 0, 0, 0, 0)
        assert cache.size == 200 and cache.length == 4
        assert isinstance(cache.sound, al.Sound)
        ch = Channel()
        engine.client.sound.channels = [ch]
        engine.client.sound.num_channels = 1
        ch.sfx, ch.entity = sfx, -1
        backend.start_channel(ch, 0.5, 0.8)
        voice, source = ch.voice, ch.voice.source
        assert voice.sound is cache.sound
        assert source.relative and source.gain == pytest.approx(0.4)
        assert source.position == (0.0, 0.0, 0.0)
        assert source.max_distance == 8192
        backend.stop_channel(ch)
        assert voice.closed and source.closed and ch.sfx is None
        # New voices must inherit underwater filtering before playback starts.
        engine.client.sound.underwater = True
        backend._update_underwater_cvars()
        ch.sfx, ch.entity = sfx, -1
        backend.start_channel(ch, 0.5, 0.8)
        assert ch.voice.source.direct_filter is backend.underwater_filter
        backend.stop_channel(ch)
        backend.delete_sfx(sfx)
        assert cache.sound.closed and backend.active_buffers == 0
    finally:
        backend.shutdown()
    """,
    """
    import numpy as np
    backend = OpenALBackend.start(engine.client.sound)
    try:
        ch = Channel()
        asset = backend.audio.sound_from_pcm(bytes(200), format=al.AudioFormat.MONO16,
                                             sample_rate=22050)
        ch.voice = backend.audio.play(asset, looping=True)
        ch.entity, ch.dist_mult = 2, 0.001
        origin, velocity = (100, 200, 300), (1, 2, 3)
        with patch.object(engine.client.sound, 'entity_sound_origin',
                          return_value=np.array(origin, dtype=np.float32)), \
             patch.object(engine.client.frame_entities, 'entity_sound_velocity',
                          side_effect=lambda ent: np.array(velocity, dtype=np.float32)):
            backend._spatialize(ch)
            assert ch.voice.source.position == (-200, 300, -100)
            assert ch.voice.source.velocity == pytest.approx((-0.063, 0.0945, -0.0315))
            assert ch.voice.source.get_send(0)[0] is backend.reverb_slot
            engine.client.sound.cvars.occlusion_strength.value = 0.5
            with patch.object(backend.engine.collision, 'box_trace',
                       return_value=SimpleNamespace(fraction=0.5)):
                backend._spatialize(ch)
            assert ch.voice.source.direct_filter is backend.occlusion_filter
            assert ch.voice.source.get_send(0) is None
    finally:
        backend.shutdown()
    """,
    """
    # When a stream drains, only the samples queued since the last update survive.
    backend = OpenALBackend.start(engine.client.sound)
    try:
        backend.raw_samples(100, 22050, 2, 1, bytes(200), 1.0)
        old = next(iter(backend.buffers))
        backend._stream_update()
        backend.stream_source.stop()
        backend.raw_samples(100, 22050, 2, 1, bytes(200), 1.0)
        backend._stream_update()
        assert old.closed
        assert backend.active_buffers == 1
        assert backend.stream_source.buffers_queued == 1
    finally:
        backend.shutdown()
    """,
    """
    with patch.object(al.Device, 'open', side_effect=al.ALCError(0xA005)):
        assert OpenALBackend.start(engine.client.sound) is None
    """,
    """
    device = al.Device.open()
    with patch.object(al.Device, 'open', return_value=device), \\
         patch.object(al.Device, 'create_context', side_effect=al.ALCError(0xA005)):
        assert OpenALBackend.start(engine.client.sound) is None
    assert device.closed
    """,
    """
    device = al.Device.open()
    context = device.create_context()
    with patch.object(al.Device, 'open', return_value=device), \\
         patch.object(al.Device, 'create_context', return_value=context), \\
         patch.object(al.Context, 'make_current', side_effect=al.ALCError(0xA005)):
        assert OpenALBackend.start(engine.client.sound) is None
    assert context.closed and device.closed
    """,
    """
    original = al.Device.supports
    def supports(device, extension):
        return extension != 'ALC_EXT_EFX' and original(device, extension)
    with patch.object(al.Device, 'supports', supports):
        backend = OpenALBackend.start(engine.client.sound)
        assert backend is not None
        assert backend.reverb_slot is None and backend.underwater_filter is None
        ch = Channel()
        asset = backend.audio.sound_from_pcm(bytes(200), format=al.AudioFormat.MONO16,
                                             sample_rate=22050)
        ch.voice = backend.audio.play(asset, looping=True)
        ch.entity, ch.dist_mult = 2, 0.001
        engine.client.sound.cvars.doppler.value = 0
        with patch.object(engine.client.sound, 'entity_sound_origin',
                          return_value=np.zeros(3, dtype=np.float32)):
            backend._spatialize(ch)
        backend.underwater()
        backend.overwater()
        backend.shutdown()
    """,
    """
    # An exhausted source pool must fail cleanly, including its stream source.
    device = al.Device.open()
    with patch.object(al.Device, 'open', return_value=device), \\
         patch.object(al.Context, 'create_source', side_effect=al.ALLError(0xA005)):
        assert OpenALBackend.start(engine.client.sound) is None
    assert device.closed
    """,
    """
    backend = OpenALBackend.start(engine.client.sound)
    try:
        with patch.object(al.Device, 'get_parameter', return_value=0), \\
             patch.object(engine.cvars, 'value', return_value=1), \\
             patch.object(engine.commands, 'add_text') as commands:
            assert not backend._recover_lost_device()
            assert not backend._recover_lost_device()
            assert not backend._recover_lost_device()
            commands.assert_called_once_with('snd_restart\\n')
    finally:
        backend.shutdown()
    """,
    """
    backend = OpenALBackend.start(engine.client.sound)
    try:
        asset = backend.audio.sound_from_pcm(bytes(200), format=al.AudioFormat.MONO16,
                                             sample_rate=22050)
        ch = Channel()
        ch.sfx = SimpleNamespace(name='generated')
        ch.voice = backend.audio.play(asset, looping=True)
        source = ch.voice.source
        source.stop()
        engine.client.sound.channels, engine.client.sound.num_channels = [ch], 1
        engine.client.sound.pending_plays = []
        engine.client.sound.cvars.doppler.value = 0
        with (
            patch.object(backend, '_add_loop_sounds'),
            patch.object(engine.client.music, 'stream'),
        ):
            backend.update()
        assert source.closed and ch.sfx is None
        assert backend.frame_count == 1
    finally:
        backend.shutdown()
    """,
    """
    import io
    import numpy as np
    import soundfile
    from quake2.client.sound.vorbis import VorbisStream

    encoded = io.BytesIO()
    samples = np.sin(np.arange(4096) * 0.1).astype(np.float32) * 0.25
    soundfile.write(encoded, samples, 22050, format='OGG', subtype='VORBIS')
    data = encoded.getvalue()
    # Decode while OpenAL owns the current context, then clean up normally.
    for attempt in range(2):
        backend = OpenALBackend.start(engine.client.sound)
        assert backend is not None
        decoder = None
        try:
            decoder = VorbisStream.from_bytes(data)
            buffer = np.zeros(1024, dtype=np.int16)
            while True:
                count = decoder.read(buffer)
                if not count:
                    break
                backend.raw_samples(count, decoder.sample_rate, 2, decoder.channels,
                                    buffer[:count].tobytes(), 0.5)
            assert backend.active_buffers > 0
            backend._stream_update()
            assert backend.stream_source.state == al.SourceState.PLAYING
            # A test or interrupt must unwind before native resources close.
            raise SystemExit(0)
        except SystemExit as finished:
            assert finished.code == 0
        finally:
            if decoder is not None:
                decoder.close()
            backend.shutdown()
        assert decoder.handle.closed
        assert backend.context.closed and backend.device.closed
    """,
], ids=[
    "restart-and-effects", "channel-and-buffer", "spatial-audio", "stream-underrun",
    "device-failure", "context-failure", "activation-failure", "without-efx",
    "source-exhaustion", "device-recovery", "finished-voice", "soundfile-stream-cleanup",
])
def test_current_openal_binding(scenario: str) -> None:
    # Library selection stays fixed after import. Isolate it from other tests.
    preamble = """
from types import SimpleNamespace
from unittest.mock import patch
import pytest
import openal_py as al
import quake2.platform.system
from quake2.client import main
from quake2.client.sound import sound
import numpy as np
from quake2.client.sound.openal import OpenALBackend
from quake2.client.sound.sfx import Channel, Sfx, WavInfo
from tests.unit.shared_engine import engine
engine.client.sound.cvars = SimpleNamespace(**{
    name: SimpleNamespace(value=value, modified=True) for name, value in {
        'doppler': 1, 'underwater': 1, 'underwater_gain_hf': 0.25, 'reverb_preset': 0,
        'show': 0, 'occlusion_strength': 0, 'volume': 1, 'ambient': 1,
    }.items()})
engine.client.sound.channels = []
engine.client.sound.num_channels = 0
"""
    result = subprocess.run(
        [sys.executable, "-c", preamble + textwrap.dedent(scenario)],
        env={**os.environ, "ALSOFT_DRIVERS": "null"},
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
