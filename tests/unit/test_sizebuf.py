"""SZ_Print: strings appended to a message join over their terminating 0, as the C."""

# imported the way the game imports the client (through the platform layer)
import backends.unix.system  # noqa: F401
from common.header import common as common_h
from common.sizebuf import SizeBuffer


def message(*parts):
    buf = SizeBuffer()
    buf.init(64)
    buf.write(b"\x04")  # clc_stringcmd
    for part in parts:
        buf.append_text(part)
    return buf


def test_print_joins_strings():
    # a forwarded command: its name, then " ", then the arguments
    buf = message("xecho", " ", "hello")
    assert bytes(buf.data[:buf.cursize]) == b"\x04xecho hello\0"
    assert len(buf.data) == buf.cursize  # nothing past the end to go out with the packet


def test_print_after_bytes_and_latin1():
    buf = message("caf\xe9")
    buf.write(b"\x01")
    buf.append_text("x")
    assert bytes(buf.data) == b"\x04caf\xe9\0\x01x\0"
