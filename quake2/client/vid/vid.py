"""The video layer between the client and the renderers (Yamagi's vid/vid.c):
loading, restarting and falling back between the renderers, the video modes,
screenshots, and the client's calls on the renderer, which do nothing while
none is loaded.

`video` and `display` are the process's, as there is one window.
"""

import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from PIL import Image

from quake2.client import scene, state
from quake2.client.renderer import dispatch, interface
from quake2.client.vid import window
from quake2.engine import printing
from quake2.engine.protocol import ERR_FATAL, PRINT_ALL
from quake2.shared.game_api import CVAR_ARCHIVE
from quake2.shared.text import parse_int

if TYPE_CHECKING:
    from quake2.client.main import Client
    from quake2.engine.cvars import CvarRegistry

# ------------------------------------------------------------ screenshots

SCREENSHOT_FORMATS = ("tga", "bmp", "png", "jpg")


# ---------------------------------------------------------------- modes


@dataclass(frozen=True, slots=True)
class VideoMode:
    description: str
    width: int
    height: int


_SIZES = ((320, 240), (400, 300), (512, 384), (640, 400), (640, 480), (800, 500), (800, 600),
          (960, 720), (1024, 480), (1024, 640), (1024, 768), (1152, 768), (1152, 864),
          (1280, 800), (1280, 720), (1280, 960), (1280, 1024), (1366, 768), (1440, 900),
          (1600, 1200), (1680, 1050), (1920, 1080), (1920, 1200), (2048, 1536), (2560, 1080),
          (2560, 1440), (2560, 1600), (3440, 1440), (3840, 1600), (3840, 2160), (4096, 2160),
          (5120, 2880), (1600, 900))
# r_mode's modes; the video menu's (videomenu.MODES) must match
MODES = [VideoMode(f"Mode {i:2d}: {w:4d}x{h}" if w >= 1000 else f"Mode {i:2d}:  {w}x{h}", w, h)
         for i, (w, h) in enumerate(_SIZES)]


def _list_modes_command() -> None:
    """vid_listmodes and r_listmodes."""
    printing.printf("Supported video modes (r_mode):\n")
    for mode in MODES:
        printing.printf(f"  {mode.description}\n")
    printing.printf("  Mode -1: r_customwidth x r_customheight\n")


def mode_size(mode: int) -> tuple[int, int] | None:
    """The width and height of an r_mode, None for an unknown one."""
    if mode < 0 or mode >= len(MODES):
        return None
    return MODES[mode].width, MODES[mode].height


def _mode_info(mode: int) -> tuple[bool, int, int]:
    """The renderers' Vid_GetModeInfo: (known, width, height)."""
    size = mode_size(mode)
    return (False, 0, 0) if size is None else (True, *size)


# ------------------------------------------------- loading the renderer

# the order to fall back through when a renderer won't load
RENDERER_ORDER = ("gl3", "gles3", "gl1", "gles1", "soft")


@dataclass(slots=True)
class Display:
    """The size the client draws at."""

    width: int = 0
    height: int = 0


@dataclass(slots=True)
class VideoCvars:
    gamma: Any
    fullscreen: Any
    renderer: Any


