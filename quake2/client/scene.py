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
from enum import Enum, IntEnum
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

# Q2RTX's reserved entity ids (RESERVED_ENTITIY_GUN and _COUNT): the view
# weapon's, and the offset of the packet entities' ids past them.
VIEW_WEAPON_ID = 1
RESERVED_ENTITY_IDS = 3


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
    # Q2RTX's entity id: the same thing keeps it from frame to frame, so a
    # path tracer finds where it was in the last frame (its motion vectors).
    # 0 for none (temporary entities); the view weapon's is VIEW_WEAPON_ID.
    id: int = 0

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
    # the sphere a path-traced renderer gives it (Q2RTX's V_AddSphereLight;
    # its V_AddLight's is 10)
    radius: float = 10.0


# Q2RTX's explosion sprites (cl_explosion_sprites): animated fireballs in
# the RTX media pack, which only the vkpt renderer mounts. Q2RTX's client
# marks them vertical: they stand upright, facing the view.
EXPLOSION_SPRITES = tuple(f"sprites/rocket_{i}.sp2" for i in (0, 1, 5, 6))


class ParticleGlow(IntEnum):
    """How bright a particle is in Q2RTX's path tracer (its client's
    cparticle_t brightness): impact puffs and blood half as bright as
    their colour, the explosions', blasters', rockets' fire, rail
    spirals' and BFG's glowing (pt_particle_emissive times). The other
    renderers draw every particle in its colour."""

    DIM = 0
    NORMAL = 1
    EMISSIVE = 2


# A particle's colour that isn't a palette index: Q2RTX's -1, whose own
# colour is in Particle.rgb (cl_show_lights' light markers).
OWN_COLOR = -1


@dataclass(slots=True)
class Particle:
    origin: np.ndarray = field(default_factory=_vec)
    color: int = 0  # a palette index, or OWN_COLOR
    alpha: float = 0.0
    glow: ParticleGlow = ParticleGlow.NORMAL
    # With OWN_COLOR (Q2RTX's light markers): the colour in bytes, how
    # bright the path tracer makes it and the radius it gives it, in place
    # of the glow and pt_particle_size.
    rgb: tuple[int, int, int] = (0, 0, 0)
    brightness: float = 0.0
    radius: float = 0.0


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
    # the game is paused under a menu (Q2RTX's renderer blurs the view then)
    menu_mode: bool = False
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
    """The engine's functions the renderer calls (vid fills it, as the C's
    refimport_t)."""

    error: Any = None
    add_command: Any = None
    remove_command: Any = None
    argc: Any = None
    argv: Any = None
    execute_text: Any = None
    print: Any = None
    add_config_file: Any = None
    load_file: Any = None
    free_file: Any = None
    add_pack: Any = None
    remove_pack: Any = None
    cvar_get: Any = None
    cvar_set: Any = None
    cvar_set_value: Any = None
    mode_info: Any = None
    menu_init: Any = None
    write_screenshot: Any = None
    request_restart: Any = None
    init_graphics: Any = None
    desktop_mode: Any = None
    # whether the pause command paused the game, with no menu or console
    # up (Q2RTX's cl_paused 2, which starts vkpt's photo mode)
    paused_by_command: Any = None
    # the opacity of this frame's HUD (Q2RTX's SCR_SetHudAlpha), which
    # vkpt's photo mode fades
    set_hud_alpha: Any = None
