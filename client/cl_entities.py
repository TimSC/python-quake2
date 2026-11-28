"""Putting the frame's entities into the view (Yamagi's cl_entities.c).

``add_entities`` runs each rendered frame: it clamps the client's time
to the server frame, works out the view (``calc_view_values``: origin,
angles, field of view and the gun), then adds the packet entities, with
their linked models, shells and trails, and the temporary entities,
particles and lights.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from typing import Any

import numpy as np

from client import (
    cl_effects,
    cl_lights,
    cl_main,
    cl_particles,
    cl_tempentities,
    cl_view,
    ref,
)
from client.header import client as client_h
from client.vid import vid
from common import clientserver, cvar, frame
from common.header import common as common_h
from common.header import shared
from common.shared import rand
from common.shared import shared as shared_c

# beams lerp only after this many frames, so a new one doesn't sweep in
LASERLERP_NSKIPS = 2
BFG_LIGHT_RAMP = (300, 400, 600, 300, 150, 75)
# powerups shown as a colored shell: (effect, shell)
POWERUP_SHELLS = (
    (shared.EF_PENT, shared.RF_SHELL_RED),
    (shared.EF_QUAD, shared.RF_SHELL_BLUE),
    (shared.EF_DOUBLE, shared.RF_SHELL_DOUBLE),
    (shared.EF_HALF_DAMAGE, shared.RF_SHELL_HALF_DAM),
)
# the light the player's own carried effects give: (effect, color)
PLAYER_LIGHTS = (
    (shared.EF_FLAG1, (1.0, 0.1, 0.1)),
    (shared.EF_FLAG2, (0.1, 0.1, 1.0)),
    (shared.EF_TAGTRAIL, (1.0, 1.0, 0.0)),
    (shared.EF_TRACKERTRAIL, (-1.0, -1.0, -1.0)),
)
# the player models with a disguise skin (RF_USE_DISGUISE)
DISGUISES = ("players/male", "players/female", "players/cyborg")
DEFENDER_SPHERE = "models/items/shell/tris.md2"


def animation_frame(effects: int, frame_number: int, time: int) -> int:
    """The model frame for an entity's animation effects (or its own frame)."""
    autoanim = int(2 * time / 1000)  # brush models animate at 2 frames a second
    if effects & shared.EF_ANIM01:
        return autoanim & 1
    if effects & shared.EF_ANIM23:
        return 2 + (autoanim & 1)
    if effects & shared.EF_ANIM_ALL:
        return autoanim
    if effects & shared.EF_ANIM_ALLFAST:
        return int(time / 100)
    return frame_number


def powerup_shells(effects: int, renderfx: int) -> tuple[int, int]:
    """Turns the powerup effects into a color shell."""
    for effect, shell in POWERUP_SHELLS:
        if effects & effect:
            effects = (effects & ~effect) | shared.EF_COLOR_SHELL
            renderfx |= shell
    return effects, renderfx


def rogue_shell_colors(renderfx: int) -> int:
    """Rogue's shell mixing: the combinations that look bad are turned into one color.

    Half damage gives way to red, blue or double; double gives way to red,
    blue or green, and turns red purple and blue cyan.
    """
    if renderfx & shared.RF_SHELL_HALF_DAM and renderfx & (
            shared.RF_SHELL_RED | shared.RF_SHELL_BLUE | shared.RF_SHELL_DOUBLE):
        renderfx &= ~shared.RF_SHELL_HALF_DAM
    if renderfx & shared.RF_SHELL_DOUBLE:
        if renderfx & (shared.RF_SHELL_RED | shared.RF_SHELL_BLUE | shared.RF_SHELL_GREEN):
            renderfx &= ~shared.RF_SHELL_DOUBLE
        if renderfx & shared.RF_SHELL_RED:
            renderfx |= shared.RF_SHELL_BLUE
        elif renderfx & shared.RF_SHELL_BLUE:
            # green if it's on already, otherwise cyan (flash green)
            if renderfx & shared.RF_SHELL_GREEN:
                renderfx &= ~shared.RF_SHELL_BLUE
            else:
                renderfx |= shared.RF_SHELL_GREEN
    return renderfx


def _clamp01(value: float) -> float:
    return min(max(value, 0.0), 1.0)