class Video:
    """The window's video: the renderer loaded in it, restarted on request.

    The client is given at init: a renderer change reloads its models and
    lets its keys up.
    """

    client: "Client"

    def __init__(self) -> None:
        self.cvars: VideoCvars | None = None  # registered by init
        # the loaded renderer's entry points, None when none is loaded
        self.renderer: interface.Renderer | None = None
        self.restart = scene.RestartKind.UNDEF  # a renderer's request

    def request_restart(self, kind: scene.RestartKind) -> None:
        """A renderer asks for a restart."""
        self.restart = kind

    def _restart_command(self) -> None:
        """vid_restart."""
        assert self.cvars is not None
        if self.restart == scene.RestartKind.UNDEF:
            self.cvars.fullscreen.modified = True
        else:
            self.restart = scene.RestartKind.FULL

    def shutdown_renderer(self) -> None:
        if self.renderer is not None:
            self.renderer.shutdown()
            window.game_window.shutdown_graphics()
            self.renderer = None
            self.client.temp_entities.clear_models()

    def _load_renderer(self) -> bool:
        """Loads and starts the renderer vid_renderer names."""
        assert self.cvars is not None
        self.shutdown_renderer()
        printing.printf("----- refresher initialization -----\n")
        name = self.cvars.renderer.string
        library = f"ref_{name}.so"  # Yamagi's library: the messages name it
        printing.printf(f"Loading library: {library}\n")
        if not has_renderer(name):
            printing.printf(f"Library {library} cannot be found!\n")
            return False

        loaded = dispatch.get_renderer().get_ref_api(self._renderer_imports())
        self.renderer = loaded
        if loaded.api_version != interface.API_VERSION:
            printing.printf(f"{library} has incompatible api_version {loaded.api_version}!\n")
            self.shutdown_renderer()
            return False
        if not loaded.init():
            self.shutdown_renderer()
            printing.printf(f"ERROR: Loading {library} as rendering backend failed.\n")
            printing.printf("------------------------------------\n\n")
            return False
        self.client.keys.mark_all_up()  # no key stays down over the change
        printing.printf(f"Successfully loaded {library} as rendering backend.\n")
        printing.printf("------------------------------------\n\n")
        return True

    def check_changes(self) -> None:
        """Restarts the renderer if one asked or vid_fullscreen changed,
        falling back through the others if it won't load."""
        assert self.cvars is not None
        # renderers still use vid_fullscreen to ask for a restart
        if self.restart == scene.RestartKind.UNDEF:
            kind = scene.RestartKind.NO
            if self.cvars.fullscreen.modified:
                kind = scene.RestartKind.FULL
                self.cvars.fullscreen.modified = False
        else:
            kind = self.restart
            self.restart = scene.RestartKind.NO
        if kind == scene.RestartKind.FULL:
            # the sound would lose its timing while the client waits
            self.client.sound.stop_all_sounds()
            self.client.level.refresh_prepped = False
            self.client.level.cinematic_palette_active = False
            self.client.persistent.disable_screen = True
            while not self._load_renderer():
                name = self.cvars.renderer.string
                following = RENDERER_ORDER.index(name) + 1 if name in RENDERER_ORDER else 0
                if following == len(RENDERER_ORDER):
                    printing.error(ERR_FATAL, "No usable renderer found!\n")
                    return
                printing.printf(f"Retrying with {RENDERER_ORDER[following]}...\n")
                self.client.engine.cvars.set("vid_renderer", RENDERER_ORDER[following])
            self.client.persistent.disable_screen = False
        elif kind == scene.RestartKind.PARTIAL:
            self.client.level.refresh_prepped = False

    def init(self, client: "Client") -> None:
        """Start the video for the client: its cvars, commands, window and
        renderer."""
        self.client = client
        # The port's default renderer is gl1 (Yamagi's is gl3). Q2_RENDERER
        # forces one for the tests; it is set, as other modules register the
        # cvar with its default first.
        self.cvars = VideoCvars(
            gamma=self.client.engine.cvars.get("vid_gamma", "1", CVAR_ARCHIVE),
            fullscreen=self.client.engine.cvars.get("vid_fullscreen", "0", CVAR_ARCHIVE),
            renderer=self.client.engine.cvars.get("vid_renderer", "gl1", CVAR_ARCHIVE))
        forced = os.environ.get("Q2_RENDERER", "")
        if forced:
            self.client.engine.cvars.set("vid_renderer", forced)
        self.client.engine.commands.add_command("vid_restart", self._restart_command)
        self.client.engine.commands.add_command("vid_listmodes", _list_modes_command)
        self.client.engine.commands.add_command("r_listmodes", _list_modes_command)  # as r_mode
        # the window system's support, not the renderer
        if not window.game_window.init(self.client.engine):
            printing.error(ERR_FATAL, "Couldn't initialize the graphics subsystem!\n")
        self.check_changes()

    def shutdown(self) -> None:
        self.shutdown_renderer()
        window.game_window.shutdown()

    def _renderer_imports(self) -> scene.RefImport:
        """What the client gives a renderer."""

        ri = scene.RefImport()
        ri.add_command = self.client.engine.commands.add_command
        ri.argc = self.client.engine.commands.argc
        ri.argv = self.client.engine.commands.arg
        ri.execute_text = self.client.engine.commands.execute_text
        ri.add_config_file = self.client.engine.commands.add_config_file
        ri.remove_command = self.client.engine.commands.remove_command
        ri.cvar_get = self.client.engine.cvars.get
        ri.cvar_set = self.client.engine.cvars.set
        ri.cvar_set_value = self.client.engine.cvars.set_value
        ri.free_file = self.client.engine.filesystem.free_file
        ri.load_file = self.client.engine.filesystem.load_file
        ri.add_pack = self.client.engine.filesystem.add_pack
        ri.remove_pack = self.client.engine.filesystem.remove_pack
        ri.error = printing.error
        ri.mode_info = _mode_info
        ri.menu_init = self.client.menus.video.init
        ri.write_screenshot = self.write_screenshot
        ri.request_restart = self.request_restart
        # console output (only some renderer messages)
        ri.print = _print
        # Yamagi's, for gl3
        ri.init_graphics = window.game_window.init_graphics
        ri.desktop_mode = window.game_window.desktop_mode
        ri.paused_by_command = self.paused_by_command
        ri.set_hud_alpha = self.client.screen.set_hud_alpha
        return ri

    def paused_by_command(self) -> bool:
        """Whether the game is paused with the view in play: the pause
        command's (Q2RTX's cl_paused 2), not a menu's or the console's,
        which set paused too in a single player game."""
        return (self.client.engine.cvars.value("paused") != 0
                and self.client.persistent.key_dest == state.KeyDest.GAME)

    def write_screenshot(self, width: int, height: int, comp: int, data: Any) -> None:
        """The screenshot command: width x height pixels of comp bytes (RGB or
        RGBA), row by row from the top left, as scrnshot/q2_NNNN.<format>.
        "screenshot [format] [quality]": jpg quality 1-100, png compression 0-9.
        """
        image_format = 0
        quality = 85
        argc = self.client.engine.commands.argc()
        if argc > 1:
            requested = self.client.engine.commands.arg(1).lower()
            if requested not in SCREENSHOT_FORMATS:
                printing.printf("the (optional) second argument to 'screenshot' is the format, "
                                    "one of \"tga\", \"bmp\", \"png\", \"jpg\"\n")
                return
            image_format = SCREENSHOT_FORMATS.index(requested)
            if argc > 2:
                text = self.client.engine.commands.arg(2)
                if any(c < "0" or c > "9" for c in text):
                    printing.printf("The (optional!) third argument to 'screenshot' is jpg "
                                        "quality, a number between 1 and 100\n")
                    printing.printf("  or png compression level, between 0 and 9!\n")
                    return
                quality = parse_int(text)
                if image_format == 2:
                    quality = min(max(quality, 0), 9)
                elif image_format == 3:
                    quality = min(max(quality, 1), 100)

        # the screenshots directory is made with the file system
        ext = SCREENSHOT_FORMATS[image_format]
        directory = f"{self.client.engine.filesystem.gamedir}/scrnshot"
        name = next((f"q2_{i:04d}.{ext}" for i in range(10000)
                     if not os.path.exists(f"{directory}/q2_{i:04d}.{ext}")), None)
        if name is None:
            printing.printf("SCR_ScreenShot_f: Couldn't create a file\n")
            return
        path = f"{directory}/{name}"
        image = Image.frombytes("RGB" if comp == 3 else "RGBA", (width, height), bytes(data))
        # Yamagi writes with stb_image_write; Pillow writes the same formats
        try:
            if image_format == 0:
                image.save(path, "TGA", compression="tga_rle")
            elif image_format == 1:
                image.save(path, "BMP")
            elif image_format == 2:
                image.save(path, "PNG", compress_level=quality if quality < 10 else 7)
            else:
                image.convert("RGB").save(path, "JPEG", quality=quality)
        except (OSError, ValueError):
            printing.printf("SCR_ScreenShot_f: Couldn't write %s\n", name)
            return
        printing.printf("Wrote %s\n", name)


