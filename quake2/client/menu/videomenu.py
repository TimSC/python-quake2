"""The video menu: renderer, mode, scaling and the renderers' own settings.

Which settings it shows depends on the renderer chosen in its list (the
running one until the list is changed); a new renderer needs its entries
here. The Vulkan path tracer's settings are many, so they have a menu of
their own, opened from the video menu.
"""

from dataclasses import dataclass
from enum import Enum, auto
from typing import TYPE_CHECKING

from quake2.client import key_numbers as kb
from quake2.client.menu import controls, menu, qmenu
from quake2.client.vid import vid
from quake2.shared.game_api import CVAR_ARCHIVE, Cvar

if TYPE_CHECKING:
    from quake2.client.main import Client
    from quake2.engine.cvars import CvarRegistry

T = qmenu.ItemType


class RendererKind(Enum):
    """The renderer families, each with its own settings in the menu."""

    CUSTOM = auto()
    GL1 = auto()  # gl1 and gles1
    GL3 = auto()  # gl3 and gles3
    GL4 = auto()
    VK = auto()
    VKPT = auto()  # the native Vulkan path tracer
    SOFT = auto()


# The renderers the menu knows, in its order: (spin control name, vid_renderer)
RENDERERS = [
    ("[OpenGL 1.4]", "gl1"),
    ("[OpenGL ES1]", "gles1"),
    ("[OpenGL 3.2]", "gl3"),
    ("[OpenGL ES3]", "gles3"),
    ("[OpenGL 4.6]", "gl4"),
    ("[Vulkan    ]", "vk"),
    ("[Vulkan RTX (Preview)]", "rtx"),
    ("[Vulkan Path Tracer]", "vkpt"),
    ("[Software  ]", "soft"),
]

RENDERER_KINDS = {
    "gl1": RendererKind.GL1, "gles1": RendererKind.GL1,
    "gl3": RendererKind.GL3, "gles3": RendererKind.GL3,
    "gl4": RendererKind.GL4, "vk": RendererKind.VK, "soft": RendererKind.SOFT,
    "rtx": RendererKind.GL3,  # the preview uses GL3 for presentation and raster passes
    "vkpt": RendererKind.VKPT,
}

# (r_mode, name), sorted by name; must match vid.MODES
MODES = [
    (0, "[320 240   ]"), (1, "[400 300   ]"), (2, "[512 384   ]"),
    (3, "[640 400   ]"), (4, "[640 480   ]"), (5, "[800 500   ]"),
    (6, "[800 600   ]"), (7, "[960 720   ]"), (8, "[1024 480  ]"),
    (9, "[1024 640  ]"), (10, "[1024 768  ]"), (11, "[1152 768  ]"),
    (12, "[1152 864  ]"), (13, "[1280 800  ]"), (14, "[1280 720  ]"),
    (15, "[1280 960  ]"), (16, "[1280 1024 ]"), (17, "[1366 768  ]"),
    (18, "[1440 900  ]"), (32, "[1600 900  ]"), (19, "[1600 1200 ]"),
    (20, "[1680 1050 ]"), (21, "[1920 1080 ]"), (22, "[1920 1200 ]"),
    (23, "[2048 1536 ]"), (24, "[2560 1080 ]"), (25, "[2560 1440 ]"),
    (26, "[2560 1600 ]"), (27, "[3440 1440 ]"), (28, "[3840 1600 ]"),
    (29, "[3840 2160 ]"), (30, "[4096 2160 ]"), (31, "[5120 2880 ]"),
]

CUSTOM_MODE_NAME = "[Custom    ]"
AUTO_MODE_NAME = "[Auto      ]"
MODE_NAMES = [name for _, name in MODES] + [AUTO_MODE_NAME, CUSTOM_MODE_NAME]

UISCALE_NAMES = ["auto", "1x", "2x", "3x", "4x", "5x", "6x", "custom"]
ONOFF_NAMES = ["off", "on"]
YESNO_NAMES = ["no", "yes"]
FULLSCREEN_NAMES = ["no", "native fullscreen", "fullscreen window"]
POW2_NAMES = ["off", "2x", "4x", "8x", "16x"]
# the menu's names for GL_FILTERS, and "custom" for any other gl_texturemode
FILTER_NAMES = ["pixelated", "linear", "standard", "trilinear", "custom"]
GL_FILTERS = ["GL_NEAREST", "GL_LINEAR", "GL_LINEAR_MIPMAP_NEAREST", "GL_LINEAR_MIPMAP_LINEAR"]

