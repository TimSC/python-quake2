"""The client's state as one object.

``Client`` holds what the C keeps in its client globals: the level being
played (``level``, the C's ``cl``, wiped at each map), the state that lasts
across connections (``persistent``, the C's ``cls``: the connection, where
the keys go, the UDP download, the demo being recorded), the cvars, and the
entities the server sent.

``cl_main.client`` is the process's one client; ``cl_main.cl`` and
``cl_main.cls`` are its ``level`` and ``persistent``, for the code that
still uses the C names.
"""

from dataclasses import dataclass
from typing import Any

from client.header import client as client_h
from common.header import shared
from common.shared import shared as shared_c

ALLOC_ENTITIES_MIN = 32  # the entities list starts this long


@dataclass(slots=True)
class ClientCvars:
    """The client's cvars (made by ``init``); each named for its cvar."""

    add_blend: Any  # cl_blend
    add_lights: Any  # cl_lights
    add_particles: Any  # cl_particles
    add_entities: Any  # cl_entities
    kickangles: Any
    gun: Any
    footsteps: Any
    noskins: Any
    predict: Any
    showfps: Any
    showspeed: Any
    laseralpha: Any
    nodownload_list: Any
    shownet: Any
    showmiss: Any
    showclamp: Any  # showclamp
    timeout: Any
    paused: Any  # paused
    loadpaused: Any
    audiopaused: Any
    unpaused_scvis: Any
    gl1_stereo: Any
    gl1_stereo_separation: Any
    gl1_stereo_convergence: Any
    rcon_password: Any  # rcon_password
    rcon_address: Any  # rcon_address
    lightlevel: Any  # r_lightlevel
    r1q2_lightstyle: Any
    limitsparksounds: Any
    vwep: Any
    # the userinfo
    name: Any
    skin: Any
    rate: Any
    hand: Any
    fov: Any
    horplus: Any
    windowed_mouse: Any
    gender: Any
    gender_auto: Any


class Client:
    """The level, the persistent client state, the cvars and the entities."""

    def __init__(self) -> None:
        self.level = client_h.ClientState()
        self.persistent = client_h.ClientStatic()
        self.cvars: ClientCvars = None  # type: ignore[assignment]  # made by cl_main.init
        self.entities: list[client_h.ClientEntity] = []  # by number, grown by alloc_entity
        # the entities of the last frames, for deltas
        self.parse_entities = [shared.entity_state_t()
                               for _ in range(client_h.MAX_PARSE_ENTITIES)]
        # the power screen and shield impact sounds this frame: a shotgun
        # into a brain would play dozens
        self.power_sounds = 0
        # whether connecting paused the game (cl_loadpaused), not the player
        self.paused_at_load = False
        self.cheat_cvars: list[Any] = []  # made at the first check
        self.log_stats_time = 0  # when the last frame was logged (log_stats)
        self.shut_down = False

    def clear_entities(self) -> None:
        self.entities.clear()

    def alloc_entity(self, number: int) -> client_h.ClientEntity | None:
        """The entity with this number, growing the list (to a power of 2) to hold it."""
        if number < 0 or number > client_h.MAX_CL_ENTNUM:
            return None
        entities = self.entities
        if number >= len(entities):
            if entities or number >= ALLOC_ENTITIES_MIN:
                size = int(shared_c.NextPow2gt(number))
            else:
                size = ALLOC_ENTITIES_MIN
            entities.extend(client_h.ClientEntity() for _ in range(size - len(entities)))
        return entities[number]

    def max_clients(self) -> int:
        """The players the server takes; 1 if its configstring is bad or empty."""
        count = shared_c.atoi(self.level.configstrings[shared.CS_MAXCLIENTS])
        return min(count, shared.MAX_CLIENTS) if count > 0 else 1
