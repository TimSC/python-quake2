"""Q2RTX's local fog volumes (fog.c): boxes of uniform or graded fog, set
with the ``fog`` console command, usually from a map's config file, and
cleared when a map loads.

The tracer blends the fog of the two nearest volumes along each camera ray,
around the traced effects (world.comp's ``trace_effects``).
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import numpy as np

from quake2.engine import printing

MAX_FOG_VOLUMES = 8
# Each volume's rows in the frame: its mins and whether it is active, its
# maxs, its colour, and its density as a*x + b*y + c*z + d.
FOG_VOLUME_ROWS = 4
# The faces a graded volume's density falls to zero at, by -f's names.
SOFT_FACES = ("none", "xa", "xb", "ya", "yb", "za", "zb")
# Q2RTX's options: the short name, the long name, and whether it takes an
# argument.
OPTIONS = (
    ("v", "volume", True),
    ("p", "print", False),
    ("r", "reset", False),
    ("R", "reset-all", False),
    ("a", "", True),
    ("b", "", True),
    ("c", "color", True),
    ("d", "distance", True),
    ("f", "softface", True),
    ("h", "help", False),
)
HELP = """\
Usage: fog [options]
Set parameters of a fog volume.
  -v, --volume=<int>      volume index
  -p, --print             print the selected volume to the console
  -r, --reset             reset the selected volume
  -R, --reset-all         reset all volumes
  -a <x,y,z>              first point on the volume diagonal, or 'here'
  -b <x,y,z>              second point on the volume diagonal, or 'here'
  -c, --color=<r,g,b>     fog color
  -d, --distance=<float>  distance at which objects in the fog are 50% visible
  -f, --softface=<face>   face where the density is zero: none, xa, xb, ya, yb, za, zb
  -h, --help              display this message
