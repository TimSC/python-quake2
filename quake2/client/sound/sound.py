"""The sound system (Yamagi's sound/sound.c): the sounds the client registers
and loads, the sounds started (queued until their start time, then given a
channel), the listener, and the console's sound commands. OpenAL
(client/sound/openal.py) plays them; without it there is no sound.

The client's ``sound`` is the process's one sound system, as there is one
audio device.
"""

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np

from q2data import FormatError
from q2data import wav as q2wav
from quake2.client import state
from quake2.client.sound import backend as sound_backend
from quake2.client.sound import music, openal
from quake2.client.sound.sfx import MAX_CHANNELS, Channel, PlaySound, Sfx, SfxCache, WavInfo
from quake2.engine import printing
from quake2.engine.protocol import ERR_DROP
from quake2.shared import text, vectors
from quake2.shared.game_api import ATTN_STATIC, CVAR_ARCHIVE, CVAR_LATCH, CVAR_SERVERINFO
from quake2.shared.limits import CS_PLAYERSKINS, MAX_MODELS, MAX_QPATH, MAX_SOUNDS

if TYPE_CHECKING:
    from quake2.client.main import Client
    from quake2.engine.engine import Engine
    from quake2.engine.filesystem import EngineFileSystem

# More sounds than a level can use, as nothing is freed during registration
# until it's sure not to be needed
MAX_SFX = MAX_SOUNDS * 2
MAX_PLAYSOUNDS = 128

# A silenced weapon's muzzle flash sound: mono, at most this long, and no
# louder than these
SILENCE_MAX_SECONDS = 2
SILENCE_MAX_MS = 3  # shorter than this is silence whatever it holds
SILENCE_MAX_AMPLITUDE_8 = 1
SILENCE_MAX_AMPLITUDE_16 = 2

MUZZLE_FLASH_SOUNDS = frozenset(f"weapons/{name}.wav" for name in (
    "bfg__f1y", "blastf1a", "disint2", "grenlf1a", "grenlr1b", "hyprbf1a", "machgf1b",
    "machgf2b", "machgf3b", "machgf4b", "machgf5b", "nail1", "plasshot", "railgf1a",
    "rippfire", "rocklf1a", "rocklr1b", "shotg2", "shotgf1b", "shotgr1b", "sshotf1b"))

# (name, default, flags) of the cvars; s_khz, s_loadas8bit, s_mixahead and
# s_testsound are the software mixer's, registered as Yamagi's
CVARS = (
    ("s_volume", "0.7", CVAR_ARCHIVE),
    ("s_khz", "44", CVAR_ARCHIVE),
    ("s_loadas8bit", "0", CVAR_ARCHIVE),
    ("s_mixahead", "0.14", CVAR_ARCHIVE),
    ("s_show", "0", 0),
    ("s_testsound", "0", 0),
    ("s_ambient", "1", 0),
    ("s_underwater", "1", CVAR_ARCHIVE),
    ("s_underwater_gain_hf", "0.25", CVAR_ARCHIVE),
    ("s_doppler", "0", CVAR_ARCHIVE),
    ("s_ps_sorting", "1", CVAR_ARCHIVE),
    # reverb and occlusion are off by default
    ("s_reverb_preset", "-1", CVAR_ARCHIVE),
    ("s_occlusion_strength", "0", CVAR_ARCHIVE),
    ("s_feedback_kind", "0", CVAR_ARCHIVE),  # 0 rumble, 1 haptic
)


@dataclass(slots=True)
class SoundCvars:
    volume: Any
    show: Any
    ambient: Any
    underwater: Any
    underwater_gain_hf: Any
    doppler: Any
    ps_sorting: Any
    reverb_preset: Any
    occlusion_strength: Any
    feedback_kind: Any

    @classmethod
    def register(cls, engine: "Engine") -> "SoundCvars":
        got = {name: engine.cvars.get(name, value, flags) for name, value, flags in CVARS}
        return cls(*(got["s_" + name] for name in (
            "volume", "show", "ambient", "underwater", "underwater_gain_hf", "doppler",
            "ps_sorting", "reverb_preset", "occlusion_strength", "feedback_kind")))


@dataclass(slots=True)
class Listener:
    origin: np.ndarray = field(default_factory=lambda: np.zeros(3, np.float32))
    forward: np.ndarray = field(default_factory=lambda: np.zeros(3, np.float32))
    right: np.ndarray = field(default_factory=lambda: np.zeros(3, np.float32))
    up: np.ndarray = field(default_factory=lambda: np.zeros(3, np.float32))