# the custom choice is the last of a list
CUSTOM_MODE = len(MODE_NAMES) - 1
CUSTOM_UISCALE = len(UISCALE_NAMES) - 1


# The renderer settings' cvars that the menu may show before their renderer
# has run (chosen in the list, not yet applied), with the renderer's own
# default for each; the menu creates them with it, and the renderer's
# registration adds its flags later. A test checks them against the
# renderers' registrations.
RENDERER_CVAR_DEFAULTS = {
    "gl1_intensity": "2", "gl1_overbrightbits": "0", "gl1_minlight": "0",
    "gl3_intensity": "1.5", "gl3_overbrightbits": "1.3",
    # vkpt's (native.py's CVARS and traced.py's TracedWorld)
    "rtx_intensity": "1.5", "rtx_reflections": "1",
    "bloom_enable": "1",
    "rtx_sun": "0", "tm_exposure_bias": "-1", "tm_reinhard": "0.5", "pt_num_bounce_rays": "1",
    "pt_reflect_refract": "2", "pt_cameras": "1", "gr_enable": "1", "flt_enable": "1",
    "flt_fixed_albedo": "0", "flt_taa": "2", "flt_fsr_enable": "0", "flt_fsr_sharpness": "0.2",
    "pt_caustics": "1", "pt_nearest": "0", "pt_projection": "0", "pt_thick_glass": "0",
    "pt_accumulation_rendering": "1", "pt_accumulation_rendering_framenum": "500",
    "pt_dof": "1", "pt_aperture_type": "0", "pt_aperture_angle": "0",
    "drs_enable": "0", "drs_target": "60", "drs_minscale": "50", "drs_maxscale": "100",
}


@dataclass(slots=True)
class CvarChoice:
    """A spin control that sets a cvar to one of its values as it turns."""

    item: qmenu.ListItem
    cvar: str
    values: list[float]


def mode_position(mode: float) -> int:
    """Where r_mode is in the menu's list (640x400 if it isn't there)."""
    for position, (number, _) in enumerate(MODES):
        if number == mode:
            return position
    return 3


def pow2_position(value: float) -> int:
    """The highest power of two in POW2_NAMES not above value (0: off)."""
    position = 0
    while position + 1 < len(POW2_NAMES) and 2 ** (position + 1) <= value:
        position += 1
    return position


def current_renderer(cvars: "CvarRegistry") -> RendererKind:
    return RENDERER_KINDS.get(vid.renderer_cvar(cvars).string.lower(), RendererKind.CUSTOM)


def _slider(name: str, cvar_name: str, low: float, high: float, step: float = 0.0,
            whole: bool = False) -> qmenu.Slider:
    return qmenu.Slider(type=T.SLIDER, name=name, cvar=cvar_name, minvalue=low, maxvalue=high,
                        slidestep=step, printformat="%.0f" if whole else None)


def _spin(name: str) -> qmenu.ListItem:
    return qmenu.ListItem(type=T.SPINCONTROL, name=name)


def _choice(name: str, cvar_name: str, choices: list[tuple[str, float]],
            statusbar: str | None = None) -> CvarChoice:
    item = qmenu.ListItem(type=T.SPINCONTROL, name=name, statusbar=statusbar,
                          itemnames=[label for label, _ in choices])
    return CvarChoice(item, cvar_name, [value for _, value in choices])


def _toggle(name: str, cvar_name: str, statusbar: str | None = None) -> CvarChoice:
    return _choice(name, cvar_name, [("off", 0), ("on", 1)], statusbar)


def ensure_cvars(cvars: "CvarRegistry", items: list[qmenu.MenuItem]) -> None:
    """Creates the items' cvars that don't exist yet, with their renderer's
    default, so a renderer chosen but not running shows its real values."""
    for item in items:
        name = item.cvar if isinstance(item, qmenu.Slider) else None
        if name in RENDERER_CVAR_DEFAULTS:
            cvars.get(name, RENDERER_CVAR_DEFAULTS[name], 0)