"""


def _vector() -> list[float]:
    return [0.0, 0.0, 0.0]


@dataclass(slots=True)
class FogVolume:
    """One volume as the command sets it: two corners on a diagonal, its
    colour, the distance that hides half of what is behind it, and the face
    its density falls to zero at (an index into SOFT_FACES)."""

    point_a: list[float] = field(default_factory=_vector)
    point_b: list[float] = field(default_factory=_vector)
    color: list[float] = field(default_factory=_vector)
    half_extinction_distance: float = 0.0
    soft_face: int = 0

    def rows(self) -> np.ndarray | None:
        """The volume's shader rows (vkpt_fog_upload), or None while it is
        flat or has no distance."""
        a = np.asarray(self.point_a, dtype="<f4")
        b = np.asarray(self.point_b, dtype="<f4")
        if self.half_extinction_distance <= 0.0 or np.any(a == b):
            return None
        rows = np.zeros((FOG_VOLUME_ROWS, 4), dtype="<f4")
        rows[0, :3] = np.minimum(a, b)
        rows[0, 3] = 1.0
        rows[1, :3] = np.maximum(a, b)
        rows[2, :3] = self.color
        # exp(-k x) is 0.5 at the half extinction distance
        density = 0.69315 / self.half_extinction_distance
        if not self.soft_face:
            rows[3, 3] = density
            return rows
        # zero at the soft face, the full density at the opposite one
        axis = (self.soft_face - 1) // 2
        zero, full = (a[axis], b[axis]) if self.soft_face & 1 else (b[axis], a[axis])
        slope = density / (full - zero)
        rows[3, axis] = slope
        rows[3, 3] = -zero * slope
        return rows


class FogVolumes:
    """The map's fog volumes and the ``fog`` command that sets them."""

    def __init__(self) -> None:
        self.volumes = [FogVolume() for _ in range(MAX_FOG_VOLUMES)]

    def reset(self) -> None:
        """Clear every volume, as each map load does (vkpt_fog_reset)."""
        self.volumes = [FogVolume() for _ in range(MAX_FOG_VOLUMES)]

    def rows(self) -> np.ndarray:
        """The active volumes' rows packed first, then zeros: the shader
        stops at the first inactive one."""
        rows = np.zeros((MAX_FOG_VOLUMES * FOG_VOLUME_ROWS, 4), dtype="<f4")
        active = [r for r in (volume.rows() for volume in self.volumes) if r is not None]
        for index, volume_rows in enumerate(active):
            rows[index * FOG_VOLUME_ROWS : (index + 1) * FOG_VOLUME_ROWS] = volume_rows
        return rows

    def command(self, args: Sequence[str], view_origin: Callable[[], Sequence[float]]) -> None:
        """fog [options]: Q2RTX's command, its options parsed as Q2PRO's
        Cmd_ParseOptions does. A corner given as 'here' is the view's origin."""
        volume: FogVolume | None = None
        index = -1
        position = 0
        while position < len(args):
            parsed = parse_option(args, position)
            if parsed is None:
                return
            short, argument, position = parsed
            if short == "h":
                printing.printf(HELP)
                return
            if short == "v":
                try:
                    index = int(argument)
                except ValueError:
                    index = -1
                if not 0 <= index < MAX_FOG_VOLUMES:
                    printing.printf(f"WARNING: invalid volume index '{argument}'\n")
                    return
                volume = self.volumes[index]
                continue
            if short == "R":
                self.reset()
                continue
            if volume is None:
                printing.printf("WARNING: volume not specified\n")
                return
            if short == "r":
                volume = self.volumes[index] = FogVolume()
                continue
            if not self._set(volume, index, short, argument, view_origin):
                return

    @staticmethod
    def _set(volume: FogVolume, index: int, short: str, argument: str,
             view_origin: Callable[[], Sequence[float]]) -> bool:
        """Apply one option to the selected volume; False stops the command."""
        match short:
            case "p":
                printing.printf(
                    f"fog -v {index} -a {_triple(volume.point_a)} -b {_triple(volume.point_b)} "
                    f"-c {_triple(volume.color)} -d {volume.half_extinction_distance:.0f} "
                    f"-f {SOFT_FACES[volume.soft_face]}\n"
                )
            case "a" | "b":
                point = ([float(v) for v in view_origin()] if argument == "here"
                         else _floats(argument, 3))
                if point is None:
                    printing.printf(f"WARNING: invalid coordinates '{argument}'\n")
                    return False
                if short == "a":
                    volume.point_a = point
                else:
                    volume.point_b = point
            case "c":
                color = _floats(argument, 3)
                if color is None:
                    printing.printf(f"WARNING: invalid color '{argument}'\n")
                    return False
                volume.color = color
            case "d":
                distance = _floats(argument, 1)
                if distance is None:
                    printing.printf(f"WARNING: invalid distance '{argument}'\n")
                    return False
                volume.half_extinction_distance = distance[0]
            case "f":
                if argument not in SOFT_FACES:
                    printing.printf(f"WARNING: invalid value for softface '{argument}'\n")
                    return False
                volume.soft_face = SOFT_FACES.index(argument)
        return True


def parse_option(args: Sequence[str], position: int) -> tuple[str, str, int] | None:
    """The option at ``position``: its short name, its argument, and where
    the next one starts. None at anything else, having said why."""
    word = args[position]
    if not word.startswith("-") or word == "--":
        return None
    argument: str | None = None
    if word.startswith("--"):
        name, equals, value = word[2:].partition("=")
        option = next((o for o in OPTIONS if o[1] and o[1] == name), None)
        if option is not None and equals:
            if not option[2]:
                printing.printf(f"--{name} does not take an argument.\n")
                return None
            argument = value
    else:
        option = next((o for o in OPTIONS if o[0] == word[1:]), None)
    if option is None:
        printing.printf(f"Unknown option: {word}.\n")
        return None
    position += 1
    if option[2] and argument is None:
        if position == len(args):
            printing.printf(f"Missing argument to {word}.\n")
            return None
        argument = args[position]
        position += 1
    return option[0], argument or "", position


def _floats(text: str, count: int) -> list[float] | None:
    """``count`` comma-separated numbers, as sscanf's "%f,%f,%f" reads them."""
    parts = text.split(",")
    if len(parts) < count:
        return None
    try:
        return [float(part) for part in parts[:count]]
    except ValueError:
        return None


def _triple(values: Sequence[float]) -> str:
    return ",".join(f"{value:.2f}" for value in values)
