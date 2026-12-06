"""The player setup menu: name, model, skin, handedness and connection speed,
with the model turning beside it."""

import functools
from typing import TYPE_CHECKING

from quake2.client import scene, view
from quake2.client.menu import qmenu
from quake2.client.vid import vid
from quake2.engine import printing
from quake2.platform import system
from quake2.shared import text, vectors
from quake2.shared.effects import RDF_NOWORLDMODEL, RF_FULLBRIGHT
from quake2.shared.game_api import CVAR_ARCHIVE, CVAR_USERINFO, Cvar
from quake2.shared.limits import MAX_QPATH

if TYPE_CHECKING:
    from quake2.client.main import Client
    from quake2.engine.cvars import CvarRegistry
    from quake2.engine.filesystem import EngineFileSystem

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


def player_directories(fs: "EngineFileSystem") -> list[str]:
    """The players/ directories (from the files in them: paks list no
    directories), male and female first."""
    prefix = "players/*"
    found = fs.list_files(prefix, 0, 0)
    directories: list[str] = []
    for path in found:
        slash = text.find_first_of(path[len(prefix):], "/\\")
        if slash is not None:
            path = path[:len(prefix) + slash]
        if path in directories:
            continue
        if len(directories) >= MAX_PLAYERMODELS:
            printing.printf("Too many player models\n")
            break
        directories.append(path)
    # the C sorts all but the last
    if len(directories) > 2:
        directories[:-1] = sorted(directories[:-1], key=functools.cmp_to_key(player_order))
    return directories


def _files_in(fs: "EngineFileSystem", directory: str, extension: str) -> list[str]:
    pattern = f"{directory}/*.{extension}"
    if len(pattern) >= MAX_QPATH:
        return []
    found = fs.list_files(pattern, 0, 0)
    return [path for path in found
            if "/" not in path[len(directory) + 1:]]


def icon_exists(skin: str, files: list[str], extension: str) -> bool:
    if len(skin) >= MAX_QPATH:
        return False
    icon = text.split_extension(skin)[0] + "_i." + extension
    return len(icon) < MAX_QPATH and icon in files


def model_skins(fs: "EngineFileSystem", directory: str) -> list[str]:
    """The model's skins that have an icon, sorted; none without a tris.md2."""
    if not directory or not fs.file_exists(f"{directory}/tris.md2"):
        return []
    files = _files_in(fs, directory, "pcx") + _files_in(fs, directory, "png")
    skins = []
    for path in files:
        if "_i.png" in path or "_i.pcx" in path:
            continue
        if not icon_exists(path, files, "png") and not icon_exists(path, files, "pcx"):
            continue
        slash = text.find_last_of(path, "/\\")
        name = path if slash is None else path[slash + 1:]
        skins.append(text.split_extension(name)[0])
    # by name, ignoring the case of ASCII letters only (Yamagi's strcasecmp)
    return sorted(skins, key=lambda name: name.encode("latin-1", "replace").lower())


def current_rate_index(cvars: "CvarRegistry") -> int:
    """The rate's entry in RATES, or the "User defined" one after them."""
    rate = int(cvars.value("rate"))
    return RATES.index(rate) if rate in RATES else len(RATES)