def _set_origin(ent: ref.Entity, cent: client_h.ClientEntity, renderfx: int, lerp: float,
                serverframe: int) -> None:
    current, prev = cent.current, cent.prev
    if renderfx & shared.RF_BEAM and serverframe - cent.server_frame_created >= LASERLERP_NSKIPS:
        ent.origin[:] = prev.origin + lerp * (current.origin - prev.origin)
        ent.oldorigin[:] = prev.old_origin + lerp * (current.old_origin - prev.old_origin)
    elif renderfx & (shared.RF_BEAM | shared.RF_FRAMELERP):
        # stepped, as the frames do the animation
        ent.origin[:] = current.origin
        ent.oldorigin[:] = current.old_origin
    else:
        ent.origin[:] = prev.origin + lerp * (current.origin - prev.origin)
        ent.oldorigin[:] = ent.origin


def _set_model_and_skin(ent: ref.Entity, s1: shared.entity_state_t, renderfx: int) -> None:
    cl = cl_main.cl
    if renderfx & shared.RF_BEAM:
        ent.alpha = _clamp01(cl_main.client.cvars.laseralpha.value)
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
        if renderfx & shared.RF_USE_DISGUISE and ent.skin is not None:
            # the C compares the start of the image's name
            for model in DISGUISES:
                if ent.skin.name.startswith(model):
                    ent.skin = vid.R_RegisterSkin(f"{model}/disguise.pcx")
                    ent.model = vid.R_RegisterModel(f"{model}/tris.md2")
                    break
    else:
        ent.skinnum = s1.skinnum
        ent.skin = None
        ent.model = cl.model_draw[s1.modelindex]


def _set_angles(ent: ref.Entity, cent: client_h.ClientEntity, s1: shared.entity_state_t,
                effects: int, autorotate: float, lerp: float) -> None:
    if effects & shared.EF_ROTATE:
        # bonus items rotate at a fixed rate
        ent.angles[:] = (0, autorotate, 0)
    elif effects & shared.EF_SPINNINGLIGHTS:
        ent.angles[0] = 0
        ent.angles[1] = shared_c.anglemod(int(cl_main.cl.time / 2)) + s1.angles[1]
        ent.angles[2] = 180
        forward = np.zeros(3, dtype=np.float32)
        start = np.zeros(3, dtype=np.float32)
        shared_c.AngleVectors(ent.angles, forward, None, None)
        shared_c.VectorMA(ent.origin, 64, forward, start)
        cl_view.scene.add_light(start, 100, 1, 0, 0)
    else:
        for i in range(3):
            ent.angles[i] = shared_c.LerpAngle(cent.prev.angles[i], cent.current.angles[i], lerp)


def _add_linked_models(ent: ref.Entity, s1: shared.entity_state_t) -> None:
    """The entity's other models: a player's weapon, and models 3 and 4."""
    cl = cl_main.cl
    if s1.modelindex2:
        if s1.modelindex2 == 255:
            # a player's weapon
            ci = cl.client_info[s1.skinnum & 0xFF]
            weapon = s1.skinnum >> 8  # 0 is the default weapon model
            if not cl_main.client.cvars.vwep.value or weapon > client_h.MAX_CLIENTWEAPONMODELS - 1:
                weapon = 0
            ent.model = (ci.weapon_models[weapon] or ci.weapon_models[0]
                         or cl.base_client_info.weapon_models[0])
        else:
            ent.model = cl.model_draw[s1.modelindex2]
        # the defender sphere's shell is translucent
        model_name = cl.configstrings[shared.CS_MODELS + s1.modelindex2]
        if not shared_c.Q_strcasecmp(model_name, DEFENDER_SPHERE):
            ent.alpha = 0.32
            ent.flags = shared.RF_TRANSLUCENT
        cl_view.scene.add_entity(ent)
        ent.flags = 0
        ent.alpha = 0
    for index in (s1.modelindex3, s1.modelindex4):
        if index:
            ent.model = cl.model_draw[index]
            cl_view.scene.add_entity(ent)


