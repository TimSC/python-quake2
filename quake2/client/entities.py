"""Putting the frame's entities into the view (Yamagi's cl_entities.c).

``add_entities`` runs each rendered frame: it clamps the client's time
to the server frame, works out the view (``calc_view_values``: origin,
angles, field of view and the gun), then adds the packet entities, with
their linked models, shells and trails, and the temporary entities,
particles and lights.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.client import (
    scene,
    state,
)
from quake2.client.vid import vid
from quake2.engine import printing, protocol
from quake2.shared import rand, text, vectors
from quake2.shared.effects import (
    EF_ANIM01,
    EF_ANIM23,
    EF_ANIM_ALL,
    EF_ANIM_ALLFAST,
    EF_BFG,
    EF_BLASTER,
    EF_BLUEHYPERBLASTER,
    EF_COLOR_SHELL,
    EF_DOUBLE,
    EF_FLAG1,
    EF_FLAG2,
    EF_FLIES,
    EF_GIB,
    EF_GRENADE,
    EF_HALF_DAMAGE,
    EF_HYPERBLASTER,
    EF_IONRIPPER,
    EF_PENT,
    EF_PLASMA,
    EF_POWERSCREEN,
    EF_QUAD,
    EF_ROCKET,
    EF_ROTATE,
    EF_SPHERETRANS,
    EF_SPINNINGLIGHTS,
    EF_TAGTRAIL,
    EF_TRACKER,
    EF_TRACKERTRAIL,
    EF_TRAP,
    RF_BEAM,
    RF_DEPTHHACK,
    RF_FRAMELERP,
    RF_MINLIGHT,
    RF_SHELL_BLUE,
    RF_SHELL_DOUBLE,
    RF_SHELL_GREEN,
    RF_SHELL_HALF_DAM,
    RF_SHELL_RED,
    RF_TRANSLUCENT,
    RF_USE_DISGUISE,
    RF_VIEWERMODEL,
    RF_WEAPONMODEL,
)
from quake2.shared.game_api import CVAR_LATCH, CVAR_SERVERINFO, EntityState, PlayerState
from quake2.shared.limits import CS_MODELS
from quake2.shared.movement import PMF_NO_PREDICTION, PmType

if TYPE_CHECKING:
    from quake2.client.main import Client

# beams lerp only after this many frames, so a new one doesn't sweep in
LASERLERP_NSKIPS = 2
BFG_LIGHT_RAMP = (300, 400, 600, 300, 150, 75)
# Q2RTX's BFG light when path traced: its colour ("nvgreen") and the
# sphere's radius
BFG_SPHERE_LIGHT = (0.2716, 0.5795, 0.04615, 20.0)
# powerups shown as a colored shell: (effect, shell)
POWERUP_SHELLS = (
    (EF_PENT, RF_SHELL_RED),
    (EF_QUAD, RF_SHELL_BLUE),
    (EF_DOUBLE, RF_SHELL_DOUBLE),
    (EF_HALF_DAMAGE, RF_SHELL_HALF_DAM),
)
# the light the player's own carried effects give: (effect, color)
PLAYER_LIGHTS = (
    (EF_FLAG1, (1.0, 0.1, 0.1)),
    (EF_FLAG2, (0.1, 0.1, 1.0)),
    (EF_TAGTRAIL, (1.0, 1.0, 0.0)),
    (EF_TRACKERTRAIL, (-1.0, -1.0, -1.0)),
)
# the player models with a disguise skin (RF_USE_DISGUISE)
DISGUISES = ("players/male", "players/female", "players/cyborg")
DEFENDER_SPHERE = "models/items/shell/tris.md2"


def animation_frame(effects: int, frame_number: int, time: int) -> int:
    """The model frame for an entity's animation effects (or its own frame)."""
    autoanim = int(2 * time / 1000)  # brush models animate at 2 frames a second
    if effects & EF_ANIM01:
        return autoanim & 1
    if effects & EF_ANIM23:
        return 2 + (autoanim & 1)
    if effects & EF_ANIM_ALL:
        return autoanim
    if effects & EF_ANIM_ALLFAST:
        return int(time / 100)
    return frame_number


def powerup_shells(effects: int, renderfx: int) -> tuple[int, int]:
    """Turns the powerup effects into a color shell."""
    for effect, shell in POWERUP_SHELLS:
        if effects & effect:
            effects = (effects & ~effect) | EF_COLOR_SHELL
            renderfx |= shell
    return effects, renderfx


