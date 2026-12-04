"""The sound system's data (Yamagi's sound/header/local.h): the sounds, their
loaded samples, the queued sounds waiting for their start time, the
playback channels and a WAV file's format."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    from openal_py import Sound, Voice

MAX_CHANNELS = 32


def _vec3() -> np.ndarray:
    return np.zeros(3, dtype=np.float32)


@dataclass(slots=True)
class WavInfo:
    """A WAV file's format and where its samples are."""

    rate: int = 0
    width: int = 0  # bytes a sample
    channels: int = 0
    loop_start: int = 0  # -1: no loop
    samples: int = 0
    data_offset: int = 0  # the samples start this many bytes into the file


@dataclass(slots=True)
class SfxCache:
    """A loaded sound: its format, its OpenAL buffer and its statistics."""

    length: int = 0
    loop_start: int = 0
    speed: int = 0
    width: int = 0
    size: int = 0
    sound: "Sound | None" = None
    stereo: int = 0
    # the parts of the sound, in milliseconds: begin <-> attack .. fade <-> end
    begin: int = 0
    end: int = 0
    attack: int = 0
    fade: int = 0
    volume: float = 0  # the average amplitude
    data: Any = None


@dataclass(slots=True)
class Sfx:
    """A sound the client has asked for by name."""

    name: str = ""
    registration_sequence: int = 0
    cache: SfxCache | None = None
    true_name: str | None = None  # an alias's file: a sexed sound falls back to male
    is_silenced_muzzle_flash: bool = False

    def clear(self) -> None:
        self.name = ""
        self.registration_sequence = 0
        self.cache = None
        self.true_name = None
        self.is_silenced_muzzle_flash = False


@dataclass(slots=True)
class PlaySound:
    """A sound started and waiting for its start time (`begin`, in
    milliseconds) to be given a channel."""

    sfx: Sfx | None = None
    volume: float = 0.0
    attenuation: float = 0.0
    entity: int = 0
    entity_channel: int = 0
    fixed_origin: bool = False
    origin: np.ndarray = field(default_factory=_vec3)
    begin: int = 0

    def clear(self) -> None:
        self.sfx = None
        self.volume = self.attenuation = 0.0
        self.entity = self.entity_channel = 0
        self.fixed_origin = False
        self.origin = _vec3()
        self.begin = 0


@dataclass(slots=True)
class Channel:
    """A sound playing."""

    sfx: Sfx | None = None
    end: int = 0  # the time it ends
    pos: int = 0
    entity: int = 0  # the entity it plays from, so it can be replaced
    entity_channel: int = 0
    origin: np.ndarray = field(default_factory=_vec3)  # with fixed_origin
    dist_mult: float = 0.0  # the attenuation's distance multiplier
    master_vol: float = 0  # 0-255
    fixed_origin: bool = False  # the origin, not the entity's
    auto_sound: bool = False  # an entity's looping sound, renewed each frame
    auto_frame: int = 0
    volume: float = 0.0  # the OpenAL gain
    voice: "Voice | None" = None

    def clear(self) -> None:
        self.sfx = None
        self.end = self.pos = self.entity = self.entity_channel = 0
        self.origin = _vec3()
        self.dist_mult = 0.0
        self.master_vol = 0
        self.fixed_origin = self.auto_sound = False
        self.auto_frame = 0
        self.volume = 0.0
        self.voice = None
