"""The gyro settings' ranges and choices, as Yamagi's gyro.h has them.

The menu clamps the gyro cvars to these. The cvar values are the numbers of
the enums, stored in the config file.
"""

from enum import IntEnum

DEFAULT_ACCEL = 1.0  # the accelerometer's magnitude at rest: 1 g

# (min, max, step) of each setting; RWS is real world sensitivity
SENSITIVITY = (0.0, 20.0, 0.1)  # RWS
TIGHTEN_THRESHOLD = (0.0, 50.0, 0.5)  # degrees a second
SMOOTH_THRESHOLD = (0.0, 50.0, 0.5)  # degrees a second
SMOOTH_WINDOW = (0.0, 0.5)  # seconds
ACCEL_MULTIPLIER = (1.0, 20.0, 0.1)  # times the RWS
ACCEL_THRESHOLD = (0.0, 300.0, 5.0)  # degrees a second


class GyroSpace(IntEnum):
    LOCAL = 0
    PLAYER = 1
    WORLD = 2


class LocalRoll(IntEnum):
    OFF = 0
    ON = 1
    INVERT = 2