class PlayerConfigMenu:
    def __init__(self, client: "Client") -> None:
        self.engine = client.engine
        self.client = client
        self.menu = qmenu.MenuFramework()
        self.models: list[str] = []
        self.skins: list[list[str]] = []  # each model's
        self.preview_start: Cvar | None = None
        self.preview_end: Cvar | None = None
        self.name = qmenu.Field(type=T.FIELD, name="name")
        self.icon = qmenu.Bitmap(type=T.BITMAP, flags=F.INACTIVE, name="")
        self.model = self._spin(70, self._model_changed)
        self.skin = self._spin(94, self._skin_changed)
        self.handedness = self._spin(118, lambda item: self.engine.cvars.set_value(
            "hand", float(item.curvalue)))
        self.rate = self._spin(166, self._rate_changed)

    @staticmethod
    def _spin(y: int, callback: qmenu.Hook) -> qmenu.ListItem:
        return qmenu.ListItem(type=T.SPINCONTROL, y=y, cursor_offset=-48, callback=callback)

    def scan(self) -> bool:
        """Finds the models with skins; False (and a message) if there are none."""
        directories = player_directories(self.engine.filesystem)
        if not directories:
            printing.printf("No valid player directories found.\n")
            return False
        self.models, self.skins = [], []
        for directory in directories:
            skins = model_skins(self.engine.filesystem, directory)
            if skins:
                self.models.append(directory[directory.rfind("/") + 1:])
                self.skins.append(skins)
        if not self.models:
            self.free()
            printing.printf("No valid player models found.\n")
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
        self.icon.name = path if model and skin and len(path) < MAX_QPATH else ""

    def _model_changed(self, _: object) -> None:
        skins = self.skins[self.model.curvalue]
        if self.skin.itemnames is not skins:
            self.skin.itemnames = skins
            self.skin.curvalue = 0
            self._skin_changed(None)

    def _rate_changed(self, _: object) -> None:
        if 0 <= self.rate.curvalue < len(RATES):
            self.engine.cvars.set_value("rate", RATES[self.rate.curvalue])

    def _close(self, _: object) -> None:
        self.engine.cvars.set("name", self.name.buffer)
        model, skin = self.selected()
        if model and skin:
            self.engine.cvars.set("skin", f"{model}/{skin}"[:MAX_QPATH - 1])
        self.free()

    def build(self) -> None:
        hand = self.engine.cvars.get("hand", "0", CVAR_USERINFO | CVAR_ARCHIVE)
        scale = self.client.screen.menu_scale()
        if not self.scan():
            self.client.menus.widgets.start_popup(self.client.menus.popup,
                                                  "No player models\nwere found", 3000)

        # the skin cvar is model/skin
        skin_cvar = self.client.cvars.skin.string[:MAX_QPATH - 1]
        slash = text.find_first_of(skin_cvar, "/\\")
        model_name, skin_name = ((skin_cvar[:slash], skin_cvar[slash + 1:]) if slash is not None
                                 else ("male", "grunt"))
        model_index = next((i for i, name in enumerate(self.models)
                            if text.caseless_equal(name, model_name)), 0)
        skins = self.skins[model_index] if self.skins else []
        skin_index = next((i for i, name in enumerate(skins)
                           if text.caseless_equal(name, skin_name)), 0)
        if hand.value < 0 or hand.value > 2:
            self.engine.cvars.set_value("hand", 0)

        self.menu.x = int(vid.display.width / 2 - 95 * scale)
        self.menu.y = int(vid.display.height / (2 * scale) - 97)
        self.menu.items.clear()
        qmenu.init_field(self.name, self.client.cvars.name.string, 20, 20)
        self.icon.x = int(((vid.display.width / scale - 95) / 2) - 87)
        self.icon.y = int(((vid.display.height / (2 * scale))) - 72)
        self.model.x = self.skin.x = self.handedness.x = self.rate.x = int(-56 * scale)
        self.model.curvalue, self.model.itemnames = model_index, self.models
        self.skin.curvalue, self.skin.itemnames = skin_index, skins
        self._skin_changed(None)
        self.handedness.curvalue = int(qmenu.clamp_cvar(0, 2, hand.value))
        self.handedness.itemnames = HANDEDNESS
        self.rate.curvalue = current_rate_index(self.engine.cvars)
        self.rate.itemnames = RATE_NAMES

        def title(name: str, x: float, y: int) -> qmenu.Separator:
            return qmenu.Separator(type=T.SEPARATOR, name=name, x=int(x * scale), y=y)

        download_options = self.client.menus.download_options_menu
        download = qmenu.Action(type=T.ACTION, name="download options", flags=F.LEFT_JUSTIFY,
                                x=int(-24 * scale), y=186,
                                callback=lambda _: download_options.open())
        for item in (self.name, self.icon, title("model", -8, 60), self.model,
                     title("skin", -16, 84), self.skin, title("handedness", 32, 108),
                     self.handedness, title("connect speed", 56, 156), self.rate, download):
            qmenu.add_item(self.menu, item)

    def _animate(self, entities: list[scene.Entity], time: int) -> None:
        if not self.preview_start:
            self.preview_start = self.engine.cvars.get("cl_model_preview_start", "84",
                                               CVAR_ARCHIVE)
        if not self.preview_end:
            self.preview_end = self.engine.cvars.get("cl_model_preview_end", "94", CVAR_ARCHIVE)
        start, end = int(self.preview_start.value), int(self.preview_end.value)
        if start >= 0 and end > start:
            for entity in entities:
                # the male salute is 84 to 94
                entity.frame = int(time / 100) % (end - start) + start

    def _draw_model(self) -> None:
        scale = self.client.screen.menu_scale()
        model, skin = self.selected()
        if not model or not skin:
            return
        refdef = scene.RefDef()
        refdef.x = int(vid.display.width / 2)
        refdef.y = int(vid.display.height / 2 - 72 * scale)
        refdef.width = int(144 * scale)
        refdef.height = int(168 * scale)
        refdef.fov_x = 40
        refdef.fov_y = view.calc_fov(refdef.fov_x, float(refdef.width), float(refdef.height))
        refdef.time = self.client.persistent.realtime * 0.001

        entities = [scene.Entity(), scene.Entity()]
        entities[0].model = vid.register_model(f"players/{model}/tris.md2")
        entities[0].skin = vid.register_skin(f"players/{model}/{skin}.pcx")
        now = system.milliseconds()
        weapons = self.client.view.weapon_models
        if weapons:  # the multiplayer weapons: a different one every 3 turns
            weapon = weapons[int(now / 9000) % len(weapons)]
            entities[1].model = vid.register_model(f"players/{model}/{weapon}")
        if not entities[1].model:
            entities[1].model = vid.register_model(f"players/{model}/weapon.md2")

        now %= 3000
        for entity in entities:
            entity.flags = RF_FULLBRIGHT
            entity.origin[0], entity.origin[1], entity.origin[2] = 80, 0, 0
            vectors.vector_copy(entity.origin, entity.oldorigin)
            entity.frame = entity.oldframe = 0
            entity.backlerp = 0.0
            entity.angles[1] = float(now) / (3000.0 / 360.0)  # a turn every 3 seconds
        self._animate(entities, now)

        refdef.areabits = None
        refdef.num_entities = 2 if entities[1].model else 1
        refdef.entities = entities
        refdef.lightstyles = None
        refdef.rdflags = RDF_NOWORLDMODEL
        self.client.menus.widgets.draw_text_box(
            int(int(refdef.x) * (320.0 / vid.display.width) - 8),
            int((vid.display.height / 2) * (240.0 / vid.display.height) - 77),
            int(refdef.width / (8 * scale)), int(refdef.height / (8 * scale)))
        refdef.height += int(4 * scale)
        vid.render_frame(refdef)

    def _draw(self, framework: qmenu.MenuFramework) -> None:
        self._draw_model()
        self.client.menus.stack.default_draw(framework)

    def open(self) -> None:
        """The menu_playerconfig command."""
        self.build()
        qmenu.set_status_bar(self.client.menus.multiplayer_menu, None)
        self.menu.draw = self._draw
        self.menu.key = self.client.menus.stack.default_key
        self.menu.close = self._close
        self.client.menus.stack.push_menu(self.menu)

    def list_models(self) -> None:
        """The playermodels command: every model/skin."""
        self.scan()
        for model, skins in zip(self.models, self.skins, strict=True):
            for skin in skins:
                printing.printf("%s/%s\n", model, skin)
        self.free()
