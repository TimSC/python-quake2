"""The player setup menu: name, model, skin, handedness and connection speed,
with the model turning beside it."""

import functools

from backends.unix import system
from client import cl_main, cl_screen, cl_view, ref
from client.menu import main_menu, menu, multiplayer, qmenu
from client.vid import vid
from common import clientserver, cvar, filesystem
from common.header import common as common_h
from common.header import shared
from common.shared import shared as shared_c

T = qmenu.ItemType
F = qmenu.ItemFlags

MAX_PLAYERMODELS = 1024
RATES = [2500, 3200, 5000, 10000, 25000]
# a name per rate, then one for any other rate
RATE_NAMES = ["28.8 Modem", "33.6 Modem", "Single ISDN", "Dual ISDN/Cable", "T1/LAN",
              "User defined"]
HANDEDNESS = ["right", "left", "center"]


def player_order(a: str, b: str) -> int:
    """Model directories: male, then female, then by name (the C's
    comparator, which isn't consistent for two males)."""
    a, b = a[a.rfind("/") + 1:], b[b.rfind("/") + 1:]
    for first in ("male", "female"):
        if a == first:
            return -1
        if b == first:
            return 1
    return (a > b) - (a < b)


def player_directories() -> list[str]:
    """The players/ directories (from the files in them: paks list no
    directories), male and female first."""
    prefix = "players/*"
    found = filesystem.FS_ListFiles2(prefix, 0, 0)
    directories: list[str] = []
    for path in (found.data or [])[:found.num]:
        slash = shared_c.Q_strchrs(path[len(prefix):], "/\\")
        if slash is not None:
            path = path[:len(prefix) + slash]
        if path in directories:
            continue
        if len(directories) >= MAX_PLAYERMODELS:
            clientserver.Com_Printf("Too many player models\n")
            break
        directories.append(path)
    # the C sorts all but the last
    if len(directories) > 2:
        directories[:-1] = sorted(directories[:-1], key=functools.cmp_to_key(player_order))
    return directories


def _files_in(directory: str, extension: str) -> list[str]:
    pattern = f"{directory}/*.{extension}"
    if len(pattern) >= shared.MAX_QPATH:
        return []
    found = filesystem.FS_ListFiles2(pattern, 0, 0)
    return [path for path in (found.data or [])[:found.num]
            if "/" not in path[len(directory) + 1:]]


def icon_exists(skin: str, files: list[str], extension: str) -> bool:
    if len(skin) >= shared.MAX_QPATH:
        return False
    icon = shared_c.COM_StripExtension2(skin)[0] + "_i." + extension
    return len(icon) < shared.MAX_QPATH and icon in files


def model_skins(directory: str) -> list[str]:
    """The model's skins that have an icon, sorted; none without a tris.md2."""
    if not directory or not common_h.FS_FileExists(f"{directory}/tris.md2"):
        return []
    files = _files_in(directory, "pcx") + _files_in(directory, "png")
    skins = []
    for path in files:
        if "_i.png" in path or "_i.pcx" in path:
            continue
        if not icon_exists(path, files, "png") and not icon_exists(path, files, "pcx"):
            continue
        slash = shared_c.Q_strrchrs(path, "/\\")
        name = path if slash is None else path[slash + 1:]
        skins.append(shared_c.COM_StripExtension2(name)[0])
    # by name, ignoring the case of ASCII letters only (Yamagi's strcasecmp)
    return sorted(skins, key=lambda name: name.encode("latin-1", "replace").lower())


def current_rate_index() -> int:
    """The rate's entry in RATES, or the "User defined" one after them."""
    rate = int(cvar.Cvar_VariableValue("rate"))
    return RATES.index(rate) if rate in RATES else len(RATES)


