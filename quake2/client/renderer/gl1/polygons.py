"""gl1's polygons: rows of floats (xyz, the texture's st, the lightmap's st).

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from dataclasses import dataclass, field

import numpy as np

VERTEX_SIZE = 7


@dataclass(slots=True)
class Poly:
    num_verts: int = 0
    flags: int = 0  # SURF_UNDERWATER
    verts: np.ndarray = field(
        default_factory=lambda: np.zeros((4, VERTEX_SIZE), dtype=np.float32))
