"""The CCITT CRC and the move commands' check byte."""

import pytest

from quake2.engine import crc


def test_the_ccitt_crc():
    assert crc.crc_block(b"123456789") == 0x29B1  # CRC-16/CCITT-FALSE's check value
    assert crc.crc_block(b"") == 0xFFFF
    assert crc.CRC_TABLE[:4] == (0x0000, 0x1021, 0x2042, 0x3063)


# recorded from the C-style module this replaced, over DATA: (start,
# length, sequence, byte)
DATA = bytes((i * 37 + 11) & 255 for i in range(80))
RECORDED = [
    (2, 7, 1234, 246),
    (0, 60, 44366, 136),
    (5, 61, 54460, 41),
    (1, 0, 3, 233),
    (9, 30, 1019, 252),
]


@pytest.mark.parametrize("start, length, sequence, byte", RECORDED)
def test_the_check_byte(start, length, sequence, byte):
    assert crc.sequence_crc_byte(DATA, start, length, sequence) == byte


def test_the_check_byte_takes_60_bytes_at_most():
    data = bytes(range(70))
    assert crc.sequence_crc_byte(data, 0, 61, 5) == crc.sequence_crc_byte(data, 0, 60, 5)
    # the sequence picks the table's bytes
    assert crc.sequence_crc_byte(data, 0, 10, 1) != crc.sequence_crc_byte(data, 0, 10, 2)
