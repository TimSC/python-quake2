"""What the client hands the renderer (Yamagi's vid/header/ref.h): the scene
(``RefDef``, with its ``Entity``, ``DynamicLight``, ``Particle`` and
``LightStyle`` lists) and the engine functions the renderer may call
(``RefImport``).

The fields keep the C's names while the renderers, which read them in their
inner loops, are still in the C's style.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import copy
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

import numpy as np

MAX_DLIGHTS = 32
MAX_ENTITIES = 128
MAX_PARTICLES = 4096
MAX_LIGHTSTYLES = 256

POWERSUIT_SCALE = 4.0
# the palette colours of the shells
SHELL_RED_COLOR = 0xF2
SHELL_GREEN_COLOR = 0xD0
SHELL_BLUE_COLOR = 0xF3
SHELL_RG_COLOR = 0xDC
SHELL_RB_COLOR = 0x68
SHELL_BG_COLOR = 0x78
SHELL_DOUBLE_COLOR = 0xDF  # Rogue's
SHELL_HALF_DAM_COLOR = 0x90
SHELL_CYAN_COLOR = 0x72
SHELL_WHITE_COLOR = 0xD7

ENTITY_FLAGS = 68


def _vec(size: int = 3) -> np.ndarray:
    return np.zeros(size, dtype=np.float32)


@dataclass(slots=True)
class Entity:
    """A model to draw."""

    model: Any = None  # opaque outside the renderer
    angles: np.ndarray = field(default_factory=_vec)
    origin: np.ndarray = field(default_factory=_vec)  # also a beam's start
    frame: int = 0  # also a beam's diameter
    # the previous frame's, for lerping
    oldorigin: np.ndarray = field(default_factory=_vec)  # also a beam's end
    oldframe: int = 0
    backlerp: float = 0.0  # 0.0 is the current frame, 1.0 the old
    skinnum: int = 0  # also a beam's palette index
    lightstyle: int = 0  # for flashing entities
    alpha: float = 1.0  # only with RF_TRANSLUCENT
    skin: Any = None  # None: the model's own
    flags: int = 0

    def copy(self) -> "Entity":
        """As the C's struct assignment: the vectors copied, the model and skin shared."""
        out = copy.copy(self)
        out.angles = self.angles.copy()
        out.origin = self.origin.copy()
        out.oldorigin = self.oldorigin.copy()
        return out


@dataclass(slots=True)
class DynamicLight:
    origin: np.ndarray = field(default_factory=_vec)
    color: np.ndarray = field(default_factory=_vec)
    intensity: float = 0.0


@dataclass(slots=True)
class Particle:
    origin: np.ndarray = field(default_factory=_vec)
    color: int = 0
    alpha: float = 0.0


@dataclass(slots=True)
class LightStyle:
    rgb: np.ndarray = field(default_factory=_vec)  # 0.0 to 2.0
    white: float = 0.0  # the highest of rgb


@dataclass(slots=True)
class RefDef:
    """The scene: the view, and what's in it."""

    x: int = 0  # in virtual screen coordinates
    y: int = 0
    width: int = 0
    height: int = 0
    fov_x: float = 0.0
    fov_y: float = 0.0
    vieworg: np.ndarray = field(default_factory=_vec)
    viewangles: np.ndarray = field(default_factory=_vec)
    blend: np.ndarray = field(default_factory=lambda: _vec(4))  # the full screen blend, rgba
    time: float = 0.0  # for animating
    rdflags: int = 0  # RDF_UNDERWATER, ...
    areabits: Any = None  # if set, only the areas with their bit set are drawn
    lightstyles: Any = None  # MAX_LIGHTSTYLES LightStyles
    num_entities: int = 0
    entities: Any = None
    num_dlights: int = 0  # up to MAX_DLIGHTS
    dlights: Any = None
    num_particles: int = 0
    particles: Any = None

    def copy(self) -> "RefDef":
        """As the C's struct assignment: the vectors copied, the lists shared."""
        out = copy.copy(self)
        out.vieworg = self.vieworg.copy()
        out.viewangles = self.viewangles.copy()
        out.blend = self.blend.copy()
        return out


class RestartKind(Enum):
    """What a renderer restart needs."""

    UNDEF = 0
    NO = 1
    FULL = 2
    PARTIAL = 3


@dataclass(slots=True)
class RefImport:
    """The engine's functions the renderer calls, named as the C's (vid fills it)."""

    Sys_Error: Any = None  # noqa: N815
    Cmd_AddCommand: Any = None  # noqa: N815
    Cmd_RemoveCommand: Any = None  # noqa: N815
    Cmd_Argc: Any = None  # noqa: N815
    Cmd_Argv: Any = None  # noqa: N815
    Cmd_ExecuteText: Any = None  # noqa: N815
    Com_VPrintf: Any = None  # noqa: N815
    Con_Printf: Any = None  # noqa: N815
    FS_LoadFile: Any = None  # noqa: N815
    FS_FreeFile: Any = None  # noqa: N815
    FS_Gamedir: Any = None  # noqa: N815
    Cvar_Get: Any = None  # noqa: N815
    Cvar_Set: Any = None  # noqa: N815
    Cvar_SetValue: Any = None  # noqa: N815
    Vid_GetModeInfo: Any = None  # noqa: N815
    Vid_MenuInit: Any = None  # noqa: N815
    Vid_NewWindow: Any = None  # noqa: N815
    Vid_WriteScreenshot: Any = None  # noqa: N815
    Vid_RequestRestart: Any = None  # noqa: N815
    GLimp_InitGraphics: Any = None  # noqa: N815
    GLimp_GetDesktopMode: Any = None  # noqa: N815
