"""The command line's arguments (Yamagi's COM_*Argv), and the info strings'
printing.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from common import clientserver
from common.header import shared

MAX_NUM_ARGVS = 50


class CommandLine:
    """The arguments, those already used blanked ("+set" ones, read early)."""

    def __init__(self) -> None:
        self.args: list[str] = []

    def load(self, argv: list[str]) -> None:
        if len(argv) > MAX_NUM_ARGVS:
            clientserver.Com_Error(shared.ERR_FATAL, "argc > MAX_NUM_ARGVS")
        # an argument as long as a token is dropped, as the C
        self.args = [arg if arg is not None and len(arg) < shared.MAX_TOKEN_CHARS else ""
                     for arg in argv]

    @property
    def count(self) -> int:
        return len(self.args)

    def get(self, index: int) -> str:
        return self.args[index] if 0 <= index < len(self.args) else ""

    def clear(self, index: int) -> None:
        if 0 <= index < len(self.args):
            self.args[index] = ""


# The process's command line.
command_line = CommandLine()


def info_print(info: str) -> None:
    """An info string's keys and values, the keys padded to 20."""
    parts = info[1:].split("\\") if info.startswith("\\") else info.split("\\")
    if len(parts) % 2 and parts[-1] == "":
        parts.pop()  # nothing after the last value's separator
    for i in range(0, len(parts), 2):
        clientserver.Com_Printf("%s", parts[i].ljust(20))
        if i + 1 >= len(parts):
            clientserver.Com_Printf("MISSING VALUE\n")
            return
        clientserver.Com_Printf("%s\n", parts[i + 1])
