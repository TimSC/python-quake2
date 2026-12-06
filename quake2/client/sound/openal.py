"""The OpenAL sound backend (Yamagi's openal.c).

Copyright (C) 1997-2005 Id Software, Inc., (C) 2010 skuller.net,
(C) 2005 Stuart Dalton; GPL version 2 or later (see the other files).

``OpenALBackend`` plays the sound system's channels through AudioEngine
voices, plus one source for streamed raw samples (music and cinematics),
moves the listener, and applies the EFX effects: the underwater low-pass
filter, distance occlusion and the reverb presets. AudioEngine owns static
sounds and voices; the backend owns the stream, effects and playback device.
"""

from collections.abc import Callable, Iterator, Sequence
from typing import TYPE_CHECKING, Any, Self

import numpy as np
import openal_py as al

from quake2.client import state
from quake2.client.sound import reverb_presets
from quake2.client.sound.sfx import MAX_CHANNELS, Channel, Sfx, SfxCache, WavInfo
from quake2.engine import printing
from quake2.shared import vectors
from quake2.shared.contents import MASK_DEADSOLID, MASK_PLAYERSOLID
from quake2.shared.game_api import CVAR_ARCHIVE

if TYPE_CHECKING:
    from quake2.client.sound.sound import SoundSystem

# avg US male height / q2PlayerHeight = 1.764 / 56.0 = 0.0315
# (see PutClientInServer()'s bounding box)
METERS_PER_UNIT = 0.0315

# Sounds start fading at this distance; looping sounds fade this fast
SOUND_FULLVOLUME = 1.0
SOUND_LOOPATTENUATE = 0.003

# EFX's limits of a low pass filter's high frequency gain
LOWPASS_MIN_GAIN_HF = 0.0
LOWPASS_MAX_GAIN_HF = 1.0

# The OpenAL implementation has to give at least this many sources.
MIN_CHANNELS = 16

# The reverb presets: s_reverb_preset is an index into this list.
REVERB_PRESETS = reverb_presets.PRESETS

# s_reverb_preset -2 picks one by the size of the space around the listener:
# (average distance to the walls below which it applies, preset)
AUTO_REVERB = [(100, 41), (200, 26), (330, 5), (450, 12), (650, 18), (float("inf"), 17)]
UNDERWATER_REVERB = 22

# Where apply_reverb() traces to from the listener: forward, back, left,
# right, up, down.
_REVERB_DIRECTIONS = np.array([
    [1000000, 0, 0], [-1000000, 0, 0], [0, 1000000, 0],
    [0, -1000000, 0], [0, 0, 1000000], [0, 0, -1000000],
], dtype=np.float32)

_ZERO = np.zeros((3,), dtype=np.float32)


def al_vector(v: Sequence[float] | np.ndarray) -> tuple[float, float, float]:
    """A Quake vector in OpenAL's coordinates."""
    return float(-v[1]), float(v[2]), float(-v[0])


def al_format(width: int, channels: int) -> al.AudioFormat:
    """The OpenAL buffer format for a sample width (bytes) and channel count."""
    return {
        (1, 1): al.AudioFormat.MONO8, (1, 2): al.AudioFormat.STEREO8,
        (2, 1): al.AudioFormat.MONO16, (2, 2): al.AudioFormat.STEREO16,
    }.get((width, channels), al.AudioFormat.MONO8)


class ChannelAudioEngine(al.AudioEngine):
    """Configure Quake's attenuation and effect routes before a voice starts."""

    configure_voice: Callable[[al.Voice], None] | None = None

    def _create_voice(self, sound: al.Sound, source: al.Source) -> al.Voice:
        voice = super()._create_voice(sound, source)
        if self.configure_voice is not None:
            self.configure_voice(voice)
        return voice


