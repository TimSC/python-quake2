"""The client's cvars (``ClientCvars``, made by the client's ``init``).

The client itself, ``Client`` in ``client.main``, holds what the C keeps in
its client globals; ``main.client`` is the process's one client.
"""

from dataclasses import dataclass
from typing import Any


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