def renderer_cvar(cvars: "CvarRegistry") -> Any:
    """vid_renderer, registered with its default if video hasn't started
    (the menus and cinematics may ask first)."""
    if video.cvars is not None:
        return video.cvars.renderer
    return cvars.get("vid_renderer", "gl1", CVAR_ARCHIVE)


def has_renderer(name: str) -> bool:
    """Whether the Python project includes a renderer under this name."""
    return name in ("gl1", "gl3", "rtx", "vkpt")


def _print(print_level: int, message: Any) -> None:
    if print_level == PRINT_ALL:
        printing.printf(str(message))
    else:
        printing.dprintf(str(message))


# the process's, as there is one window
video = Video()
display = Display()


# ---------------------------------------- the client's calls on the renderer


def begin_registration(name: str) -> None:
    if video.renderer is not None:
        video.renderer.begin_registration(name)


def register_model(name: str) -> Any:
    return video.renderer.register_model(name) if video.renderer is not None else None


def register_skin(name: str) -> Any:
    return video.renderer.register_skin(name) if video.renderer is not None else None


def set_sky(name: str, rotate: float, axis: Any) -> None:
    if video.renderer is not None:
        video.renderer.set_sky(name, rotate, axis)


def end_registration() -> None:
    if video.renderer is not None:
        video.renderer.end_registration()


