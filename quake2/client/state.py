"""The client's state (Yamagi's client.h): what it keeps for one map
(``ClientState``, ``cl_main.cl``) and for the whole session
(``ClientStatic``, ``cl_main.cls``), and the frames and entities the server
sends.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from dataclasses import dataclass, field, fields
from enum import Enum
from typing import Any

import numpy as np

from quake2.client import scene
from quake2.engine import net_channel, protocol
from quake2.shared.collision import InlineModel
from quake2.shared.game_api import EntityState, PlayerState
from quake2.shared.limits import (
    MAX_CLIENTS,
    MAX_CONFIGSTRINGS,
    MAX_IMAGES,
    MAX_ITEMS,
    MAX_MODELS,
    MAX_SOUNDS,
)
from quake2.shared.movement import UserCmd

MAX_CLIENTWEAPONMODELS = 20  # Rogue's: upped from 16 for the chainfist
CMD_BACKUP = 64  # commands kept, for very fast systems
# the entities of UPDATE_BACKUP frames, so a delta from any of them parses
MAX_PARSE_ENTITIES = 1024
MAX_CL_ENTNUM = 32767  # SHRT_MAX
NUM_ADDRESSBOOK_ENTRIES = 9
PARTICLE_GRAVITY = 40
INSTANT_PARTICLE = -10000.0
BEAMLENGTH = 16


def _vec3() -> np.ndarray:
    return np.zeros(3, dtype=np.float32)


@dataclass(slots=True)
class Frame:
    """A frame from the server: the player and the entities in view."""

    valid: bool = False  # cleared if the delta it came from was invalid
    server_frame: int = 0
    server_time: int = 0  # the server's time the frame is valid for (ms)
    delta_frame: int = 0
    area_bits: Any = field(default_factory=list)  # the visible areas, a bit each
    player_state: PlayerState = field(default_factory=PlayerState)
    num_entities: int = 0
    parse_entities: int = 0  # unmasked index into the parse entities

    def clear(self) -> None:
        for f in fields(self):
            setattr(self, f.name, f.default_factory() if callable(f.default_factory)
                    else f.default)


@dataclass(slots=True)
class ClientEntity:
    """An entity as the client knows it, between the server's frames."""

    baseline: EntityState = field(default_factory=EntityState)
    current: EntityState = field(default_factory=EntityState)
    # always valid, if only a copy of current
    prev: EntityState = field(default_factory=EntityState)
    server_frame: int = 0  # not the frame's: the entity isn't in it
    server_frame_created: int = 0  # set when the entity is made
    trail_count: int = 0  # for the diminishing grenade trails
    lerp_origin: np.ndarray = field(default_factory=_vec3)  # for trails
    fly_stop_time: int = 0
    # Q2RTX's centity id: a new one each time the entity starts fresh, for
    # the renderer's entity ids (scene.Entity.id)
    id: int = 0


@dataclass(slots=True)
class ClientInfo:
    """A player's name, skin and models."""

    name: str = ""
    cinfo: str = ""  # the configstring
    skin: Any = None
    icon: Any = None
    icon_name: str = ""
    model: Any = None
    weapon_models: list[Any] = field(default_factory=lambda: [None] * MAX_CLIENTWEAPONMODELS)


