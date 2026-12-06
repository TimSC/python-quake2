"""The helpers every part of the engine shares (Yamagi's shared.c and
shared.h): the vector and angle maths, to the float32 bit as the C computes
it (prediction and demos depend on it), the token parser, the string and
info-string helpers, and the structs' copies."""

import numpy as np
import pytest

from quake2.shared import infostring, vectors, text as stringlib
from quake2.shared.collision import Plane, Trace
from quake2.shared.game_api import EntityState, MAX_STATS, PlayerState
from quake2.shared.limits import MAX_TOKEN_CHARS
from quake2.shared.movement import PmType, UserCmd


def _hex(vector: np.ndarray) -> list[str]:
    return [float(x).hex() for x in vector]


def _vec(*values: float) -> np.ndarray:
    return np.array(values, dtype=np.float32)


@pytest.mark.parametrize(("angles", "forward", "right", "up"), [
    ((0, 0, 0),
     ["0x1.0000000000000p+0", "0x0.0p+0", "-0x0.0p+0"],
     ["0x0.0p+0", "-0x1.0000000000000p+0", "-0x0.0p+0"],
     ["0x0.0p+0", "0x0.0p+0", "0x1.0000000000000p+0"]),
    ((30, 45, 10),
     ["0x1.3988e00000000p-1", "0x1.3988e00000000p-1", "-0x1.0000000000000p-1"],
     ["0x1.451ad40000000p-1", "-0x1.83f8e00000000p-1", "-0x1.33fc620000000p-3"],
     ["0x1.e245f00000000p-2", "0x1.cd9b880000000p-3", "0x1.b4ab2e0000000p-1"]),
    ((-80.5, 270.25, -33),
     ["0x1.7996620000000p-11", "-0x1.5203a20000000p-3", "0x1.f8fa6e0000000p-1"],
     ["-0x1.ae98680000000p-1", "0x1.1127920000000p-1", "0x1.7031ea0000000p-4"],
     ["0x1.15012a0000000p-1", "0x1.a8b9200000000p-1", "0x1.1b7c3a0000000p-3"]),
    ((90, 0, 0),
     ["-0x1.777a5c0000000p-25", "-0x0.0p+0", "-0x1.0000000000000p+0"],
     ["0x0.0p+0", "-0x1.0000000000000p+0", "0x0.0p+0"],
     ["0x1.0000000000000p+0", "0x0.0p+0", "-0x1.777a5c0000000p-25"]),
])
def test_angle_vectors_are_the_cs_floats(angles: tuple[float, float, float], forward: list[str],
                                         right: list[str], up: list[str]) -> None:
    out = [np.zeros(3, dtype=np.float32) for _ in range(3)]
    vectors.angle_vectors(_vec(*angles), *out)
    assert [_hex(v) for v in out] == [forward, right, up]
    # any of them may be left out
    only_right = np.zeros(3, dtype=np.float32)
    vectors.angle_vectors(_vec(*angles), None, only_right, None)
    assert _hex(only_right) == right


def test_normalize_and_length() -> None:
    v = _vec(3, 4, 12)
    length = vectors.vector_normalize(v)
    assert type(length) is np.float32 and float(length) == 13.0
    assert _hex(v) == ["0x1.d89d8c0000000p-3", "0x1.3b13b20000000p-2", "0x1.d89d8c0000000p-1"]
    zero = _vec(0, 0, 0)
    assert vectors.vector_normalize(zero) == 0 and not zero.any()
    length = vectors.vector_length(_vec(1.1, 2.2, 3.3))
    assert type(length) is np.float32 and float(length).hex() == "0x1.0769a40000000p+2"
    out = np.zeros(3, dtype=np.float32)
    assert vectors.vector_normalize_to(_vec(0, 0, 2), out) == 2.0
    assert out.tolist() == [0, 0, 1]


def test_scaled_adds_write_into_the_output() -> None:
    out = np.zeros(3, dtype=np.float32)
    vectors.vector_ma(_vec(1, 2, 3), 0.1, _vec(0.3, 0.7, 1.9), out)
    assert _hex(out) == ["0x1.07ae140000000p+0", "0x1.08f5c20000000p+1", "0x1.9851ec0000000p+1"]
    vectors.vector_scale(_vec(0.3, 0.7, 1.9), 1 / 3, out)
    assert _hex(out) == ["0x1.99999c0000000p-4", "0x1.ddddde0000000p-3", "0x1.4444440000000p-1"]
    # the output may be an input, and keeps its type
    v = _vec(1, 2, 3)
    vectors.vector_ma(v, 2, v, v)
    assert v.dtype == np.float32 and v.tolist() == [3, 6, 9]


