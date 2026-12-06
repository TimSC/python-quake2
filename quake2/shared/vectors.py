"""Vector and angle maths shared by the client, server, renderers and game
(Yamagi's shared.c and the vector macros of shared.h).

Vectors are three-float sequences, usually float32 numpy arrays, as the C's
vec3_t. The helpers keep the C's arithmetic exactly: they work element by
element, in float32 where the C does (AngleVectors, VectorNormalize,
VectorLength), and write their results into an output vector the caller
passes, which may be one of the inputs. That keeps the output's type (an
entity's float32 origin stays float32) and the rounding prediction, demos
and the C harnesses depend on.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from collections.abc import MutableSequence, Sequence
from typing import Any

import numpy as np

PITCH = 0  # up and down
YAW = 1  # left and right
ROLL = 2  # falling over

# The zero vector. Shared: never written to.
ORIGIN = np.zeros(3, dtype=np.float32)


def zero_vector() -> np.ndarray:
    """A new zero vector, float32 as the C's vec3_t (one to write to)."""
    return np.zeros(3, dtype=np.float32)


Vector = Sequence[Any]
Out = MutableSequence[Any]

_F32 = np.float32
_DEGREES_TO_RADIANS = math.pi * 2 / 360


def vector_copy(source: Vector, out: Out) -> None:
    out[:] = source[:]


def vector_add(a: Vector, b: Vector, out: Out) -> None:
    out[:] = [a[i] + b[i] for i in range(3)]


def vector_subtract(a: Vector, b: Vector, out: Out) -> None:
    out[:] = [a[i] - b[i] for i in range(3)]


def vector_negate(a: Vector, out: Out) -> None:
    out[0] = -a[0]
    out[1] = -a[1]
    out[2] = -a[2]


def vector_set(out: Out, x: float, y: float, z: float) -> None:
    out[0] = x
    out[1] = y
    out[2] = z


def vector_clear(out: Out) -> None:
    out[0] = 0
    out[1] = 0
    out[2] = 0


def dot_product(a: Vector, b: Vector) -> Any:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross_product(a: Vector, b: Vector, out: Out) -> None:
    out[0] = a[1] * b[2] - a[2] * b[1]
    out[1] = a[2] * b[0] - a[0] * b[2]
    out[2] = a[0] * b[1] - a[1] * b[0]


def vector_ma(a: Vector, scale: float, b: Vector, out: Out) -> None:
    """out = a + scale * b."""
    out[:] = [a[i] + scale * b[i] for i in range(3)]


def vector_scale(a: Vector, scale: float, out: Out) -> None:
    out[:] = [a[i] * scale for i in range(3)]


def vector_length(v: Vector) -> np.float32:
    # the C's sqrtf: the double square root, rounded to a float
    return _F32(math.sqrt((v[0] * v[0]) + (v[1] * v[1]) + (v[2] * v[2])))


def vector_normalize(v: Out) -> np.float32:
    """Makes v a unit vector, in place (the zero vector stays), and returns
    its length."""
    length = _F32(math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]))
    if length:
        inverse = 1 / length
        v[0] *= inverse
        v[1] *= inverse
        v[2] *= inverse
    return length


def vector_normalize_to(v: Vector, out: Out) -> np.float32:
    """out = v as a unit vector; returns v's length."""
    vector_copy(v, out)
    return vector_normalize(out)


def vectors_equal(a: Vector, b: Vector) -> bool:
    return a[0] == b[0] and a[1] == b[1] and a[2] == b[2]


def closest_point_on_bounds(point: Vector, mins: Vector, maxs: Vector, out: Out) -> None:
    for i in range(3):
        if mins[i] > point[i]:
            out[i] = mins[i]
        elif maxs[i] < point[i]:
            out[i] = maxs[i]
        else:
            out[i] = point[i]


def clamp(value: Any, low: Any, high: Any) -> Any:
    """The C's Q_clamp: low if value is under it, high if over."""
    return low if low > value else (high if value > high else value)


def larger(a: Any, b: Any) -> Any:
    """The C's Q_max: b when they are equal (unlike max)."""
    return a if a > b else b


