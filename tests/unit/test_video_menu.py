"""The video menu: what it shows for each renderer and what applying it sets."""

from types import SimpleNamespace

import pytest

# imported the way the game imports the client (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.client import main
from quake2.client import key_numbers as kb
from quake2.client.menu import controls, menu, videomenu
from tests.unit.shared_engine import engine
from quake2.engine.cvars import CvarRegistry
from quake2.shared.game_api import CVAR_ARCHIVE


@pytest.fixture
def video(monkeypatch):
    registry = CvarRegistry()
    monkeypatch.setattr(engine, "cvars", registry)
    vid = videomenu.vid
    monkeypatch.setattr(vid.video, "cvars", vid.VideoCvars(
        gamma=registry.get("vid_gamma", "1", 0), fullscreen=registry.get("vid_fullscreen", "0", 0),
        renderer=registry.get("vid_renderer", "gl1", 0)))
    monkeypatch.setattr(vid, "display", SimpleNamespace(width=640, height=480))
    monkeypatch.setattr(vid, "has_renderer", lambda name: name in ("gl1", "gl3"))
    monkeypatch.setattr(engine.client.screen, "menu_scale", lambda: 1)
    commands = []
    monkeypatch.setattr(engine.commands, "add_text", commands.append)
    monkeypatch.setattr(menu.MenuStack, "force_menu_off", lambda self: None)
    video_menu = videomenu.VideoMenu(engine.client)
    return SimpleNamespace(menu=video_menu, registry=registry, commands=commands)


def names(video):
    return [item.name for item in video.menu.menu.items]


def test_mode_and_power_of_two_positions():
    assert videomenu.MODES[videomenu.mode_position(32)] == (32, "[1600 900  ]")
    assert videomenu.mode_position(99) == 3
    assert [videomenu.pow2_position(v) for v in (0, 1, 2, 3, 8, 64, -4)] == [0, 0, 1, 1, 3, 4, 0]


def test_gl1_menu(video):
    video.menu.build()
    assert names(video) == [
        "renderer", "video mode", "brightness", "field of view", "color intensity",
        "overbrights", "min. light level", "ui scale", "fullscreen", "vertical sync",
        "aniso filtering", "multisampling", "texture filter", "reset to default", "apply"]
    items = video.menu.menu.items
    assert [item.y for item in items[-3:]] == [150, 170, 180]  # a gap before the actions
    renderer = video.menu.renderer
    assert (renderer.itemnames, renderer.curvalue) == (
        ["[OpenGL 1.4]", "[OpenGL 3.2]", "[Custom    ]"], 0)
    assert video.menu.mode.curvalue == videomenu.mode_position(4)
    assert video.menu.uiscale.curvalue == 0  # auto


def test_gl3_menu_and_an_unknown_renderer(video):
    video.registry.set("vid_renderer", "GL3")  # the families ignore case
    video.registry.set("gl_texturemode", "gl_linear")
    video.menu.build()
    assert "color light" in names(video)
    assert video.menu.renderer.curvalue == 2  # but the list doesn't: custom
    assert video.menu.filter.curvalue == 1
    video.registry.set("vid_renderer", "mine")
    video.menu.build()
    assert "texture filter" not in names(video) and "color intensity" not in names(video)


@pytest.mark.parametrize(("hud", "others", "position"), [
    ("-1", "-1", 0), ("2", "2", 2), ("2.5", "2.5", 7), ("9", "9", 7), ("2", "3", 7)])
def test_ui_scale(video, hud, others, position):
    video.registry.set("r_hudscale", hud)
    for name in ("r_consolescale", "r_menuscale", "crosshair_scale"):
        video.registry.get(name, "-1", CVAR_ARCHIVE)
        video.registry.set(name, others)
    video.menu.build()
    assert video.menu.uiscale.curvalue == position