def test_small_vector_operations() -> None:
    out = np.zeros(3, dtype=np.float32)
    vectors.vector_add(_vec(1, 2, 3), _vec(4, 5, 6), out)
    assert out.tolist() == [5, 7, 9]
    vectors.vector_subtract(_vec(1, 2, 3), _vec(4, 5, 6), out)
    assert out.tolist() == [-3, -3, -3]
    vectors.vector_copy(_vec(7, 8, 9), out)
    assert out.tolist() == [7, 8, 9]
    vectors.vector_negate(_vec(1, -2, 3), out)
    assert out.tolist() == [-1, 2, -3]
    vectors.vector_set(out, 1, 2, 3)
    assert out.tolist() == [1, 2, 3]
    vectors.vector_clear(out)
    assert out.tolist() == [0, 0, 0]
    assert vectors.dot_product(_vec(1, 2, 3), _vec(4, 5, 6)) == 32
    vectors.cross_product(_vec(1, 0, 0), _vec(0, 1, 0), out)
    assert out.tolist() == [0, 0, 1]
    assert vectors.vectors_equal(_vec(1, 2, 3), [1, 2, 3])
    assert not vectors.vectors_equal(_vec(1, 2, 3), _vec(1, 2, 4))
    vectors.closest_point_on_bounds(_vec(-5, 1, 9), _vec(0, 0, 0), _vec(4, 4, 4), out)
    assert out.tolist() == [0, 1, 4]


def test_angles() -> None:
    assert [vectors.angle_mod(a) for a in (0, 359.99, -1, 720.5)] == [
        0.0, 359.989013671875, 359.000244140625, 0.4998779296875]
    # the short way round
    assert [vectors.lerp_angle(a, b, f) for a, b, f in ((350, 10, 0.5), (10, 350, 0.25),
                                                       (0, 90, 0.5))] == [360.0, 5.0, 45.0]
    angles = np.zeros(3, dtype=np.float32)
    vectors.vector_to_angles(_vec(1, 1, 1), angles)
    assert _hex(angles) == ["-0x1.1a1d780000000p+5", "0x1.6800000000000p+5", "0x0.0p+0"]
    vectors.vector_to_angles(_vec(0, 0, -5), angles)
    assert angles.tolist() == [-270, 0, 0]
    assert vectors.angle_to_short(90) == 16384 and vectors.angle_to_short(-90) == 49152
    assert vectors.short_to_angle(16384) == 90.0
    assert vectors.to_short(49152) == -16384 and vectors.to_short(-32769) == 32767


def test_rotations() -> None:
    point = np.zeros(3, dtype=np.float32)
    vectors.rotate_point_around_vector(point, _vec(0, 0, 1), _vec(1, 0, 0), 90)
    assert _hex(point) == ["0x1.1a62640000000p-54", "0x1.0000000000000p+0", "0x0.0p+0"]
    vectors.perpendicular_vector(point, _vec(0, 0, 1))
    assert point.tolist() == [1, 0, 0]


def _plane(normal: tuple[float, float, float], dist: float, type_: int) -> Plane:
    plane = Plane()
    plane.normal = _vec(*normal)
    plane.dist = dist
    plane.type = type_
    plane.signbits = sum(1 << i for i in range(3) if normal[i] < 0)
    return plane


def test_box_on_plane_side() -> None:
    mins, maxs = _vec(-1, -1, -1), _vec(1, 1, 1)
    # axial: in front, behind, across
    assert vectors.box_on_plane_side(mins, maxs, _plane((1, 0, 0), -2, 0)) == 1
    assert vectors.box_on_plane_side(mins, maxs, _plane((0, 1, 0), 2, 1)) == 2
    assert vectors.box_on_plane_side(mins, maxs, _plane((0, 0, 1), 0, 2)) == 3
    # any other plane, by its sign bits
    diagonal = (-0.6, 0.8, 0.0)
    assert vectors.box_on_plane_side(mins, maxs, _plane(diagonal, -2, 3)) == 1
    assert vectors.box_on_plane_side(mins, maxs, _plane(diagonal, 2, 3)) == 2
    assert vectors.box_on_plane_side(mins, maxs, _plane(diagonal, 0, 3)) == 3
    # lists, as the renderer's frustum planes keep their normals
    plane = _plane(diagonal, 0.5, 3)
    plane.normal_l = list(diagonal)
    assert vectors.box_on_plane_side([0, 0, 0], [1, 1, 1], plane) == 3


def test_parse() -> None:
    text = '  hello "a b" // a comment\n x "unclosed'
    tokens = []
    cursor: int | None = 0
    while True:
        token, cursor = stringlib.parse_token(text, cursor)
        if cursor is None:
            break
        tokens.append(token)
    assert tokens == ["hello", "a b", "x", "unclosed"]
    assert stringlib.parse_token(None, 0) == ("", None)
    # a token as long as the buffer is dropped
    assert stringlib.parse_token("x" * MAX_TOKEN_CHARS, 0)[0] == ""
    assert stringlib.parse_token("x" * 1023, 0)[0] == "x" * 1023