class OpenALBackend:
    """The sound backend on OpenAL (see client/sound/backend.py)."""

    name: str = "openal"

    def __init__(self, audio: ChannelAudioEngine, sound: "SoundSystem") -> None:
        self.engine = sound.engine
        self.audio: ChannelAudioEngine = audio
        self.sound = sound
        self.device: al.Device = audio.device
        self.context: al.Context = audio.context
        self.has_disconnect: bool = self.device.supports("ALC_EXT_disconnect")
        self.channel_count: int = 0
        self.stream_source: al.Source = self.context.create_source(
            relative=True, rolloff_factor=0.0)
        self.stream_playing: bool = False
        self.stream_queued: int = 0
        self.frame_count: int = 0
        self.underwater_filter: al.Filter | None = None
        self.occlusion_filter: al.Filter | None = None
        self.reverb_effect: al.Effect | None = None
        self.reverb_slot: al.AuxiliaryEffectSlot | None = None
        self.last_reverb: int = -1
        self.underwater_enabled: bool = False
        self.disconnect_frames: int = 0
        self.buffers: set[al.Buffer] = set()
        self.sounds: set[al.Sound] = set()

    @classmethod
    def start(cls, sound: "SoundSystem") -> Self | None:
        """Open the device and sources for the sound system; report failures
        through the console."""
        selected = sound.engine.cvars.get("al_device", "", CVAR_ARCHIVE)
        driver = sound.engine.cvars.get("al_driver", "libopenal.so.1", CVAR_ARCHIVE)
        assert selected is not None and driver is not None
        if ".." in driver.string or any(c in driver.string for c in ":/\\"):
            printing.printf(
                "al_driver must not contain '..', ':', '/' or '\\': "
                f"{driver.string}\n")
            return None

        printing.printf(f"OpenAL library: {al.library_path()}\n")
        device = None
        audio = None
        backend = None
        try:
            printing.printf("...opening OpenAL device: ")
            device = al.Device.open(selected.string or None)
            printing.printf("ok\n...creating OpenAL context: ")
            audio = ChannelAudioEngine(device=device, max_voices=MAX_CHANNELS - 1)
            context = audio.context
            printing.printf("ok\n...making context current: ")
            # The game owns the process's playback context on the frame thread.
            # SoundFile decodes music without creating another playback context.
            context.make_current()
            printing.printf("ok\n\n")
            if not context.supports("AL_EXT_LINEAR_DISTANCE"):
                printing.printf(
                    "ERROR: Required AL_EXT_LINEAR_DISTANCE extension is missing.\n")
                audio.close()
                device.close()
                return None

            backend = cls(audio, sound)
            # Probe the same minimum capacity as Yamagi, then let AudioEngine
            # allocate and reclaim voices as channels start and finish.
            probes: list[al.Source] = []
            try:
                while len(probes) < MAX_CHANNELS - 1:
                    try:
                        probes.append(context.create_source())
                    except al.ALLError:
                        break
                backend.channel_count = len(probes)
            finally:
                for source in probes:
                    source.close()
            if backend.channel_count < MIN_CHANNELS - 1:
                printing.printf(f"ERROR: Required at least {MIN_CHANNELS} sources, "
                                        f"but got {backend.channel_count + 1}.\n")
                backend.shutdown()
                return None

            backend._init_underwater_filter()
            backend._init_occlusion_filter()
            backend._init_reverb_effect()
            if sound.cvars.doppler.value:
                context.doppler_factor = 2.0  # exaggerated, realistic is barely noticeable
            context.distance_model = al.DistanceModel.LINEAR_CLAMPED
            backend._sound_info(False)
            printing.printf(f"Number of OpenAL sources: {backend.channel_count}\n\n")
            return backend
        except (al.OpenALError, al.LifecycleError) as error:
            printing.dprintf(f"failed: {error}\n")
            if backend is not None:
                backend.shutdown()
            else:
                if audio is not None:
                    audio.close()
                if device is not None:
                    device.close()
            printing.printf("ERROR: OpenAL failed to initialize.\n")
            return None

    @property
    def active_buffers(self) -> int:
        return len(self.buffers) + len(self.sounds)

    @property
    def num_channels(self) -> int:
        return self.channel_count

    def _make_lowpass(self, what: str) -> al.Filter | None:
        if not self.device.supports("ALC_EXT_EFX"):
            return None
        try:
            return self.context.create_filter(al.FilterType.LOWPASS, gain=1.0, gain_hf=1.0)
        except (al.ALLError, NotImplementedError):
            printing.printf(f"Couldn't generate {what}!\n")
            return None

    def _init_underwater_filter(self) -> None:
        self.underwater_filter = self._make_lowpass("an OpenAL filter")
        if self.underwater_filter is not None:
            self.sound.cvars.underwater.modified = True
            self.sound.cvars.underwater_gain_hf.modified = True

    def _init_occlusion_filter(self) -> None:
        self.occlusion_filter = self._make_lowpass("occlusion filter")

    def _init_reverb_effect(self) -> None:
        if not self.device.supports("ALC_EXT_EFX"):
            return
        try:
            self.reverb_effect = self.context.create_effect(al.EffectType.REVERB)
            self.reverb_slot = self.context.create_effect_slot(effect=self.reverb_effect)
            self.set_reverb(int(self.sound.cvars.reverb_preset.value))
        except (al.ALLError, NotImplementedError):
            printing.printf("Couldn't generate an OpenAL reverb effect!\n")
            if self.reverb_slot is not None:
                self.reverb_slot.close()
                self.reverb_slot = None
            if self.reverb_effect is not None:
                self.reverb_effect.close()
                self.reverb_effect = None

    def shutdown(self) -> None:
        if self.context.closed:
            return
        printing.printf("Shutting down OpenAL.\n")
        self.stop_all_channels()
        # Sources retain their buffers and effect routes. Release them first.
        self.stream_source.close()
        self.audio.stop_all()
        for buffer in list(self.buffers):
            self._delete_buffer(buffer)
        for resource in (self.reverb_slot, self.reverb_effect,
                         self.underwater_filter, self.occlusion_filter):
            if resource is not None:
                resource.close()
        self.audio.close()
        self.sounds.clear()
        self.device.close()

    # -- sounds -----------------------------------------------------------

    def _gen_buffer(self, data: bytes, size: int, fmt: int, rate: int) -> al.Buffer:
        buffer = self.context.buffer_from_pcm(data[:size], format=fmt, sample_rate=rate)
        self.buffers.add(buffer)
        return buffer

    def _delete_buffer(self, buffer: al.Buffer) -> None:
        buffer.close()
        self.buffers.discard(buffer)

    def upload_sfx(self, s: Sfx, info: WavInfo, data: Any, volume: int,
                   begin_length: int, end_length: int,
                   attack_length: int, fade_length: int) -> SfxCache | None:
        """Uploads a sound to an OpenAL buffer and gives it a placeholder cache.

        The cache holds no samples, only the Sound object and the lengths
        (in milliseconds) the sound system needs.
        """
        size = info.samples * info.width
        if not size:
            return None

        try:
            sound = self.audio.sound_from_pcm(bytes(data[:size]),
                                              format=al_format(info.width, info.channels),
                                              sample_rate=info.rate)
        except al.ALLError:
            return None

        sc = s.cache = SfxCache()
        sc.length = (info.samples * 1000) // info.rate
        sc.loop_start = info.loop_start
        sc.width = info.width
        sc.size = size
        sc.sound = sound
        self.sounds.add(sound)
        sc.stereo = info.channels - 1
        sc.volume = int(volume)
        sc.begin = int(begin_length * 1000 / info.rate)
        sc.end = int(end_length * 1000 / info.rate)
        sc.fade = int(fade_length * 1000 / info.rate)
        sc.attack = int(attack_length * 1000 / info.rate)
        return sc

    def delete_sfx(self, s: Sfx) -> None:
        """Deletes a sound's buffer (the sound system frees the cache)."""
        if s.cache and s.cache.sound is not None:
            s.cache.sound.close()
            self.sounds.discard(s.cache.sound)

    # -- reverb -----------------------------------------------------------

    def set_reverb(self, preset: int) -> None:
        """Sets the reverb effect to a preset, unless it's set already."""
        if preset == self.last_reverb or not 0 <= preset < len(REVERB_PRESETS):
            return
        if self.reverb_effect is None or self.reverb_slot is None:
            return  # no EFX
        reverb = REVERB_PRESETS[preset][1]
        self.last_reverb = preset

        effect = self.reverb_effect
        for param, value in (
            ('density', reverb.density),
            ('diffusion', reverb.diffusion),
            ('gain', reverb.gain),
            ('gain_hf', reverb.gain_hf),
            ('decay_time', reverb.decay_time),
            ('decay_hf_ratio', reverb.decay_hf_ratio),
            ('reflections_gain', reverb.reflections_gain),
            ('reflections_delay', reverb.reflections_delay),
            ('late_reverb_gain', reverb.late_reverb_gain),
            ('late_reverb_delay', reverb.late_reverb_delay),
            ('air_absorption_gain_hf', reverb.air_absorption_gain_hf),
            ('room_rolloff_factor', reverb.room_rolloff_factor),
        ):
            effect.parameters[param] = value
        effect.parameters["decay_hf_limit"] = reverb.decay_hf_limit
        self.reverb_slot.refresh()

    def apply_reverb(self) -> None:
        """Picks a reverb preset by the size of the space around the listener."""
        if self.reverb_effect is None:
            return

        average = 0.0
        length = np.zeros((3,), dtype=np.float32)
        origin = self.sound.listener.origin
        for direction in _REVERB_DIRECTIONS:
            trace = self.engine.collision.box_trace(origin, direction, _ZERO, _ZERO, 0,
                                               MASK_DEADSOLID)
            vectors.vector_subtract(trace.endpos, origin, length)
            average += vectors.vector_length(length)
        average /= 5  # five, as down is near to us

        for limit, preset in AUTO_REVERB:
            if average < limit:
                self.set_reverb(preset)
                break

    def _update_reverb_cvar(self) -> None:
        cv = self.sound.cvars.reverb_preset
        if not cv.modified:
            return
        cv.modified = False

        preset = int(cv.value)
        if preset == -2:
            printing.printf("Reverb set to: AUTO\n")
        elif preset == -1:
            printing.printf("Reverb set to: Disabled\n")
        elif 0 <= preset < len(REVERB_PRESETS):
            printing.printf(f"Reverb set to: {REVERB_PRESETS[preset][0]}\n")
            self.set_reverb(preset)
        else:
            printing.printf("Uknown reverb effect, supported:\n-2: Auto\n-1: Disabled\n")
            for i, (name, _) in enumerate(REVERB_PRESETS):
                printing.printf(f"{i}: {name}\n")

    # -- underwater -------------------------------------------------------

    def _set_direct_filter(self, flt: al.Filter | None) -> None:
        for voice in self.audio.voices:
            voice.source.direct_filter = flt

    def underwater(self) -> None:
        """The listener went under water: muffle every source."""
        if not self.underwater_enabled or self.underwater_filter is None:
            return
        self._set_direct_filter(self.underwater_filter)
        self.set_reverb(UNDERWATER_REVERB)

    def overwater(self) -> None:
        """The listener came out of the water."""
        if not self.underwater_enabled or self.underwater_filter is None:
            return
        self._set_direct_filter(None)
        self.set_reverb(int(self.sound.cvars.reverb_preset.value))

    def _update_underwater_cvars(self) -> None:
        if self.underwater_filter is None:
            return

        update = False
        if self.sound.cvars.underwater.modified:
            update = True
            self.sound.cvars.underwater.modified = False
            self.underwater_enabled = int(self.sound.cvars.underwater.value) != 0
        if self.sound.cvars.underwater_gain_hf.modified:
            update = True
            self.sound.cvars.underwater_gain_hf.modified = False
        if not update:
            return

        gain_hf = min(max(self.sound.cvars.underwater_gain_hf.value, LOWPASS_MIN_GAIN_HF),
                      LOWPASS_MAX_GAIN_HF)
        self.underwater_filter.parameters["gain_hf"] = gain_hf

        under = self.underwater_enabled and self.sound.underwater
        self._set_direct_filter(self.underwater_filter if under else None)

    # -- channels ---------------------------------------------------------

    def _spatialize(self, ch: Channel) -> None:
        """Moves a channel's source to where its sound comes from."""
        if self._from_listener(ch):
            return  # relative, at the listener (see start_channel())
        assert ch.voice is not None
        source = ch.voice.source

        if ch.fixed_origin:
            ch.voice.position = al_vector(ch.origin)
            return

        origin = self.sound.entity_sound_origin(ch.entity)
        ch.voice.position = al_vector(origin)

        if self.sound.cvars.doppler.value:
            velocity = self.sound.client.frame_entities.entity_sound_velocity(ch.entity)
            vectors.vector_scale(velocity, METERS_PER_UNIT, velocity)
            source.velocity = al_vector(velocity)

        occluded = False
        strength = self.sound.cvars.occlusion_strength.value
        if not self.sound.underwater and strength and self.occlusion_filter is not None:
            trace = self.engine.collision.box_trace(origin, self.sound.listener.origin, _ZERO,
                                               _ZERO, 0, MASK_PLAYERSOLID)
            if trace.fraction < 1.0:
                distance = np.zeros((3,), dtype=np.float32)
                vectors.vector_subtract(origin, self.sound.listener.origin, distance)
                dist = vectors.vector_length(distance)

                gain = 1.0 - ((dist / 1000) * (1.0 - strength))
                ch.voice.gain = min(max(gain, 0), 1)

                # high frequencies fade with distance, but keep enough for
                # HRTF's spatial cues
                gain_hf = 1.0 - (0.5 * strength * min(dist / 1000.0, 1.0))
                gain_hf = min(max(gain_hf, LOWPASS_MIN_GAIN_HF),
                              LOWPASS_MAX_GAIN_HF)
                self.occlusion_filter.parameters["gain_hf"] = float(gain_hf)
                source.direct_filter = self.occlusion_filter
                occluded = True

        reverb = False
        if not occluded:
            if not self.sound.underwater and self.occlusion_filter is not None:
                source.direct_filter = None
            if self.sound.cvars.reverb_preset.value != -1 and self.reverb_slot is not None:
                source.set_send(0, self.reverb_slot)
                reverb = True
        if not reverb and self.reverb_slot is not None:
            source.set_send(0, None)

    def _configure_channel(self, ch: Channel, voice: al.Voice) -> None:
        ch.voice = voice
        source = voice.source
        source.reference_distance = SOUND_FULLVOLUME
        source.max_distance = 8192
        source.rolloff_factor = ch.dist_mult * (8192 - SOUND_FULLVOLUME)
        if (self.underwater_enabled and self.sound.underwater
                and self.underwater_filter is not None):
            source.direct_filter = self.underwater_filter
        self._spatialize(ch)

    def _play(self, ch: Channel) -> None:
        if self.sound.cvars.show.value > 1:
            printing.printf(f"AL_PlayChannel: {ch.sfx.name}\n")
        self.audio.configure_voice = lambda voice: self._configure_channel(ch, voice)
        try:
            ch.voice = self.audio.play(ch.sfx.cache.sound, gain=min(ch.volume, 1.0),
                                       looping=bool(ch.auto_sound),
                                       relative=self._from_listener(ch))
        except (al.ALLError, al.ResourceInUseError):
            self.stop_channel(ch)  # don't keep a broken channel
        finally:
            self.audio.configure_voice = None

    def _from_listener(self, ch: Channel) -> bool:
        """A channel that plays at the listener, at full volume."""
        return (ch.entity == -1 or ch.entity == self.sound.client.level.player_number + 1
                or not ch.dist_mult)

    def start_channel(self, ch: Channel, volume: float, master: float) -> None:
        ch.volume = volume * master  # clamped to 1.0 in _play()
        self._play(ch)

    def stop_channel(self, ch: Channel) -> None:
        if self.sound.cvars.show.value > 1:
            printing.printf("{}: {}\n".format("AL_StopChannel", ch.sfx.name))
        if ch.voice is not None:
            ch.voice.stop()
        ch.clear()

    def _active_channels(self) -> Iterator[Channel]:
        return (ch for ch in self.sound.channels[:self.sound.num_channels] if ch.sfx)

    def stop_all_channels(self) -> None:
        for ch in list(self._active_channels()):
            self.stop_channel(ch)
        self.sound.raw_end = 0
        self._stream_die()

    def playsound_start(self, timeofs: float, volume: float, painted: int) -> tuple[int, float]:
        return int(painted + timeofs * 1000), volume  # OpenAL counts in milliseconds

    def _find_looping_sound(
        self, entnum: int, sfx: Sfx,
    ) -> Channel | None:
        for ch in self._active_channels():
            if ch.auto_sound and ch.entity == entnum and ch.sfx is sfx:
                return ch
        return None

    def _add_loop_sounds(self) -> None:
        """Keeps the entities' looping sounds playing, one channel each."""
        client = self.sound.client
        cl = client.level
        if (client.persistent.state != state.ConnectionState.ACTIVE
            or (client.cvars.paused.value and client.cvars.audiopaused.value)
            or not self.sound.cvars.ambient.value):
            return

        for i, sound in enumerate(self.sound.build_sound_list()):
            if not sound:
                continue
            sfx = cl.sound_precache[sound]
            if not sfx or not sfx.cache:
                continue  # bad sound effect
            sc = sfx.cache

            num = (cl.frame.parse_entities + i) & (state.MAX_PARSE_ENTITIES - 1)
            ent = client.parse_entities[num]

            ch = self._find_looping_sound(ent.number, sfx)
            if ch:
                ch.auto_frame = self.frame_count
                ch.end = self.sound.painted_time + sc.length
                continue

            ch = self.sound.pick_channel(0, 0)
            if not ch:
                continue

            ch.auto_sound = True  # removed next frame unless still there
            ch.auto_frame = self.frame_count
            ch.sfx = sfx
            ch.entity = ent.number
            ch.master_vol = 1
            ch.dist_mult = SOUND_LOOPATTENUATE
            ch.end = self.sound.painted_time + sc.length
            # looping sounds play at full volume (SDL_AddLoopSounds() uses 255)
            ch.volume = self.sound.cvars.volume.value
            self._play(ch)

    # -- raw samples (music, cinematics) ------------------------------------

    def _unqueue(self, count: int) -> None:
        for buffer in self.stream_source.unqueue_buffers(count):
            self._delete_buffer(buffer)

    def _stream_die(self) -> None:
        """Stops the stream and drops its buffers."""
        if self.context.closed:  # OpenAL might not be initialised yet
            return
        self.stream_playing = False
        self.stream_source.stop()
        self._unqueue(self.stream_source.buffers_queued)
        self.stream_queued = 0

    def _stream_update(self) -> None:
        """Drops played stream buffers and restarts the stream if it stopped."""
        src = self.stream_source
        if src.state == al.SourceState.STOPPED:
            self.stream_playing = False
            # A source that ran dry (a cinematic paused by the menu or
            # console) stops with its played buffers still queued, and
            # playing it again would loop the last chunk. Drop them, but
            # keep the ones queued since the last update: a stopped source
            # counts every buffer as processed.
            self._unqueue(max(src.buffers_queued
                              - self.stream_queued, 0))
        else:
            self._unqueue(src.buffers_processed)

        if not self.stream_playing and src.buffers_queued:
            src.play()
            self.stream_playing = True
        self.stream_queued = 0

    def raw_samples(self, samples: int, rate: int, width: int, channels: int,
                    data: Any, volume: float) -> None:
        """Queues raw samples (music or a cinematic's sound) on the stream."""
        size = samples * width * channels
        buffer = self._gen_buffer(bytes(data), size, al_format(width, channels), rate)
        self.stream_source.gain = min(volume, 1.0)
        self.stream_source.queue_buffers([buffer])
        self.stream_queued += 1
        self.sound.raw_end += samples  # as S_RawSamples() keeps it

    def unqueue_raw_samples(self) -> None:
        """Drops the queued raw samples (music stops on silence)."""
        self._stream_die()

    # -- every frame ------------------------------------------------------

    def update(self) -> None:
        self.sound.painted_time = self.sound.client.persistent.realtime

        # Without an output device skip the frame, after paintedtime moved
        # on: otherwise sound and game drift apart.
        if not self._recover_lost_device():
            return

        # the listener
        listener = self.context.listener
        listener.position = al_vector(self.sound.listener.origin)
        listener.orientation = (al_vector(self.sound.listener.forward),
                                al_vector(self.sound.listener.up))

        if self.sound.cvars.reverb_preset.value == -2:
            self.apply_reverb()
        elif self.sound.cvars.reverb_preset.value >= 0:
            self.set_reverb(int(self.sound.cvars.reverb_preset.value))

        if self.sound.cvars.doppler.value:
            velocity = self.sound.client.frame_entities.view_velocity()
            vectors.vector_scale(velocity, METERS_PER_UNIT, velocity)
            listener.velocity = al_vector(velocity)

        self.audio.update()
        # the channels: drop the finished ones and move the others
        for ch in list(self._active_channels()):
            if ch.auto_sound:
                if ch.auto_frame != self.frame_count:
                    self.stop_channel(ch)  # looping sounds are added again each frame
                    continue
            else:
                if ch.voice is None or ch.voice.closed:
                    self.stop_channel(ch)
                    continue

            if self.sound.cvars.show.value:
                printing.printf(f"{ch.master_vol:3} {ch.sfx.name}\n")
            self._spatialize(ch)

        self.frame_count += 1

        self._add_loop_sounds()
        self.sound.client.music.stream()  # the music
        self._stream_update()

        # start the playsounds that are due
        system = self.sound.client.sound
        while system.pending_plays and system.pending_plays[0].begin <= system.painted_time:
            system.issue(system.pending_plays[0])

        self._update_underwater_cvars()
        self._update_reverb_cvar()

    def sound_info(self) -> None:
        self._sound_info(True)

    def _sound_info(self, show_extensions: bool) -> None:
        output = printing.printf if show_extensions else printing.dprintf
        extensions = " ".join(sorted(self.context.extensions))
        printing.printf("OpenAL features:\n")
        for name, value in (("AL_VENDOR", self.context.vendor),
                            ("AL_RENDERER", self.context.renderer),
                            ("AL_VERSION", self.context.version)):
            printing.printf(f"{name}: {value}\n")
        output(f"AL_EXTENSIONS: {extensions}\n")
        printing.printf(f"AL_EXTENSIONS number: {len(self.context.extensions)}\n")
        if self.device.supports("ALC_ENUMERATE_ALL_EXT"):
            printing.printf("\nAvailable OpenAL devices:\n")
            for name in al.enumerate_devices():
                printing.printf(f"- {name}\n")
            printing.printf(f"\nCurrent OpenAL device:\n- {self.device.spec}\n")

    def _recover_lost_device(self) -> bool:
        if not self.has_disconnect:
            return True
        if not self.disconnect_frames:
            if self.device.get_parameter("ALC_CONNECTED"):
                return True
            self.disconnect_frames = 1
        elif self.disconnect_frames < int(self.engine.cvars.value("cl_maxfps") * 2.5):
            self.disconnect_frames += 1
        else:
            self.engine.commands.add_text("snd_restart\n")
            self.disconnect_frames = 0
        return False
