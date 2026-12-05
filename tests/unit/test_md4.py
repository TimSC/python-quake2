"""MD4 and the checksum the maps are compared by."""

import pytest

from quake2.engine import md4


@pytest.mark.parametrize("data, digest", [
    (b"", "31d6cfe0d16ae931b73c59d7e0c089c0"),  # RFC 1320's test suite
    (b"abc", "a448017aaf21d8525fc10ae87aa6729d"),
    (b"message digest", "d9130a8164549fe818874806e1c7014b"),
    (b"1234567890" * 8, "e33b4ddc9c38f2199c3e7b164fcc0536"),
])
def test_the_rfc_vectors(data, digest):
    assert md4.md4(data).hex() == digest


def test_the_block_checksum():
    digest = md4.md4(b"abc")
    words = [int.from_bytes(digest[i:i + 4], "little") for i in range(0, 16, 4)]
    assert md4.block_checksum(b"abc") == words[0] ^ words[1] ^ words[2] ^ words[3]
