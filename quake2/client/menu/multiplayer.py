"""The multiplayer setup menus: joining a server, the address book, starting
a server, the deathmatch flags and the download options."""

import copy
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from quake2.client import state
from quake2.client.menu import menu, qmenu
from quake2.client.vid import vid
from quake2.engine import protocol
from quake2.platform import network
from quake2.shared import game_api
from quake2.shared.game_api import CVAR_ARCHIVE
from quake2.shared.text import parse_float, parse_token

if TYPE_CHECKING:
    from quake2.client.main import Client
    from quake2.engine.filesystem import EngineFileSystem

T = qmenu.ItemType
F = qmenu.ItemFlags

YES_NO_NAMES = ["no", "yes"]


def _spin(name: str, names: list[str], callback: qmenu.Hook, curvalue: int = 0
          ) -> qmenu.ListItem:
    return qmenu.ListItem(type=T.SPINCONTROL, name=name, itemnames=names, callback=callback,
                          curvalue=curvalue)


# ---------------------------------------------------------- join server

MAX_LOCAL_SERVERS = 8
NO_SERVER_STRING = "<no server>"


@dataclass(slots=True)
class FoundServer:
    address: protocol.NetAddress
    name: str  # the server's info text
    address_text: str


class JoinServerMenu:
    """The servers that answered a search, and the address book."""

    def __init__(self, client: "Client") -> None:
        self.engine = client.engine
        self.client = client
        self.menu = qmenu.MenuFramework()
        self.servers: list[FoundServer] = []
        self.entries = [qmenu.Action(type=T.ACTION, flags=F.LEFT_JUSTIFY, y=40 + i * 10,
                                     name="", statusbar="", callback=self._join)
                        for i in range(MAX_LOCAL_SERVERS)]
        for index, entry in enumerate(self.entries):
            entry.localdata[0] = index

    def _show_servers(self) -> None:
        # the C's entries point at the list's text, and change with it
        for index, entry in enumerate(self.entries):
            found = self.servers[index] if index < len(self.servers) else None
            entry.name = found.name if found else NO_SERVER_STRING
            entry.statusbar = found.address_text if found else ""

    def add_server(self, address: protocol.NetAddress, info: str) -> None:
        """A server answered the search (cl_main calls it)."""
        if len(self.servers) == MAX_LOCAL_SERVERS:
            return
        info = info.lstrip(" ")
        text = network.address_to_string(address)
        if any(s.name == info and s.address_text == text for s in self.servers):
            return
        self.servers.append(FoundServer(copy.copy(address), info[:79], text[:79]))
        self._show_servers()

    def _join(self, item: qmenu.MenuItem) -> None:
        index = item.localdata[0]
        # (the C also refuses a server whose info is the empty entry's text)
        if (index >= len(self.servers)
                or self.servers[index].name.lower() == NO_SERVER_STRING.lower()):
            return
        address = network.address_to_string(self.servers[index].address)
        self.engine.commands.add_text(f"connect {address}\n")
        self.client.menus.stack.force_menu_off()

    def search(self, _: object = None) -> None:
        self.servers = []
        self._show_servers()
        self.client.menus.widgets.start_popup(
            self.client.menus.popup,
            "Searching for local servers. This\ncould take up to a minute, so\nplease be patient.",
            2000)
        self.client.menus.widgets.draw_popup(320, 240, self.client.menus.popup)
        vid.end_frame()  # the popup shows only after a buffer swap
        self.client.connection.ping_servers()

    def open(self) -> None:
        scale = self.client.screen.menu_scale()
        self.menu.x = int(int(vid.display.width * 0.50) - 120 * scale)
        self.menu.items.clear()
        self.menu.banner = "m_banner_join_server"
        qmenu.add_item(self.menu, qmenu.Action(
            type=T.ACTION, flags=F.LEFT_JUSTIFY, name="address book",
            callback=lambda _: self.client.menus.address_book.open()))
        qmenu.add_item(self.menu, qmenu.Separator(type=T.SEPARATOR, name="connect to...",
                                                  x=int(80 * scale), y=30))
        qmenu.add_item(self.menu, qmenu.Action(
            type=T.ACTION, flags=F.LEFT_JUSTIFY, name="refresh server list", y=10,
            statusbar="search for servers", callback=self.search))
        for entry in self.entries:
            qmenu.add_item(self.menu, entry)
        self.client.menus.widgets.center_menu(self.menu)
        self.search()
        self.client.menus.stack.push_with_defaults(self.menu)