def test_apply(video):
    video.menu.build()
    menu = video.menu
    menu.renderer.curvalue = 1
    menu.mode.curvalue = videomenu.CUSTOM_MODE - 1
    menu.uiscale.curvalue = 3
    menu.anisotropic.curvalue = 2
    menu.apply_changes()
    value = video.registry.string
    assert (value("vid_renderer"), value("r_mode"), value("r_anisotropic")) == ("gl3", "-2", "4")
    assert {value(n) for n in ("r_hudscale", "r_consolescale", "r_menuscale",
                               "crosshair_scale")} == {"3"}
    assert video.commands == ["vid_restart\n"]


def test_apply_keeps_custom_choices(video):
    video.registry.set("r_mode", "-1")
    video.registry.get("r_consolescale", "-1", 0)
    video.registry.set("r_consolescale", "2")
    video.menu.build()
    menu = video.menu
    menu.renderer.curvalue = len(menu.renderers)  # custom: can't be set
    menu.apply_changes()
    assert (video.registry.string("vid_renderer"), video.registry.string("r_mode")) == ("gl1",
                                                                                        "-1")
    assert video.registry.string("r_consolescale") == "2"


def test_select_vulkan_rtx_preview(video, monkeypatch) -> None:
    monkeypatch.setattr(videomenu.vid, "has_renderer", lambda name: name in ("gl1", "gl3", "rtx"))
    video.menu.build()
    renderer = video.menu.renderer
    renderer.curvalue = renderer.itemnames.index("[Vulkan RTX (Preview)]")
    video.menu.apply_changes()

    assert video.registry.string("vid_renderer") == "rtx"
    assert video.commands == ["vid_restart\n"]
    video.menu.build()
    assert renderer.itemnames[renderer.curvalue] == "[Vulkan RTX (Preview)]"


def test_select_the_vulkan_path_tracer_and_its_settings(video, monkeypatch) -> None:
    monkeypatch.setattr(videomenu.vid, "has_renderer", lambda name: name in ("gl1", "vkpt"))
    video.menu.build()
    renderer = video.menu.renderer
    renderer.curvalue = renderer.itemnames.index("[Vulkan Path Tracer]")
    video.menu.apply_changes()

    assert video.registry.string("vid_renderer") == "vkpt"
    video.menu.build()
    # the path tracer's settings have their own menu
    assert "path tracer settings" in names(video)
    assert "color intensity" not in names(video) and "render scale" not in names(video)


def test_choosing_a_renderer_shows_its_settings_before_apply(video, monkeypatch) -> None:
    monkeypatch.setattr(videomenu.vid, "has_renderer", lambda name: name in ("gl1", "gl3", "vkpt"))
    video.menu.build()
    menu = video.menu
    menu.mode.curvalue = 7
    renderer = menu.renderer
    renderer.curvalue = renderer.itemnames.index("[Vulkan Path Tracer]")
    renderer.callback(renderer)

    assert "path tracer settings" in names(video) and "min. light level" not in names(video)
    assert menu.mode.curvalue == 7  # the other choices stay
    assert video.registry.string("vid_renderer") == "gl1"  # nothing set until apply
    assert video.commands == []

    renderer.curvalue = renderer.itemnames.index("[OpenGL 3.2]")
    renderer.callback(renderer)
    assert "color light" in names(video)
    # gl3 hasn't run: its sliders' cvars are made with gl3's defaults
    assert video.registry.string("gl3_intensity") == "1.5"
    assert video.registry.string("gl3_overbrightbits") == "1.3"


def test_path_tracer_menu_sets_its_cvars_as_they_change(video) -> None:
    tracer = videomenu.PathTracerMenu(engine.client)
    video.registry.set("pt_num_bounce_rays", "2")
    video.registry.set("bloom_enable", "0.5")  # not a choice: the nearest is shown
    items = tracer.items()

    by_name = {item.name: item for item in items}
    assert [item.name for item in items] == [
        "resolution scaling options...", "exposure bias", "contrast", "anti-aliasing", "AMD FSR 1.0", "AMD FSR 1.0 sharpness",
        "global illumination", "reflection/refraction depth", "reflections",
        "security cameras",
        "caustics",
        "god rays", "bloom", "denoiser", "textures", "texture filtering",
        "thick glass refraction", "projection", "color intensity", "manual sun",
        "photo mode settings"]
    # every cvar exists, with vkpt's default where it hadn't run
    assert video.registry.string("tm_exposure_bias") == "-1"
    gi = by_name["global illumination"]
    assert videomenu.qmenu.selected_name(gi) == "high"
    assert by_name["bloom"].curvalue in (0, 1)

    assert videomenu.qmenu.slide_list(gi, -1)
    assert video.registry.value("pt_num_bounce_rays") == 1
    textures = by_name["textures"]
    textures.curvalue = 1
    assert videomenu.qmenu.slide_list(textures, -1)  # off: a fixed albedo
    assert video.registry.value("flt_fixed_albedo") == 1
    assert videomenu.qmenu.selected_name(by_name["anti-aliasing"]) == "temporal upscaling"