def rogue_shell_colors(renderfx: int) -> int:
    """Rogue's shell mixing: the combinations that look bad are turned into one color.

    Half damage gives way to red, blue or double; double gives way to red,
    blue or green, and turns red purple and blue cyan.
    """
    if renderfx & RF_SHELL_HALF_DAM and renderfx & (
            RF_SHELL_RED | RF_SHELL_BLUE | RF_SHELL_DOUBLE):
        renderfx &= ~RF_SHELL_HALF_DAM
    if renderfx & RF_SHELL_DOUBLE:
        if renderfx & (RF_SHELL_RED | RF_SHELL_BLUE | RF_SHELL_GREEN):
            renderfx &= ~RF_SHELL_DOUBLE
        if renderfx & RF_SHELL_RED:
            renderfx |= RF_SHELL_BLUE
        elif renderfx & RF_SHELL_BLUE:
            # green if it's on already, otherwise cyan (flash green)
            if renderfx & RF_SHELL_GREEN:
                renderfx &= ~RF_SHELL_BLUE
            else:
                renderfx |= RF_SHELL_GREEN
    return renderfx


def _clamp01(value: float) -> float:
    return min(max(value, 0.0), 1.0)


def _set_origin(ent: scene.Entity, cent: state.ClientEntity, renderfx: int, lerp: float,
                serverframe: int) -> None:
    current, prev = cent.current, cent.prev
    if renderfx & RF_BEAM and serverframe - cent.server_frame_created >= LASERLERP_NSKIPS:
        ent.origin[:] = prev.origin + lerp * (current.origin - prev.origin)
        ent.oldorigin[:] = prev.old_origin + lerp * (current.old_origin - prev.old_origin)
    elif renderfx & (RF_BEAM | RF_FRAMELERP):
        # stepped, as the frames do the animation
        ent.origin[:] = current.origin
        ent.oldorigin[:] = current.old_origin
    else:
        ent.origin[:] = prev.origin + lerp * (current.origin - prev.origin)
        ent.oldorigin[:] = ent.origin


# how far Q2RTX's client sets the player's own model back from the eye, so
# that the view point is in front of its head
VIEWER_MODEL_OFFSET = -15.0


def _stand_behind_the_eye(ent: scene.Entity) -> None:
    """The player's own model as Q2RTX's client hands it to a path tracer:
    upright (a tilted model looks wrong) and set back along its yaw."""
    ent.angles[0] = 0.0
    yaw = math.radians(ent.angles[1])
    offset = np.array([math.cos(yaw), math.sin(yaw), 0.0], dtype=np.float32) * VIEWER_MODEL_OFFSET
    ent.origin += offset
    ent.oldorigin += offset


def adapt_fov(fov: float, width: float, height: float) -> float:
    """A 4:3 field of view adapted to the view's aspect (Hor+).

    ``2 * atan(width / height * 3 / 4 * tan(fov / 2))``, in degrees.
    """
    if width <= 0 or height <= 0:
        return fov
    return math.atan(math.tan(fov / 360.0 * math.pi) * (width / height * 0.75)) / math.pi * 360.0