# --------------------------------------------------------- address book


class AddressBook:
    def __init__(self, client: "Client") -> None:
        self.engine = client.engine
        self.client = client
        address_book_menu = self.client.menus.address_book_menu
        self.menu = address_book_menu
        self.fields: list[qmenu.Field] = []

    def _close(self, _: object) -> None:
        for index, entry in enumerate(self.fields):
            self.engine.cvars.set(f"adr{index}", entry.buffer)

    def open(self) -> None:
        scale = self.client.screen.menu_scale()
        self.menu.x = int(vid.display.width / 2 - (142 * scale))
        self.menu.y = int(vid.display.height / (2 * scale) - 58)
        self.menu.banner = "m_banner_addressbook"
        self.menu.items.clear()
        self.fields = []
        for index in range(state.NUM_ADDRESSBOOK_ENTRIES):
            address = self.engine.cvars.get(f"adr{index}", "", CVAR_ARCHIVE)
            entry = qmenu.Field(type=T.FIELD, y=index * 18)
            entry.localdata[0] = index
            qmenu.init_field(entry, address.string, 60, 30)
            qmenu.add_item(self.menu, entry)
            self.fields.append(entry)
        self.menu.close = self._close
        self.client.menus.stack.push_with_defaults(self.menu)


# --------------------------------------------------------- start server

# The coop maps' start spots
START_SPOTS = {
    "bunk1": "start", "mintro": "start", "fact1": "start", "power1": "pstart",
    "biggun": "bstart", "hangar1": "unitstart", "city1": "unitstart", "boss1": "bosstart",
}

RULES = ["deathmatch", "cooperative"]
ROGUE_RULES = [*RULES, "tag"]  # Ground Zero's tag


def maps_in_list(fs: "EngineFileSystem") -> list[str]:
    """maps.lst's maps, as 'Long name\\nSHORTNAME' (pairs of tokens: the map,
    then its name)."""
    maps: list[str] = []
    length, data = fs.load_file("maps.lst")
    if length <= 0:
        return maps
    text = bytes(data[:length]).decode("latin-1")
    position: int | None = 0
    while position is not None:
        token, position = parse_token(text, position)
        if not token:
            break
        if len(token) >= 64:
            continue
        short = token.upper()
        token, position = parse_token(text, position)
        if not token:
            break
        entry = f"{token[:63]}\n{short}"
        if len(entry) < 128:
            maps.append(entry)
    return maps


def _short_name(entry: str) -> str | None:
    newline = entry.find("\n")
    return None if newline < 0 else entry[newline + 1:]


def add_maps_in_folder(fs: "EngineFileSystem", maps: list[str]) -> None:
    """The maps/ directory's maps that maps.lst doesn't have, by file name."""
    found = fs.list_files("maps/*.bsp", 0, 0)
    for path in found:
        if len(path) <= 9 or len(path) > 63 + 9:  # maps/ and .bsp
            continue
        name = path[5:-4]
        # an entry without its short name matches any (the C's ls_mapeq)
        if any(short is None or short.lower() == name.lower()
               for short in map(_short_name, maps)):
            continue
        maps.append(f"{name}\n{name}")


