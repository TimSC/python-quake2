"""The Ogg Vorbis decoder (SoundFile), without game data or an audio device."""

import io
import unittest

import numpy as np
import soundfile

from quake2.client.sound.vorbis import INVALID_STREAM, VorbisError, VorbisStream


class VorbisTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rate = 22050
        t = np.arange(4097) / self.rate
        self.data = np.column_stack(
            (0.5 * np.sin(2 * np.pi * 440 * t), 0.25 * np.sin(2 * np.pi * 880 * t))
        )
        encoded = io.BytesIO()
        soundfile.write(encoded, self.data, self.rate, format="OGG", subtype="VORBIS")
        self.encoded = encoded.getvalue()
        self.expected, _ = soundfile.read(io.BytesIO(self.encoded), dtype="int16", always_2d=True)

    def test_stream_seek_and_eof(self) -> None:
        decoder = VorbisStream.from_bytes(self.encoded)
        self.assertEqual((decoder.sample_rate, decoder.channels), (self.rate, 2))
        self.assertEqual(len(decoder), len(self.data))
        try:
            chunks = []
            buffer = np.full(257, -12345, dtype=np.int16)
            while True:
                frames = decoder.read(buffer)
                self.assertEqual(buffer[-1], -12345)  # incomplete frames stay untouched
                if frames == 0:
                    break
                chunks.append(buffer[: frames * 2].copy())
            np.testing.assert_array_equal(np.concatenate(chunks), self.expected.reshape(-1))
            self.assertEqual(decoder.tell(), len(self.data))
            self.assertTrue(decoder.seek(123))
            self.assertEqual(decoder.tell(), 123)
            frames = decoder.read(buffer[:256])
            np.testing.assert_array_equal(
                buffer[: frames * 2], self.expected[123 : 123 + frames].reshape(-1)
            )
            self.assertFalse(decoder.seek(-1))
        finally:
            decoder.close()
        self.assertTrue(decoder.handle.closed)

    def test_handle_ownership_and_invalid_input(self) -> None:
        for owned in (False, True):
            for data in (self.encoded, b"not an ogg file"):
                handle = io.BytesIO(data)
                if data == self.encoded:
                    VorbisStream(handle, owned).close()
                else:
                    with self.assertRaises(VorbisError) as caught:
                        VorbisStream(handle, owned)
                    self.assertEqual(caught.exception.code, INVALID_STREAM)
                self.assertEqual(handle.closed, owned)
                handle.close()

    def test_mono_and_non_vorbis(self) -> None:
        for format_, subtype in (("OGG", "VORBIS"), ("WAV", "PCM_16")):
            handle = io.BytesIO()
            soundfile.write(handle, self.data[:, 0], self.rate, format=format_, subtype=subtype)
            handle.seek(0)
            if format_ == "OGG":
                decoder = VorbisStream(handle, True)
                self.assertEqual(decoder.channels, 1)
                self.assertEqual(decoder.read(np.zeros(100, dtype=np.int16)), 100)
                decoder.close()
            else:
                with self.assertRaises(VorbisError):
                    VorbisStream(handle, True)
            self.assertTrue(handle.closed)


if __name__ == "__main__":
    unittest.main()