def open_page(client: "Client", framework: qmenu.MenuFramework,
              rows: list[tuple[int, qmenu.MenuItem]], key: qmenu.KeyHook = None) -> None:
    """Opens one of the path tracer's pages: its items, each the given gap
    below the one before, centred under the video banner."""
    framework.clear()
    framework.x = int(vid.display.width * 0.50)
    framework.banner = "m_banner_video"
    y = 30
    for gap, item in rows:
        y += gap
        item.x, item.y = 0, y
        qmenu.add_item(framework, item)
    client.menus.widgets.center_menu(framework)
    framework.x -= 8
    client.menus.stack.push_with_defaults(framework, key)


def show_choices(cvars: "CvarRegistry", choices: list[CvarChoice]) -> None:
    """Turns each choice's spin control to its cvar's value: the nearest
    choice, for a value set at the console."""
    for choice in choices:
        cvar = cvars.get(choice.cvar, RENDERER_CVAR_DEFAULTS.get(choice.cvar, "0"), 0)
        assert cvar is not None
        value = float(cvar.value or 0.0)
        distances = [abs(choice_value - value) for choice_value in choice.values]
        choice.item.curvalue = distances.index(min(distances))


def set_on_change(cvars: "CvarRegistry", choices: list[CvarChoice]) -> None:
    """Has each choice set its cvar as it turns."""
    for choice in choices:
        def set_cvar(_: object, choice: CvarChoice = choice) -> None:
            cvars.set_value(choice.cvar, choice.values[choice.item.curvalue])
        choice.item.callback = set_cvar


class PhotoModeMenu:
    """Q2RTX's photo mode settings (q2rtx.menu's photomode page), less its
    free camera, which the port doesn't have. Each takes effect as it is
    changed; the activation key is bound as in the key bindings menu."""

    ACTIVATION_COMMAND = "pause"

    def __init__(self, client: "Client") -> None:
        self.engine = client.engine
        self.client = client
        self.menu = qmenu.MenuFramework()
        self.enable = _choice("enable photo mode", "pt_accumulation_rendering",
                              [("no", 0), ("yes", 1), ("yes, hide GUI immediately", 2)])
        self.pause_plaque = _toggle("show pause plaque", "scr_showpause")
        self.depth_of_field = _toggle("depth of field", "pt_dof")
        self.aperture_shape = _choice(
            "camera aperture shape", "pt_aperture_type",
            [("circle", 0), ("triangle", 3), ("square", 4), ("pentagon", 5),
             ("hexagon", 6), ("heptagon", 7), ("octagon", 8)])
        self.choices = [self.enable, self.pause_plaque, self.depth_of_field,
                        self.aperture_shape]
        set_on_change(self.engine.cvars, self.choices)
        self.frames = _slider("number of frames to accumulate",
                              "pt_accumulation_rendering_framenum", 100, 8000, 100, whole=True)
        self.aperture_angle = _slider("aperture rotation", "pt_aperture_angle", 0.0, 1.0, 0.1)
        # the key bindings menu's binding, for one command, drawn and
        # bound in this menu
        self.binding = controls.BindingMenu(
            client, [(self.ACTIVATION_COMMAND, "activation key")],
            controls.Filter.KEYBOARD_MOUSE, False, "press a key or button for this action")
        self.binding.menu = self.menu
        self.activation = qmenu.Action(type=T.ACTION, name="activation key",
                                       ownerdraw=self.binding._draw_binding)
        self.activation.localdata[0] = 0

    def rows(self) -> list[tuple[int, qmenu.MenuItem]]:
        """The items, each with the gap above it, their controls showing
        their cvars."""
        ensure_cvars(self.engine.cvars, [self.frames, self.aperture_angle])
        show_choices(self.engine.cvars, self.choices)
        return [
            (0, self.enable.item), (10, self.activation), (10, self.pause_plaque.item),
            (20, self.frames),
            (20, self.depth_of_field.item), (10, self.aperture_shape.item),
            (10, self.aperture_angle),
        ]

    def _key(self, framework: qmenu.MenuFramework, key: int) -> str | None:
        capture = self.client.menus.capture
        if capture.waiting or (qmenu.item_at_cursor(framework) is self.activation
                               and menu.menu_key(key) in (kb.K_ENTER, kb.K_DEL,
                                                          kb.K_BACKSPACE)):
            sound = self.binding._key(framework, key)
            if not capture.waiting:
                qmenu.set_status_bar(self.menu, None)
            return sound
        return self.client.menus.stack.default_key(framework, key)

    def open(self) -> None:
        open_page(self.client, self.menu, self.rows(), self._key)


