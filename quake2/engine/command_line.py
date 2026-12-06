"""The command line's arguments (Yamagi's COM_*Argv).

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from quake2.engine import printing
from quake2.engine.protocol import ERR_FATAL
from quake2.shared.limits import MAX_TOKEN_CHARS

MAX_NUM_ARGVS = 50


class CommandLine:
    """The arguments, those already used blanked ("+set" ones, read early)."""

    def __init__(self) -> None:
        self.args: list[str] = []

    def load(self, argv: list[str]) -> None:
        if len(argv) > MAX_NUM_ARGVS:
            printing.error(ERR_FATAL, "argc > MAX_NUM_ARGVS")
        # an argument as long as a token is dropped, as the C
        self.args = [arg if arg is not None and len(arg) < MAX_TOKEN_CHARS else ""
                     for arg in argv]

    @property
    def count(self) -> int:
        return len(self.args)

    def get(self, index: int) -> str:
        return self.args[index] if 0 <= index < len(self.args) else ""

    def clear(self, index: int) -> None:
        if 0 <= index < len(self.args):
            self.args[index] = ""