# ---------------------------------------------------------- the samples


def read_wav_info(name: str, data: bytes, length: int) -> WavInfo:
    """The format and sample range of a WAV file.

    A file that can't be read prints why and gives an empty info (0
    channels), which the sound loader refuses. A loop longer than the sound
    drops to the console, as in Quake II.
    """
    info = WavInfo()
    if data is None:
        return info
    try:
        parsed = q2wav.read_wav_header(bytes(data[:length]))
    except FormatError as err:
        message = str(err)
        if message == "has a bad loop length":
            printing.error(ERR_DROP,
                                   f"GetWavinfo: Sound {name} has a bad loop length")
        printing.printf(message if message == "Invalid bits per sample"
                                else message + "\n")
        return info

    info.rate = parsed.rate
    info.width = parsed.width
    info.channels = parsed.channels
    info.loop_start = parsed.loop_start
    info.samples = parsed.samples
    info.data_offset = parsed.data_offset
    return info


def is_short_silence(info: WavInfo, data: bytes) -> bool:
    """Whether a mono sound is too short or too quiet to hear.

    As Yamagi's, it reads from the start of the file, not of the samples,
    and 16 bit sounds for samples * width values.
    """
    if info.channels != 1:
        return False
    if (info.samples * 1000) // info.rate <= SILENCE_MAX_MS:
        return True
    if info.samples > info.rate * SILENCE_MAX_SECONDS:
        return False
    count = info.samples * info.width
    if info.width == 1:
        samples = np.frombuffer(data, np.uint8, min(count, len(data))).astype(np.int32) - 0x80
        return not np.any(np.abs(samples) > SILENCE_MAX_AMPLITUDE_8)
    if info.width == 2:
        samples = np.frombuffer(data, "<i2", min(count, len(data) // 2)).astype(np.int32)
        return not np.any(np.abs(samples) > SILENCE_MAX_AMPLITUDE_16)
    return False


def is_silenced_muzzle_flash(info: WavInfo, data: bytes, name: str) -> bool:
    """A weapon's muzzle flash sound that is silent: s_ps_sorting 3 drops it."""
    return name[len("sound/"):] in MUZZLE_FLASH_SOUNDS and is_short_silence(info, data)


def _samples(data: bytes, length: int, width: int) -> np.ndarray | None:
    """The samples as 16 bit values (8 bit ones shifted up, as Yamagi
    normalizes them), as ints."""
    if width == 2:
        return np.frombuffer(data, "<i2", min(length, len(data) // 2)).astype(np.int32)
    if width == 1:
        raw = np.frombuffer(data, np.uint8, min(length, len(data))).astype(np.int32)
        return (raw << 8).astype(np.int16).astype(np.int32)
    return None


def sound_volume(data: bytes, length: int, width: int) -> float:
    """The root mean square of the samples (sqrtf, as the C's)."""
    samples = _samples(data, length, width)
    volume = 0.0
    if samples is not None:
        as_float = samples.astype(np.float64)
        volume = float(np.sum(as_float * as_float))
    if length:
        volume = float(np.sqrt(np.float32(volume / length)))
    return volume


def _short(value: float) -> int:
    """The C's short: wrapped to 16 bits."""
    return ((int(value) + 32768) & 0xFFFF) - 32768


def sound_statistics(data: bytes, length: int, width: int, channels: int,
                     volume: float) -> tuple[int, int, int, int]:
    """Where the sound starts, reaches its attack level, starts fading and
    ends: (begin, end, attack, fade) lengths, in samples a channel.

    Yamagi walks the samples one at a time; these are numpy searches with
    the same stopping points, and its short arithmetic.
    """
    samples = _samples(data, length, width)
    if samples is None:
        return 0, 0, 0, 0
    # a truncated file reads as silence
    samples = np.concatenate((samples, np.zeros(length - len(samples), np.int32)))
    loudness = np.abs(samples)

    # The loudest sample: Yamagi's short maximum turns a -32768 sample's
    # 32768 into -32768, after which the next sample always replaces it, so
    # it is the loudest after the last -32768.
    peak = 0
    wrapped = np.flatnonzero(samples == -32768)
    if len(wrapped):
        peak = _short(loudness[wrapped[-1] + 1:].max()) if wrapped[-1] + 1 < length else -32768
    elif length:
        peak = _short(loudness.max())
    peak = _short((peak + volume) / 2)  # something in the middle
    threshold = _short(int(peak / 2))

    def forwards(pos: int, end: int, limit: int) -> int:
        # do { sample = *pos++; } while (pos < end && abs(sample) < limit)
        if pos >= end:
            return pos + 1
        found = np.flatnonzero(loudness[pos:end - 1] >= limit)
        return pos + int(found[0]) + 1 if len(found) else end

    def backwards(pos: int, start: int, limit: int) -> int:
        # do { sample = *--pos; } while (pos > start && abs(sample) < limit)
        if pos - 1 <= start:
            return pos - 1
        found = np.flatnonzero(loudness[start + 1:pos] >= limit)
        return start + 1 + int(found[-1]) if len(found) else start

    end = length
    delay_end = forwards(0, end, threshold)
    begin_length = int(delay_end / channels)
    attack_end = forwards(delay_end, end, peak)
    attack_length = int((attack_end - delay_end) / channels)
    end_start = backwards(end, attack_end, threshold)
    end_length = int((end - end_start) / channels)
    fade_start = backwards(end_start, attack_end, peak)
    fade_length = int((end_start - fade_start) / channels)
    return begin_length, end_length, attack_length, fade_length


def _load_vorbis(fs: "EngineFileSystem", path: str) -> tuple[WavInfo | None, bytes | None]:
    """The sound's .ogg in place of its .wav, if there is one."""
    ext = text.file_extension(path)
    if not path or not ext:
        return None, None
    base_length = len(path) - len(ext) - 1
    if base_length < 1 or base_length > MAX_QPATH - 5:
        printing.dprintf("%s: Bad filename %s\n", "S_LoadVorbis", path)
        return None, None
    return music.load_as_wav(fs, path[:base_length] + ".ogg")


def _model_name(configstring: str | None) -> str:
    """The model of a player's skin configstring ("name\\model/skin")."""
    if not configstring:
        return ""
    start = configstring.find("\\")
    if start == -1 or len(configstring) - start - 1 >= MAX_QPATH:
        return ""
    return configstring[start + 1:].split("/", 1)[0]


# --------------------------------------------------------- the system


class SoundSystem:
    def __init__(self, client: "Client") -> None:
        self.engine = client.engine
        self.client = client
        self.cvars: SoundCvars | None = None  # registered by init
        self.backend: sound_backend.SoundBackend | None = None  # while running
        self.channels = [Channel() for _ in range(MAX_CHANNELS)]
        self.num_channels = 0  # how many the backend gives
        self.playsounds = [PlaySound() for _ in range(MAX_PLAYSOUNDS)]
        self.free_plays: list[PlaySound] = []
        self.pending_plays: list[PlaySound] = []  # by start time, per s_ps_sorting
        self.known_sfx = [Sfx() for _ in range(MAX_SFX)]
        self.num_sfx = 0
        self.max_used = 0
        self.painted_time = 0  # milliseconds: the time sounds are started for
        self.raw_end = 0
        self.registration_sequence = 0
        self.registering = False
        self.active = False  # off while the window is in the background
        self.underwater = False  # the view: the backend muffles the sound
        self.listener = Listener()
        self._game: Any = None  # the game cvar, the first time a sound starts
        self._bsp_sound_pos: Any = None  # s_bsp_soundpos, the first time it's needed

    @property
    def started(self) -> bool:
        return self.backend is not None

    # ------------------------------------------------------------ loading

    def load_sound(self, sfx: Sfx) -> SfxCache | None:
        """The sound's samples, loaded (the .ogg if there is one) and given
        to the backend."""
        if sfx.name[0] == "*":
            return None
        if sfx.cache:
            return sfx.cache
        name = sfx.true_name or sfx.name
        if name[0] == "#":
            path = name[1:][:MAX_QPATH - 1]
        else:
            path = f"sound/{name}"[:MAX_QPATH - 1]
        info, data = _load_vorbis(self.engine.filesystem, path)
        if not data:
            size, data = self.engine.filesystem.load_file(path)
            if data:
                info = read_wav_info(sfx.name, data, size)
        if not data:
            sfx.cache = None
            printing.dprintf("Couldn't load %s\n", path)
            return None
        assert info is not None
        if info.channels < 1 or info.channels > 2:
            printing.printf("%s has an invalid number of channels\n", sfx.name)
            self.engine.filesystem.free_file(data)
            return None
        if is_silenced_muzzle_flash(info, data, path):
            sfx.is_silenced_muzzle_flash = True
        samples = data[info.data_offset:]
        volume = sound_volume(samples, info.samples, info.width)
        begin, end, attack, fade = sound_statistics(samples, info.samples, info.width,
                                                    info.channels, volume)
        cache = None
        if self.backend is not None:
            cache = self.backend.upload_sfx(sfx, info, samples, volume, begin, end, attack, fade)
        self.engine.filesystem.free_file(data)
        return cache

    def _find(self, name: str) -> Sfx | None:
        return next((sfx for sfx in self.known_sfx[:self.num_sfx] if sfx.name == name), None)

    def _next_free(self) -> Sfx | None:
        for sfx in self.known_sfx[:self.num_sfx]:
            if not sfx.name:
                return sfx
        if self.num_sfx >= MAX_SFX:
            return None
        self.num_sfx += 1
        return self.known_sfx[self.num_sfx - 1]

    def _find_or_create(self, name: str) -> Sfx | None:
        if not name:
            printing.printf("%s: blank name\n", "S_FindOrCreateSfx")
            return None
        sfx = self._find(name)
        if sfx:
            return sfx
        if len(name) >= MAX_QPATH:
            printing.printf("%s: name is too long: %s\n", "S_FindOrCreateSfx", name)
            return None
        sfx = self._next_free()
        if not sfx:
            printing.printf("%s: out of sfx for: %s\n", "S_FindOrCreateSfx", name)
            return None
        sfx.true_name = None
        sfx.name = name
        sfx.registration_sequence = self.registration_sequence
        sfx.is_silenced_muzzle_flash = False
        return sfx

    def _alias(self, alias: str, true_name: str) -> Sfx | None:
        """A sound by another file's name."""
        if len(alias) >= MAX_QPATH:
            printing.printf("%s: name is too long: %s\n", "S_AliasName", alias)
            return None
        sfx = self._next_free()
        if not sfx:
            printing.printf("%s: out of sfx for: %s\n", "S_AliasName", alias)
            return None
        sfx.cache = None
        sfx.name = alias[:MAX_QPATH - 1]
        sfx.registration_sequence = self.registration_sequence
        sfx.true_name = true_name
        return sfx

    def begin_registration(self) -> None:
        self.registration_sequence += 1
        self.registering = True

    def register(self, name: str) -> Sfx | None:
        """A sound by name; loaded now, or at the end of the registration."""
        if not self.started:
            return None
        sfx = self._find_or_create(name)
        if not sfx:
            return None
        sfx.registration_sequence = self.registration_sequence
        if not self.registering:
            self.load_sound(sfx)
        return sfx

    def _register_sexed(self, entity: int, base: str) -> Sfx | None:
        """A player's sound ("*name") of the player's model, or the male one."""
        configstring = None
        if 0 < entity <= self.client.max_clients():
            configstring = self.client.level.configstrings[CS_PLAYERSKINS + entity - 1]
        model = _model_name(configstring) or "male"  # if we can't tell, they're male
        sexed = f"#players/{model}/{base[1:]}"[:MAX_QPATH - 1]
        sfx = self._find(sexed)
        if sfx:
            return sfx
        if self.engine.filesystem.file_exists(sexed[1:]):
            return self.register(sexed)
        return self._alias(sexed, f"player/male/{base[1:]}"[:MAX_QPATH - 1])

    def _used(self) -> int:
        return sum(1 for sfx in self.known_sfx[:self.num_sfx]
                   if sfx.name and sfx.registration_sequence == self.registration_sequence)

    def _has_free_space(self) -> bool:
        used = self._used()
        self.max_used = max(self.max_used, used)
        # as many free slots as are used
        return self.num_sfx + used < MAX_SFX

    def end_registration(self) -> None:
        """Frees the sounds the level doesn't use, if space is short, and
        loads the rest."""
        if not self._has_free_space():
            for sfx in self.known_sfx[:self.num_sfx]:
                if sfx.name and sfx.registration_sequence != self.registration_sequence:
                    sfx.cache = None
                    sfx.name = ""
        for sfx in self.known_sfx[:self.num_sfx]:
            if sfx.name:
                self.load_sound(sfx)
        self.registering = False

    # ----------------------------------------------------------- playing

    def pick_channel(self, entity: int, entity_channel: int) -> Channel | None:
        """A channel for a sound: the one the entity's channel plays on, or
        the one closest to its end (not the player's for another entity's)."""
        player = self.client.level.player_number + 1
        if entity_channel < 0:
            printing.error(ERR_DROP, "%s: entchannel<0", "S_PickChannel")
        first_to_die = -1
        life_left = 0x7FFFFFFF
        for i, ch in enumerate(self.channels[:self.num_channels]):
            # channel 0 never overrides
            if entity_channel != 0 and ch.entity == entity and ch.entity_channel == entity_channel:
                first_to_die = i  # always override the same entity's channel
                break
            # monsters' sounds don't override the player's
            if ch.entity == player and entity != player and ch.sfx:
                continue
            if ch.end - self.painted_time < life_left:
                life_left = ch.end - self.painted_time
                first_to_die = i
        if first_to_die == -1:
            return None
        ch = self.channels[first_to_die]
        if self.backend is not None and ch.sfx:
            self.backend.stop_channel(ch)
        ch.clear()
        return ch

    def _free_playsound(self, ps: PlaySound) -> None:
        if ps in self.pending_plays:
            self.pending_plays.remove(ps)
        self.free_plays.insert(0, ps)

    def issue(self, ps: PlaySound) -> None:
        """Starts a queued sound on a channel (the backend does it when its
        time comes)."""
        assert self.cvars is not None and ps.sfx is not None
        if self.cvars.show.value:
            printing.printf("Issue %i\n", ps.begin)
        if self.cvars.ps_sorting.value == 3 and ps.sfx.is_silenced_muzzle_flash:
            self._free_playsound(ps)
            return
        ch = self.pick_channel(ps.entity, ps.entity_channel)
        if not ch:
            self._free_playsound(ps)
            return
        cache = self.load_sound(ps.sfx)
        if not cache:
            printing.printf("S_IssuePlaysound: couldn't load %s\n", ps.sfx.name)
            self._free_playsound(ps)
            return
        # how quickly it fades with distance
        ch.dist_mult = ps.attenuation * (0.001 if ps.attenuation == ATTN_STATIC
                                         else 0.0005)
        ch.entity = ps.entity
        ch.entity_channel = ps.entity_channel
        ch.sfx = ps.sfx
        ch.origin[:] = ps.origin
        ch.fixed_origin = ps.fixed_origin
        if self.backend is not None:
            self.backend.start_channel(ch, ps.volume, self.cvars.volume.value)
        ch.pos = 0
        ch.end = self.painted_time + cache.length
        self._free_playsound(ps)

    def start_sound(self, origin: Any, entity: int, entity_channel: int, sfx: Sfx | None,
                    volume: float, attenuation: float, time_offset: float) -> None:
        """Queues a sound. Without an origin it comes from the entity, as it
        moves; entity channel 0 never overrides a playing sound."""
        if not self.started or not self.active or not sfx:
            return
        assert self.cvars is not None
        # -1 is local (the menus)
        if entity < -1 or entity >= len(self.client.entities):
            return
        if sfx.name[0] == "*":
            sfx = self._register_sexed(entity, sfx.name)
            if not sfx:
                return
        if not self.load_sound(sfx):
            return  # its data couldn't be loaded
        if not self.free_plays:
            return  # too many sounds at once: they stutter
        ps = self.free_plays.pop(0)
        if origin is not None:
            bsp_origin = self._bsp_entity_sound_origin(entity, self.listener.origin)
            ps.origin[:] = origin if bsp_origin is None else bsp_origin
            ps.fixed_origin = True
        else:
            ps.fixed_origin = False
        # Yamagi's haptic and rumble feedback goes to the game controllers,
        # which aren't here
        ps.entity = entity
        ps.entity_channel = entity_channel
        ps.attenuation = attenuation
        ps.sfx = sfx
        if self.backend is not None:
            ps.begin, ps.volume = self.backend.playsound_start(time_offset, volume,
                                                               self.painted_time)
        self._queue(ps)

    def _queue(self, ps: PlaySound) -> None:
        """Puts the playsound among the pending ones, as s_ps_sorting says."""
        assert self.cvars is not None
        if self._game is None:
            self._game = self.engine.cvars.get("game", "", CVAR_LATCH | CVAR_SERVERINFO)
        mission_pack = self._game.string in ("", "rogue", "xatrix")
        sorting = self.cvars.ps_sorting.value
        pending = self.pending_plays
        if (sorting == 1 and mission_pack) or sorting in (2, 3):
            place = next((i for i, other in enumerate(pending) if other.begin > ps.begin),
                         len(pending))
        elif sorting == 1:
            place = next((i for i, other in enumerate(pending) if other.begin >= ps.begin),
                         len(pending))
        else:
            # no sorting: as Yamagi's, in front of the last one
            place = len(pending) - 1 if pending else 0
        pending.insert(place, ps)

    def start_local_sound(self, name: str) -> None:
        """A sound outside a level (the menus)."""
        if not self.started:
            return
        sfx = self.register(name)
        if not sfx:
            printing.printf("%s: can't cache %s\n", "S_StartLocalSound", name)
            return
        self.start_sound(None, -1, 0, sfx, 1, 1, 0)

    def stop_all_sounds(self) -> None:
        """The stopsound command: the queued sounds and the channels."""
        if not self.started:
            return
        for ps in self.playsounds:
            ps.clear()
        self.free_plays = list(reversed(self.playsounds))  # as Yamagi links them
        self.pending_plays = []
        if self.backend is not None:
            self.backend.stop_all_channels()
        for ch in self.channels:
            ch.clear()

    def build_sound_list(self) -> list[int]:
        """The sound of each entity in the frame (s_ambient 2 keeps only the
        visible ones', 3 only the player's)."""
        cl = self.client.level
        assert self.cvars is not None
        ambient = self.cvars.ambient.value
        player = cl.player_number + 1
        frame = cl.frame
        sounds = []
        for i in range(min(frame.num_entities, state.MAX_CL_ENTNUM + 1)):
            num = (frame.parse_entities + i) & (state.MAX_PARSE_ENTITIES - 1)
            ent = self.client.parse_entities[num]
            if (ambient == 2 and not ent.modelindex) or (ambient == 3 and ent.number != player):
                sounds.append(0)
            else:
                sounds.append(ent.sound)
        return sounds

    def raw_samples(self, samples: int, rate: int, width: int, channels: int, data: Any,
                    volume: float) -> None:
        """Streamed samples: the music and the cinematics."""
        if not self.started:
            return
        self.raw_end = max(self.raw_end, self.painted_time)
        if self.backend is not None:
            self.backend.raw_samples(samples, rate, width, channels, data, volume)

    def update(self, origin: Any, forward: Any, right: Any, up: Any) -> None:
        """Moves the listener and lets the backend update its channels."""
        if not self.started or not self.active:
            return
        self.listener.origin[:] = origin
        self.listener.forward[:] = forward
        self.listener.right[:] = right
        self.listener.up[:] = up
        if self.backend is not None:
            self.backend.update()

    def activate(self, active: bool) -> None:
        self.active = active
        if not active:
            self.stop_all_sounds()

    # ------------------------------------------------- where sounds are

    def _bsp_entity_sound_origin(self, entity: int, listener_origin: Any) -> np.ndarray | None:
        """Where a brush model entity's sound comes from (doors, lifts...): its
        model's centre, or with s_bsp_soundpos 2 its nearest point. None for
        other entities."""
        if entity < 0 or entity >= len(self.client.entities):
            return None
        ent = self.client.entities[entity]
        index = ent.current.modelindex
        model = self.client.level.model_clip[index] if 0 < index < MAX_MODELS else None
        if not model:
            return None
        if not self._bsp_sound_pos:
            self._bsp_sound_pos = self.engine.cvars.get("s_bsp_soundpos", "1", CVAR_ARCHIVE)
        if not self._bsp_sound_pos.value:
            return None
        origin = np.zeros(3, np.float32)
        if listener_origin is None or self._bsp_sound_pos.value < 2.0:
            vectors.vector_add(model.mins, model.maxs, origin)
            vectors.vector_scale(origin, 0.5, origin)
            vectors.vector_add(origin, ent.lerp_origin, origin)
        else:
            low = np.zeros(3, np.float32)
            high = np.zeros(3, np.float32)
            vectors.vector_add(model.mins, ent.lerp_origin, low)
            vectors.vector_add(model.maxs, ent.lerp_origin, high)
            vectors.closest_point_on_bounds(listener_origin, low, high, origin)
        return origin

    def entity_sound_origin(self, entity: int) -> np.ndarray:
        """Where an entity's sound comes from, as the listener hears it."""
        origin = self._bsp_entity_sound_origin(entity, self.listener.origin)
        if origin is not None:
            return origin
        if 0 <= entity < len(self.client.entities):
            return np.array(self.client.entities[entity].lerp_origin, dtype=np.float32)
        return np.zeros(3, np.float32)

    # ------------------------------------------------------- commands

    def _play_command(self) -> None:
        """play <sound> ...: the sounds, from the player."""
        for i in range(1, self.engine.commands.argc()):
            arg = self.engine.commands.arg(i)
            name = arg[:256 - 5] + ".wav" if "." not in arg else arg[:255]
            if ".." in name or name[0] in "/\\":
                printing.printf("Bad filename %s\n", name)
                return
            sfx = self.register(name)
            self.start_sound(None, self.client.level.player_number + 1, 0, sfx, 1.0, 1.0, 0)

    def _list_command(self) -> None:
        """soundlist: the sounds, loaded or not."""
        total = used = count = 0
        for sfx in self.known_sfx[:self.num_sfx]:
            if not sfx.name:
                continue
            if sfx.registration_sequence == self.registration_sequence:
                used += 1
            cache = sfx.cache
            if cache:
                size = cache.length * cache.width * (cache.stereo + 1)
                total += size
                # Python's log10 of 0 is an error, not -inf
                db = (10 * math.log10(cache.volume / (2 << 15)) if cache.volume > 0
                      else float("-inf"))
                printing.printf(
                    "%s(%2ib) %8i(%i ch) %s %2.1f dB %.1fs:%.1f..%.1f..%.1f..%.1f\n",
                    "L" if cache.loop_start != -1 else " ", cache.width * 8, size,
                    cache.stereo + 1, sfx.name, db, cache.length / 1000 / (cache.stereo + 1),
                    cache.begin / 1000, cache.attack / 1000, cache.fade / 1000,
                    cache.end / 1000)
            elif sfx.name[0] == "*":
                printing.printf("    placeholder : %s\n", sfx.name)
            else:
                printing.printf("    not loaded  : %s\n", sfx.name)
            count += 1
        printing.printf("Total resident: %i bytes (%.2f MB) in %i sounds\n", total,
                            total / 1024 / 1024, count)
        free = self._has_free_space()
        printing.printf("Used %i of %i sounds%s.\n", used, self.max_used,
                            ", has free space" if free else "")

    def _info_command(self) -> None:
        """soundinfo: the backend's."""
        if not self.started:
            printing.printf("Sound system not started\n")
            return
        assert self.backend is not None
        self.backend.sound_info()

    # --------------------------------------------------- start and stop

    def init(self) -> None:
        printing.printf("\n------- sound initialization -------\n")
        if not self.engine.cvars.get("s_initsound", "1", 0).value:
            printing.printf("Not initializing.\n")
            printing.printf("------------------------------------\n\n")
            return
        self.cvars = SoundCvars.register(self.engine)
        self.engine.commands.add_command("play", self._play_command)
        self.engine.commands.add_command("stopsound", self.stop_all_sounds)
        self.engine.commands.add_command("soundlist", self._list_command)
        self.engine.commands.add_command("soundinfo", self._info_command)
        # OpenAL is the only backend (client/sound/backend.py): without it,
        # no sound
        if self.engine.cvars.get("s_openal", "1", CVAR_ARCHIVE).value:
            self.backend = openal.OpenALBackend.start(self)
        if self.backend is None:
            printing.printf(
                "SDL audio backend is not available, there is no software mixer.\n")
            return
        self.num_channels = self.backend.num_channels
        self.num_sfx = 0
        self.painted_time = 0
        self.max_used = 0
        self.active = True
        self.client.music.init()
        # Yamagi prints the software mixer's rate: 0 with OpenAL
        printing.printf("Sound sampling rate: %i\n", 0)
        self.stop_all_sounds()
        printing.printf("------------------------------------\n\n")

    def shutdown(self) -> None:
        if not self.started:
            return
        assert self.backend is not None
        self.stop_all_sounds()
        self.client.music.shutdown()
        for sfx in self.known_sfx[:self.num_sfx]:
            if sfx.name:
                self.backend.delete_sfx(sfx)
        for sfx in self.known_sfx:
            sfx.clear()
        self.num_sfx = 0
        self.backend.shutdown()
        self.backend = None
        self.num_channels = 0
        for name in ("soundlist", "soundinfo", "play", "stopsound"):
            self.engine.commands.remove_command(name)


