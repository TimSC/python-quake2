"""SZ_Print: strings appended to a message join over their terminating 0, as the C."""

# imported the way the game imports the client (through the platform layer)
import backends.unix.system  # noqa: F401
from common import szone
from common.header import common as common_h


def message(*parts):
    buf = common_h.sizebuf_t()
    szone.SZ_Init(buf, 64)
    szone.SZ_Write(buf, b"\x04")  # clc_stringcmd
    for part in parts:
        szone.SZ_Print(buf, part)
    return buf


def test_print_joins_strings():
    # a forwarded command: its name, then " ", then the arguments
    buf = message("xecho", " ", "hello")
    assert bytes(buf.data[:buf.cursize]) == b"\x04xecho hello\0"
    assert len(buf.data) == buf.cursize  # nothing past the end to go out with the packet


def test_print_after_bytes_and_latin1():
    buf = message("caf\xe9")
    szone.SZ_Write(buf, b"\x01")
    szone.SZ_Print(buf, "x")
    assert bytes(buf.data) == b"\x04caf\xe9\0\x01x\0"
