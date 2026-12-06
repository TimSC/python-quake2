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

import functools
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from quake2.client import state
from quake2.engine import shared, text, vectors

if TYPE_CHECKING:
    from quake2.client import (
        cinematic,
        console,
        download,
        keyboard,
        lights,
        move_commands,
        particles,
        screen,
        temp_entities,
        view,
    )
    from quake2.client.curl import download as http_download
    from quake2.client.menu import menus
    from quake2.client.sound import music, sound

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
    """The client: the level, the persistent client state, the cvars and
    the entities, and its parts (the console, screen, view and scene, lights,
    temporary entities and the sound system)."""

    def __init__(self) -> None:
        self.level = state.ClientState()
        self.persistent = state.ClientStatic()
        self.cvars: ClientCvars = None  # type: ignore[assignment]  # made by cl_main.init
        self.entities: list[state.ClientEntity] = []  # by number, grown by alloc_entity
        # the entities of the last frames, for deltas
        self.parse_entities = [shared.EntityState()
                               for _ in range(state.MAX_PARSE_ENTITIES)]
        # the power screen and shield impact sounds this frame: a shotgun
        # into a brain would play dozens
        self.power_sounds = 0
        # whether connecting paused the game (cl_loadpaused), not the player
        self.paused_at_load = False
        self.cheat_cvars: list[Any] = []  # made at the first check
        self.log_stats_time = 0  # when the last frame was logged (log_stats)
        self.shut_down = False

    # The client's parts are made when first used, not with the client: their
    # modules import the client's main, which makes the client as it loads.

    @functools.cached_property
    def light_styles(self) -> "lights.LightStyles":
        from quake2.client import lights

        return lights.LightStyles()

    @functools.cached_property
    def dynamic_lights(self) -> "lights.DynamicLights":
        from quake2.client import lights

        return lights.DynamicLights()

    @functools.cached_property
    def temp_entities(self) -> "temp_entities.TempEntities":
        from quake2.client import temp_entities

        return temp_entities.TempEntities()

    @functools.cached_property
    def console(self) -> "console.Console":
        from quake2.client import console

        return console.Console()

    @functools.cached_property
    def screen(self) -> "screen.Screen":
        from quake2.client import screen

        return screen.Screen()

    @functools.cached_property
    def view(self) -> "view.View":
        from quake2.client import view

        return view.View()

    @functools.cached_property
    def scene(self) -> "view.Scene":
        from quake2.client import view

        return view.Scene()

    @functools.cached_property
    def sound(self) -> "sound.SoundSystem":
        """The sound system (the process has one: there is one audio device)."""
        from quake2.client.sound import sound

        return sound.SoundSystem()

    @functools.cached_property
    def particles(self) -> "particles.ParticleSystem":
        from quake2.client import particles

        return particles.ParticleSystem()

    @functools.cached_property
    def cinematic(self) -> "cinematic.Cinematic":
        from quake2.client import cinematic

        return cinematic.Cinematic()

    @functools.cached_property
    def keys(self) -> "keyboard.Keys":
        from quake2.client import keyboard

        return keyboard.Keys()

    @functools.cached_property
    def command_line(self) -> "keyboard.CommandLine":
        """The console's input line."""
        from quake2.client import keyboard

        return keyboard.CommandLine()

    @functools.cached_property
    def chat(self) -> "keyboard.Chat":
        from quake2.client import keyboard

        return keyboard.Chat()

    @functools.cached_property
    def controls(self) -> "move_commands.Controls":
        from quake2.client import move_commands

        return move_commands.Controls()

    @functools.cached_property
    def precacher(self) -> "download.Precacher":
        from quake2.client import download

        return download.Precacher()

    @functools.cached_property
    def http_downloads(self) -> "http_download.HttpDownloads":
        from quake2.client.curl import download as http_download

        return http_download.HttpDownloads()

    @functools.cached_property
    def music(self) -> "music.MusicPlayer":
        """The music player (the process has one: there is one audio device)."""
        from quake2.client.sound import music

        return music.MusicPlayer()

    @functools.cached_property
    def menus(self) -> "menus.Menus":
        from quake2.client.menu import menus

        return menus.Menus()

    def clear_entities(self) -> None:
        self.entities.clear()

    def alloc_entity(self, number: int) -> state.ClientEntity | None:
        """The entity with this number, growing the list (to a power of 2) to hold it."""
        if number < 0 or number > state.MAX_CL_ENTNUM:
            return None
        entities = self.entities
        if number >= len(entities):
            if entities or number >= ALLOC_ENTITIES_MIN:
                size = int(vectors.next_pow2_above(number))
            else:
                size = ALLOC_ENTITIES_MIN
            entities.extend(state.ClientEntity() for _ in range(size - len(entities)))
        return entities[number]

    def max_clients(self) -> int:
        """The players the server takes; 1 if its configstring is bad or empty."""
        count = text.parse_int(self.level.configstrings[shared.CS_MAXCLIENTS])
        return min(count, shared.MAX_CLIENTS) if count > 0 else 1
