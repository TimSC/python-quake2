"""The platform layer (Yamagi's backends/unix/main.c and system.c): the
command line options the argument parser can't take, the clock, the
terminal, the user's directories, file helpers, the game module and the
fatal exit.

The clock's start, the terminal and the config directory are the process's,
as the C's.
"""

import fnmatch
import os
import select
import sys
import time
from dataclasses import dataclass
from typing import Any, NoReturn

from quake2.client import main as cl_main
from quake2.engine import frame, printing, protocol, shared
from quake2.engine.engine import engine
from quake2.game import main as g_main

# The port's own config directory (~/.yq2py), so its configs and saves don't
# replace those of a Yamagi Quake II install in ~/.yq2. -cfgdir works as
# Yamagi's.
PORT_CFGDIRNAME_SHORT = "yq2py"


@dataclass(slots=True)
class Platform:
    cfgdir: str = protocol.CFGDIRNAME
    custom_cfgdir: bool = False  # -cfgdir: ~/<cfgdir>
    home: str = ""  # the config directory, once made
    nostdout: Any = None  # the cvar
    stdin_active: bool = True  # until stdin ends
    clock_start: int | None = None  # nanoseconds, at the first reading


def set_custom_cfgdir(directory: str) -> None:
    platform = engine.platform
    platform.cfgdir = directory[:shared.MAX_OSPATH - 1]
    platform.custom_cfgdir = True


# ------------------------------------------------------------ the clock


def microseconds() -> int:
    """Microseconds since the first reading (the monotonic clock), from 1000:
    neither this nor milliseconds() ever gives 0."""
    platform = engine.platform
    now = time.monotonic_ns()
    if platform.clock_start is None:
        platform.clock_start = now - 1_000_000
    return (now - platform.clock_start) // 1000


def milliseconds() -> int:
    """The same clock as microseconds(), which the main loop runs on."""
    return microseconds() // 1000


def sleep(nanoseconds: int) -> None:
    time.sleep(nanoseconds / 1_000_000_000)


# ---------------------------------------------------------- the terminal


def console_input() -> str | None:
    """A line typed on the terminal, if one is waiting: a dedicated server's,
    or the game's with Q2STDIN=1 (scripts drive the game through it)."""
    platform = engine.platform
    dedicated = engine.frame_cvars.dedicated
    if (dedicated is None or not dedicated.value) and os.environ.get("Q2STDIN") != "1":
        return None
    if not platform.stdin_active:
        return None
    try:
        readable, _, _ = select.select([0], [], [], 0)
    except (OSError, ValueError):
        return None
    if 0 not in readable:
        return None
    text = os.read(0, 256)
    if not text:  # the end of stdin
        platform.stdin_active = False
        return None
    return text[:-1].decode("latin-1")  # without the newline


def console_output(text: str) -> None:
    platform = engine.platform
    if platform.nostdout is not None and platform.nostdout.value:
        return
    print(text, end="")


# ------------------------------------------------------- leaving

def error(message: str) -> NoReturn:
    """A fatal error: shuts down and exits with the message."""
    cl_main.shutdown()
    frame.shutdown()
    sys.stderr.write(f"Error: {message}\n")
    sys.exit(1)


def quit_game() -> NoReturn:
    cl_main.shutdown()
    frame.shutdown()
    sys.stdout.flush()  # _exit doesn't flush Python's buffered stdout
    os._exit(0)


# --------------------------------------------------------------- files


def find_files(path: str) -> list[str]:
    """The entries of a directory matching a pattern ("dir/*.pak"), without
    . and .., in the directory's order."""
    base, _, pattern = path.rpartition("/")
    if not base and "/" not in path:
        base, pattern = path, "*"
    if pattern == "*.*":
        pattern = "*"
    try:
        names = os.listdir(base)
    except OSError:
        return []
    return [f"{base}/{name}" for name in names
            if name not in (".", "..") and (not pattern or fnmatch.fnmatchcase(name, pattern))]


def make_dir(path: str) -> None:
    """Makes the directory if it isn't there: a fatal error if it can't."""
    if not os.path.isdir(path):
        try:
            os.mkdir(path, 0o755)
        except OSError:
            printing.error(shared.ERR_FATAL, "Couldn't create dir %s\n", path)


def home_dir() -> str | None:
    """The config directory (~/.yq2py/, or ~/<cfgdir>/ with -cfgdir), made if
    needed; None without a HOME."""
    platform = engine.platform
    if not platform.home:
        home = os.environ.get("HOME")
        if not home:
            return None
        if platform.custom_cfgdir:
            platform.home = f"{home}/{platform.cfgdir}/"
        else:
            platform.home = f"{home}/.{PORT_CFGDIRNAME_SHORT}/"
    make_dir(platform.home)
    return platform.home


def rename(source: str, target: str) -> bool:
    """Whether the file was renamed."""
    try:
        os.rename(source, target)
    except OSError:
        return False
    return True


def remove(path: str) -> None:
    """Removes a file; one that isn't there is fine."""
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError as err:
        printing.printf("%s: remove %s: %s\n", "Sys_Remove", path, err.strerror)


def remove_dir(path: str) -> None:
    """Removes a directory and the files in it (not its subdirectories')."""
    if not os.path.isdir(path):
        return
    try:
        names = os.listdir(path)
    except OSError:
        return
    for name in names:
        try:
            os.remove(f"{path}/{name}")
        except OSError:
            pass
    try:
        os.rmdir(path)
    except OSError:
        pass


def realpath(path: str) -> str | None:
    if not os.path.exists(path):
        printing.printf("Couldn't get realpath for %s\n", path)
        return None
    return os.path.realpath(path)


# ------------------------------------------------------------ the game


def get_game_api(imports: Any) -> Any:
    """The game's exports. Yamagi loads the game library from the search
    path; here the game is a package."""
    return g_main.get_game_api(imports)


def unload_game() -> None:
    """Nothing to unload: the game stays imported."""


# ---------------------------------------------------------------- main


def _parse_options(argv: list[str]) -> bool:
    """The options the argument parser can't take: -portable, -datadir and
    -cfgdir. False (with a message) for a bad one."""
    for i, arg in enumerate(argv):
        value = argv[i + 1] if i != len(argv) - 1 else None
        if arg == "-portable":
            engine.frame_state.is_portable = True
        elif arg == "-datadir":
            if value is None:
                print("-datadir needs an argument")
                return False
            if not os.path.exists(value):
                print(f"-datadir {value} could not be found")
                return False
            if not os.path.isdir(value):
                print(f"-datadir {value} is not a directory")
                return False
            engine.filesystem.datadir = os.path.realpath(value)
        elif arg == "-cfgdir":
            if value is None:
                print("-cfgdir needs an argument")
                return False
            set_custom_cfgdir(value)
    return True


def main() -> int:
    platform = engine.platform
    if not _parse_options(sys.argv):
        return 1
    frame.init()
    platform.nostdout = engine.cvars.get("nostdout", "0", 0)
    # Yamagi's init runs the main loop; here it returns first, so nostdout
    # is set. The music, the audio device and the window are released on
    # this thread, also when an interrupt or a test unwinds the loop.
    try:
        frame.main_loop()
    finally:
        try:
            cl_main.shutdown()
        finally:
            frame.shutdown()
    return 0