class ResolutionMenu:
    """Q2RTX's resolution scaling options (q2rtx.menu's resolution page):
    its dynamic resolution, and the fixed scale, which is viewsize."""

    def __init__(self, client: "Client") -> None:
        self.engine = client.engine
        self.client = client
        self.menu = qmenu.MenuFramework()
        self.dynamic = _toggle("dynamic resolution scaling", "drs_enable")
        set_on_change(self.engine.cvars, [self.dynamic])
        only_dynamic = "only effective in dynamic mode"
        self.target = _slider("target frames per second", "drs_target", 30, 250, 1, whole=True)
        self.min_scale = _slider("minimum scale", "drs_minscale", 25, 100, 5, whole=True)
        self.max_scale = _slider("maximum scale", "drs_maxscale", 50, 150, 5, whole=True)
        for slider in (self.target, self.min_scale, self.max_scale):
            slider.statusbar = only_dynamic
        self.fixed = _slider("fixed resolution scale", "viewsize", 25, 200, 5, whole=True)

    def rows(self) -> list[tuple[int, qmenu.MenuItem]]:
        """The items, each with the gap above it, their controls showing
        their cvars."""
        ensure_cvars(self.engine.cvars, [self.target, self.min_scale, self.max_scale])
        show_choices(self.engine.cvars, [self.dynamic])
        return [(0, self.dynamic.item), (20, self.target), (10, self.min_scale),
                (10, self.max_scale), (20, self.fixed)]

    def open(self) -> None:
        open_page(self.client, self.menu, self.rows())