class StartServerMenu:
    """The maps are found once, and kept until the game changes."""

    def __init__(self, client: "Client") -> None:
        self.engine = client.engine
        self.client = client
        self.menu = qmenu.MenuFramework()
        self.maps: list[str] = []
        self.map_list = qmenu.ListItem(type=T.SPINCONTROL, name="initial map", y=18)
        self.rules = qmenu.ListItem(type=T.SPINCONTROL, name="rules", callback=self._rules_changed)
        self.capture_limit = self._field("capture limit", "0 = no limit")
        self.time_limit = self._field("time limit", "0 = no limit")
        self.frag_limit = self._field("frag limit", "0 = no limit")
        self.max_players = self._field("max players")
        self.hostname = qmenu.Field(type=T.FIELD, name="hostname")
        self.dm_flags = qmenu.Action(
            type=T.ACTION, name=" deathmatch flags", flags=F.LEFT_JUSTIFY,
            callback=lambda _: self.client.menus.dm_options.open())
        self.begin = qmenu.Action(type=T.ACTION, name=" begin", flags=F.LEFT_JUSTIFY,
                                  callback=self._start)

    @staticmethod
    def _field(name: str, statusbar: str | None = None) -> qmenu.Field:
        return qmenu.Field(type=T.FIELD, name=name, flags=F.NUMBERS_ONLY, statusbar=statusbar)

    def forget_maps(self) -> None:
        """The game changed: find the maps again next time."""
        self.maps = []
        self.map_list.itemnames = None

    def _rules_changed(self, _: object) -> None:
        rogue = menu.is_game(self.engine.cvars, "rogue")
        if self.rules.curvalue == 0 or (rogue and self.rules.curvalue == 2):
            self.max_players.statusbar = None
            self.dm_flags.statusbar = None

    def _start(self, _: object) -> None:
        if self.map_list.curvalue >= len(self.maps):
            return
        start_map = _short_name(self.maps[self.map_list.curvalue])
        if start_map is None:
            return
        max_players = parse_float(self.max_players.buffer)
        time_limit = parse_float(self.time_limit.buffer)
        frag_limit = parse_float(self.frag_limit.buffer)
        if menu.is_game(self.engine.cvars, "ctf"):
            capture_limit = parse_float(self.capture_limit.buffer)
            self.engine.cvars.set_value("capturelimit",
                                   qmenu.clamp_cvar(0, capture_limit, capture_limit))
        for name, value in (("maxclients", max_players), ("timelimit", time_limit),
                            ("fraglimit", frag_limit)):
            self.engine.cvars.set_value(name, qmenu.clamp_cvar(0, value, value))
        self.engine.cvars.set("hostname", self.hostname.buffer)
        self.engine.cvars.set_value("singleplayer", 0)
        rules = self.rules.curvalue
        if rules < 2 or menu.is_game(self.engine.cvars, "rogue"):
            self.engine.cvars.set_value("deathmatch", float(not rules))
            self.engine.cvars.set_value("coop", float(rules))
        else:
            # deathmatch for the other games' tag: works for the main game and both addons
            self.engine.cvars.set_value("deathmatch", 1)
            self.engine.cvars.set_value("coop", 0)
        spot = START_SPOTS.get(start_map.lower()) if rules == 1 else None
        if spot:
            if self.engine.frame_state.server_state:
                self.engine.commands.add_text("disconnect\n")
            self.engine.commands.add_text(f'gamemap "*{start_map}${spot}"\n')
        else:
            self.engine.commands.add_text(f"map {start_map}\n")
        self.client.menus.stack.force_menu_off()

    def open(self) -> None:
        scale = self.client.screen.menu_scale()
        if not self.maps:
            self.map_list.curvalue = 0
            self.maps = maps_in_list(self.engine.filesystem)
            add_maps_in_folder(self.engine.filesystem, self.maps)
            if not self.maps:
                self.client.menus.widgets.start_popup(self.client.menus.popup,
                                                      "No maps were found\nin maps.lst or folders",
                                                      2000)
        self.menu.x = int(vid.display.width * 0.50)
        self.menu.banner = "m_banner_start_server"
        self.menu.items.clear()
        self.map_list.itemnames = self.maps
        rows: list[tuple[int, qmenu.MenuItem]] = []
        if menu.is_game(self.engine.cvars, "ctf"):
            qmenu.init_field(self.capture_limit, self.engine.cvars.string("capturelimit"), 3, 3)
            rows.append((26, self.capture_limit))
        else:
            rogue = menu.is_game(self.engine.cvars, "rogue")
            self.rules.itemnames = ROGUE_RULES if rogue else RULES
            self.rules.curvalue = 1 if self.engine.cvars.value("coop") else 0
            rows.append((20, self.rules))
        qmenu.init_field(self.time_limit, self.engine.cvars.string("timelimit"), 3, 3)
        qmenu.init_field(self.frag_limit, self.engine.cvars.string("fraglimit"), 3, 3)
        # one player (single player) offers 8; the server clamps it on start
        players = self.engine.cvars.string("maxclients")
        qmenu.init_field(self.max_players,
                         "8" if self.engine.cvars.value("maxclients") == 1 else players, 3, 3)
        qmenu.init_field(self.hostname, self.engine.cvars.string("hostname"), 12, 12)
        self.max_players.statusbar = None
        self.dm_flags.statusbar = None
        self.dm_flags.x = self.begin.x = int(24 * scale)
        rows += [(18, self.time_limit), (18, self.frag_limit), (18, self.max_players),
                 (18, self.hostname), (18, self.dm_flags), (20, self.begin)]
        qmenu.add_item(self.menu, self.map_list)
        y = self.map_list.y
        for gap, item in rows:
            y += gap
            item.y = y
            qmenu.add_item(self.menu, item)
        self.client.menus.widgets.center_menu(self.menu)
        self._rules_changed(None)
        self.client.menus.stack.push_with_defaults(self.menu)