def test_c_number_parsing() -> None:
    assert [stringlib.parse_int(s) for s in (" 12abc", "-3", "+4", "x", "")] == [12, -3, 4, 0, 0]
    assert [stringlib.parse_float(s) for s in ("1e3x", ".5", "  -2.5.1", "e5", "7")] == [
        1000.0, 0.5, -2.5, 0.0, 7.0]


def test_strings() -> None:
    assert stringlib.caseless_equal("Base1", "bASE1")
    assert not stringlib.caseless_equal("base1", "base2")
    assert not stringlib.caseless_equal(None, "x")
    assert stringlib.caseless_equal("A", "a")
    assert stringlib.find_caseless("Hello World", "WORLD") == "World"
    assert stringlib.find_caseless("Hello", "x") is None
    assert stringlib.delete("abcdef", 1, 2) == "adef"
    assert stringlib.delete("abc", 2, 5) == "abc"
    # inserted only if it fits the buffer's size, with its terminator
    assert stringlib.insert("abc", "XY", 1, 10) == ("aXYbc", 2)
    assert stringlib.insert("abc", "XY", 1, 5) == ("abc", 0)
    assert stringlib.is_digits("0123") and not stringlib.is_digits("1a")
    assert stringlib.is_digits("")
    assert stringlib.find_first_of("players/male\\a", "/\\") == 7
    assert stringlib.find_last_of("players/male\\a", "/\\") == 12
    assert stringlib.find_first_of("abc", "/") is None
    assert stringlib.word_count("  a bb\tc\n") == 3 and stringlib.word_count("") == 0


def test_paths() -> None:
    # up to the first dot, as the C's
    assert stringlib.strip_extension("a.b/c.txt") == "a"
    assert stringlib.split_extension("maps/base1.bsp") == ("maps/base1", "bsp")
    assert stringlib.split_extension("maps/a.b/c") == ("maps/a.b/c", None)
    assert stringlib.split_extension("") == ("", None)
    assert stringlib.file_extension("x.tar.gz") == "gz"
    assert stringlib.file_extension(".cfg") == ""
    assert stringlib.file_extension("noext") == ""


def test_powers_of_two() -> None:
    assert [vectors.next_pow2(i) for i in (0, 1, 5, 64, 2**31 + 1)] == [1, 1, 8, 64, 0]
    assert vectors.next_pow2_above(64) == 128


def test_info_strings() -> None:
    s = ""
    s = infostring.set_value_for_key(s, "name", "Player")
    s = infostring.set_value_for_key(s, "skin", "male/grunt")
    s = infostring.set_value_for_key(s, "hand", "2")
    assert s == "\\name\\Player\\skin\\male/grunt\\hand\\2"
    assert infostring.value_for_key(s, "skin") == "male/grunt"
    assert infostring.value_for_key(s, "nam") == ""
    assert infostring.value_for_key(s, "x") == ""
    # a key set again moves to the end
    s = infostring.set_value_for_key(s, "skin", "female/athena")
    assert s == "\\name\\Player\\hand\\2\\skin\\female/athena"
    s = infostring.remove_key(s, "name")
    assert s == "\\hand\\2\\skin\\female/athena"
    # refused: the string is kept
    assert infostring.set_value_for_key(s, "bad;key", "1") == s
    assert infostring.set_value_for_key(s, "k", 'a"b') == s
    assert infostring.set_value_for_key(s, "k" * 64, "1") == s
    # an empty value removes the key
    assert infostring.set_value_for_key(s, "hand", "") == "\\skin\\female/athena"
    assert infostring.is_valid("abc") and not infostring.is_valid("a;b")
    # the string's limit: what doesn't fit isn't added
    full = infostring.set_value_for_key("", "a", "x" * 63)
    for key in "bcdefgh":
        full = infostring.set_value_for_key(full, key, "x" * 63)
    assert len(full) == 8 * 66 - 66 and infostring.value_for_key(full, "h") == ""


def test_trace_copy_is_a_struct_copy() -> None:
    trace = Trace()
    trace.endpos[:] = (1, 2, 3)
    trace.plane.normal[:] = (0, 0, 1)
    trace.ent = object()
    copy = trace.copy()
    copy.endpos[0] = 9
    copy.plane.normal[0] = 9
    assert trace.endpos[0] == 1 and trace.plane.normal[0] == 0
    # the surface and the entity are pointers
    assert copy.surface is trace.surface and copy.ent is trace.ent


def test_entity_and_player_states() -> None:
    state = EntityState()
    state.origin[:] = (1, 2, 3)
    state.modelindex2 = 5
    other = EntityState()
    other.copy_from(state)
    state.origin[0] = 9
    assert other.origin.tolist() == [1, 2, 3] and other.modelindex2 == 5
    player = PlayerState()
    player.stats[3] = 7
    player.fov = 120
    player.clear()
    assert player.stats == [0] * MAX_STATS and player.fov == 90
    assert player.pmove.pm_type == PmType.NORMAL
    command = UserCmd()
    command.angles[1] = 4
    command.reset()
    assert command.angles == [0, 0, 0]