class PlayerConfigMenu:
    def __init__(self) -> None:
        self.menu = qmenu.MenuFramework()
        self.models: list[str] = []
        self.skins: list[list[str]] = []  # each model's
        self.preview_start: shared.cvar_t | None = None
        self.preview_end: shared.cvar_t | None = None
        self.name = qmenu.Field(type=T.FIELD, name="name")
        self.icon = qmenu.Bitmap(type=T.BITMAP, flags=F.INACTIVE, name="")
        self.model = self._spin(70, self._model_changed)
        self.skin = self._spin(94, self._skin_changed)
        self.handedness = self._spin(118, lambda item: cvar.Cvar_SetValue(
            "hand", float(item.curvalue)))
        self.rate = self._spin(166, self._rate_changed)

    @staticmethod
    def _spin(y: int, callback: qmenu.Hook) -> qmenu.ListItem:
        return qmenu.ListItem(type=T.SPINCONTROL, y=y, cursor_offset=-48, callback=callback)

    def scan(self) -> bool:
        """Finds the models with skins; False (and a message) if there are none."""
        directories = player_directories()
        if not directories:
            clientserver.Com_Printf("No valid player directories found.\n")
            return False
        self.models, self.skins = [], []
        for directory in directories:
            skins = model_skins(directory)
            if skins:
                self.models.append(directory[directory.rfind("/") + 1:])
                self.skins.append(skins)
        if not self.models:
            self.free()
            clientserver.Com_Printf("No valid player models found.\n")
            return False
        return True

    def free(self) -> None:
        self.models, self.skins = [], []
        self.model.itemnames = None
        self.skin.itemnames = None
        self.preview_start = self.preview_end = None

    def selected(self) -> tuple[str | None, str | None]:
        """The model and skin chosen (None for either that isn't there)."""
        model, skin = self.model.curvalue, self.skin.curvalue
        if not 0 <= model < len(self.models):
            return None, None
        skins = self.skins[model]
        return self.models[model], skins[skin] if 0 <= skin < len(skins) else None

    def _skin_changed(self, _: object) -> None:
        model, skin = self.selected()
        path = f"/players/{model}/{skin}_i.pcx"
        self.icon.name = path if model and skin and len(path) < shared.MAX_QPATH else ""

    def _model_changed(self, _: object) -> None:
        skins = self.skins[self.model.curvalue]
        if self.skin.itemnames is not skins:
            self.skin.itemnames = skins
            self.skin.curvalue = 0
            self._skin_changed(None)

    def _rate_changed(self, _: object) -> None:
        if 0 <= self.rate.curvalue < len(RATES):
            cvar.Cvar_SetValue("rate", RATES[self.rate.curvalue])

    def _close(self, _: object) -> None:
        cvar.Cvar_Set("name", self.name.buffer)
        model, skin = self.selected()
        if model and skin:
            cvar.Cvar_Set("skin", f"{model}/{skin}"[:shared.MAX_QPATH - 1])
        self.free()

    def build(self) -> None:
        hand = cvar.Cvar_Get("hand", "0", shared.CVAR_USERINFO | shared.CVAR_ARCHIVE)
        scale = cl_screen.menu_scale()
        if not self.scan():
            qmenu.start_popup(menu.popup, "No player models\nwere found", 3000)

        # the skin cvar is model/skin
        skin_cvar = cl_main.client.cvars.skin.string[:shared.MAX_QPATH - 1]
        slash = shared_c.Q_strchrs(skin_cvar, "/\\")
        model_name, skin_name = ((skin_cvar[:slash], skin_cvar[slash + 1:]) if slash is not None
                                 else ("male", "grunt"))
        model_index = next((i for i, name in enumerate(self.models)
                            if shared_c.Q_stricmp(name, model_name) == 0), 0)
        skins = self.skins[model_index] if self.skins else []
        skin_index = next((i for i, name in enumerate(skins)
                           if shared_c.Q_stricmp(name, skin_name) == 0), 0)
        if hand.value < 0 or hand.value > 2:
            cvar.Cvar_SetValue("hand", 0)

        self.menu.x = int(vid.viddef.width / 2 - 95 * scale)
        self.menu.y = int(vid.viddef.height / (2 * scale) - 97)
        self.menu.items.clear()
        qmenu.init_field(self.name, cl_main.client.cvars.name.string, 20, 20)
        self.icon.x = int(((vid.viddef.width / scale - 95) / 2) - 87)
        self.icon.y = int(((vid.viddef.height / (2 * scale))) - 72)
        self.model.x = self.skin.x = self.handedness.x = self.rate.x = int(-56 * scale)
        self.model.curvalue, self.model.itemnames = model_index, self.models
        self.skin.curvalue, self.skin.itemnames = skin_index, skins
        self._skin_changed(None)
        self.handedness.curvalue = int(qmenu.clamp_cvar(0, 2, hand.value))
        self.handedness.itemnames = HANDEDNESS
        self.rate.curvalue = current_rate_index()
        self.rate.itemnames = RATE_NAMES

        def title(name: str, x: float, y: int) -> qmenu.Separator:
            return qmenu.Separator(type=T.SEPARATOR, name=name, x=int(x * scale), y=y)

        download = qmenu.Action(type=T.ACTION, name="download options", flags=F.LEFT_JUSTIFY,
                                x=int(-24 * scale), y=186,
                                callback=lambda _: multiplayer.open_download_options())
        for item in (self.name, self.icon, title("model", -8, 60), self.model,
                     title("skin", -16, 84), self.skin, title("handedness", 32, 108),
                     self.handedness, title("connect speed", 56, 156), self.rate, download):
            qmenu.add_item(self.menu, item)

    def _animate(self, entities: list[ref.Entity], time: int) -> None:
        if not self.preview_start:
            self.preview_start = cvar.Cvar_Get("cl_model_preview_start", "84",
                                               shared.CVAR_ARCHIVE)
        if not self.preview_end:
            self.preview_end = cvar.Cvar_Get("cl_model_preview_end", "94", shared.CVAR_ARCHIVE)
        start, end = int(self.preview_start.value), int(self.preview_end.value)
        if start >= 0 and end > start:
            for entity in entities:
                # the male salute is 84 to 94
                entity.frame = int(time / 100) % (end - start) + start

    def _draw_model(self) -> None:
        scale = cl_screen.menu_scale()
        model, skin = self.selected()
        if not model or not skin:
            return
        refdef = ref.RefDef()
        refdef.x = int(vid.viddef.width / 2)
        refdef.y = int(vid.viddef.height / 2 - 72 * scale)
        refdef.width = int(144 * scale)
        refdef.height = int(168 * scale)
        refdef.fov_x = 40
        refdef.fov_y = cl_view.calc_fov(refdef.fov_x, float(refdef.width), float(refdef.height))
        refdef.time = cl_main.cls.realtime * 0.001

        entities = [ref.Entity(), ref.Entity()]
        entities[0].model = vid.R_RegisterModel(f"players/{model}/tris.md2")
        entities[0].skin = vid.R_RegisterSkin(f"players/{model}/{skin}.pcx")
        now = system.Sys_Milliseconds()
        weapons = cl_view.view.weapon_models
        if weapons:  # the multiplayer weapons: a different one every 3 turns
            weapon = weapons[int(now / 9000) % len(weapons)]
            entities[1].model = vid.R_RegisterModel(f"players/{model}/{weapon}")
        if not entities[1].model:
            entities[1].model = vid.R_RegisterModel(f"players/{model}/weapon.md2")

        now %= 3000
        for entity in entities:
            entity.flags = shared.RF_FULLBRIGHT
            entity.origin[0], entity.origin[1], entity.origin[2] = 80, 0, 0
            shared.VectorCopy(entity.origin, entity.oldorigin)
            entity.frame = entity.oldframe = 0
            entity.backlerp = 0.0
            entity.angles[1] = float(now) / (3000.0 / 360.0)  # a turn every 3 seconds
        self._animate(entities, now)

        refdef.areabits = None
        refdef.num_entities = 2 if entities[1].model else 1
        refdef.entities = entities
        refdef.lightstyles = None
        refdef.rdflags = shared.RDF_NOWORLDMODEL
        qmenu.draw_text_box(int(int(refdef.x) * (320.0 / vid.viddef.width) - 8),
                           int((vid.viddef.height / 2) * (240.0 / vid.viddef.height) - 77),
                           int(refdef.width / (8 * scale)), int(refdef.height / (8 * scale)))
        refdef.height += int(4 * scale)
        vid.R_RenderFrame(refdef)

    def _draw(self, framework: qmenu.MenuFramework) -> None:
        self._draw_model()
        menu.default_draw(framework)

    def open(self) -> None:
        """The menu_playerconfig command."""
        self.build()
        qmenu.set_status_bar(main_menu.multiplayer_menu, None)
        self.menu.draw = self._draw
        self.menu.key = menu.default_key
        self.menu.close = self._close
        menu.push_menu(self.menu)


player_config = PlayerConfigMenu()


def list_models() -> None:
    """The playermodels command: every model/skin."""
    player_config.scan()
    for model, skins in zip(player_config.models, player_config.skins, strict=True):
        for skin in skins:
            clientserver.Com_Printf("%s/%s\n", model, skin)
    player_config.free()


COMMANDS = {"menu_playerconfig": player_config.open, "playermodels": list_models}