def test_photo_mode_menu_is_q2rtxs_page(video) -> None:
    # q2rtx.menu's photomode page, less the free camera
    photo = videomenu.PhotoModeMenu(engine.client)
    video.registry.set("pt_aperture_type", "5.2")  # the nearest shape is shown
    rows = photo.rows()

    assert [item.name for _, item in rows] == [
        "enable photo mode", "activation key", "show pause plaque",
        "number of frames to accumulate", "depth of field", "camera aperture shape",
        "aperture rotation"]
    by_name = {item.name: item for _, item in rows}
    assert videomenu.qmenu.selected_name(by_name["enable photo mode"]) == "yes"
    assert videomenu.qmenu.selected_name(by_name["camera aperture shape"]) == "pentagon"
    assert video.registry.string("pt_accumulation_rendering_framenum") == "500"

    enable = by_name["enable photo mode"]
    assert videomenu.qmenu.slide_list(enable, 1)
    assert video.registry.value("pt_accumulation_rendering") == 2
    assert videomenu.qmenu.slide_list(by_name["camera aperture shape"], -1)
    assert video.registry.value("pt_aperture_type") == 4


def test_resolution_menu_is_q2rtxs_page(video) -> None:
    # q2rtx.menu's resolution page: the dynamic resolution, and viewsize,
    # which is vkpt's fixed render scale
    page = videomenu.ResolutionMenu(engine.client)
    video.registry.get("viewsize", "100", CVAR_ARCHIVE)
    rows = page.rows()

    assert [item.name for _, item in rows] == [
        "dynamic resolution scaling", "target frames per second", "minimum scale",
        "maximum scale", "fixed resolution scale"]
    assert video.registry.string("drs_target") == "60"
    by_name = {item.name: item for _, item in rows}
    assert videomenu.qmenu.slide_list(by_name["dynamic resolution scaling"], 1)
    assert video.registry.value("drs_enable") == 1


def test_menu_defaults_match_the_renderers() -> None:
    from quake2.client.renderer.gl1 import main as gl1
    from quake2.client.renderer.gl3 import main as gl3
    from quake2.client.renderer.vulkan import native

    defaults = {name: default for table in (gl1._CVARS, gl3._CVARS, native.CVARS)
                for _, name, default, _ in table}
    defaults["gl1_intensity"] = "2"  # gl1's image.py registers it
    # traced.py's, with vkpt's render scale
    defaults |= {"rtx_reflections": "1"}
    defaults["flt_fixed_albedo"] = f"{native.Denoiser().fixed_albedo:g}"
    for name, default in videomenu.RENDERER_CVAR_DEFAULTS.items():
        assert defaults[name] == default, name


def test_photo_mode_menu_binds_its_activation_key(video, monkeypatch) -> None:
    # Q2RTX's "activation key": a binding of the pause command
    photo = videomenu.PhotoModeMenu(engine.client)
    bound = []
    monkeypatch.setattr(engine.commands, "insert_text", bound.append)
    monkeypatch.setattr(engine.client.menus, "capture", controls.KeyCapture())
    framework = photo.menu
    for gap, item in photo.rows():
        videomenu.qmenu.add_item(framework, item)
    framework.cursor = 1  # the activation key

    photo._key(framework, kb.K_ENTER)
    assert engine.client.menus.capture.waiting
    photo._key(framework, ord("p"))
    assert bound == ['bind "p" "pause"\n']
    assert not engine.client.menus.capture.waiting and framework.statusbar is None
