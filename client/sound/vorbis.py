"""Ogg Vorbis decoding with SoundFile (libsndfile), in place of Yamagi's
stb_vorbis: the music streams and .ogg sounds."""

import io
from typing import BinaryIO

import numpy as np
import soundfile

INVALID_STREAM = 34  # stb_vorbis's error number for a stream it can't decode


class VorbisError(Exception):
    """The file isn't an Ogg Vorbis stream. `code` is stb_vorbis's error
    number, which the music player's messages show."""

    def __init__(self, code: int = INVALID_STREAM) -> None:
        super().__init__(f"not a valid Ogg Vorbis stream (error {code})")
        self.code = code


class VorbisStream:
    """A decoder reading a file's samples as interleaved 16 bit ints."""

    def __init__(self, handle: BinaryIO, owns_handle: bool) -> None:
        """Opens the stream; raises VorbisError if it isn't Ogg Vorbis. If it
        owns the handle, it closes it, on failure too."""
        try:
            source = soundfile.SoundFile(handle, mode="r")
        except (soundfile.SoundFileError, OSError):
            if owns_handle:
                handle.close()
            raise VorbisError from None
        if source.format != "OGG" or source.subtype != "VORBIS":
            source.close()
            if owns_handle:
                handle.close()
            raise VorbisError
        self.source: soundfile.SoundFile | None = source
        self.handle = handle
        self.owns_handle = owns_handle
        self.sample_rate: int = source.samplerate
        self.channels: int = source.channels

    @classmethod
    def from_bytes(cls, data: bytes) -> "VorbisStream":
        return cls(io.BytesIO(bytes(data)), True)

    def __len__(self) -> int:
        """The length in samples (a sample has a value for each channel)."""
        assert self.source is not None
        return len(self.source)

    def read(self, buffer: np.ndarray) -> int:
        """Decodes into the int16 buffer as many whole samples as fit; returns
        how many (0 at the end)."""
        assert self.source is not None
        data = self.source.read(len(buffer) // self.channels, dtype="int16", always_2d=True)
        buffer[:data.size] = data.reshape(-1)
        return len(data)

    def tell(self) -> int:
        assert self.source is not None
        return self.source.tell()

    def seek(self, sample: int) -> bool:
        assert self.source is not None
        if sample < 0 or sample > len(self.source):
            return False
        try:
            self.source.seek(sample)
        except (soundfile.SoundFileError, OSError):
            return False
        return True

    def close(self) -> None:
        if self.source is None:
            return
        self.source.close()
        if self.owns_handle:
            self.handle.close()
        self.source = None