def _add_trail(ent: ref.Entity, cent: client_h.ClientEntity, s1: shared.entity_state_t,
               effects: int) -> None:
    """The particle trail and light of a moving effect (the first that applies)."""
    origin, last = ent.origin, cent.lerp_origin
    add_light = cl_view.scene.add_light
    if effects & shared.EF_ROCKET:
        cl_effects.rocket_trail(last, origin, cent)
        if cl_main.client.cvars.r1q2_lightstyle.value:
            add_light(origin, 200, 1, 0.23, 0)
        else:
            add_light(origin, 200, 1, 1, 0)
    # EF_BLASTER comes before EF_HYPERBLASTER: EF_BLASTER | EF_TRACKER is
    # the green blaster
    elif effects & shared.EF_BLASTER:
        if effects & shared.EF_TRACKER:
            cl_effects.blaster_trail2(last, origin)
            add_light(origin, 200, 0, 1, 0)
        else:
            cl_effects.blaster_trail(last, origin)
            add_light(origin, 200, 1, 1, 0)
    elif effects & shared.EF_HYPERBLASTER:
        if effects & shared.EF_TRACKER:
            add_light(origin, 200, 0, 1, 0)
        else:
            add_light(origin, 200, 1, 1, 0)
    elif effects & (shared.EF_GIB | shared.EF_GRENADE):
        cl_effects.diminishing_trail(last, origin, cent, effects)
    elif effects & shared.EF_FLIES:
        cl_effects.fly_effect(cent, origin)
    elif effects & shared.EF_BFG:
        if effects & shared.EF_ANIM_ALLFAST:
            cl_effects.bfg_particles(ent)
            intensity = 200
        else:
            intensity = BFG_LIGHT_RAMP[s1.frame]
        add_light(origin, intensity, 0, 1, 0)
    elif effects & shared.EF_TRAP:
        origin[2] += 32
        cl_effects.trap_particles(ent)
        add_light(origin, (rand.randk() % 100) + 100, 1, 0.8, 0.1)
    elif effects & shared.EF_FLAG1:
        cl_effects.flag_trail(last, origin, 242)
        add_light(origin, 225, 1, 0.1, 0.1)
    elif effects & shared.EF_FLAG2:
        cl_effects.flag_trail(last, origin, 115)
        add_light(origin, 225, 0.1, 0.1, 1)
    elif effects & shared.EF_TAGTRAIL:
        cl_effects.tag_trail(last, origin, 220)
        add_light(origin, 225, 1.0, 1.0, 0.0)
    elif effects & shared.EF_TRACKERTRAIL:
        if effects & shared.EF_TRACKER:
            intensity = 50 + (500 * (math.sin(cl_main.cl.time / 500.0) + 1.0))
            add_light(origin, intensity, -1.0, -1.0, -1.0)
        else:
            cl_effects.tracker_shell(last)
            add_light(origin, 155, -1.0, -1.0, -1.0)
    elif effects & shared.EF_TRACKER:
        cl_effects.tracker_trail(last, origin, 0)
        add_light(origin, 200, -1, -1, -1)
    elif effects & shared.EF_IONRIPPER:
        cl_effects.ionripper_trail(last, origin)
        add_light(origin, 100, 1, 0.5, 0.5)
    elif effects & shared.EF_BLUEHYPERBLASTER:
        add_light(origin, 200, 0, 0, 1)
    elif effects & shared.EF_PLASMA:
        if effects & shared.EF_ANIM_ALLFAST:
            cl_effects.blaster_trail(last, origin)
        add_light(origin, 130, 1, 0.5, 0.5)


