"""Setting the video mode (gl1's R_SetMode and SetMode_impl, gl3's
GL3_SetMode and SetMode_impl): the window in r_mode, else without
multisampling, else in the last mode that worked.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from enum import IntEnum

from quake2.engine import printing


class ModeResult(IntEnum):
    OK = 0
    INVALID_MODE = 1
    UNKNOWN = 2


class StartUp:
    """The renderer's methods: Setting the video mode."""

    # the C's name in set_mode's messages
    SET_MODE_NAME = "ref_gl::R_SetMode()"

    def _after_init_graphics(self, mode: float, fullscreen: int) -> None:
        """What the renderer does once the window is made (gl3: unbinds the
        vertex buffer for a fullscreen or desktop mode)."""

    def _try_mode(self, width: int, height: int, mode: float,
                  fullscreen: int) -> tuple[ModeResult, int, int]:
        """Makes the window in the mode (-1: the given size; -2: the desktop's),
        and the drawable's size."""
        printing.printf(f"Setting mode {int(mode)}:")
        if mode >= 0:
            ok, w, h = self.ri.mode_info(int(mode))
            if not ok:
                printing.printf(" invalid mode\n")
                return ModeResult.INVALID_MODE, width, height
            width, height = w, h
        if mode == -2:
            ok, w, h = self.ri.desktop_mode()
            if not ok:
                printing.printf(" can't detect mode\n")
                return ModeResult.INVALID_MODE, width, height
            width, height = w, h
        printing.printf(f" {width}x{height} (vid_fullscreen {int(fullscreen)})\n")

        if not self.ri.init_graphics(int(fullscreen), width, height):
            return ModeResult.INVALID_MODE, width, height
        self._after_init_graphics(mode, fullscreen)

        # The renderer has the size twice: the client's (in the refdef) and
        # vid's. They are the same: the window's size goes to the client, which
        # puts it in the refdef. But with high DPI the drawable can differ from
        # the size asked for, and is known only now that there's a context, so
        # vid takes the drawable's size as the client does. A fullscreen window
        # (vid_fullscreen 2) takes it only for the desktop's mode; otherwise it
        # would scale every mode to the window.
        if self.context.high_dpi_aware:
            if self.cvars.vid_fullscreen.value != 2 or self.cvars.r_mode.value == -2:
                width, height = self.context.drawable_size()
        return ModeResult.OK, width, height

    def set_mode(self) -> bool:
        """The window in r_mode; else without multisampling; else in the last
        mode that worked."""
        vid = self.vid
        fullscreen = int(self.cvars.vid_fullscreen.value)
        r_mode = self.cvars.r_mode
        # mode -1 takes the custom size
        vid.width = int(self.cvars.r_customwidth.value)
        vid.height = int(self.cvars.r_customheight.value)

        result, vid.width, vid.height = self._try_mode(vid.width, vid.height, r_mode.value,
                                                       fullscreen)
        if result == ModeResult.OK:
            # 4: safe for a custom mode
            self.state.prev_mode = 4 if r_mode.value == -1 else int(r_mode.value)
            return True

        if result == ModeResult.INVALID_MODE:
            printing.printf(f"{self.SET_MODE_NAME} - invalid mode\n")
            msaa = self.cvars.r_msaa_samples
            if msaa.value != 0.0:
                printing.printf(f"gl_msaa_samples was {int(msaa.value)} - will try again "
                                "with gl_msaa_samples = 0\n")
                self.ri.cvar_set_value("r_msaa_samples", 0.0)
                msaa.modified = False
                result, vid.width, vid.height = self._try_mode(vid.width, vid.height, r_mode.value,
                                                               0)
                if result == ModeResult.OK:
                    return True
            if r_mode.value == self.state.prev_mode:
                # trying again would crash anyway (it already failed in the safe mode)
                return False
            self.ri.cvar_set_value("r_mode", self.state.prev_mode)
            r_mode.modified = False

        # back to something safe
        result, vid.width, vid.height = self._try_mode(vid.width, vid.height, self.state.prev_mode,
                                                       0)
        if result != ModeResult.OK:
            printing.printf(f"{self.SET_MODE_NAME} - could not revert to safe mode\n")
            return False
        return True
