"""Starts the game: `python main.py` with Yamagi Quake II's command line."""

import sys

from quake2.platform import system

if __name__ == "__main__":
    sys.exit(system.main())