def angle_vectors(angles: Vector, forward: Out | None, right: Out | None,
                  up: Out | None) -> None:
    """The view's forward, right and up vectors for the angles (pitch, yaw,
    roll), each written if given. In float32 scalars, as the C's floats: the
    results match its bit for bit."""
    angle = _F32(float(angles[YAW]) * _DEGREES_TO_RADIANS)
    sy = _F32(math.sin(angle))
    cy = _F32(math.cos(angle))
    angle = _F32(float(angles[PITCH]) * _DEGREES_TO_RADIANS)
    sp = _F32(math.sin(angle))
    cp = _F32(math.cos(angle))
    angle = _F32(float(angles[ROLL]) * _DEGREES_TO_RADIANS)
    sr = _F32(math.sin(angle))
    cr = _F32(math.cos(angle))

    if forward is not None:
        forward[0] = cp * cy
        forward[1] = cp * sy
        forward[2] = -sp
    if right is not None:
        right[0] = -1 * sr * sp * cy + -1 * cr * -sy
        right[1] = -1 * sr * sp * sy + -1 * cr * cy
        right[2] = -1 * sr * cp
    if up is not None:
        up[0] = cr * sp * cy + -sr * -sy
        up[1] = cr * sp * sy + -sr * cy
        up[2] = cr * cp


def vector_to_angles(vector: Vector, angles: Out) -> None:
    """The angles (pitch, yaw, 0) that look along the vector (the C's
    AngleVectors2). The pitch is negated, as the models' angles are."""
    if vector[1] == 0 and vector[0] == 0:
        yaw: float = 0
        pitch: float = 90 if vector[2] > 0 else 270
    else:
        if vector[0]:
            yaw = float(math.atan2(vector[1], vector[0])) * 180 / math.pi
        elif vector[1] > 0:
            yaw = 90
        else:
            yaw = 270
        if yaw < 0:
            yaw += 360
        forward = float(math.sqrt(vector[0] * vector[0] + vector[1] * vector[1]))
        pitch = float(math.atan2(vector[2], forward)) * 180 / math.pi
        if pitch < 0:
            pitch += 360
    angles[PITCH] = -pitch
    angles[YAW] = yaw
    angles[ROLL] = 0


def _project_point_on_plane(out: Out, point: Vector, normal: Vector) -> None:
    denominator = dot_product(normal, normal)
    if denominator == 0.0:
        out[0] = point[0]
        out[1] = point[1]
        out[2] = point[2]
        return
    inverse = 1.0 / denominator
    d = dot_product(normal, point) * inverse
    out[0] = point[0] - d * normal[0] * inverse
    out[1] = point[1] - d * normal[1] * inverse
    out[2] = point[2] - d * normal[2] * inverse


def perpendicular_vector(out: Out, source: Vector) -> None:
    """A unit vector at right angles to the (unit) source vector."""
    # the axis the source is least along
    smallest = 1.0
    axis = 0
    for i in range(3):
        value = abs(source[i])
        if value < smallest:
            axis = i
            smallest = value
    unit = np.zeros(3, dtype=np.float32)
    unit[axis] = 1.0
    _project_point_on_plane(out, unit, source)
    vector_normalize(out)


def _concat_rotations(a: np.ndarray, b: np.ndarray, out: np.ndarray) -> None:
    for i in range(3):
        for j in range(3):
            out[i][j] = a[i][0] * b[0][j] + a[i][1] * b[1][j] + a[i][2] * b[2][j]


def rotate_point_around_vector(out: Out, direction: Vector, point: Vector,
                               degrees: float) -> None:
    """The point turned by degrees around the (unit) direction."""
    vf = np.array(direction[:3], dtype=np.float32)
    vr = np.zeros(3, dtype=np.float32)
    vup = np.zeros(3, dtype=np.float32)
    perpendicular_vector(vr, direction)
    cross_product(vr, vf, vup)

    m = np.zeros((3, 3), dtype=np.float32)
    m[:, 0] = vr
    m[:, 1] = vup
    m[:, 2] = vf
    inverse = m.T.copy()

    radians = (degrees * math.pi) / 180.0
    z_rotation = np.zeros((3, 3), dtype=np.float32)
    z_rotation[0][0] = math.cos(radians)
    z_rotation[0][1] = math.sin(radians)
    z_rotation[1][0] = -math.sin(radians)
    z_rotation[1][1] = math.cos(radians)
    z_rotation[2][2] = 1.0

    temp = np.zeros((3, 3), dtype=np.float32)
    rotation = np.zeros((3, 3), dtype=np.float32)
    _concat_rotations(m, z_rotation, temp)
    _concat_rotations(temp, inverse, rotation)
    for i in range(3):
        out[i] = rotation[i][0] * point[0] + rotation[i][1] * point[1] + rotation[i][2] * point[2]