# ------------------------------------------------------ deathmatch flags


@dataclass(slots=True)
class FlagOption:
    """A yes/no control for a dmflags bit (inverted: yes clears it)."""

    name: str
    bit: int
    inverted: bool = False
    item: qmenu.ListItem = field(init=False)


def _flags(*options: tuple[str, int, bool]) -> list[FlagOption]:
    return [FlagOption(name, bit, inverted) for name, bit, inverted in options]


FLAG_OPTIONS = _flags(
    ("falling damage", game_api.DF_NO_FALLING, True),
    ("weapons stay", game_api.DF_WEAPONS_STAY, False),
    ("instant powerups", game_api.DF_INSTANT_ITEMS, False),
    ("allow powerups", game_api.DF_NO_ITEMS, True),
    ("allow health", game_api.DF_NO_HEALTH, True),
    ("allow armor", game_api.DF_NO_ARMOR, True),
    ("spawn farthest", game_api.DF_SPAWN_FARTHEST, False),
    ("same map", game_api.DF_SAME_LEVEL, False),
    ("force respawn", game_api.DF_FORCE_RESPAWN, False),
)
LATE_FLAG_OPTIONS = _flags(  # after teamplay
    ("allow exit", game_api.DF_ALLOW_EXIT, False),
    ("infinite ammo", game_api.DF_INFINITE_AMMO, False),
    ("fixed FOV", game_api.DF_FIXED_FOV, False),
    ("quad drop", game_api.DF_QUAD_DROP, False),
)
FRIENDLY_FIRE = FlagOption("friendly fire", game_api.DF_NO_FRIENDLY_FIRE, True)
ROGUE_FLAG_OPTIONS = _flags(
    ("remove mines", game_api.DF_NO_MINES, False),
    ("remove nukes", game_api.DF_NO_NUKES, False),
    ("2x/4x stacking off", game_api.DF_NO_STACK_DOUBLE, False),
    ("remove spheres", game_api.DF_NO_SPHERES, False),
)
# CTF gives the rogue bits its own meanings
CTF_FLAG_OPTIONS = _flags(
    ("force join", game_api.DF_NO_MINES, False),
    ("armor protect", game_api.DF_NO_STACK_DOUBLE, False),
    ("techs off", game_api.DF_NO_NUKES, False),
)
TEAMPLAY_NAMES = ["disabled", "by skin", "by model"]


