"""SZ_Print: strings appended to a message join over their terminating 0, as the C."""

# imported the way the game imports the client (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.engine import protocol
from quake2.engine.messages import SizeBuffer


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


def buffer(size=256):
    buf = SizeBuffer()
    buf.init(size)
    return buf


def test_the_writes_bytes():
    buf = buffer()
    buf.write_byte(300)  # the low 8 bits, as the C
    buf.write_char(-2)
    buf.write_short(-2)
    buf.write_long(-2)
    buf.write_float(1.5)
    buf.write_string("hi")
    buf.write_string(None)
    assert bytes(buf.data) == (b"\x2c\xfe" + b"\xfe\xff" + b"\xfe\xff\xff\xff"
                               + b"\x00\x00\xc0\x3f" + b"hi\0" + b"\0")


def test_reading_back():
    buf = buffer()
    buf.write_char(-5)
    buf.write_byte(200)
    buf.write_short(-300)
    buf.write_long(70000)
    buf.write_float(0.25)
    buf.write_string("base1")
    buf.write_pos((1.5, -2.25, 8))
    buf.write_angle(90)
    buf.write_angle16(45)
    buf.write_config_string(33, "line\nnext")
    buf.begin_reading()
    assert (buf.read_char(), buf.read_byte(), buf.read_short(), buf.read_long()) == (
        -5, 200, -300, 70000)
    assert buf.read_float() == 0.25 and buf.read_string() == "base1"
    pos = [0.0, 0.0, 0.0]
    buf.read_pos(pos)
    assert pos == [1.5, -2.25, 8.0]  # in 1/8 units
    assert buf.read_angle() == 90 and abs(buf.read_angle16() - 45) < 0.01
    assert buf.read_short() == 33 and buf.read_string_line() == "line"
    assert buf.read_string() == "next"
    # past the end: -1, as the C
    assert buf.read_byte() == -1 and buf.read_short() == -1 and buf.read_string() == ""


def test_the_signed_and_unsigned_longs():
    buf = buffer()
    buf.write_long(-1)
    buf.write_long(-1)
    buf.begin_reading()
    assert buf.read_long() == 0xFFFFFFFF and buf.read_slong() == -1


def test_a_direction_is_its_nearest_normal():
    import numpy as np

    from quake2.engine import messages

    buf = buffer()
    up = np.array([0, 0, 1], dtype=np.float32)
    buf.write_dir(up)
    buf.write_dir(None)
    buf.begin_reading()
    out = np.zeros(3, dtype=np.float32)
    buf.read_dir(out)
    assert out[2] > 0.99 and len(messages.VERTEX_NORMALS) == protocol.NUMVERTEXNORMALS
    assert buf.read_byte() == 0
    assert messages.config_string_size("abc") == 7
