"""The video layer between the client and the renderers (Yamagi's vid/vid.c):
loading, restarting and falling back between the renderers, the video modes,
screenshots, and the client's calls on the renderer, which do nothing while
none is loaded.

`video` and `display` are the process's, as there is one window.
"""

import os
from dataclasses import dataclass
from typing import Any

from PIL import Image

from client import cl_keyboard, cl_main, cl_tempentities, ref
from client.refresh import renderer
from client.sound import sound as sound_c
from client.vid import glimp_sdl2
from common import clientserver, cmdparser, cvar, filesystem
from common.header import shared
from common.shared import shared as shared_c

# ------------------------------------------------------------ screenshots

SCREENSHOT_FORMATS = ("tga", "bmp", "png", "jpg")


def write_screenshot(width: int, height: int, comp: int, data: Any) -> None:
    """The screenshot command: width x height pixels of comp bytes (RGB or
    RGBA), row by row from the top left, as scrnshot/q2_NNNN.<format>.
    "screenshot [format] [quality]": jpg quality 1-100, png compression 0-9.
    """
    image_format = 0
    quality = 85
    argc = cmdparser.Cmd_Argc()
    if argc > 1:
        requested = cmdparser.Cmd_Argv(1).lower()
        if requested not in SCREENSHOT_FORMATS:
            clientserver.printf("the (optional) second argument to 'screenshot' is the format, "
                                "one of \"tga\", \"bmp\", \"png\", \"jpg\"\n")
            return
        image_format = SCREENSHOT_FORMATS.index(requested)
        if argc > 2:
            text = cmdparser.Cmd_Argv(2)
            if any(c < "0" or c > "9" for c in text):
                clientserver.printf("The (optional!) third argument to 'screenshot' is jpg "
                                    "quality, a number between 1 and 100\n")
                clientserver.printf("  or png compression level, between 0 and 9!\n")
                return
            quality = shared_c.atoi(text)
            if image_format == 2:
                quality = min(max(quality, 0), 9)
            elif image_format == 3:
                quality = min(max(quality, 1), 100)

    # the screenshots directory is made with the file system
    ext = SCREENSHOT_FORMATS[image_format]
    directory = f"{filesystem.gamedir()}/scrnshot"
    name = next((f"q2_{i:04d}.{ext}" for i in range(10000)
                 if not os.path.exists(f"{directory}/q2_{i:04d}.{ext}")), None)
    if name is None:
        clientserver.printf("SCR_ScreenShot_f: Couldn't create a file\n")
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
        clientserver.printf("SCR_ScreenShot_f: Couldn't write %s\n", name)
        return
    clientserver.printf("Wrote %s\n", name)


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
    clientserver.printf("Supported video modes (r_mode):\n")
    for mode in MODES:
        clientserver.printf(f"  {mode.description}\n")
    clientserver.printf("  Mode -1: r_customwidth x r_customheight\n")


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
    def __init__(self) -> None:
        self.cvars: VideoCvars | None = None  # registered by init
        # the loaded renderer's entry points, None when none is loaded
        self.renderer: renderer.Renderer | None = None
        self.restart = ref.RestartKind.UNDEF  # a renderer's request

    def request_restart(self, kind: ref.RestartKind) -> None:
        """A renderer asks for a restart."""
        self.restart = kind

    def _restart_command(self) -> None:
        """vid_restart."""
        assert self.cvars is not None
        if self.restart == ref.RestartKind.UNDEF:
            self.cvars.fullscreen.modified = True
        else:
            self.restart = ref.RestartKind.FULL

    def shutdown_renderer(self) -> None:
        if self.renderer is not None:
            self.renderer.shutdown()
            glimp_sdl2.GLimp_ShutdownGraphics()
            self.renderer = None
            cl_tempentities.temp_entities.clear_models()

    def _load_renderer(self) -> bool:
        """Loads and starts the renderer vid_renderer names."""
        assert self.cvars is not None
        self.shutdown_renderer()
        clientserver.printf("----- refresher initialization -----\n")
        name = self.cvars.renderer.string
        library = f"ref_{name}.so"  # Yamagi's library: the messages name it
        clientserver.printf(f"Loading library: {library}\n")
        if not has_renderer(name):
            clientserver.printf(f"Library {library} cannot be found!\n")
            return False
        # Yamagi loads the library; here the renderer is a module
        from client.refresh import ref_dispatch

        loaded = ref_dispatch.get_renderer().GetRefAPI(_renderer_imports())
        self.renderer = loaded
        if loaded.api_version != renderer.API_VERSION:
            clientserver.printf(f"{library} has incompatible api_version {loaded.api_version}!\n")
            self.shutdown_renderer()
            return False
        if not loaded.init():
            self.shutdown_renderer()
            clientserver.printf(f"ERROR: Loading {library} as rendering backend failed.\n")
            clientserver.printf("------------------------------------\n\n")
            return False
        cl_keyboard.keys.mark_all_up()  # no key stays down over the change
        clientserver.printf(f"Successfully loaded {library} as rendering backend.\n")
        clientserver.printf("------------------------------------\n\n")
        return True

    def check_changes(self) -> None:
        """Restarts the renderer if one asked or vid_fullscreen changed,
        falling back through the others if it won't load."""
        assert self.cvars is not None
        # renderers still use vid_fullscreen to ask for a restart
        if self.restart == ref.RestartKind.UNDEF:
            kind = ref.RestartKind.NO
            if self.cvars.fullscreen.modified:
                kind = ref.RestartKind.FULL
                self.cvars.fullscreen.modified = False
        else:
            kind = self.restart
            self.restart = ref.RestartKind.NO
        if kind == ref.RestartKind.FULL:
            # the sound would lose its timing while the client waits
            sound_c.system.stop_all_sounds()
            cl_main.cl.refresh_prepped = False
            cl_main.cl.cinematic_palette_active = False
            cl_main.cls.disable_screen = True
            while not self._load_renderer():
                name = self.cvars.renderer.string
                following = RENDERER_ORDER.index(name) + 1 if name in RENDERER_ORDER else 0
                if following == len(RENDERER_ORDER):
                    clientserver.error(shared.ERR_FATAL, "No usable renderer found!\n")
                    return
                clientserver.printf(f"Retrying with {RENDERER_ORDER[following]}...\n")
                cvar.Cvar_Set("vid_renderer", RENDERER_ORDER[following])
            cl_main.cls.disable_screen = False
        elif kind == ref.RestartKind.PARTIAL:
            cl_main.cl.refresh_prepped = False

    def init(self) -> None:
        # The port's default renderer is gl1 (Yamagi's is gl3). Q2_RENDERER
        # forces one for the tests; it is set, as other modules register the
        # cvar with its default first.
        self.cvars = VideoCvars(
            gamma=cvar.Cvar_Get("vid_gamma", "1", shared.CVAR_ARCHIVE),
            fullscreen=cvar.Cvar_Get("vid_fullscreen", "0", shared.CVAR_ARCHIVE),
            renderer=cvar.Cvar_Get("vid_renderer", "gl1", shared.CVAR_ARCHIVE))
        forced = os.environ.get("Q2_RENDERER", "")
        if forced:
            cvar.Cvar_Set("vid_renderer", forced)
        cmdparser.Cmd_AddCommand("vid_restart", self._restart_command)
        cmdparser.Cmd_AddCommand("vid_listmodes", _list_modes_command)
        cmdparser.Cmd_AddCommand("r_listmodes", _list_modes_command)  # as r_mode
        # the window system's support, not the renderer
        if not glimp_sdl2.GLimp_Init():
            clientserver.error(shared.ERR_FATAL, "Couldn't initialize the graphics subsystem!\n")
        self.check_changes()

    def shutdown(self) -> None:
        self.shutdown_renderer()
        glimp_sdl2.GLimp_Shutdown()


