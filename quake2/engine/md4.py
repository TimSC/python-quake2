"""MD4 (RFC 1320), and the checksum Quake II makes of it (Yamagi's
common/md4.c): a map's checksum, which the client and server compare, and
the PCX palette check. Python's hashlib may not have MD4 (OpenSSL 3 drops
it), so it's here.

Public domain C implementation of RFC 1320 by Steven Fuller.
"""

import struct

M = 0xFFFFFFFF
INIT_STATE = (0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476)


def _transform(state: tuple[int, int, int, int], block: bytes,
               offset: int) -> tuple[int, int, int, int]:
    # written out: a call for each of the 48 steps is too slow over a whole
    # map
    a, b, c, d = state
    x = struct.unpack_from("<16I", block, offset)
    # round 1
    a = (a + ((b & c) | (~b & d)) + x[0]) & M
    a = ((a << 3) | (a >> 29)) & M
    d = (d + ((a & b) | (~a & c)) + x[1]) & M
    d = ((d << 7) | (d >> 25)) & M
    c = (c + ((d & a) | (~d & b)) + x[2]) & M
    c = ((c << 11) | (c >> 21)) & M
    b = (b + ((c & d) | (~c & a)) + x[3]) & M
    b = ((b << 19) | (b >> 13)) & M
    a = (a + ((b & c) | (~b & d)) + x[4]) & M
    a = ((a << 3) | (a >> 29)) & M
    d = (d + ((a & b) | (~a & c)) + x[5]) & M
    d = ((d << 7) | (d >> 25)) & M
    c = (c + ((d & a) | (~d & b)) + x[6]) & M
    c = ((c << 11) | (c >> 21)) & M
    b = (b + ((c & d) | (~c & a)) + x[7]) & M
    b = ((b << 19) | (b >> 13)) & M
    a = (a + ((b & c) | (~b & d)) + x[8]) & M
    a = ((a << 3) | (a >> 29)) & M
    d = (d + ((a & b) | (~a & c)) + x[9]) & M
    d = ((d << 7) | (d >> 25)) & M
    c = (c + ((d & a) | (~d & b)) + x[10]) & M
    c = ((c << 11) | (c >> 21)) & M
    b = (b + ((c & d) | (~c & a)) + x[11]) & M
    b = ((b << 19) | (b >> 13)) & M
    a = (a + ((b & c) | (~b & d)) + x[12]) & M
    a = ((a << 3) | (a >> 29)) & M
    d = (d + ((a & b) | (~a & c)) + x[13]) & M
    d = ((d << 7) | (d >> 25)) & M
    c = (c + ((d & a) | (~d & b)) + x[14]) & M
    c = ((c << 11) | (c >> 21)) & M
    b = (b + ((c & d) | (~c & a)) + x[15]) & M
    b = ((b << 19) | (b >> 13)) & M
    # round 2
    a = (a + ((b & c) | (b & d) | (c & d)) + x[0] + 0x5A827999) & M
    a = ((a << 3) | (a >> 29)) & M
    d = (d + ((a & b) | (a & c) | (b & c)) + x[4] + 0x5A827999) & M
    d = ((d << 5) | (d >> 27)) & M
    c = (c + ((d & a) | (d & b) | (a & b)) + x[8] + 0x5A827999) & M
    c = ((c << 9) | (c >> 23)) & M
    b = (b + ((c & d) | (c & a) | (d & a)) + x[12] + 0x5A827999) & M
    b = ((b << 13) | (b >> 19)) & M
    a = (a + ((b & c) | (b & d) | (c & d)) + x[1] + 0x5A827999) & M
    a = ((a << 3) | (a >> 29)) & M
    d = (d + ((a & b) | (a & c) | (b & c)) + x[5] + 0x5A827999) & M
    d = ((d << 5) | (d >> 27)) & M
    c = (c + ((d & a) | (d & b) | (a & b)) + x[9] + 0x5A827999) & M
    c = ((c << 9) | (c >> 23)) & M
    b = (b + ((c & d) | (c & a) | (d & a)) + x[13] + 0x5A827999) & M
    b = ((b << 13) | (b >> 19)) & M
    a = (a + ((b & c) | (b & d) | (c & d)) + x[2] + 0x5A827999) & M
    a = ((a << 3) | (a >> 29)) & M
    d = (d + ((a & b) | (a & c) | (b & c)) + x[6] + 0x5A827999) & M
    d = ((d << 5) | (d >> 27)) & M
    c = (c + ((d & a) | (d & b) | (a & b)) + x[10] + 0x5A827999) & M
    c = ((c << 9) | (c >> 23)) & M
    b = (b + ((c & d) | (c & a) | (d & a)) + x[14] + 0x5A827999) & M
    b = ((b << 13) | (b >> 19)) & M
    a = (a + ((b & c) | (b & d) | (c & d)) + x[3] + 0x5A827999) & M
    a = ((a << 3) | (a >> 29)) & M
    d = (d + ((a & b) | (a & c) | (b & c)) + x[7] + 0x5A827999) & M
    d = ((d << 5) | (d >> 27)) & M
    c = (c + ((d & a) | (d & b) | (a & b)) + x[11] + 0x5A827999) & M
    c = ((c << 9) | (c >> 23)) & M
    b = (b + ((c & d) | (c & a) | (d & a)) + x[15] + 0x5A827999) & M
    b = ((b << 13) | (b >> 19)) & M
    # round 3
    a = (a + (b ^ c ^ d) + x[0] + 0x6ED9EBA1) & M
    a = ((a << 3) | (a >> 29)) & M
    d = (d + (a ^ b ^ c) + x[8] + 0x6ED9EBA1) & M
    d = ((d << 9) | (d >> 23)) & M
    c = (c + (d ^ a ^ b) + x[4] + 0x6ED9EBA1) & M
    c = ((c << 11) | (c >> 21)) & M
    b = (b + (c ^ d ^ a) + x[12] + 0x6ED9EBA1) & M
    b = ((b << 15) | (b >> 17)) & M
    a = (a + (b ^ c ^ d) + x[2] + 0x6ED9EBA1) & M
    a = ((a << 3) | (a >> 29)) & M
    d = (d + (a ^ b ^ c) + x[10] + 0x6ED9EBA1) & M
    d = ((d << 9) | (d >> 23)) & M
    c = (c + (d ^ a ^ b) + x[6] + 0x6ED9EBA1) & M
    c = ((c << 11) | (c >> 21)) & M
    b = (b + (c ^ d ^ a) + x[14] + 0x6ED9EBA1) & M
    b = ((b << 15) | (b >> 17)) & M
    a = (a + (b ^ c ^ d) + x[1] + 0x6ED9EBA1) & M
    a = ((a << 3) | (a >> 29)) & M
    d = (d + (a ^ b ^ c) + x[9] + 0x6ED9EBA1) & M
    d = ((d << 9) | (d >> 23)) & M
    c = (c + (d ^ a ^ b) + x[5] + 0x6ED9EBA1) & M
    c = ((c << 11) | (c >> 21)) & M
    b = (b + (c ^ d ^ a) + x[13] + 0x6ED9EBA1) & M
    b = ((b << 15) | (b >> 17)) & M
    a = (a + (b ^ c ^ d) + x[3] + 0x6ED9EBA1) & M
    a = ((a << 3) | (a >> 29)) & M
    d = (d + (a ^ b ^ c) + x[11] + 0x6ED9EBA1) & M
    d = ((d << 9) | (d >> 23)) & M
    c = (c + (d ^ a ^ b) + x[7] + 0x6ED9EBA1) & M
    c = ((c << 11) | (c >> 21)) & M
    b = (b + (c ^ d ^ a) + x[15] + 0x6ED9EBA1) & M
    b = ((b << 15) | (b >> 17)) & M
    return (state[0] + a) & M, (state[1] + b) & M, (state[2] + c) & M, (state[3] + d) & M


def md4(data: bytes | bytearray) -> bytes:
    """The 16-byte digest."""
    length = len(data)
    padded = bytes(data) + b"\x80" + bytes((55 - length) % 64)
    padded += struct.pack("<Q", (length << 3) & 0xFFFFFFFFFFFFFFFF)
    state = INIT_STATE
    for offset in range(0, len(padded), 64):
        state = _transform(state, padded, offset)
    return struct.pack("<4I", *state)


def block_checksum(data: bytes | bytearray) -> int:
    """The digest's four words xored (the C's Com_BlockChecksum)."""
    a, b, c, d = struct.unpack("<4I", md4(data))
    return a ^ b ^ c ^ d
