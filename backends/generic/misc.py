"""The platform's small helpers (Yamagi's backends/generic/misc.c).

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import functools
import os
import sys


@functools.cache
def binary_dir() -> str:
    """The program's directory, with a trailing slash: main.py's (the C's
    executable's), where the -portable files go."""
    return os.path.dirname(os.path.abspath(sys.argv[0] if sys.argv and sys.argv[0] else ".")) + "/"