class DMOptionsMenu:
    def __init__(self, client: "Client") -> None:
        self.engine = client.engine
        self.client = client
        self.menu = qmenu.MenuFramework()
        for option in (*FLAG_OPTIONS, *LATE_FLAG_OPTIONS, FRIENDLY_FIRE, *ROGUE_FLAG_OPTIONS,
                       *CTF_FLAG_OPTIONS):
            option.item = _spin(option.name, YES_NO_NAMES, self._flag_changed(option))
        # the C never sets it from dmflags: it keeps what it showed last
        self.teamplay = _spin("teamplay", TEAMPLAY_NAMES, self._teamplay_changed)

    def _set_flags(self, flags: int) -> None:
        self.engine.cvars.set_value("dmflags", float(flags))
        self.menu.statusbar = f"dmflags = {flags}"

    def _flag_changed(self, option: FlagOption) -> qmenu.Hook:
        def callback(_: object) -> None:
            flags = int(self.engine.cvars.value("dmflags"))
            if bool(option.item.curvalue) != option.inverted:
                flags |= option.bit
            else:
                flags &= ~option.bit
            self._set_flags(flags)
        return callback

    def _teamplay_changed(self, _: object) -> None:
        flags = int(self.engine.cvars.value("dmflags"))
        flags &= ~(game_api.DF_MODELTEAMS | game_api.DF_SKINTEAMS)
        teams = {1: game_api.DF_SKINTEAMS, 2: game_api.DF_MODELTEAMS}
        flags |= teams.get(self.teamplay.curvalue, 0)
        self._set_flags(flags)

    def open(self) -> None:
        flags = int(self.engine.cvars.value("dmflags"))
        self.menu.x = int(vid.display.width * 0.50)
        self.menu.items.clear()
        ctf = menu.is_game(self.engine.cvars, "ctf")
        items: list[qmenu.MenuItem] = [option.item for option in FLAG_OPTIONS]
        if not ctf:
            items.append(self.teamplay)
        options = list(LATE_FLAG_OPTIONS)
        if not ctf:
            options.append(FRIENDLY_FIRE)
        if menu.is_game(self.engine.cvars, "rogue"):
            options += ROGUE_FLAG_OPTIONS
        elif ctf:
            options += CTF_FLAG_OPTIONS
        items += [option.item for option in options]
        for option in (*FLAG_OPTIONS, *options):
            option.item.curvalue = int(bool(flags & option.bit) != option.inverted)
        for row, item in enumerate(items):
            item.y = row * 10
            qmenu.add_item(self.menu, item)
        self.client.menus.widgets.center_menu(self.menu)
        self._set_flags(flags)  # shows them
        self.client.menus.stack.push_with_defaults(self.menu)


# ------------------------------------------------------------ downloads

# (name, cvar); a gap of 20 before the first two, 10 before the others
DOWNLOAD_OPTIONS = [
    ("allow downloading", "allow_download"),
    ("http downloading", "cl_http_downloads"),
    ("maps", "allow_download_maps"),
    ("player models/skins", "allow_download_players"),
    ("models", "allow_download_models"),
    ("sounds", "allow_download_sounds"),
]


class DownloadOptionsMenu:
    """The download options menu."""

    def __init__(self, client: "Client") -> None:
        self.engine = client.engine
        self.client = client

    def open(self) -> None:
        """The menu_downloadoptions command."""
        download_options = self.client.menus.download_options
        scale = self.client.screen.menu_scale()
        download_options.x = int(vid.display.width * 0.50)
        download_options.items.clear()
        qmenu.add_item(download_options, qmenu.Separator(type=T.SEPARATOR, name="Download Options",
                                                         x=int(48 * scale)))
        y = 0
        for row, (name, cvar_name) in enumerate(DOWNLOAD_OPTIONS):
            y += 20 if row < 2 else 10
            item = _spin(name, YES_NO_NAMES, self._set_download(cvar_name),
                         int(self.engine.cvars.value(cvar_name) != 0))
            item.y = y
            qmenu.add_item(download_options, item)
        self.client.menus.widgets.center_menu(download_options)
        if download_options.cursor == 0:  # not on the title
            download_options.cursor = 1
        self.client.menus.stack.push_with_defaults(download_options)

    def _set_download(self, cvar_name: str) -> qmenu.Hook:
        return lambda item: self.engine.cvars.set_value(cvar_name, float(item.curvalue))
