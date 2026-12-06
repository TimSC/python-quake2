"""The server's cvars (the server itself is ``quake2.server.main.Server``)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(slots=True)
class ServerCvars:
    """The server's cvars (made by ``Server.init``)."""

    optimize_sp_loadtime: Any
    optimize_mp_loadtime: Any
    rcon_password: Any  # password for remote server commands
    maxclients: Any
    hostname: Any
    timeout: Any  # seconds without a message before a client is dropped
    zombietime: Any  # seconds to keep sending to a dropped client
    showclamp: Any
    paused: Any
    timedemo: Any
    enforcetime: Any
    allow_download: Any
    allow_download_players: Any
    allow_download_models: Any
    allow_download_sounds: Any
    allow_download_maps: Any
    downloadserver: Any  # the HTTP download server given to clients
    noreload: Any  # don't reload a level's state when entering it again
    airaccelerate: Any
    public: Any  # send heartbeats to the masters
    entfile: Any  # load external entity files