def render_frame(refdef: Any) -> None:
    if video.renderer is not None:
        video.renderer.render_frame(refdef)


def find_pic(name: str) -> Any:
    return video.renderer.find_pic(name) if video.renderer is not None else None


def pic_size(name: str) -> tuple[int, int]:
    """(0, 0) without a renderer."""
    return video.renderer.pic_size(name) if video.renderer is not None else (0, 0)


def draw_stretch_pic(x: int, y: int, w: int, h: int, name: str) -> None:
    if video.renderer is not None:
        video.renderer.draw_stretch_pic(x, y, w, h, name)


def draw_pic_scaled(x: int, y: int, name: str, factor: float) -> None:
    if video.renderer is not None:
        video.renderer.draw_pic_scaled(x, y, name, factor)


def draw_pic_scaled_col(x: int, y: int, name: str, factor: float, color: Any) -> None:
    if video.renderer is not None:
        video.renderer.draw_pic_scaled_col(x, y, name, factor, color)


def draw_char_scaled(x: int, y: int, num: int, scale: float) -> None:
    if video.renderer is not None:
        video.renderer.draw_char_scaled(x, y, num, scale)


def draw_tile_clear(x: int, y: int, w: int, h: int, name: str) -> None:
    if video.renderer is not None:
        video.renderer.draw_tile_clear(x, y, w, h, name)


def set_alpha_scale(alpha: float) -> None:
    """The opacity of the 2D drawing that follows, where the renderer has
    one (Q2RTX's R_SetAlphaScale)."""
    if video.renderer is not None and video.renderer.set_alpha_scale is not None:
        video.renderer.set_alpha_scale(alpha)


def draw_fill(x: int, y: int, w: int, h: int, color: int) -> None:
    if video.renderer is not None:
        video.renderer.draw_fill(x, y, w, h, color)


def draw_fade_screen() -> None:
    if video.renderer is not None:
        video.renderer.draw_fade_screen()


def draw_stretch_raw(x: int, y: int, w: int, h: int, cols: int, rows: int, data: Any,
                     bits: int) -> None:
    """The cinematics' frames: 8 bit, so `bits` isn't passed on."""
    if video.renderer is not None:
        video.renderer.draw_stretch_raw(x, y, w, h, cols, rows, data)


def set_palette(palette: Any) -> None:
    if video.renderer is not None:
        video.renderer.set_palette(palette)


def begin_frame(camera_separation: float) -> None:
    if video.renderer is not None:
        video.renderer.begin_frame(camera_separation)


def end_world_renderpass() -> bool:
    return video.renderer.end_world_renderpass() if video.renderer is not None else False


def end_frame() -> None:
    if video.renderer is not None:
        video.renderer.end_frame()


def is_vsync_active() -> bool:
    return video.renderer.is_vsync_active() if video.renderer is not None else False


def path_traced() -> bool:
    """Whether the renderer path traces (Q2RTX's REF_TYPE_VKPT)."""
    return video.renderer is not None and video.renderer.path_traced


def refresh_rate() -> float:
    """The display's refresh rate (only asked with vsync on)."""
    return window.game_window.get_refresh_rate()