def add_packet_entities(server_frame: client_h.Frame) -> None:
    cl = cl_main.cl
    # reused for every entity, as in the C: some fields carry over
    ent = ref.Entity()
    autorotate = shared_c.anglemod(cl.time * 0.1)
    lerp = cl.lerpfrac
    mask = client_h.MAX_PARSE_ENTITIES - 1

    for pnum in range(server_frame.num_entities):
        s1 = cl_main.client.parse_entities[(server_frame.parse_entities + pnum) & mask]
        if s1.number < 0 or s1.number >= len(cl_main.client.entities):
            continue
        cent = cl_main.client.entities[s1.number]

        ent.frame = animation_frame(s1.effects, s1.frame, cl.time)
        effects, renderfx = powerup_shells(s1.effects, s1.renderfx)
        ent.oldframe = cent.prev.frame
        ent.backlerp = 1.0 - lerp
        _set_origin(ent, cent, renderfx, lerp, cl.frame.server_frame)
        _set_model_and_skin(ent, s1, renderfx)
        # only the black hole model so far
        if renderfx & shared.RF_TRANSLUCENT and not renderfx & shared.RF_BEAM:
            ent.alpha = 0.70
        # the renderfx go on the shell entity, when there is one
        ent.flags = 0 if effects & shared.EF_COLOR_SHELL else renderfx
        _set_angles(ent, cent, s1, effects, autorotate, lerp)

        if s1.number == cl.player_number + 1:
            # the player's own model isn't drawn in first person, only its light
            ent.flags |= shared.RF_VIEWERMODEL
            for effect, color in PLAYER_LIGHTS:
                if effects & effect:
                    cl_view.scene.add_light(ent.origin, 225, *color)
                    break
            continue

        # invisible
        if not s1.modelindex:
            continue

        if effects & shared.EF_BFG:
            ent.flags |= shared.RF_TRANSLUCENT
            ent.alpha = 0.30
        if effects & shared.EF_PLASMA:
            ent.flags |= shared.RF_TRANSLUCENT
            ent.alpha = 0.6
        if effects & shared.EF_SPHERETRANS:
            ent.flags |= shared.RF_TRANSLUCENT
            ent.alpha = 0.6 if effects & shared.EF_TRACKERTRAIL else 0.3
        cl_view.scene.add_entity(ent)

        # the color shell is a second entity over the model
        if effects & shared.EF_COLOR_SHELL:
            if _game_is_rogue():
                renderfx = rogue_shell_colors(renderfx)
            ent.flags = renderfx | shared.RF_TRANSLUCENT
            ent.alpha = 0.30
            cl_view.scene.add_entity(ent)

        ent.skin = None  # never a custom skin on the linked models
        ent.skinnum = 0
        ent.flags = 0
        ent.alpha = 0
        _add_linked_models(ent, s1)

        if effects & shared.EF_POWERSCREEN:
            ent.model = cl_tempentities.temp_entities.models["powerscreen"]
            ent.oldframe = 0
            ent.frame = 0
            ent.flags |= shared.RF_TRANSLUCENT | shared.RF_SHELL_GREEN
            ent.alpha = 0.30
            cl_view.scene.add_entity(ent)

        if effects & ~shared.EF_ROTATE:
            _add_trail(ent, cent, s1, effects)
        cent.lerp_origin[:] = ent.origin


def _game_is_rogue() -> bool:
    """Whether the game is Rogue's (the mission pack with its own shell colors)."""
    return cvar.Cvar_Get("game", "", shared.CVAR_LATCH | shared.CVAR_SERVERINFO).string == "rogue"


def _add_view_weapon(ps: shared.player_state_t, ops: shared.player_state_t) -> None:
    """The gun in the player's view."""
    cl = cl_main.cl
    if not cl_main.client.cvars.gun.value:
        return
    # no gun in a wide angle view, unless forced
    if ps.fov > 90 and cl_main.client.cvars.gun.value < 2:
        return
    gun = ref.Entity()
    gun.model = cl_view.view.gun_model or cl.model_draw[ps.gunindex]
    if not gun.model:
        return

    lerp = cl.lerpfrac
    for i in range(3):
        gun.origin[i] = (cl.refdef.vieworg[i] + ops.gunoffset[i]
                         + lerp * (ps.gunoffset[i] - ops.gunoffset[i]))
        gun.angles[i] = cl.refdef.viewangles[i] + shared_c.LerpAngle(
            ops.gunangles[i], ps.gunangles[i], lerp)
    if cl_view.view.gun_frame:
        gun.frame = gun.oldframe = cl_view.view.gun_frame
    else:
        gun.frame = ps.gunframe
        # frame 0: the weapon just changed, so no lerp from the old one
        gun.oldframe = 0 if gun.frame == 0 else ops.gunframe
    gun.flags = shared.RF_MINLIGHT | shared.RF_DEPTHHACK | shared.RF_WEAPONMODEL
    gun.backlerp = 1.0 - lerp
    gun.oldorigin[:] = gun.origin  # no lerp at all
    cl_view.scene.add_entity(gun)


def adapt_fov(fov: float, width: float, height: float) -> float:
    """A 4:3 field of view adapted to the view's aspect (Hor+).

    ``2 * atan(width / height * 3 / 4 * tan(fov / 2))``, in degrees.
    """
    if width <= 0 or height <= 0:
        return fov
    return math.atan(math.tan(fov / 360.0 * math.pi) * (width / height * 0.75)) / math.pi * 360.0


def _previous_frame() -> client_h.Frame:
    """The frame to lerp from: the one before, unless it was dropped or invalid."""
    cl = cl_main.cl
    oldframe = cl.frames[(cl.frame.server_frame - 1) & common_h.UPDATE_MASK]
    if oldframe.server_frame != cl.frame.server_frame - 1 or not oldframe.valid:
        return cl.frame
    return oldframe