class PathTracerMenu:
    """The Vulkan path tracer's settings: Q2RTX's video menu entries that the
    port has, and the port's own rtx_* cvars. Each takes effect as it is
    changed, as Q2RTX's do."""

    def __init__(self, client: "Client") -> None:
        self.engine = client.engine
        self.client = client
        self.menu = qmenu.MenuFramework()
        self.sliders = [
            _slider("exposure bias", "tm_exposure_bias", -5.0, 0.0, 0.5),
            _slider("contrast", "tm_reinhard", 0.0, 1.0, 0.1),
        ]
        self.choices = [
            _choice("anti-aliasing", "flt_taa",
                    [("none", 0), ("temporal AA", 1), ("temporal upscaling", 2)]),
            _toggle("AMD FSR 1.0", "flt_fsr_enable"),
            _choice("global illumination", "pt_num_bounce_rays",
                    [("off", 0), ("low", 0.5), ("medium", 1), ("high", 2)]),
            _choice("reflection/refraction depth", "pt_reflect_refract",
                    [("off", 0), ("1", 1), ("2", 2), ("4", 4), ("8", 8)]),
            _toggle("reflections", "rtx_reflections"),
            _toggle("security cameras", "pt_cameras",
                    "some monitors show security camera views"),
            _toggle("caustics", "pt_caustics"),
            _toggle("god rays", "gr_enable"),
            _toggle("bloom", "bloom_enable"),
            _toggle("denoiser", "flt_enable"),
            _choice("textures", "flt_fixed_albedo", [("off", 1), ("on", 0)]),
            _choice("texture filtering", "pt_nearest",
                    [("anisotropic", 0), ("mixed", 1), ("nearest (noisy)", 2)]),
            _choice("thick glass refraction", "pt_thick_glass",
                    [("disabled", 0), ("photo mode only", 1), ("enabled", 2)],
                    "experimental feature - simulates reflection and refraction "
                    "effects in thick glass"),
            _choice("projection", "pt_projection",
                    [("perspective", 0), ("panini", 1), ("stereographic", 2),
                     ("cylindrical", 3), ("equirectangular", 4), ("mercator", 5)]),
        ]
        self.intensity = _slider("color intensity", "rtx_intensity", 0.1, 5.0)
        # Q2RTX's, after its FSR toggle
        self.sharpness = _slider("AMD FSR 1.0 sharpness", "flt_fsr_sharpness", 0.0, 2.0, 0.1)
        self.sharpness.statusbar = "lower is sharper"
        # Q2RTX's, first in its video menu's path tracer part
        self.resolution = ResolutionMenu(client)
        self.resolution_settings = qmenu.Action(type=T.ACTION,
                                                name="resolution scaling options...",
                                                callback=lambda _: self.resolution.open())
        self.sun = _toggle("manual sun", "rtx_sun", "a directional sun without a sky")
        set_on_change(self.engine.cvars, [*self.choices, self.sun])
        # Q2RTX's options menu opens it; here the path tracer's own
        self.photo_mode = PhotoModeMenu(client)
        self.photo_mode_settings = qmenu.Action(type=T.ACTION, name="photo mode settings",
                                                callback=lambda _: self.photo_mode.open())

    def items(self) -> list[qmenu.MenuItem]:
        """The items in order, their spin controls showing their cvars."""
        rows: list[qmenu.MenuItem] = [self.resolution_settings, *self.sliders]
        rows += [choice.item for choice in self.choices[:2]]
        rows += [self.sharpness]
        rows += [choice.item for choice in self.choices[2:]]
        rows += [self.intensity, self.sun.item, self.photo_mode_settings]
        ensure_cvars(self.engine.cvars, rows)
        show_choices(self.engine.cvars, [*self.choices, self.sun])
        return rows

    def open(self) -> None:
        items = self.items()
        open_page(self.client, self.menu, [(0 if index == 0 else 10, item)
                                           for index, item in enumerate(items)])


