"""What Yamagi's build system sets (as -D flags for the engine and the game
alike): the system, the architecture and the date of the build. Here Python
finds them. They name the game in its version string, and the save games
are checked against the system and architecture.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import platform
import time

YQ2OSTYPE = platform.system()
BUILD_DATE = time.strftime("%b %d %Y")
YQ2ARCH = {"x86_64": "x86_64", "AMD64": "x86_64", "aarch64": "arm64", "arm64": "arm64",
           "i386": "x86", "i686": "x86"}.get(platform.machine(), platform.machine())