def calc_view_values() -> None:
    """Sets the view's origin, angles, field of view and blend, and adds the gun."""
    cl = cl_main.cl
    refdef = cl.refdef
    ps = cl.frame.player_state
    ops = _previous_frame().player_state
    # teleported this frame: don't lerp
    if any(abs(int(ops.pmove.origin[i]) - int(ps.pmove.origin[i])) > 256 * 8
           for i in range(3)):
        ops = ps
    lerp = 1.0 if cl_main.client.cvars.paused.value else cl.lerpfrac

    if cl_main.client.cvars.predict.value and not ps.pmove.pm_flags & shared.PMF_NO_PREDICTION:
        # the predicted origin, less what's left of the prediction error
        backlerp = 1.0 - lerp
        for i in range(3):
            refdef.vieworg[i] = (cl.predicted_origin[i] + ops.viewoffset[i]
                                 + cl.lerpfrac * (ps.viewoffset[i] - ops.viewoffset[i])
                                 - backlerp * cl.prediction_error[i])
        # smooth out climbing stairs
        delta = cl_main.cls.realtime - cl.predicted_step_time
        if delta < 100:
            refdef.vieworg[2] -= cl.predicted_step * (100 - delta) * 0.01
    else:
        for i in range(3):
            refdef.vieworg[i] = (ops.pmove.origin[i] * 0.125 + ops.viewoffset[i]
                                 + lerp * (ps.pmove.origin[i] * 0.125 + ps.viewoffset[i]
                                           - (ops.pmove.origin[i] * 0.125 + ops.viewoffset[i])))

    if ps.pmove.pm_type < shared.pmtype_t.PM_DEAD.value:
        # the predicted angles, with the local movement
        refdef.viewangles[:] = cl.predicted_angles
    else:
        # a demo or a locked view: the lerped angles
        for i in range(3):
            refdef.viewangles[i] = shared_c.LerpAngle(ops.viewangles[i], ps.viewangles[i], lerp)
    if cl_main.client.cvars.kickangles.value:
        for i in range(3):
            refdef.viewangles[i] += shared_c.LerpAngle(ops.kick_angles[i], ps.kick_angles[i],
                                                       lerp)
    shared_c.AngleVectors(refdef.viewangles, cl.v_forward, cl.v_right, cl.v_up)

    fov = ops.fov + lerp * (ps.fov - ops.fov)
    horplus = cl_main.client.cvars.horplus.value
    refdef.fov_x = adapt_fov(fov, refdef.width, refdef.height) if horplus else fov
    # the blend isn't lerped
    refdef.blend[:] = ps.blend
    _add_view_weapon(ps, ops)


def add_entities() -> None:
    """Adds the entities, particles and lights of the frame to the view."""
    cl = cl_main.cl
    if cl_main.cls.state != client_h.ConnectionState.ACTIVE:
        return
    servertime = cl.frame.server_time
    if cl.time > servertime:
        if cl_main.client.cvars.showclamp.value:
            clientserver.Com_Printf("high clamp %i\n", cl.time - servertime)
        cl.time = servertime
        cl.lerpfrac = 1.0
    elif cl.time < servertime - 100:
        if cl_main.client.cvars.showclamp.value:
            clientserver.Com_Printf("low clamp %i\n", servertime - 100 - cl.time)
        cl.time = servertime - 100
        cl.lerpfrac = 0
    else:
        cl.lerpfrac = 1.0 - (servertime - cl.time) * 0.01
    if frame.cl_timedemo.value:
        cl.lerpfrac = 1.0

    calc_view_values()
    add_packet_entities(cl.frame)
    cl_tempentities.temp_entities.add_to_view()
    cl_particles.particles.add_to_view(cl.time)
    cl_lights.dynamic_lights.add_to_view()
    cl_lights.light_styles.add_to_view()


def entity_sound_velocity(entity: int) -> np.ndarray:
    """How far an entity moved in the last frame, for the sound's Doppler effect."""
    if entity < 0 or entity >= len(cl_main.client.entities):
        return np.zeros(3, dtype=np.float32)
    cent = cl_main.client.entities[entity]
    return cent.current.origin - cent.prev.origin


def view_velocity() -> np.ndarray:
    """The player's velocity (from the 12.3 fixed point of pmove)."""
    velocity: Any = cl_main.cl.frame.player_state.pmove.velocity
    return (velocity * (1.0 / 8.0)).astype(np.float32)
