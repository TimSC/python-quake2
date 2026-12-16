"""The 3D view (Yamagi's cl_view.c).

``render_view`` builds the frame's scene, the entities, particles,
lights and light styles the renderer draws (the client's ``scene``), sets the view
(``cl.refdef``) and renders it. ``prep_refresh`` loads a level's models,
images, player skins and sky before it is first drawn.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.client import scene as ref
from quake2.client import state
from quake2.client.vid import vid
from quake2.engine import printing
from quake2.engine.protocol import ERR_DROP
from quake2.platform import system
from quake2.shared import vectors
from quake2.shared.effects import RF_DEPTHHACK, RF_FULLBRIGHT, RF_NOSHADOW
from quake2.shared.game_api import CVAR_ARCHIVE
from quake2.shared.limits import (
    CS_CDTRACK,
    CS_IMAGES,
    CS_MODELS,
    CS_PLAYERSKINS,
    CS_SKY,
    CS_SKYAXIS,
    CS_SKYROTATE,
    MAX_CLIENTS,
    MAX_IMAGES,
    MAX_MODELS,
    MAX_QPATH,
)
from quake2.shared.text import parse_float
from quake2.shared.vectors import PITCH, ROLL, YAW

if TYPE_CHECKING:
    from quake2.client.main import Client


class Scene:
    """What the renderer draws this frame: entities, particles, lights and light styles.

    The lists are fixed-size, as the C's arrays; the counts say how many
    are in use, and what's past a full list is dropped.
    """

    def __init__(self) -> None:
        self.entities = [ref.Entity() for _ in range(ref.MAX_ENTITIES)]
        # the particles' origins are rows of one array, so add_particles
        # sets them all at once
        self.particle_origins = np.zeros((ref.MAX_PARTICLES, 3), dtype=np.float32)
        self.particles = [ref.Particle(origin=origin) for origin in self.particle_origins]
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

    def add_particle(self, org: np.ndarray, color: int, alpha: float,
                     glow: ref.ParticleGlow = ref.ParticleGlow.NORMAL) -> None:
        if self.num_particles >= ref.MAX_PARTICLES:
            return
        p = self.particles[self.num_particles]
        p.origin[:] = org
        p.color = color
        p.alpha = alpha
        p.glow = glow
        self.num_particles += 1

    def add_particles(self, origins: np.ndarray, colors: Sequence[int],
                      alphas: Sequence[float], glows: Sequence[ref.ParticleGlow]) -> None:
        """add_particle for each, as many as there is room for."""
        start = self.num_particles
        count = max(0, min(len(origins), ref.MAX_PARTICLES - start))
        self.particle_origins[start:start + count] = origins[:count]
        # the view is full past count: the rest are dropped, as add_particle does
        for p, color, alpha, glow in zip(self.particles[start:start + count], colors[:count],
                                         alphas[:count], glows[:count], strict=True):
            p.color = color
            p.alpha = alpha
            p.glow = glow
        self.num_particles = start + count

    def add_light(self, org: np.ndarray, intensity: float, r: float, g: float,
                  b: float, radius: float = 10.0) -> None:
        if self.num_lights >= ref.MAX_DLIGHTS:
            return
        light = self.lights[self.num_lights]
        light.origin[:] = org
        light.intensity = intensity
        light.radius = radius
        light.color[0] = r
        light.color[1] = g
        light.color[2] = b
        self.num_lights += 1

    def add_light_markers(self) -> None:
        """Q2RTX's cl_show_lights: a particle on each light, of its colour
        and the radius of its sphere, as bright as its brightest channel."""
        for light in self.lights[:self.num_lights]:
            if self.num_particles >= ref.MAX_PARTICLES:
                return
            brightness = float(max(light.color))
            p = self.particles[self.num_particles]
            p.origin[:] = light.origin
            p.color = ref.OWN_COLOR
            p.alpha = 1.0
            p.radius = light.radius
            p.brightness = brightness
            # Q2RTX's bytes: each channel over the brightest, clamped
            r, g, b = (int(min(255.0, max(0.0, c / brightness * 255.0))) if brightness else 0
                       for c in light.color)
            p.rgb = (r, g, b)
            self.num_particles += 1

    def add_light_style(self, style: int, r: float, g: float, b: float) -> None:
        # the C's test, which lets MAX_LIGHTSTYLES itself through
        if style < 0 or style > ref.MAX_LIGHTSTYLES:
            printing.error(ERR_DROP, "Bad light style %i", style)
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
    cl_show_lights: Any
    cl_stats: Any


@dataclass(slots=True)
class View:
    """The view's state between frames."""

    client: "Client" = field(repr=False, compare=False)
    cvars: ViewCvars | None = None  # None until init
    # the weapon models players can carry (their names, from the level's `#`
    # models, after the default weapon.md2); none until a level is loaded
    weapon_models: list[str] = field(default_factory=list)
    # development tools for the weapons: the gun's frame and model
    gun_frame: int = 0
    gun_model: Any = None

    def _test_particles(self) -> None:
        """cl_testparticles: a grid of particles in front of the view."""
        scene = self.client.scene
        cl = self.client.level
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
            p.alpha = self.cvars.cl_testparticles.value

    def _test_entities(self) -> None:
        """cl_testentities: 32 player models in front of the view."""
        scene = self.client.scene
        cl = self.client.level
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

    def _test_lights(self) -> None:
        """cl_testlights: 32 colored lights in front of the view."""
        scene = self.client.scene
        cl = self.client.level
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

    def _loading(self, stage: str) -> None:
        """Shows how far loading has got, on the console's last line."""
        printing.printf("%s\r", stage)
        self.client.screen.update_screen()

    def prep_refresh(self) -> None:
        """Loads the level's models, images, player skins and sky (before a new level)."""
        cl = self.client.level
        configstrings = cl.configstrings
        if not configstrings[CS_MODELS + 1]:
            return
        self.client.screen.add_dirty_point(0, 0)
        self.client.screen.add_dirty_point(vid.display.width - 1, vid.display.height - 1)

        # the map: "maps/<name>.bsp"
        mapname = configstrings[CS_MODELS + 1][5:][:MAX_QPATH - 1]
        mapname = mapname[:len(mapname) - 4]
        self._loading(f"Map: {mapname}")
        vid.begin_registration(mapname)
        self._loading("pics")
        self.client.screen.touch_pics()
        self.client.temp_entities.register_models()

        self.weapon_models = ["weapon.md2"]
        self._loading("models")
        for i in range(1, MAX_MODELS):
            name = configstrings[CS_MODELS + i]
            if not name:
                break
            if name[0] == "#":
                # a player weapon model
                if len(self.weapon_models) < state.MAX_CLIENTWEAPONMODELS:
                    self.weapon_models.append(name[1:][:MAX_QPATH - 1])
            else:
                cl.model_draw[i] = vid.register_model(name)
                cl.model_clip[i] = (self.client.engine.collision.inline_model(name)
                                    if name[0] == "*" else None)

        self._loading("images")
        for i in range(1, MAX_IMAGES):
            name = configstrings[CS_IMAGES + i]
            if not name:
                break
            cl.image_precache[i] = vid.find_pic(name)

        self._loading("clients")
        for i in range(MAX_CLIENTS):
            if configstrings[CS_PLAYERSKINS + i]:
                self.client.parser.parse_clientinfo(i)
        self.client.parser.load_clientinfo(cl.base_client_info, "unnamed\\male/grunt")

        self._loading("sky")
        rotate = parse_float(configstrings[CS_SKYROTATE])
        vid.set_sky(configstrings[CS_SKY], rotate,
                    sky_axis(configstrings[CS_SKYAXIS]))
        printing.printf("                                     \r")

        # the renderer can now free what it doesn't need
        vid.end_registration()
        self.client.console.clear_notify()
        self.client.screen.update_screen()
        cl.refresh_prepped = True
        cl.force_refdef = True  # make sure there is a valid refdef
        self.client.music.play_track(configstrings[CS_CDTRACK], True, True)

    def _render_3d_crosshair(self) -> None:
        """crosshair_3d: a model where the view's line meets something; crosshair_3d_glow: a
        light there."""
        scene = self.client.scene
        crosshair_3d = self.client.engine.cvars.get("crosshair_3d", "0", CVAR_ARCHIVE)
        glow = self.client.engine.cvars.get("crosshair_3d_glow", "0", CVAR_ARCHIVE)
        if not crosshair_3d.value and not glow.value:
            return
        cl = self.client.level
        end = np.zeros(3, dtype=np.float32)
        vectors.vector_ma(cl.refdef.vieworg, 8192, cl.v_forward, end)
        hit = self.client.prediction.trace(cl.refdef.vieworg, vectors.ORIGIN, vectors.ORIGIN, end)
        if glow.value:
            colors = [self.client.engine.cvars.get(f"crosshair_3d_glow_{c}", default,
                                       CVAR_ARCHIVE).value
                      for c, default in (("r", "5"), ("g", "1"), ("b", "4"))]
            scene.add_light(hit.endpos, glow.value, *colors)
        if crosshair_3d.value:
            ent = ref.Entity()
            ent.origin[:] = hit.endpos
            ent.model = vid.register_model("models/crosshair/tris.md2")
            vectors.vector_to_angles(hit.plane.normal, ent.angles)
            ent.flags = RF_DEPTHHACK | RF_FULLBRIGHT | RF_NOSHADOW
            scene.add_entity(ent)

    def _offset_view(self, stereo_separation: float) -> None:
        """Moves the eye for stereo, and off the exact 1/8 grid.

        The eye never sits exactly on a node line, where a water plane can
        disappear: the protocol only gives 1/8 units, so 1/16 is added.
        """
        cl = self.client.level
        if stereo_separation != 0:
            offset = np.zeros(3, dtype=np.float32)
            vectors.vector_scale(cl.v_right, stereo_separation, offset)
            vectors.vector_add(cl.refdef.vieworg, offset, cl.refdef.vieworg)
        for i in range(3):
            cl.refdef.vieworg[i] += 1.0 / 16
        cl.refdef.time = cl.time * 0.001

    def _build_scene(self, stereo_separation: float) -> None:
        scene = self.client.scene
        cl = self.client.level
        refdef = cl.refdef
        cvars = self.cvars
        scene.clear()
        # the entities, and cl.refdef's view (v_forward, ...)
        self.client.frame_entities.add_entities()
        # before the viewport changes
        self._render_3d_crosshair()
        if cvars.cl_testparticles.value:
            self._test_particles()
        if cvars.cl_testentities.value:
            self._test_entities()
        if cvars.cl_testlights.value:
            self._test_lights()
        if cvars.cl_show_lights.value:
            scene.add_light_markers()
        if cvars.cl_testblend.value:
            refdef.blend[:] = (1, 0.5, 0.25, 0.5)
        self._offset_view(stereo_separation)
        refdef.areabits = cl.frame.area_bits

        if not self.client.cvars.add_entities.value:
            scene.num_entities = 0
        if not self.client.cvars.add_particles.value:
            scene.num_particles = 0
        if not self.client.cvars.add_lights.value:
            scene.num_lights = 0
        if not self.client.cvars.add_blend.value:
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

    def render_view(self, stereo_separation: float) -> None:
        scene = self.client.scene
        cl = self.client.level
        if self.client.persistent.state != state.ConnectionState.ACTIVE or not cl.refresh_prepped:
            # not in a level, or still loading
            vid.end_world_renderpass()
            return
        if self.client.engine.frame_cvars.timedemo.value:
            if not cl.timedemo_start:
                cl.timedemo_start = system.milliseconds()
            cl.timedemo_frames += 1

        # an invalid frame keeps the previous refdef, unless the video mode
        # changed
        if cl.frame.valid and (cl.force_refdef or not self.client.cvars.paused.value):
            cl.force_refdef = False
            self._build_scene(stereo_separation)
        elif (cl.frame.valid and self.client.cvars.paused.value
              and self.client.cvars.gl1_stereo.value):
            # stereo while paused: the view still needs each eye's offset
            self.client.frame_entities.calc_view_values()
            self._offset_view(stereo_separation)

        refdef = cl.refdef
        vrect = self.client.screen.vrect
        refdef.x = vrect.x
        refdef.y = vrect.y
        refdef.width = vrect.width
        refdef.height = vrect.height
        # the game is paused under a menu: Q2RTX's frame_menu_mode
        refdef.menu_mode = bool(
            self.client.persistent.key_dest == state.KeyDest.MENU
            and self.client.cvars.paused.value == 1
        )
        refdef.fov_y = calc_fov(refdef.fov_x, float(refdef.width), float(refdef.height))
        vid.render_frame(refdef)

        if self.cvars.cl_stats.value:
            printing.printf("ent:%i  lt:%i  part:%i\n", scene.num_entities,
                            scene.num_lights, scene.num_particles)
        engine = self.client.engine
        if engine.frame_cvars.log_stats.value and engine.frame_state.log_stats_file is not None:
            engine.frame_state.log_stats_file.write(
                f"{scene.num_entities},{scene.num_lights},{scene.num_particles},")
        self.client.screen.add_dirty_point(vrect.x, vrect.y)
        self.client.screen.add_dirty_point(vrect.x + vrect.width - 1, vrect.y + vrect.height - 1)
        self.client.screen.draw_crosshair()

    def _gun_next(self) -> None:
        self.gun_frame += 1
        printing.printf("frame %i\n", self.gun_frame)

    def _gun_prev(self) -> None:
        self.gun_frame = max(self.gun_frame - 1, 0)
        printing.printf("frame %i\n", self.gun_frame)

    def _gun_model(self) -> None:
        if self.client.engine.commands.argc() != 2:
            self.gun_model = None
            return
        name = self.client.engine.commands.arg(1)
        self.gun_model = vid.register_model(f"models/{name}/tris.md2")

    def _viewpos(self) -> None:
        refdef = self.client.level.refdef
        printing.printf("position: %i %i %i, angles: %i %i %i\n", *refdef.vieworg,
                                refdef.viewangles[PITCH], refdef.viewangles[YAW],
                                refdef.viewangles[ROLL])

    def init(self) -> None:
        commands = {
            "gun_next": self._gun_next,
            "gun_prev": self._gun_prev,
            "gun_model": self._gun_model,
            "viewpos": self._viewpos,
        }
        for name, command in commands.items():
            self.client.engine.commands.add_command(name, command)

        def get(name: str, default: str, flags: int = CVAR_ARCHIVE) -> Any:
            return self.client.engine.cvars.get(name, default, flags)

        self.cvars = ViewCvars(
            crosshair=get("crosshair", "0"),
            crosshair_scale=get("crosshair_scale", "-1"),
            crosshair_color_r=get("crosshair_color_r", "1"),
            crosshair_color_g=get("crosshair_color_g", "1"),
            crosshair_color_b=get("crosshair_color_b", "1"),
            cl_testblend=get("cl_testblend", "0", 0),
            cl_testparticles=get("cl_testparticles", "0", 0),
            cl_testentities=get("cl_testentities", "0", 0),
            cl_testlights=get("cl_testlights", "0", 0),
            # Q2RTX's
            cl_show_lights=get("cl_show_lights", "0", 0),
            cl_stats=get("cl_stats", "0", 0),
        )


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


def calc_fov(fov_x: float, width: float, height: float) -> float:
    """The vertical field of view for a horizontal one."""
    if fov_x < 1 or fov_x > 179:
        printing.error(ERR_DROP, "Bad fov: %f", fov_x)
    x = width / math.tan(fov_x / 360 * math.pi)
    return math.atan(height / x) * 360 / math.pi