def renderer_cvar() -> Any:
    """vid_renderer, registered with its default if video hasn't started
    (the menus and cinematics may ask first)."""
    if video.cvars is not None:
        return video.cvars.renderer
    return cvar.Cvar_Get("vid_renderer", "gl1", shared.CVAR_ARCHIVE)


def has_renderer(name: str) -> bool:
    """The renderers are modules here: gl1 and gl3."""
    return name in ("gl1", "gl3")


def _new_window(width: int, height: int) -> None:
    display.width = width
    display.height = height


def _print(print_level: int, message: Any) -> None:
    if print_level == shared.PRINT_ALL:
        clientserver.printf(str(message))
    else:
        clientserver.dprintf(str(message))


def _renderer_imports() -> ref.RefImport:
    """What the client gives a renderer."""
    from client.menu import videomenu  # here: the menus need the client loaded

    ri = ref.RefImport()
    ri.Cmd_AddCommand = cmdparser.Cmd_AddCommand
    ri.Cmd_Argc = cmdparser.Cmd_Argc
    ri.Cmd_Argv = cmdparser.Cmd_Argv
    ri.Cmd_ExecuteText = cmdparser.Cbuf_ExecuteText
    ri.Cmd_RemoveCommand = cmdparser.Cmd_RemoveCommand
    ri.Cvar_Get = cvar.Cvar_Get
    ri.Cvar_Set = cvar.Cvar_Set
    ri.Cvar_SetValue = cvar.Cvar_SetValue
    ri.FS_FreeFile = filesystem.free_file
    ri.FS_Gamedir = filesystem.gamedir
    ri.FS_LoadFile = filesystem.load_file
    ri.Sys_Error = clientserver.error
    ri.Vid_GetModeInfo = _mode_info
    ri.Vid_MenuInit = videomenu.init
    ri.Vid_WriteScreenshot = write_screenshot
    ri.Vid_RequestRestart = video.request_restart
    # id's imports, which the old renderer code still reads
    ri.Com_VPrintf = clientserver.vprintf
    ri.Con_Printf = _print
    ri.Vid_NewWindow = _new_window
    # Yamagi's, for gl3
    ri.GLimp_InitGraphics = glimp_sdl2.GLimp_InitGraphics
    ri.GLimp_GetDesktopMode = glimp_sdl2.GLimp_GetDesktopMode
    return ri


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


def refresh_rate() -> float:
    """The display's refresh rate (only asked with vsync on)."""
    return glimp_sdl2.GLimp_GetRefreshRate()
