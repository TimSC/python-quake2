"""The engine's printing and errors (Yamagi's common/clientserver.c): every
message goes to the console, the terminal and the log file (or to a remote
command's reply while one runs); an error drops the game to the console, or
ends the process.

The format strings are the C's printf ones (``%s``, ``%i``): the messages,
the console's and the log's, stay the C's.

The printing goes to the process's ``ConsoleOutput``, which the engine
installs when it's made: a process-wide singleton on purpose, as the C's,
since there's one terminal and one log, and every part of the engine prints
(723 calls), as a logging module would.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import sys
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from quake2.engine import errors
from quake2.engine.protocol import ERR_DISCONNECT, ERR_DROP, PRINT_ALL, PRINT_DEVELOPER
from quake2.platform import system

if TYPE_CHECKING:
    from quake2.engine.engine import Engine

MAXPRINTMSG = 4096

# the unprintable characters, as the terminal and the log show them
UNPRINTABLE = {c: " " for c in range(32) if c < ord("\t") or c > ord("\r")}
UNPRINTABLE.update({0x10: "[", 0x11: "]", 0x1D: "-", 0x1F: "-", 0x1E: "="})


class ConsoleOutput:
    """Where the printing goes. One for the process, as the C's: there's one
    console, one terminal and one log, whether the client or the server
    prints."""

    def __init__(self, engine: "Engine") -> None:
        self.engine = engine
        self.logfile: Any = None
        self.logfile_active: Any = None  # the logfile cvar: 1 buffered, 2 flushed, 3 appended
        self.color_terminal: Any = None  # the colorterminal cvar
        # a remote command's reply (rcon, sv's status): the text is gathered
        # and flushed in packets
        self.rd_target = 0
        self.rd_buffer: str | None = None
        self.rd_buffersize = 0
        self.rd_flush: Callable[[int, str], None] | None = None
        # an error being handled, and its message: an error while one is
        # handled ends the process
        self.in_error = False
        self.error_message = ""

    def begin_redirect(self, target: int, buffersize: int,
                       flush: Callable[[int, str], None]) -> None:
        if not target or not buffersize or flush is None:
            return
        self.rd_target = target
        self.rd_buffer = ""
        self.rd_buffersize = buffersize
        self.rd_flush = flush

    def end_redirect(self) -> None:
        self.rd_flush(self.rd_target, self.rd_buffer)
        self.rd_target = 0
        self.rd_buffer = None
        self.rd_buffersize = 0
        self.rd_flush = None

    def vprintf(self, print_level: int, fmt: str, args: tuple) -> None:
        developer = self.engine.frame_cvars.developer
        if print_level == PRINT_DEVELOPER and (developer is None or not developer.value):
            return  # don't confuse non-developers with techie stuff...
        msg = (fmt % args) if args else fmt
        msg = msg[:MAXPRINTMSG - 1]

        if self.rd_target:
            if len(msg) + len(self.rd_buffer) > self.rd_buffersize - 1:
                self.rd_flush(self.rd_target, self.rd_buffer)
                self.rd_buffer = ""
            self.rd_buffer += msg
            return

        self.engine.client.console.console_print(msg)

        # the terminal: the colour marker skipped where it shows colours, the
        # unprintable characters replaced
        colour_marker = msg[:1] in ("\x01", "\x02")
        skip = 1 if colour_marker and self.color_terminal is not None \
            and self.color_terminal.value else 0
        msg = msg[:skip] + msg[skip:].translate(UNPRINTABLE)
        system.console_output(msg)
        self._log(msg)

    def _log(self, msg: str) -> None:
        if self.logfile_active is None or not self.logfile_active.value:
            return
        if msg[:1] in ("\x01", "\x02"):
            msg = " " + msg[1:]  # remove the colour marker
        if self.logfile is None:
            name = f"{self.engine.filesystem.gamedir}/qconsole.log"
            try:
                self.logfile = open(name, "a" if self.logfile_active.value > 2 else "w")
            except OSError:
                self.logfile = None
        if self.logfile is not None:
            self.logfile.write(msg)
            if self.logfile_active.value > 1:
                self.logfile.flush()  # force it to save every time

    def close_log(self) -> None:
        if self.logfile is not None:
            self.logfile.close()
            self.logfile = None


# The process's output: the engine installs its own when it's made.
_output: ConsoleOutput | None = None


def install(output: ConsoleOutput) -> None:
    """Sends the printing to an engine's output."""
    global _output
    _output = output


def _current() -> ConsoleOutput:
    if _output is None:
        raise RuntimeError("no engine to print to: make an Engine first")
    return _output


def begin_redirect(target: int, buffersize: int, flush: Callable[[int, str], None]) -> None:
    _current().begin_redirect(target, buffersize, flush)


def end_redirect() -> None:
    _current().end_redirect()


def vprintf(print_level: int, fmt: str, args: tuple) -> None:
    _current().vprintf(print_level, fmt, args)


def printf(fmt: str, *args: Any) -> None:
    """Printed everywhere: the console, the terminal, the log."""
    _current().vprintf(PRINT_ALL, fmt, args)


def dprintf(fmt: str, *args: Any) -> None:
    """Printed only with the developer cvar set."""
    _current().vprintf(PRINT_DEVELOPER, fmt, args)


def mdprintf(fmt: str, *args: Any) -> None:
    """Printed only with the modder or the developer cvar set."""
    cvars = _current().engine.frame_cvars
    if ((cvars.modder is None or not cvars.modder.value)
            and (cvars.developer is None or not cvars.developer.value)):
        return
    printf("%s", ((fmt % args) if args else fmt)[:MAXPRINTMSG - 1])


def print_byte_order() -> None:
    """The start-up's report of the machine's byte order (the C's
    Swap_Init, which the engine and each renderer call)."""
    printf("Byte ordering: %s endian\n\n", sys.byteorder)


def error(code: int, fmt: str, *args: Any) -> None:
    """An error: a disconnect or a drop shuts the server and the client's
    game down and raises (the frame loop catches it, as the C's longjmp);
    a fatal one ends the process."""
    output = _current()
    engine = output.engine
    if output.in_error:
        system.error(engine, f"recursive error after: {output.error_message}")
    output.in_error = True
    msg = ((fmt % args) if args else fmt)[:MAXPRINTMSG - 1]
    output.error_message = msg

    if code == ERR_DISCONNECT:
        engine.client.connection.drop()
        output.in_error = False
        raise errors.DisconnectError(msg)
    if code == ERR_DROP:
        printf("********************\nERROR: %s\n********************\n", msg)
        engine.server.shutdown(f"Server crashed: {msg}\n", False)
        engine.client.connection.drop()
        output.in_error = False
        raise errors.DropError(msg)

    engine.server.shutdown(f"Server fatal crashed: {msg}\n", False)
    engine.client.shutdown()
    output.close_log()
    system.error(engine, msg)
    output.in_error = False


def quit_game() -> None:
    engine = _current().engine
    printf("\n----------- shutting down ----------\n")
    engine.server.shutdown("Server quit\n", False)
    system.quit_game(engine)