class VideoMenu:
    """The menu and its items, kept between openings as the C's statics are.

    A renderer's own items keep their values while another renderer runs,
    and are applied again if the cvar they were read from is still known.
    """

    def __init__(self, client: "Client") -> None:
        self.engine = client.engine
        self.client = client
        self.menu = qmenu.MenuFramework()
        self.renderers: list[str] = []  # the vid_renderer of each available renderer
        self.renderer = _spin("renderer")
        self.renderer.callback = self._show_chosen_renderer
        self.shown_kind = RendererKind.CUSTOM  # whose settings the menu shows
        self.mode = _spin("video mode")
        self.brightness = _slider("brightness", "vid_gamma", 0.1, 2.0)
        self.brightness.callback = self._restart_needed_for_gles1
        self.fov = _slider("field of view", "fov", 60, 120, 1, whole=True)
        self.gl1_intensity = _slider("color intensity", "gl1_intensity", 1.0, 10.0)
        self.gl1_intensity.callback = self._restart_needed
        self.gl1_overbrightbits = _slider("overbrights", "gl1_overbrightbits", 0, 2, 1, whole=True)
        self.gl1_minlight = _slider("min. light level", "gl1_minlight", 0, 32, 4, whole=True)
        self.gl1_minlight.callback = self._restart_needed
        self.gl3_intensity = _slider("color intensity", "gl3_intensity", 0.1, 5.0)
        self.gl3_overbrightbits = _slider("overbrights", "gl3_overbrightbits", 0.1, 5.0)
        self.gl3_colorlight = _spin("color light")
        self.path_tracer = PathTracerMenu(client)
        self.vkpt_settings = qmenu.Action(type=T.ACTION, name="path tracer settings",
                                          callback=lambda _: self.path_tracer.open())
        self.gl4_intensity = _slider("color intensity", "gl4_intensity", 0.1, 5.0)
        self.gl4_overbrightbits = _slider("overbrights", "gl4_overbrightbits", 0.1, 5.0)
        self.gl4_colorlight = _spin("color light")
        self.gl4_bloom = _spin("bloom")
        self.vk_intensity = _slider("color intensity", "vk_intensity", 0, 5, 1, whole=True)
        self.vk_overbrightbits = _slider("overbrights", "vk_overbrightbits", 0.1, 5.0)
        self.vk_dynamic = _spin("dynamic light")
        self.uiscale = _spin("ui scale")
        self.fullscreen = _spin("fullscreen")
        self.vsync = _spin("vertical sync")
        self.anisotropic = _spin("aniso filtering")
        self.msaa = _spin("multisampling")
        self.filter = _spin("texture filter")
        self.filter.callback = self._apply_filter
        self.defaults = qmenu.Action(type=T.ACTION, name="reset to default",
                                     callback=lambda _: self.build())
        self.apply = qmenu.Action(type=T.ACTION, name="apply", callback=self.apply_changes)
        # the renderers' cvars, once their items have been shown; the gl1
        # menu forgets gl3's, as the C does
        self.gl3_colorlight_cvar: Cvar | None = None
        self.gl4_colorlight_cvar: Cvar | None = None
        self.gl4_bloom_cvar: Cvar | None = None

    def _current_renderer_index(self) -> int:
        """The renderer list's entry for vid_renderer (the custom one if unknown)."""
        if vid.video.cvars.renderer.string in self.renderers:
            return self.renderers.index(vid.video.cvars.renderer.string)
        return len(self.renderers)

    def _renderer_items(self, kind: RendererKind) -> list[qmenu.MenuItem]:
        """The renderer's own items, with their values read from its cvars."""
        if kind == RendererKind.GL3:
            self.gl3_colorlight_cvar = self.engine.cvars.get("gl3_colorlight", "1", CVAR_ARCHIVE)
            self.gl3_colorlight.itemnames = YESNO_NAMES
            self.gl3_colorlight.curvalue = int(self.gl3_colorlight_cvar.value != 0)
            return [self.gl3_intensity, self.gl3_overbrightbits, self.gl3_colorlight]
        if kind == RendererKind.GL4:
            self.gl4_colorlight_cvar = self.engine.cvars.get("gl4_colorlight", "1", CVAR_ARCHIVE)
            self.gl4_colorlight.itemnames = YESNO_NAMES
            self.gl4_colorlight.curvalue = int(self.gl4_colorlight_cvar.value != 0)
            self.gl4_bloom_cvar = self.engine.cvars.get("r_bloom", "1", CVAR_ARCHIVE)
            self.gl4_bloom.itemnames = YESNO_NAMES
            self.gl4_bloom.curvalue = int(self.gl4_bloom_cvar.value != 0)
            return [self.gl4_intensity, self.gl4_overbrightbits, self.gl4_colorlight,
                    self.gl4_bloom]
        if kind == RendererKind.VK:
            vk_dynamic = self.engine.cvars.get("vk_dynamic", "1", CVAR_ARCHIVE)
            self.vk_dynamic.itemnames = YESNO_NAMES
            self.vk_dynamic.curvalue = int(vk_dynamic.value != 0)
            return [self.vk_intensity, self.vk_overbrightbits, self.vk_dynamic]
        if kind == RendererKind.VKPT:
            return [self.vkpt_settings]
        if kind == RendererKind.GL1:
            self.gl3_colorlight_cvar = None
            return [self.gl1_intensity, self.gl1_overbrightbits, self.gl1_minlight]
        return []

    def _uiscale_position(self) -> int:
        hud = self.engine.cvars.get("r_hudscale", "-1", CVAR_ARCHIVE).value
        others = [self.engine.cvars.get(name, "-1", CVAR_ARCHIVE).value
                  for name in ("r_consolescale", "r_menuscale", "crosshair_scale")]
        if any(hud != value for value in others):
            return CUSTOM_UISCALE
        if hud < 0:
            return 0
        if 0 < hud < CUSTOM_UISCALE and hud == int(hud):
            return int(hud)
        return CUSTOM_UISCALE

    def _filter_position(self, kind: RendererKind) -> int | None:
        """The filter list's names and choice, for the renderers that have one."""
        if kind in (RendererKind.GL3, RendererKind.GL1):
            self.filter.itemnames = FILTER_NAMES
            mode = self.engine.cvars.string("gl_texturemode").lower()
            filters = [name.lower() for name in GL_FILTERS]
            return filters.index(mode) if mode in filters else len(GL_FILTERS)
        if kind == RendererKind.SOFT:
            self.filter.itemnames = ONOFF_NAMES
            return int(self.engine.cvars.string("sw_texture_filtering") == "1")
        return None

    def build(self) -> None:
        """Lays the menu out for the current renderer, from the cvars."""
        r_mode = self.engine.cvars.get("r_mode", "4", 0)
        self.engine.cvars.get("vid_displayindex", "0", CVAR_ARCHIVE)
        r_vsync = self.engine.cvars.get("r_vsync", "1", CVAR_ARCHIVE)
        anisotropic = self.engine.cvars.get("r_anisotropic", "0", CVAR_ARCHIVE)
        msaa = self.engine.cvars.get("r_msaa_samples", "0", CVAR_ARCHIVE)

        available = [(name, renderer) for name, renderer in RENDERERS
                     if vid.has_renderer(renderer)]
        self.renderers = [renderer for _, renderer in available]
        # the custom renderer last: shown, but the menu can't set it
        self.renderer.itemnames = [name for name, _ in available] + [CUSTOM_MODE_NAME]
        self.renderer.curvalue = self._current_renderer_index()

        self.mode.itemnames = MODE_NAMES
        if r_mode.value >= 0:
            self.mode.curvalue = mode_position(r_mode.value)
        elif r_mode.value == -2:
            self.mode.curvalue = CUSTOM_MODE - 1  # auto
        else:
            self.mode.curvalue = CUSTOM_MODE

        self.uiscale.itemnames = UISCALE_NAMES
        self.uiscale.curvalue = self._uiscale_position()
        self.fullscreen.itemnames = FULLSCREEN_NAMES
        self.fullscreen.curvalue = int(vid.video.cvars.fullscreen.value)
        self.vsync.itemnames = YESNO_NAMES
        self.vsync.curvalue = int(r_vsync.value != 0)
        self.anisotropic.itemnames = POW2_NAMES
        self.anisotropic.curvalue = pow2_position(anisotropic.value)
        self.msaa.itemnames = POW2_NAMES
        self.msaa.curvalue = pow2_position(msaa.value)
        self._lay_out(current_renderer(self.engine.cvars))

    def _chosen_kind(self) -> RendererKind:
        """The family of the renderer chosen in the list (the running one's
        for the custom entry, which the menu can't set)."""
        if self.renderer.curvalue >= len(self.renderers):
            return current_renderer(self.engine.cvars)
        return RENDERER_KINDS[self.renderers[self.renderer.curvalue]]

    def _show_chosen_renderer(self, _: object) -> None:
        """Shows the settings of the renderer just chosen in the list, keeping
        the other items' choices; nothing is set until apply."""
        self._lay_out(self._chosen_kind())

    def _lay_out(self, kind: RendererKind) -> None:
        """Lays the menu out with the given renderer family's settings."""
        self.shown_kind = kind
        filter_position = self._filter_position(kind)
        self.filter.curvalue = filter_position or 0

        items: list[qmenu.MenuItem] = [self.renderer, self.mode, self.brightness, self.fov]
        renderer_items = self._renderer_items(kind)
        ensure_cvars(self.engine.cvars, renderer_items)
        items += renderer_items
        items += [self.uiscale, self.fullscreen, self.vsync, self.anisotropic, self.msaa]
        if filter_position is not None:
            items.append(self.filter)

        self.menu.x = int(vid.display.width * 0.50)
        self.menu.items.clear()
        self.menu.banner = "m_banner_video"
        y = 30
        for item in items:
            item.x, item.y = 0, y
            y += 10
        # a gap before the actions
        self.defaults.x, self.defaults.y = 0, y + 10
        self.apply.x, self.apply.y = 0, y + 20
        for item in [*items, self.defaults, self.apply]:
            qmenu.add_item(self.menu, item)
        qmenu.set_status_bar(self.menu, None)
        self.client.menus.widgets.center_menu(self.menu)
        self.menu.x -= 8

    def _restart_needed(self, _: object) -> None:
        qmenu.set_status_bar(self.menu, "apply required")

    def _restart_needed_for_gles1(self, _: object) -> None:
        # Yamagi says so under SDL3 too; gles1 needs a restart for gamma
        if vid.renderer_cvar(self.engine.cvars).string.lower() == "gles1":
            self._restart_needed(None)

    def _apply_filter(self, _: object) -> None:
        kind = self.shown_kind
        if kind in (RendererKind.GL3, RendererKind.GL1):
            if self.filter.curvalue < len(GL_FILTERS):
                self.engine.cvars.set("gl_texturemode", GL_FILTERS[self.filter.curvalue])
        elif kind == RendererKind.SOFT and self.filter.curvalue in (0, 1):
            self.engine.cvars.set("sw_texture_filtering", str(self.filter.curvalue))

    def _set_power_of_two(self, name: str, item: qmenu.ListItem) -> bool:
        """Sets r_anisotropic or r_msaa_samples from its list; True if it changed."""
        value = 0.0 if item.curvalue == 0 else 2.0 ** item.curvalue
        if self.engine.cvars.value(name) == value:
            return False
        self.engine.cvars.set_value(name, value)
        return True

    def apply_changes(self, _: object = None) -> None:
        """Sets the cvars from the menu, restarting the renderer if needed."""
        restart = False

        # the custom renderer can't be set: the menu doesn't know its name
        if (self.renderer.curvalue != self._current_renderer_index()
                and self.renderer.curvalue != len(self.renderers)):
            self.engine.cvars.set("vid_renderer", self.renderers[self.renderer.curvalue])
            restart = True

        mode_name = MODE_NAMES[self.mode.curvalue]
        if mode_name == AUTO_MODE_NAME:
            self.engine.cvars.set_value("r_mode", -2)
        elif mode_name == CUSTOM_MODE_NAME:
            self.engine.cvars.set_value("r_mode", -1)
        else:
            self.engine.cvars.set_value("r_mode", MODES[self.mode.curvalue][0])
        restart = True  # Yamagi restarts for any mode, even the same one

        if self.uiscale.curvalue == 0:
            self.engine.cvars.set_value("r_hudscale", -1)
        elif self.uiscale.curvalue < CUSTOM_UISCALE:
            self.engine.cvars.set_value("r_hudscale", self.uiscale.curvalue)
        if self.uiscale.curvalue != CUSTOM_UISCALE:
            hud = self.engine.cvars.value("r_hudscale")
            for name in ("r_consolescale", "r_menuscale", "crosshair_scale"):
                self.engine.cvars.set_value(name, hud)

        if vid.video.cvars.fullscreen.value != self.fullscreen.curvalue:
            self.engine.cvars.set_value("vid_fullscreen", self.fullscreen.curvalue)
            restart = True
        if self.fullscreen.curvalue == 2:
            self.engine.cvars.set_value("r_mode", -2.0)

        if self.engine.cvars.value("r_vsync") != self.vsync.curvalue:
            self.engine.cvars.set_value("r_vsync", self.vsync.curvalue)
            restart = True

        for var, item, name in ((self.gl3_colorlight_cvar, self.gl3_colorlight, "gl3_colorlight"),
                                (self.gl4_colorlight_cvar, self.gl4_colorlight, "gl4_colorlight"),
                                (self.gl4_bloom_cvar, self.gl4_bloom, "r_bloom")):
            if var is not None and var.value != item.curvalue:
                self.engine.cvars.set_value(name, item.curvalue)

        restart |= self._set_power_of_two("r_anisotropic", self.anisotropic)
        restart |= self._set_power_of_two("r_msaa_samples", self.msaa)

        if restart:
            self.engine.commands.add_text("vid_restart\n")
        self.client.menus.stack.force_menu_off()

    def init(self) -> None:
        """Builds the menu (the renderers call it, as the C's VID_MenuInit)."""
        self.build()

    def open(self) -> None:
        """The menu_video command."""
        self.build()
        self.menu.draw = self.client.menus.stack.default_draw
        self.menu.key = self.client.menus.stack.default_key
        self.client.menus.stack.push_menu(self.menu)


