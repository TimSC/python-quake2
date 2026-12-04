"""gl3's vertex records and polygons. The records are numpy dtypes with the
C structs' layout, so an array of them is the vertex buffer's data (and
``dtype.fields`` gives the offsets).

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from dataclasses import dataclass, field

import numpy as np

# brushes, sprites, the sky and more (44 bytes)
BRUSH_VERTEX = np.dtype([
    ("pos", "<f4", 3),
    ("texCoord", "<f4", 2),
    ("lmTexCoord", "<f4", 2),  # the lightmap's (not always used)
    ("normal", "<f4", 3),
    ("lightFlags", "<u4"),  # bit i set: dynamic light i lights the surface
])

# alias models (36 bytes)
ALIAS_VERTEX = np.dtype([
    ("pos", "<f4", 3),
    ("texCoord", "<f4", 2),
    ("color", "<f4", 4),
])


@dataclass(slots=True)
class Poly:
    num_verts: int = 4
    flags: int = 0  # SURF_UNDERWATER
    vertices: np.ndarray = field(init=False)

    def __post_init__(self) -> None:
        self.vertices = np.zeros(self.num_verts, dtype=BRUSH_VERTEX)