def lerp_angle(a2: float, a1: float, fraction: float) -> float:
    """From a2 towards a1, the short way round."""
    if a1 - a2 > 180:
        a1 -= 360
    if a1 - a2 < -180:
        a1 += 360
    return a2 + fraction * (a1 - a2)


def angle_mod(a: float) -> float:
    """The angle in [0, 360), at the network's precision."""
    return (360.0 / 65536.0) * (int(a * (65536.0 / 360.0)) & 65535)


def angle_to_short(x: float) -> int:
    """An angle in the network's 16 bits (0 to 65535)."""
    return int(x * 65536 / 360) & 65535


def short_to_angle(x: float) -> float:
    return x * (360.0 / 65536)


def to_short(x: float) -> int:
    """An int truncated to a C short, as storing into a short field does."""
    return ((int(x) + 32768) & 65535) - 32768


def box_on_plane_side(mins: Vector, maxs: Vector, plane: Any) -> int:
    """Which sides of the plane the box is on: 1 in front, 2 behind, 3 both.

    Called over a million times a demo (culling and the leafs a box
    touches), so it works in Python floats: the sums are in doubles rather
    than the C's floats. A plane may carry its normal as a list already
    (`normal_l`, the renderer's frustum)."""
    if plane.type < 3:
        if plane.dist <= mins[plane.type]:
            return 1
        if plane.dist >= maxs[plane.type]:
            return 2
        return 3

    n = plane.normal.tolist() if plane.normal_l is None else plane.normal_l
    if type(mins) is np.ndarray:
        mins = mins.tolist()
    if type(maxs) is np.ndarray:
        maxs = maxs.tolist()
    # the corners nearest and furthest along the normal, by its signs
    bits = plane.signbits
    if bits == 0:
        dist1 = n[0] * maxs[0] + n[1] * maxs[1] + n[2] * maxs[2]
        dist2 = n[0] * mins[0] + n[1] * mins[1] + n[2] * mins[2]
    elif bits == 1:
        dist1 = n[0] * mins[0] + n[1] * maxs[1] + n[2] * maxs[2]
        dist2 = n[0] * maxs[0] + n[1] * mins[1] + n[2] * mins[2]
    elif bits == 2:
        dist1 = n[0] * maxs[0] + n[1] * mins[1] + n[2] * maxs[2]
        dist2 = n[0] * mins[0] + n[1] * maxs[1] + n[2] * mins[2]
    elif bits == 3:
        dist1 = n[0] * mins[0] + n[1] * mins[1] + n[2] * maxs[2]
        dist2 = n[0] * maxs[0] + n[1] * maxs[1] + n[2] * mins[2]
    elif bits == 4:
        dist1 = n[0] * maxs[0] + n[1] * maxs[1] + n[2] * mins[2]
        dist2 = n[0] * mins[0] + n[1] * mins[1] + n[2] * maxs[2]
    elif bits == 5:
        dist1 = n[0] * mins[0] + n[1] * maxs[1] + n[2] * mins[2]
        dist2 = n[0] * maxs[0] + n[1] * mins[1] + n[2] * maxs[2]
    elif bits == 6:
        dist1 = n[0] * maxs[0] + n[1] * mins[1] + n[2] * mins[2]
        dist2 = n[0] * mins[0] + n[1] * maxs[1] + n[2] * maxs[2]
    elif bits == 7:
        dist1 = n[0] * mins[0] + n[1] * mins[1] + n[2] * mins[2]
        dist2 = n[0] * maxs[0] + n[1] * maxs[1] + n[2] * maxs[2]
    else:
        dist1 = dist2 = 0

    sides = 0
    if dist1 >= plane.dist:
        sides = 1
    if dist2 < plane.dist:
        sides |= 2
    return sides


def next_pow2(i: int) -> int:
    """The smallest power of two at least i, as a 32-bit unsigned (0 past
    2**31)."""
    if not i:
        return 1
    i -= 1
    if i & (1 << 31):
        return 0
    i |= i >> 1
    i |= i >> 2
    i |= i >> 4
    i |= i >> 8
    i |= i >> 16
    return (i + 1) & 0xFFFFFFFF


def next_pow2_above(i: int) -> int:
    """The smallest power of two greater than i."""
    return next_pow2(i + 1)
