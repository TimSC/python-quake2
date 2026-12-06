"""The collision model's structs the game sees (Yamagi's shared.h): planes,
surfaces, inline models and traces.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from quake2.shared.vectors import zero_vector


@dataclass(slots=True, eq=False)
class Plane:
    """A plane: points p with normal . p == dist."""

    normal: np.ndarray = field(default_factory=zero_vector)
    dist: float = 0.0
    type: int = 0  # 0 to 2: along that axis, for the quick side tests
    signbits: int | None = None  # the normal's negative axes: x 1, y 2, z 4
    pad: list[Any] = field(default_factory=lambda: [None, None])
    # The normal as a list of Python floats for mathlib.box_on_plane_side(),
    # set only for the renderer's frustum (None: use the normal).
    normal_l: list[float] | None = None



@dataclass(slots=True, eq=False)
class InlineModel:
    """A map's brush model ("*1", ...) to collide with."""

    mins: np.ndarray = field(default_factory=zero_vector)
    maxs: np.ndarray = field(default_factory=zero_vector)
    origin: np.ndarray = field(default_factory=zero_vector)  # for sounds or lights
    headnode: int | None = None



@dataclass(slots=True, eq=False)
class CollisionSurface:
    """A surface a trace hits: its texture's name, flags and value."""

    name: str = ""  # empty as the C's zeroed statics (the null surface's)
    flags: int = 0
    value: int = 0



@dataclass(slots=True, eq=False)
class MapSurface:
    """A map's surface: the one traces see, and the texture's full name."""

    c: CollisionSurface = field(default_factory=CollisionSurface)
    rname: str | None = None



@dataclass(slots=True, eq=False)
class Trace:
    """A box swept through the world, and what it hit."""

    allsolid: bool = False  # all in a solid: the plane isn't valid
    startsolid: bool = False  # it started in a solid
    fraction: float = 1.0  # of the move done; 1.0: nothing hit
    endpos: np.ndarray = field(default_factory=zero_vector)
    plane: Plane = field(default_factory=Plane)  # the surface's normal where it hit
    surface: CollisionSurface = field(default_factory=CollisionSurface)
    contents: int = 0  # the contents on the other side
    ent: Any = None  # the entity hit (not set by the collision model)

    def copy(self) -> "Trace":
        """A copy, as the C's struct assignment: the plane by value, the
        surface and the entity by reference."""
        plane = Plane(np.array(self.plane.normal, dtype=np.float32), self.plane.dist,
                      self.plane.type, self.plane.signbits, list(self.plane.pad))
        return Trace(self.allsolid, self.startsolid, self.fraction,
                     np.array(self.endpos, dtype=np.float32), plane, self.surface,
                     self.contents, self.ent)
