"""The part of HandmadeMath (Yamagi's gl3 uses its header) that gl3 needs:
4x4 matrices and small vectors as float32 numpy arrays.

A matrix is indexed as HandmadeMath's ``Elements[column][row]``, so the
functions read as the C's. Row after row, that array is GL's column-major
order: it is uploaded with a plain ``flatten()``. numpy's ``@`` works on the
transposed matrices, so ``multiply(left, right)`` is ``right @ left``.
"""

import math

import numpy as np

PI32 = 3.14159265359  # HandmadeMath's, which the angles are converted with


def to_radians(degrees: float) -> float:
    return degrees * (PI32 / 180.0)


def vec3(x: float, y: float, z: float) -> np.ndarray:
    return np.array([x, y, z], dtype=np.float32)


def vec4(x: float, y: float, z: float, w: float) -> np.ndarray:
    return np.array([x, y, z, w], dtype=np.float32)


def matrix(diagonal: float = 0.0) -> np.ndarray:
    """A matrix with diagonal on its diagonal (1.0: the identity)."""
    result = np.zeros((4, 4), dtype=np.float32)
    if diagonal:
        np.fill_diagonal(result, diagonal)
    return result


def normalize(a: np.ndarray) -> np.ndarray:
    a = np.asarray(a, dtype=np.float32)
    length = math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])
    if length > 0:
        a = a / length
    return a


def multiply(left: np.ndarray, right: np.ndarray) -> np.ndarray:
    """left * right ((L R)^T = R^T L^T, as the arrays are transposed)."""
    return np.matmul(right, left).astype(np.float32)


def orthographic(left: float, right: float, bottom: float, top: float, near: float,
                 far: float) -> np.ndarray:
    result = matrix(1.0)
    result[0][0] = 2.0 / (right - left)
    result[1][1] = 2.0 / (top - bottom)
    result[2][2] = -2.0 / (far - near)
    result[3][0] = -(right + left) / (right - left)
    result[3][1] = -(top + bottom) / (top - bottom)
    result[3][2] = -(far + near) / (far - near)
    return result


def perspective(fov: float, aspect_ratio: float, near: float, far: float) -> np.ndarray:
    result = matrix()
    tan_theta_over_2 = math.tan(fov * (PI32 / 360.0))
    result[0][0] = 1.0 / tan_theta_over_2
    result[1][1] = aspect_ratio / tan_theta_over_2
    result[2][3] = -1.0
    result[2][2] = (near + far) / (near - far)
    result[3][2] = (2.0 * near * far) / (near - far)
    result[3][3] = 0.0
    return result


def translate(translation: np.ndarray) -> np.ndarray:
    result = matrix(1.0)
    result[3][0:3] = translation[0:3]
    return result


def rotate(angle: float, axis: np.ndarray) -> np.ndarray:
    """A rotation by angle degrees around axis."""
    result = matrix(1.0)
    ax, ay, az = normalize(axis)[:3]
    sin_theta = math.sin(to_radians(angle))
    cos_theta = math.cos(to_radians(angle))
    cos_value = 1.0 - cos_theta

    result[0][0] = (ax * ax * cos_value) + cos_theta
    result[0][1] = (ax * ay * cos_value) + (az * sin_theta)
    result[0][2] = (ax * az * cos_value) - (ay * sin_theta)

    result[1][0] = (ay * ax * cos_value) - (az * sin_theta)
    result[1][1] = (ay * ay * cos_value) + cos_theta
    result[1][2] = (ay * az * cos_value) + (ax * sin_theta)

    result[2][0] = (az * ax * cos_value) + (ay * sin_theta)
    result[2][1] = (az * ay * cos_value) - (ax * sin_theta)
    result[2][2] = (az * az * cos_value) + cos_theta
    return result