@dataclass(slots=True)
class ClientState:
    """What the client keeps for one map: wiped at every map change."""

    timeout_count: int = 0
    timedemo_frames: int = 0
    timedemo_start: int = 0
    refresh_prepped: bool = False  # false for a new level or renderer
    sound_prepped: bool = False  # ambient sounds can start
    force_refdef: bool = False  # vid changed: a paused refdef won't do
    parse_entities: int = 0  # unmasked index into the parse entities

    cmd: UserCmd = field(default_factory=UserCmd)
    # each message sends several old commands
    cmds: list[UserCmd] = field(
        default_factory=lambda: [UserCmd() for _ in range(CMD_BACKUP)])
    cmd_time: list[int] = field(default_factory=lambda: [0] * CMD_BACKUP)  # for pings
    # for debug comparing against the server
    predicted_origins: list[np.ndarray] = field(
        default_factory=lambda: [np.zeros(3, dtype=np.int16) for _ in range(CMD_BACKUP)])
    predicted_step: float | None = None  # smoothing stairs up
    predicted_step_time: int = 0
    predicted_origin: np.ndarray = field(default_factory=_vec3)
    predicted_angles: np.ndarray = field(default_factory=_vec3)
    prediction_error: np.ndarray = field(default_factory=_vec3)

    frame: Frame = field(default_factory=Frame)  # the server's latest
    frames: list[Frame] = field(
        default_factory=lambda: [Frame() for _ in range(protocol.UPDATE_BACKUP)])
    suppress_count: int = 0  # messages the rate held back

    # The client's own view angles, sent each frame; the server sends the
    # deltas for rotating platforms and teleports
    viewangles: np.ndarray = field(default_factory=_vec3)
    time: int = 0  # the time being drawn, always <= cls.realtime
    lerpfrac: float = 0.0  # between the old frame and frame

    refdef: scene.RefDef = field(default_factory=scene.RefDef)
    v_forward: np.ndarray = field(default_factory=_vec3)  # set with refdef.viewangles
    v_right: np.ndarray = field(default_factory=_vec3)
    v_up: np.ndarray = field(default_factory=_vec3)

    # from the server
    layout: str = ""  # the 2D overlay
    inventory: list[int] = field(default_factory=lambda: [0] * MAX_ITEMS)

    cinematic_file: Any = 0
    cinematic_time: int = 0  # cls.realtime at the first frame
    cinematic_frame: int | None = None
    cinematic_palette: Any = None  # 768 bytes
    cinematic_palette_active: bool = False

    attract_loop: bool = False  # a demo: any key opens the menu
    server_count: int = 0  # the server's spawn count, for prespawns
    gamedir: str | None = None
    player_number: int = 0
    configstrings: list[str] = field(
        default_factory=lambda: [""] * MAX_CONFIGSTRINGS)

    # what the configstrings registered; index 0 is no model
    model_draw: list[Any] = field(default_factory=lambda: [None] * MAX_MODELS)
    model_clip: list[Any] = field(
        default_factory=lambda: [InlineModel() for _ in range(MAX_MODELS)])
    sound_precache: list[Any] = field(default_factory=lambda: [None] * MAX_SOUNDS)
    image_precache: list[Any] = field(default_factory=lambda: [None] * MAX_IMAGES)
    client_info: list[ClientInfo] = field(
        default_factory=lambda: [ClientInfo() for _ in range(MAX_CLIENTS)])
    base_client_info: ClientInfo = field(default_factory=ClientInfo)

    def reset(self) -> None:
        """Wipes it for a new map; the view angles in place (the window
        system's input state points at them)."""
        fresh = ClientState()
        for f in fields(self):
            if f.name != "viewangles":
                setattr(self, f.name, getattr(fresh, f.name))
        self.viewangles[:] = 0


class ConnectionState(Enum):
    UNINITIALIZED = 0
    DISCONNECTED = 1  # not talking to a server
    CONNECTING = 2  # sending request packets to the server
    CONNECTED = 3  # the channel is up, waiting for svc_serverdata
    ACTIVE = 4  # the game is shown


class KeyDest(Enum):
    """Where the keys go."""

    GAME = 0
    CONSOLE = 1
    MESSAGE = 2
    MENU = 3


class GamepadLabels(Enum):
    """How the menus name a gamepad's buttons (joy_labels)."""

    SDL = 0
    XBOX = 1
    PLAYSTATION = 2
    SWITCH = 3


@dataclass(slots=True)
class ClientStatic:
    """What the client keeps for the whole session, across connections."""

    state: ConnectionState = ConnectionState.UNINITIALIZED
    key_dest: KeyDest = KeyDest.GAME
    frame_count: int = 0
    realtime: int = 0  # always increasing, no clamping
    render_frame_time: float = 0.0  # seconds since the last render frame
    net_frame_time: float = 0.0  # seconds since the last packet frame

    # the loading plaque between levels or renderers; broken if over 30 s
    disable_screen: float = 0.0
    # when a frame comes with cl.server_count above it, the plaque goes
    disable_server_count: int = 0

    server_name: str | None = None  # as connect was given it
    connect_time: float = 0.0  # for resending the connect
    # a 16 bit number that lets servers work through address translation
    quake_port: int = 0
    netchan: net_channel.NetChannel = field(default_factory=net_channel.NetChannel)
    server_protocol: int = 0
    challenge: int = 0  # the server's, for connecting
    force_packet: bool = False  # send a packet next frame

    # the file coming over UDP
    download: Any = None
    download_name: str = ""
    download_temp_name: str = ""
    download_number: int = 0
    download_position: int = 0
    download_percent: int = 0

    # here so a level change doesn't stop a recording
    demo_recording: bool = False
    demo_waiting: bool = False  # not until a message that isn't a delta
    demo_file: Any = None
