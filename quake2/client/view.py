"""The 3D view (Yamagi's cl_view.c).

``render_view`` builds the frame's scene, the entities, particles,
lights and light styles the renderer draws (the client's ``scene``), sets the view
(``cl.refdef``) and renders it. ``prep_refresh`` loads a level's models,
images, player skins and sky before it is first drawn.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from quake2.client import entities, main, parse, prediction, screen, state
from quake2.client import scene as ref
from quake2.client.vid import vid
from quake2.engine import printing, shared, vectors
from quake2.engine import text as stringlib
from quake2.engine.engine import engine
from quake2.platform import system


class Scene:
    """What the renderer draws this frame: entities, particles, lights and light styles.

    The lists are fixed-size, as the C's arrays; the counts say how many
    are in use, and what's past a full list is dropped.
    """

    def __init__(self) -> None:
        self.entities = [ref.Entity() for _ in range(ref.MAX_ENTITIES)]
        self.particles = [ref.Particle() for _ in range(ref.MAX_PARTICLES)]
        self.lights = [ref.DynamicLight() for _ in range(ref.MAX_DLIGHTS)]
        self.light_styles = [ref.LightStyle() for _ in range(ref.MAX_LIGHTSTYLES)]
        self.num_entities = 0
        self.num_particles = 0
        self.num_lights = 0

    def clear(self) -> None:
        self.num_entities = 0
        self.num_particles = 0
        self.num_lights = 0

    def add_entity(self, ent: ref.Entity) -> None:
        if self.num_entities >= ref.MAX_ENTITIES:
            return
        self.entities[self.num_entities] = ent.copy()
        self.num_entities += 1

    def add_particle(self, org: np.ndarray, color: int, alpha: float) -> None:
        if self.num_particles >= ref.MAX_PARTICLES:
            return
        p = self.particles[self.num_particles]
        p.origin[:] = org
        p.color = color
        p.alpha = alpha
        self.num_particles += 1

    def add_light(self, org: np.ndarray, intensity: float, r: float, g: float,
                  b: float) -> None:
        if self.num_lights >= ref.MAX_DLIGHTS:
            return
        light = self.lights[self.num_lights]
        light.origin[:] = org
        light.intensity = intensity
        light.color[0] = r
        light.color[1] = g
        light.color[2] = b
        self.num_lights += 1

    def add_light_style(self, style: int, r: float, g: float, b: float) -> None:
        # the C's test, which lets MAX_LIGHTSTYLES itself through
        if style < 0 or style > ref.MAX_LIGHTSTYLES:
            printing.error(shared.ERR_DROP, "Bad light style %i", style)
        light_style = self.light_styles[style]
        light_style.white = r + g + b
        light_style.rgb[0] = r
        light_style.rgb[1] = g
        light_style.rgb[2] = b

    def sort_entities(self) -> None:
        """Groups the entities by model, then skin, for the renderer (the C's qsort)."""
        live = self.entities[:self.num_entities]
        self.entities[:self.num_entities] = sorted(
            live, key=lambda ent: (id(ent.model), id(ent.skin)))


@dataclass(slots=True)
class ViewCvars:
    """The view's cvars (made by ``init``)."""

    crosshair: Any
    crosshair_scale: Any
    crosshair_color_r: Any
    crosshair_color_g: Any
    crosshair_color_b: Any
    cl_testblend: Any
    cl_testparticles: Any
    cl_testentities: Any
    cl_testlights: Any
    cl_stats: Any


@dataclass(slots=True)
class View:
    """The view's state between frames."""

    cvars: ViewCvars | None = None  # None until init
    # the weapon models players can carry (their names, from the level's `#`
    # models, after the default weapon.md2); none until a level is loaded
    weapon_models: list[str] = field(default_factory=list)
    # development tools for the weapons: the gun's frame and model
    gun_frame: int = 0
    gun_model: Any = None


def _test_particles() -> None:
    """cl_testparticles: a grid of particles in front of the view."""
    scene = main.client.scene
    view = main.client.view
    cl = main.cl
    scene.num_particles = ref.MAX_PARTICLES
    for i in range(scene.num_particles):
        d = i * 0.25
        r = 4 * ((i & 7) - 3.5)
        u = 4 * (((i >> 3) & 7) - 3.5)
        p = scene.particles[i]
        for j in range(3):
            p.origin[j] = (cl.refdef.vieworg[j] + cl.v_forward[j] * d + cl.v_right[j] * r
                           + cl.v_up[j] * u)
        p.color = 8
        p.alpha = view.cvars.cl_testparticles.value


def _test_entities() -> None:
    """cl_testentities: 32 player models in front of the view."""
    scene = main.client.scene
    cl = main.cl
    scene.entities[:] = [ref.Entity() for _ in range(ref.MAX_ENTITIES)]
    scene.num_entities = 32
    for i in range(scene.num_entities):
        ent = scene.entities[i]
        r = 64.0 * (float(i % 4) - 1.5)
        f = float(64 * (i // 4) + 128)
        for j in range(3):
            ent.origin[j] = cl.refdef.vieworg[j] + cl.v_forward[j] * f + cl.v_right[j] * r
        ent.model = cl.base_client_info.model
        ent.skin = cl.base_client_info.skin


def _test_lights() -> None:
    """cl_testlights: 32 colored lights in front of the view."""
    scene = main.client.scene
    cl = main.cl
    scene.lights[:] = [ref.DynamicLight() for _ in range(ref.MAX_DLIGHTS)]
    scene.num_lights = 32
    for i in range(scene.num_lights):
        light = scene.lights[i]
        r = 64 * ((i % 4) - 1.5)
        f = 64 * (i / 4.0) + 128
        for j in range(3):
            light.origin[j] = cl.refdef.vieworg[j] + cl.v_forward[j] * f + cl.v_right[j] * r
        bits = (i % 6) + 1
        light.color[0] = float(bits & 1)
        light.color[1] = float((bits & 2) >> 1)
        light.color[2] = float((bits & 4) >> 2)
        light.intensity = 200


def _loading(stage: str) -> None:
    """Shows how far loading has got, on the console's last line."""
    printing.printf("%s\r", stage)
    screen.update_screen()


def sky_axis(text: str) -> np.ndarray:
    """The sky's rotation axis: up to three numbers, stopping at the first that isn't
    one (the C's sscanf)."""
    axis = np.zeros(3, dtype=np.float32)
    for j, value in enumerate(text.split()[:3]):
        try:
            axis[j] = float(value)
        except ValueError:
            break
    return axis


def prep_refresh() -> None:
    """Loads the level's models, images, player skins and sky (before a new level)."""
    view = main.client.view
    cl = main.cl
    configstrings = cl.configstrings
    if not configstrings[shared.CS_MODELS + 1]:
        return
    screen.add_dirty_point(0, 0)
    screen.add_dirty_point(vid.display.width - 1, vid.display.height - 1)

    # the map: "maps/<name>.bsp"
    mapname = configstrings[shared.CS_MODELS + 1][5:][:shared.MAX_QPATH - 1]
    mapname = mapname[:len(mapname) - 4]
    _loading(f"Map: {mapname}")
    vid.begin_registration(mapname)
    _loading("pics")
    screen.touch_pics()
    main.client.temp_entities.register_models()

    view.weapon_models = ["weapon.md2"]
    _loading("models")
    for i in range(1, shared.MAX_MODELS):
        name = configstrings[shared.CS_MODELS + i]
        if not name:
            break
        if name[0] == "#":
            # a player weapon model
            if len(view.weapon_models) < state.MAX_CLIENTWEAPONMODELS:
                view.weapon_models.append(name[1:][:shared.MAX_QPATH - 1])
        else:
            cl.model_draw[i] = vid.register_model(name)
            cl.model_clip[i] = engine.collision.inline_model(name) if name[0] == "*" else None

    _loading("images")
    for i in range(1, shared.MAX_IMAGES):
        name = configstrings[shared.CS_IMAGES + i]
        if not name:
            break
        cl.image_precache[i] = vid.find_pic(name)

    _loading("clients")
    for i in range(shared.MAX_CLIENTS):
        if configstrings[shared.CS_PLAYERSKINS + i]:
            parse.parse_clientinfo(i)
    parse.load_clientinfo(cl.base_client_info, "unnamed\\male/grunt")

    _loading("sky")
    rotate = stringlib.parse_float(configstrings[shared.CS_SKYROTATE])
    vid.set_sky(configstrings[shared.CS_SKY], rotate, sky_axis(configstrings[shared.CS_SKYAXIS]))
    printing.printf("                                     \r")

    # the renderer can now free what it doesn't need
    vid.end_registration()
    main.client.console.clear_notify()
    screen.update_screen()
    cl.refresh_prepped = True
    cl.force_refdef = True  # make sure there is a valid refdef
    main.client.music.play_track(configstrings[shared.CS_CDTRACK], True, True)


def calc_fov(fov_x: float, width: float, height: float) -> float:
    """The vertical field of view for a horizontal one."""
    if fov_x < 1 or fov_x > 179:
        printing.error(shared.ERR_DROP, "Bad fov: %f", fov_x)
    x = width / math.tan(fov_x / 360 * math.pi)
    return math.atan(height / x) * 360 / math.pi


def _render_3d_crosshair() -> None:
    """crosshair_3d: a model where the view's line meets something; crosshair_3d_glow: a
    light there."""
    scene = main.client.scene
    crosshair_3d = engine.cvars.get("crosshair_3d", "0", shared.CVAR_ARCHIVE)
    glow = engine.cvars.get("crosshair_3d_glow", "0", shared.CVAR_ARCHIVE)
    if not crosshair_3d.value and not glow.value:
        return
    cl = main.cl
    end = np.zeros(3, dtype=np.float32)
    vectors.vector_ma(cl.refdef.vieworg, 8192, cl.v_forward, end)
    hit = prediction.trace(cl.refdef.vieworg, vectors.ORIGIN, vectors.ORIGIN, end)
    if glow.value:
        colors = [engine.cvars.get(f"crosshair_3d_glow_{c}", default, shared.CVAR_ARCHIVE).value
                  for c, default in (("r", "5"), ("g", "1"), ("b", "4"))]
        scene.add_light(hit.endpos, glow.value, *colors)
    if crosshair_3d.value:
        ent = ref.Entity()
        ent.origin[:] = hit.endpos
        ent.model = vid.register_model("models/crosshair/tris.md2")
        vectors.vector_to_angles(hit.plane.normal, ent.angles)
        ent.flags = shared.RF_DEPTHHACK | shared.RF_FULLBRIGHT | shared.RF_NOSHADOW
        scene.add_entity(ent)


def _offset_view(stereo_separation: float) -> None:
    """Moves the eye for stereo, and off the exact 1/8 grid.

    The eye never sits exactly on a node line, where a water plane can
    disappear: the protocol only gives 1/8 units, so 1/16 is added.
    """
    cl = main.cl
    if stereo_separation != 0:
        offset = np.zeros(3, dtype=np.float32)
        vectors.vector_scale(cl.v_right, stereo_separation, offset)
        vectors.vector_add(cl.refdef.vieworg, offset, cl.refdef.vieworg)
    for i in range(3):
        cl.refdef.vieworg[i] += 1.0 / 16
    cl.refdef.time = cl.time * 0.001


def _build_scene(stereo_separation: float) -> None:
    scene = main.client.scene
    view = main.client.view
    cl = main.cl
    refdef = cl.refdef
    cvars = view.cvars
    scene.clear()
    # the entities, and cl.refdef's view (v_forward, ...)
    entities.add_entities()
    # before the viewport changes
    _render_3d_crosshair()
    if cvars.cl_testparticles.value:
        _test_particles()
    if cvars.cl_testentities.value:
        _test_entities()
    if cvars.cl_testlights.value:
        _test_lights()
    if cvars.cl_testblend.value:
        refdef.blend[:] = (1, 0.5, 0.25, 0.5)
    _offset_view(stereo_separation)
    refdef.areabits = cl.frame.area_bits

    if not main.client.cvars.add_entities.value:
        scene.num_entities = 0
    if not main.client.cvars.add_particles.value:
        scene.num_particles = 0
    if not main.client.cvars.add_lights.value:
        scene.num_lights = 0
    if not main.client.cvars.add_blend.value:
        vectors.vector_clear(refdef.blend)
    refdef.num_entities = scene.num_entities
    refdef.entities = scene.entities
    refdef.num_particles = scene.num_particles
    refdef.particles = scene.particles
    refdef.num_dlights = scene.num_lights
    refdef.dlights = scene.lights
    refdef.lightstyles = scene.light_styles
    refdef.rdflags = cl.frame.player_state.rdflags
    scene.sort_entities()


def render_view(stereo_separation: float) -> None:
    scene = main.client.scene
    view = main.client.view
    cl = main.cl
    if main.cls.state != state.ConnectionState.ACTIVE or not cl.refresh_prepped:
        # not in a level, or still loading
        vid.end_world_renderpass()
        return
    if engine.frame_cvars.timedemo.value:
        if not cl.timedemo_start:
            cl.timedemo_start = system.milliseconds()
        cl.timedemo_frames += 1

    # an invalid frame keeps the previous refdef, unless the video mode
    # changed
    if cl.frame.valid and (cl.force_refdef or not main.client.cvars.paused.value):
        cl.force_refdef = False
        _build_scene(stereo_separation)
    elif (cl.frame.valid and main.client.cvars.paused.value
          and main.client.cvars.gl1_stereo.value):
        # stereo while paused: the view still needs each eye's offset
        entities.calc_view_values()
        _offset_view(stereo_separation)

    refdef = cl.refdef
    vrect = main.client.screen.vrect
    refdef.x = vrect.x
    refdef.y = vrect.y
    refdef.width = vrect.width
    refdef.height = vrect.height
    refdef.fov_y = calc_fov(refdef.fov_x, float(refdef.width), float(refdef.height))
    vid.render_frame(refdef)

    if view.cvars.cl_stats.value:
        printing.printf("ent:%i  lt:%i  part:%i\n", scene.num_entities,
                                scene.num_lights, scene.num_particles)
    if engine.frame_cvars.log_stats.value and engine.frame_state.log_stats_file is not None:
        engine.frame_state.log_stats_file.write(
            f"{scene.num_entities},{scene.num_lights},{scene.num_particles},")
    screen.add_dirty_point(vrect.x, vrect.y)
    screen.add_dirty_point(vrect.x + vrect.width - 1, vrect.y + vrect.height - 1)
    screen.draw_crosshair()


def _gun_next() -> None:
    view = main.client.view
    view.gun_frame += 1
    printing.printf("frame %i\n", view.gun_frame)


def _gun_prev() -> None:
    view = main.client.view
    view.gun_frame = max(view.gun_frame - 1, 0)
    printing.printf("frame %i\n", view.gun_frame)


def _gun_model() -> None:
    view = main.client.view
    if engine.commands.argc() != 2:
        view.gun_model = None
        return
    view.gun_model = vid.register_model(f"models/{engine.commands.arg(1)}/tris.md2")


def _viewpos() -> None:
    refdef = main.cl.refdef
    printing.printf("position: %i %i %i, angles: %i %i %i\n", *refdef.vieworg,
                            refdef.viewangles[shared.PITCH], refdef.viewangles[shared.YAW],
                            refdef.viewangles[shared.ROLL])


COMMANDS = {
    "gun_next": _gun_next,
    "gun_prev": _gun_prev,
    "gun_model": _gun_model,
    "viewpos": _viewpos,
}


def init() -> None:
    view = main.client.view
    for name, command in COMMANDS.items():
        engine.commands.add_command(name, command)

    def get(name: str, default: str, flags: int = shared.CVAR_ARCHIVE) -> Any:
        return engine.cvars.get(name, default, flags)

    view.cvars = ViewCvars(
        crosshair=get("crosshair", "0"),
        crosshair_scale=get("crosshair_scale", "-1"),
        crosshair_color_r=get("crosshair_color_r", "1"),
        crosshair_color_g=get("crosshair_color_g", "1"),
        crosshair_color_b=get("crosshair_color_b", "1"),
        cl_testblend=get("cl_testblend", "0", 0),
        cl_testparticles=get("cl_testparticles", "0", 0),
        cl_testentities=get("cl_testentities", "0", 0),
        cl_testlights=get("cl_testlights", "0", 0),
        cl_stats=get("cl_stats", "0", 0),
    )
