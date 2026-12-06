"""The player's view: the blends, the pain sounds and the model's animation."""

from types import SimpleNamespace

import numpy as np
import pytest

# imported the way the game imports the server (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.shared.effects import EF_QUAD
from quake2.shared.movement import PMF_DUCKED
from quake2.game import main
from quake2.game import local
from quake2.game.player import frames
from quake2.game.player import view as p_view


def test_add_blend_mixes_by_alpha():
    blend = np.zeros(4, dtype=np.float32)
    p_view.add_blend(1, 0, 0, 0.5, blend)
    p_view.add_blend(0, 0, 1, 0.5, blend)
    # the red was half of the 0.75: two thirds of the colour
    assert blend.tolist() == pytest.approx([2 / 3, 0, 1 / 3, 0.75])
    p_view.add_blend(0, 1, 0, 0, blend)  # no alpha: no change
    assert blend[3] == pytest.approx(0.75)


@pytest.mark.parametrize(("health", "level"), [(10, 25), (25, 50), (60, 75), (75, 100)])
def test_pain_sound_by_health(health, level):
    assert p_view._pain_level(health) == level


def player(frame, priority, end, ground=True, ducked=False, duck=False, run=False):
    client = SimpleNamespace(anim_priority=priority, anim_end=end, anim_duck=duck,
                             anim_run=run, ps=SimpleNamespace(pmove=SimpleNamespace(
                                 pm_flags=PMF_DUCKED if ducked else 0)))
    return SimpleNamespace(client=client, groundentity=object() if ground else None,
                           s=SimpleNamespace(modelindex=p_view.PLAYER_MODEL, frame=frame))


def animate(ent, speed=0.0):
    view = p_view.PlayerView()
    view.xyspeed = speed
    view.set_client_frame(ent)
    return ent.s.frame, ent.client.anim_priority, ent.client.anim_end


def test_an_animation_plays_on():
    ent = player(frames.FRAME_attack1, local.ANIM_ATTACK, frames.FRAME_attack8)
    assert animate(ent) == (frames.FRAME_attack1 + 1, local.ANIM_ATTACK, frames.FRAME_attack8)


def test_a_finished_animation_goes_back_to_standing():
    # the port stayed on the attack's last frame
    ent = player(frames.FRAME_attack8, local.ANIM_ATTACK, frames.FRAME_attack8)
    assert animate(ent) == (frames.FRAME_stand01, local.ANIM_BASIC, frames.FRAME_stand40)


def test_crouching_starts_its_animation_at_once():
    # the port finished the attack first
    ent = player(frames.FRAME_attack2, local.ANIM_ATTACK, frames.FRAME_attack8, ducked=True)
    assert animate(ent, speed=100) == (frames.FRAME_crwalk1, local.ANIM_BASIC,
                                       frames.FRAME_crwalk6)


def test_landing_and_dying():
    ent = player(frames.FRAME_jump2, local.ANIM_JUMP, frames.FRAME_jump2)
    assert animate(ent) == (frames.FRAME_jump3, local.ANIM_WAVE, frames.FRAME_jump6)
    ent = player(frames.FRAME_jump2, local.ANIM_JUMP, frames.FRAME_jump2, ground=False)
    assert animate(ent) == (frames.FRAME_jump2, local.ANIM_JUMP, frames.FRAME_jump2)
    ent = player(frames.FRAME_death106, local.ANIM_DEATH, frames.FRAME_death106)
    assert animate(ent) == (frames.FRAME_death106, local.ANIM_DEATH, frames.FRAME_death106)


def test_reversing_then_standing():
    ent = player(frames.FRAME_pain104, local.ANIM_REVERSE, frames.FRAME_pain101)
    assert animate(ent)[0] == frames.FRAME_pain103
    ent = player(frames.FRAME_pain101, local.ANIM_REVERSE, frames.FRAME_pain101)
    assert animate(ent) == (frames.FRAME_stand01, local.ANIM_BASIC, frames.FRAME_stand40)


@pytest.mark.parametrize(("remaining", "shows"), [
    (100.0, True),  # well before the end
    (29.0, True),   # fading: 29 has bit 4 set
    (28.5, True),   # truncated to 28, as the C's int: bit 4 set
    (19.0, False),  # fading, bit 4 clear
    (0.0, False),   # run out
])
def test_quad_shell_with_a_loaded_save_s_float_frame_numbers(monkeypatch, remaining, shows):
    # a loaded save gives the client's frame numbers as floats (gclient_t's are)
    monkeypatch.setattr(main.game, "level", SimpleNamespace(
        time=10.0, framenum=100, intermissiontime=0), raising=False)
    client = SimpleNamespace(quad_framenum=100 + remaining, invincible_framenum=0.0)
    ent = SimpleNamespace(health=100, client=client, powerarmor_time=0, flags=0,
                          s=SimpleNamespace(effects=0, renderfx=0))
    p_view.view.set_client_effects(main.game, ent)
    assert bool(ent.s.effects & EF_QUAD) == shows