class FrameEntities:
    """Puts the frame's entities into the view: the server's entities,
    lerped, with their effects, and the player's gun."""

    def __init__(self, client: "Client") -> None:
        self.engine = client.engine
        self.client = client

    def _set_model_and_skin(self, ent: scene.Entity, s1: EntityState,
                            renderfx: int) -> None:
        cl = self.client.level
        if renderfx & RF_BEAM:
            ent.alpha = _clamp01(self.client.cvars.laseralpha.value)
            # the four beam colors are packed in the 32 bits of skinnum
            ent.skinnum = (s1.skinnum >> ((rand.randk() % 4) * 8)) & 0xFF
            ent.model = None
        elif s1.modelindex == 255:
            # a player: their own skin and model
            ent.skinnum = 0
            ci = cl.client_info[s1.skinnum & 0xFF]
            ent.skin = ci.skin
            ent.model = ci.model
            if not ent.skin or not ent.model:
                ent.skin = cl.base_client_info.skin
                ent.model = cl.base_client_info.model
            if renderfx & RF_USE_DISGUISE and ent.skin is not None:
                # the C compares the start of the image's name
                for model in DISGUISES:
                    if ent.skin.name.startswith(model):
                        ent.skin = vid.register_skin(f"{model}/disguise.pcx")
                        ent.model = vid.register_model(f"{model}/tris.md2")
                        break
        else:
            ent.skinnum = s1.skinnum
            ent.skin = None
            ent.model = cl.model_draw[s1.modelindex]

    def _set_angles(self, ent: scene.Entity, cent: state.ClientEntity, s1: EntityState,
                    effects: int, autorotate: float, lerp: float) -> None:
        if effects & EF_ROTATE:
            # bonus items rotate at a fixed rate
            ent.angles[:] = (0, autorotate, 0)
        elif effects & EF_SPINNINGLIGHTS:
            ent.angles[0] = 0
            ent.angles[1] = vectors.angle_mod(int(self.client.level.time / 2)) + s1.angles[1]
            ent.angles[2] = 180
            forward = np.zeros(3, dtype=np.float32)
            start = np.zeros(3, dtype=np.float32)
            vectors.angle_vectors(ent.angles, forward, None, None)
            vectors.vector_ma(ent.origin, 64, forward, start)
            self.client.scene.add_light(start, 100, 1, 0, 0)
        else:
            for i in range(3):
                ent.angles[i] = vectors.lerp_angle(cent.prev.angles[i], cent.current.angles[i],
                                                   lerp)

    def _add_linked_models(self, ent: scene.Entity, s1: EntityState, viewer: int = 0,
                           shell: int = 0) -> None:
        """The entity's other models: a player's weapon, and models 3 and 4;
        ``viewer`` (RF_VIEWERMODEL or 0) goes on them as on the entity, and
        ``shell`` (a path tracer's shell renderfx) on the weapon, as Q2RTX's
        client does."""
        cl = self.client.level
        if s1.modelindex2:
            if s1.modelindex2 == 255:
                # a player's weapon
                ci = cl.client_info[s1.skinnum & 0xFF]
                weapon = s1.skinnum >> 8  # 0 is the default weapon model
                if not self.client.cvars.vwep.value or weapon > state.MAX_CLIENTWEAPONMODELS - 1:
                    weapon = 0
                ent.model = (ci.weapon_models[weapon] or ci.weapon_models[0]
                             or cl.base_client_info.weapon_models[0])
            else:
                ent.model = cl.model_draw[s1.modelindex2]
            # the defender sphere's shell is translucent
            model_name = cl.configstrings[CS_MODELS + s1.modelindex2]
            if text.caseless_equal(model_name, DEFENDER_SPHERE):
                ent.alpha = 0.32
                ent.flags = RF_TRANSLUCENT
            ent.flags |= shell
            self.client.scene.add_entity(ent)
            ent.flags = viewer
            ent.alpha = 0
        for index in (s1.modelindex3, s1.modelindex4):
            if index:
                ent.model = cl.model_draw[index]
                self.client.scene.add_entity(ent)

    def _add_trail(self, ent: scene.Entity, cent: state.ClientEntity, s1: EntityState,
                   effects: int) -> None:
        """The particle trail and light of a moving effect (the first that applies)."""
        origin, last = ent.origin, cent.lerp_origin
        add_light = self.client.scene.add_light
        if effects & EF_ROCKET:
            self.client.effects.rocket_trail(last, origin, cent)
            if self.client.cvars.r1q2_lightstyle.value:
                add_light(origin, 200, 1, 0.23, 0)
            else:
                add_light(origin, 200, 1, 1, 0)
        # EF_BLASTER comes before EF_HYPERBLASTER: EF_BLASTER | EF_TRACKER is
        # the green blaster
        elif effects & EF_BLASTER:
            if effects & EF_TRACKER:
                self.client.effects.blaster_trail2(last, origin)
                add_light(origin, 200, 0, 1, 0)
            else:
                self.client.effects.blaster_trail(last, origin)
                add_light(origin, 200, 1, 1, 0)
        elif effects & EF_HYPERBLASTER:
            if effects & EF_TRACKER:
                add_light(origin, 200, 0, 1, 0)
            else:
                add_light(origin, 200, 1, 1, 0)
        elif effects & (EF_GIB | EF_GRENADE):
            self.client.effects.diminishing_trail(last, origin, cent, effects)
        elif effects & EF_FLIES:
            self.client.entity_effects.fly_effect(cent, origin)
        elif effects & EF_BFG:
            path_traced = vid.path_traced()
            if effects & EF_ANIM_ALLFAST:
                self.client.entity_effects.bfg_particles(ent)
                # Q2RTX's flying ball is half as bright as Yamagi's
                intensity = 100 if path_traced else 200
            else:
                intensity = BFG_LIGHT_RAMP[s1.frame]
            if path_traced:
                # Q2RTX's client lights the BFG with a yellow-green sphere
                add_light(origin, intensity, *BFG_SPHERE_LIGHT)
            else:
                add_light(origin, intensity, 0, 1, 0)
        elif effects & EF_TRAP:
            origin[2] += 32
            self.client.entity_effects.trap_particles(ent)
            add_light(origin, (rand.randk() % 100) + 100, 1, 0.8, 0.1)
        elif effects & EF_FLAG1:
            self.client.effects.flag_trail(last, origin, 242)
            add_light(origin, 225, 1, 0.1, 0.1)
        elif effects & EF_FLAG2:
            self.client.effects.flag_trail(last, origin, 115)
            add_light(origin, 225, 0.1, 0.1, 1)
        elif effects & EF_TAGTRAIL:
            self.client.effects.tag_trail(last, origin, 220)
            add_light(origin, 225, 1.0, 1.0, 0.0)
        elif effects & EF_TRACKERTRAIL:
            if effects & EF_TRACKER:
                intensity = 50 + (500 * (math.sin(self.client.level.time / 500.0) + 1.0))
                add_light(origin, intensity, -1.0, -1.0, -1.0)
            else:
                self.client.effects.tracker_shell(last)
                add_light(origin, 155, -1.0, -1.0, -1.0)
        elif effects & EF_TRACKER:
            self.client.effects.tracker_trail(last, origin, 0)
            add_light(origin, 200, -1, -1, -1)
        elif effects & EF_IONRIPPER:
            self.client.effects.ionripper_trail(last, origin)
            add_light(origin, 100, 1, 0.5, 0.5)
        elif effects & EF_BLUEHYPERBLASTER:
            add_light(origin, 200, 0, 0, 1)
        elif effects & EF_PLASMA:
            if effects & EF_ANIM_ALLFAST:
                self.client.effects.blaster_trail(last, origin)
            add_light(origin, 130, 1, 0.5, 0.5)

    def add_packet_entities(self, server_frame: state.Frame) -> None:
        cl = self.client.level
        # reused for every entity, as in the C: some fields carry over
        ent = scene.Entity()
        autorotate = vectors.angle_mod(cl.time * 0.1)
        lerp = cl.lerpfrac
        mask = state.MAX_PARSE_ENTITIES - 1

        for pnum in range(server_frame.num_entities):
            s1 = self.client.parse_entities[(server_frame.parse_entities + pnum) & mask]
            if s1.number < 0 or s1.number >= len(self.client.entities):
                continue
            cent = self.client.entities[s1.number]
            ent.id = cent.id + scene.RESERVED_ENTITY_IDS

            ent.frame = animation_frame(s1.effects, s1.frame, cl.time)
            effects, renderfx = powerup_shells(s1.effects, s1.renderfx)
            ent.oldframe = cent.prev.frame
            ent.backlerp = 1.0 - lerp
            _set_origin(ent, cent, renderfx, lerp, cl.frame.server_frame)
            self._set_model_and_skin(ent, s1, renderfx)
            # only the black hole model so far
            if renderfx & RF_TRANSLUCENT and not renderfx & RF_BEAM:
                ent.alpha = 0.70
            # the renderfx go on the shell entity, when there is one
            ent.flags = 0 if effects & EF_COLOR_SHELL else renderfx
            self._set_angles(ent, cent, s1, effects, autorotate, lerp)

            viewer = 0
            if s1.number == cl.player_number + 1:
                # the player's own model isn't drawn in first person, only its light
                ent.flags |= RF_VIEWERMODEL
                for effect, color in PLAYER_LIGHTS:
                    if effects & effect:
                        self.client.scene.add_light(ent.origin, 225, *color)
                        break
                if not vid.path_traced():
                    continue
                # Q2RTX's client hands a path tracer the player's model and
                # its linked ones, seen only in shadows and reflections
                viewer = RF_VIEWERMODEL
                _stand_behind_the_eye(ent)

            # invisible
            if not s1.modelindex:
                continue

            if effects & EF_BFG:
                ent.flags |= RF_TRANSLUCENT
                ent.alpha = 0.30
            if effects & EF_PLASMA:
                ent.flags |= RF_TRANSLUCENT
                ent.alpha = 0.6
            if effects & EF_SPHERETRANS:
                ent.flags |= RF_TRANSLUCENT
                ent.alpha = 0.6 if effects & EF_TRACKERTRAIL else 0.3
            # Q2RTX's client gives a path tracer the color shell on the
            # model itself, which glows with it
            shell = 0
            if effects & EF_COLOR_SHELL:
                if self._game_is_rogue():
                    renderfx = rogue_shell_colors(renderfx)
                if vid.path_traced():
                    shell = renderfx
            ent.flags |= shell
            self.client.scene.add_entity(ent)

            # else the color shell is a second entity over the model
            if effects & EF_COLOR_SHELL and not vid.path_traced():
                ent.flags = renderfx | RF_TRANSLUCENT | viewer
                ent.alpha = 0.30
                self.client.scene.add_entity(ent)

            ent.skin = None  # never a custom skin on the linked models
            ent.skinnum = 0
            ent.flags = viewer
            ent.alpha = 0
            self._add_linked_models(ent, s1, viewer, shell)

            if effects & EF_POWERSCREEN:
                ent.model = self.client.temp_entities.models["powerscreen"]
                ent.oldframe = 0
                ent.frame = 0
                ent.flags |= RF_TRANSLUCENT | RF_SHELL_GREEN
                ent.alpha = 0.30
                self.client.scene.add_entity(ent)

            if effects & ~EF_ROTATE:
                self._add_trail(ent, cent, s1, effects)
            cent.lerp_origin[:] = ent.origin

    def _add_view_weapon(self, ps: PlayerState, ops: PlayerState) -> None:
        """The gun in the player's view."""
        cl = self.client.level
        if not self.client.cvars.gun.value:
            return
        # no gun in a wide angle view, unless forced
        if ps.fov > 90 and self.client.cvars.gun.value < 2:
            return
        gun = scene.Entity()
        gun.model = self.client.view.gun_model or cl.model_draw[ps.gunindex]
        if not gun.model:
            return

        lerp = cl.lerpfrac
        for i in range(3):
            gun.origin[i] = (cl.refdef.vieworg[i] + ops.gunoffset[i]
                             + lerp * (ps.gunoffset[i] - ops.gunoffset[i]))
            gun.angles[i] = cl.refdef.viewangles[i] + vectors.lerp_angle(
                ops.gunangles[i], ps.gunangles[i], lerp)
        if self.client.view.gun_frame:
            gun.frame = gun.oldframe = self.client.view.gun_frame
        else:
            gun.frame = ps.gunframe
            # frame 0: the weapon just changed, so no lerp from the old one
            gun.oldframe = 0 if gun.frame == 0 else ops.gunframe
        gun.flags = RF_MINLIGHT | RF_DEPTHHACK | RF_WEAPONMODEL
        if vid.path_traced():
            # Q2RTX's shell_effect_hack: a path tracer's gun glows with the
            # player's powerups
            gun.flags |= self._player_shell()
        gun.id = scene.VIEW_WEAPON_ID
        gun.backlerp = 1.0 - lerp
        gun.oldorigin[:] = gun.origin  # no lerp at all
        self.client.scene.add_entity(gun)

    def _player_shell(self) -> int:
        """The shell renderfx of the player's powerups, if the player's
        entity is in this frame."""
        cl = self.client.level
        number = cl.player_number + 1
        if number >= len(self.client.entities):
            return 0
        player = self.client.entities[number]
        if player.server_frame != cl.frame.server_frame or not player.current.modelindex:
            return 0
        return powerup_shells(player.current.effects, 0)[1]

    def _previous_frame(self) -> state.Frame:
        """The frame to lerp from: the one before, unless it was dropped or invalid."""
        cl = self.client.level
        oldframe = cl.frames[(cl.frame.server_frame - 1) & protocol.UPDATE_MASK]
        if oldframe.server_frame != cl.frame.server_frame - 1 or not oldframe.valid:
            return cl.frame
        return oldframe

    def calc_view_values(self) -> None:
        """Sets the view's origin, angles, field of view and blend, and adds the gun."""
        cl = self.client.level
        refdef = cl.refdef
        ps = cl.frame.player_state
        ops = self._previous_frame().player_state
        # teleported this frame: don't lerp
        if any(abs(int(ops.pmove.origin[i]) - int(ps.pmove.origin[i])) > 256 * 8
               for i in range(3)):
            ops = ps
        lerp = 1.0 if self.client.cvars.paused.value else cl.lerpfrac

        if self.client.cvars.predict.value and not ps.pmove.pm_flags & PMF_NO_PREDICTION:
            # the predicted origin, less what's left of the prediction error
            backlerp = 1.0 - lerp
            for i in range(3):
                refdef.vieworg[i] = (cl.predicted_origin[i] + ops.viewoffset[i]
                                     + cl.lerpfrac * (ps.viewoffset[i] - ops.viewoffset[i])
                                     - backlerp * cl.prediction_error[i])
            # smooth out climbing stairs
            delta = self.client.persistent.realtime - cl.predicted_step_time
            if delta < 100:
                refdef.vieworg[2] -= cl.predicted_step * (100 - delta) * 0.01
        else:
            for i in range(3):
                old = ops.pmove.origin[i] * 0.125 + ops.viewoffset[i]
                new = ps.pmove.origin[i] * 0.125 + ps.viewoffset[i]
                refdef.vieworg[i] = old + lerp * (new - old)

        if ps.pmove.pm_type < PmType.DEAD:
            # the predicted angles, with the local movement
            refdef.viewangles[:] = cl.predicted_angles
        else:
            # a demo or a locked view: the lerped angles
            for i in range(3):
                refdef.viewangles[i] = vectors.lerp_angle(ops.viewangles[i], ps.viewangles[i],
                                                          lerp)
        if self.client.cvars.kickangles.value:
            for i in range(3):
                refdef.viewangles[i] += vectors.lerp_angle(ops.kick_angles[i], ps.kick_angles[i],
                                                           lerp)
        vectors.angle_vectors(refdef.viewangles, cl.v_forward, cl.v_right, cl.v_up)

        fov = ops.fov + lerp * (ps.fov - ops.fov)
        horplus = self.client.cvars.horplus.value
        refdef.fov_x = adapt_fov(fov, refdef.width, refdef.height) if horplus else fov
        # the blend isn't lerped
        refdef.blend[:] = ps.blend
        self._add_view_weapon(ps, ops)

    def add_entities(self) -> None:
        """Adds the entities, particles and lights of the frame to the view."""
        cl = self.client.level
        if self.client.persistent.state != state.ConnectionState.ACTIVE:
            return
        servertime = cl.frame.server_time
        if cl.time > servertime:
            if self.client.cvars.showclamp.value:
                printing.printf("high clamp %i\n", cl.time - servertime)
            cl.time = servertime
            cl.lerpfrac = 1.0
        elif cl.time < servertime - 100:
            if self.client.cvars.showclamp.value:
                printing.printf("low clamp %i\n", servertime - 100 - cl.time)
            cl.time = servertime - 100
            cl.lerpfrac = 0
        else:
            cl.lerpfrac = 1.0 - (servertime - cl.time) * 0.01
        if self.engine.frame_cvars.timedemo.value:
            cl.lerpfrac = 1.0

        self.calc_view_values()
        self.add_packet_entities(cl.frame)
        self.client.temp_entities.add_to_view()
        self.client.particles.add_to_view(cl.time)
        self.client.dynamic_lights.add_to_view()
        self.client.light_styles.add_to_view()

    def entity_sound_velocity(self, entity: int) -> np.ndarray:
        """How far an entity moved in the last frame, for the sound's Doppler effect."""
        if entity < 0 or entity >= len(self.client.entities):
            return np.zeros(3, dtype=np.float32)
        cent = self.client.entities[entity]
        return cent.current.origin - cent.prev.origin

    def view_velocity(self) -> np.ndarray:
        """The player's velocity (from the 12.3 fixed point of pmove)."""
        velocity: Any = self.client.level.frame.player_state.pmove.velocity
        return (velocity * (1.0 / 8.0)).astype(np.float32)

    def _game_is_rogue(self) -> bool:
        """Whether the game is Rogue's (the mission pack with its own shell colors)."""
        game = self.engine.cvars.get("game", "", CVAR_LATCH | CVAR_SERVERINFO)
        return game.string == "rogue"
