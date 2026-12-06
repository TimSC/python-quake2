"""The single player menus: the game menu, loading and saving, the credits
and the mods."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from quake2.client import key_numbers as kb
from quake2.client import state
from quake2.client.menu import menu, qmenu
from quake2.client.vid import vid
from quake2.engine import protocol
from quake2.platform import system

if TYPE_CHECKING:
    from quake2.client.main import Client
    from quake2.engine.filesystem import EngineFileSystem

T = qmenu.ItemType
F = qmenu.ItemFlags


# ----------------------------------------------------------------- mods

MODS_MAX_DISPNAMELEN = 15

MOD_TITLES = {
    protocol.BASEDIRNAME: "Quake II",
    "ctf": "Quake II Capture The Flag",
    "rogue": "Quake II Mission Pack: Ground Zero",
    "xatrix": "Quake II Mission Pack: The Reckoning",
}


def mod_display_name(mod: str) -> str:
    """The mod's directory in brackets, padded or cut to the same width."""
    if len(mod) <= MODS_MAX_DISPNAMELEN:
        return f"[{mod.ljust(MODS_MAX_DISPNAMELEN)}]"
    return f"[{mod[:MODS_MAX_DISPNAMELEN - 3]}...]"


class ModsMenu:
    """The mods (game directories) found, listed once and then kept."""

    def __init__(self, client: "Client") -> None:
        self.engine = client.engine
        self.client = client
        self.menu = qmenu.MenuFramework()
        self.mods: list[str] = []
        self.list = qmenu.ListItem(type=T.SPINCONTROL, name="mod", callback=self._show_title)
        self.apply = qmenu.Action(type=T.ACTION, name="apply", y=20, callback=self._apply)

    def find_mods(self) -> None:
        if not self.mods:
            found = self.engine.filesystem.list_mods()
            self.mods = list(found)

    def free(self) -> None:
        self.mods = []
        self.list.itemnames = None

    def _show_title(self, _: object) -> None:
        index = self.list.curvalue
        if 0 <= index < len(self.mods):
            self.menu.statusbar = MOD_TITLES.get(self.mods[index], "")
        else:
            self.menu.statusbar = "(invalid)"

    def _apply(self, _: object) -> None:
        index = self.list.curvalue
        if not 0 <= index < len(self.mods) or menu.is_game(self.engine.cvars, self.mods[index]):
            return
        if self.engine.frame_state.server_state:
            # as killserver, but without latching the cvars
            self.engine.server.shutdown("Server is changing games.\n", False)
            self.engine.network.config(False)
        # through the command buffer, so a running server has time to shut down
        self.engine.commands.add_text(f"game {self.mods[index]}\n")
        self.client.menus.stack.start_demo_loop = True  # the demos of the new game
        self.client.menus.stack.force_menu_off()

    def open(self) -> None:
        self.find_mods()
        self.menu.x = int(vid.display.width * 0.50)
        self.menu.items.clear()
        self.list.itemnames = [mod_display_name(mod) for mod in self.mods]
        self.list.curvalue = next(
            (index for index, mod in enumerate(self.mods)
             if menu.is_game(self.engine.cvars, mod)), 0)
        qmenu.add_item(self.menu, self.list)
        qmenu.add_item(self.menu, self.apply)
        self.client.menus.widgets.center_menu(self.menu)
        self._show_title(None)
        self.client.menus.stack.push_with_defaults(self.menu)


# ---------------------------------------------------------- game menu


# ------------------------------------------------------ loading, saving

MAX_SAVESLOTS = 14
MAX_SAVEPAGES = 4
QUICKSAVE = -1  # the quicksave slot's number


def _read_comment(fs: "EngineFileSystem", path: str) -> str | None:
    """A save's comment (its server.ssv's first 32 bytes), None if there's no save."""
    _, handle = fs.open_file(path, True)
    if not handle:
        return None
    data = bytes(fs.read(32, handle))
    fs.close_file(handle)
    return data.split(b"\0")[0].decode("latin-1")


def quicksave_name(comment: str) -> str:
    """The quicksave's comment, 'HH:MM mm:dd  Level Name', as 'QUICKSAVE Level
    Name', to match the autosaves' 'ENTERING Level Name'."""
    comment = comment[:31]
    if len(comment) > 12:
        return f"QUICKSAVE {comment[13:]}"[:31]
    return comment


@dataclass(slots=True)
class SaveSlots:
    """The save slots' comments, a page at a time (both menus share them)."""

    page: int = 0
    quicksave: str = ""
    quicksave_valid: bool = False
    comments: list[str] = field(default_factory=lambda: [""] * MAX_SAVESLOTS)
    valid: list[bool] = field(default_factory=lambda: [False] * MAX_SAVESLOTS)
    statusbar: str = ""
    deleting: bool = False  # asking whether to delete the slot at the cursor

    def read(self, fs: "EngineFileSystem") -> None:
        comment = _read_comment(fs, "save/quick/server.ssv")
        self.quicksave_valid = comment is not None
        self.quicksave = "QUICKSAVE <empty>" if comment is None else quicksave_name(comment)
        for i in range(MAX_SAVESLOTS):
            comment = _read_comment(fs, f"save/save{self.page * MAX_SAVESLOTS + i}/server.ssv")
            self.valid[i] = comment is not None
            self.comments[i] = "<empty>" if comment is None else comment

    def turn_page(self, direction: int) -> None:
        self.page = (self.page + direction) % MAX_SAVEPAGES
        self.statusbar = "pages: " + "".join(
            f"[{i + 1}]" if i == self.page else f" {i + 1} " for i in range(MAX_SAVEPAGES))

    def slot_valid(self, slot: int) -> bool:
        if slot == QUICKSAVE:
            return self.quicksave_valid
        return self.valid[slot - self.page * MAX_SAVESLOTS]


class SaveMenu:
    """The load or the save menu: the quicksave, then a page of slots."""

    def __init__(self, client: "Client", saving: bool) -> None:
        self.engine = client.engine
        self.client = client
        self.menu = qmenu.MenuFramework()
        self.saving = saving
        self.banner = "m_banner_save_game" if saving else "m_banner_load_game"

    def build(self) -> None:
        slots = self.client.menus.slots
        scale = self.client.screen.menu_scale()
        self.menu.x = int(vid.display.width / 2 - (120 * scale))
        self.menu.y = int(vid.display.height / (2 * scale) - 58)
        self.menu.banner = self.banner
        self.menu.items.clear()
        slots.read(self.engine.filesystem)
        rows = [(QUICKSAVE, slots.quicksave, slots.quicksave_valid, 0)]
        rows += [(slots.page * MAX_SAVESLOTS + i, slots.comments[i], slots.valid[i], i * 10 + 20)
                 for i in range(MAX_SAVESLOTS)]
        for slot, name, valid, y in rows:
            # only a save can be loaded, any slot saved to
            callback = self._save if self.saving else (self._load if valid else None)
            item = qmenu.Action(type=T.ACTION, flags=F.LEFT_JUSTIFY, name=name, y=y,
                                callback=callback)
            item.localdata[0] = slot
            qmenu.add_item(self.menu, item)
        qmenu.set_status_bar(self.menu, slots.statusbar)

    def _load(self, item: qmenu.MenuItem) -> None:
        slot = item.localdata[0]
        name = "quick" if slot == QUICKSAVE else f"save{slot}"
        self.engine.commands.add_text(f"load {name}\n")
        self.client.menus.stack.force_menu_off()

    def _save(self, item: qmenu.MenuItem) -> None:
        slot = item.localdata[0]
        reserved = {QUICKSAVE: "quicksaving", 0: "autosaving"}.get(slot)
        if reserved:
            self.client.menus.widgets.start_popup(
                self.client.menus.popup,
                f"This slot is reserved for\n{reserved}, so please select\nanother one.", 2000)
            self.client.menus.widgets.draw_popup(320, 240, self.client.menus.popup)
            return
        self.engine.commands.add_text(f"save save{slot}\n")
        self.client.menus.stack.force_menu_off()

    def _ask_delete(self) -> None:
        slots = self.client.menus.slots
        item = qmenu.item_at_cursor(self.menu)
        if item is None or item.type != T.ACTION:
            return
        if slots.slot_valid(item.localdata[0]):
            slots.deleting = True
            qmenu.set_status_bar(self.menu, "are you sure you want to delete? y\\n")

    def _answer_delete(self, menu_key: int) -> bool:
        """Deletes the save at the cursor on a yes; True if it did."""
        slots = self.client.menus.slots
        item = qmenu.item_at_cursor(self.menu)
        slots.deleting = False
        if menu_key in (kb.K_ENTER, ord("y"), ord("Y")):
            slot = item.localdata[0]
            name = "quick" if slot == QUICKSAVE else f"save{slot}"
            system.remove_dir(f"{self.engine.filesystem.gamedir}/save/{name}/")
            return True
        qmenu.set_status_bar(self.menu, slots.statusbar)
        return False

    def _other(self) -> "SaveMenu":
        load_menu = self.client.menus.load_menu
        save_menu = self.client.menus.save_menu
        return load_menu if self.saving else save_menu

    def _key(self, framework: qmenu.MenuFramework, key: int) -> str | None:
        slots = self.client.menus.slots
        menu_key = menu.menu_key(key)
        if self.saving and self.client.menus.widgets.popup_active(self.client.menus.popup):
            self.client.menus.widgets.close_popup(self.client.menus.popup)
            return None
        if slots.deleting:
            if self._answer_delete(menu_key):
                self.build()
            return qmenu.MENU_MOVE_SOUND
        # up from the first slot or down from the last turns the page too
        if menu_key == kb.K_UPARROW:
            if framework.cursor == 0:
                slots.turn_page(-1)
                self.build()
        elif menu_key == kb.K_DOWNARROW:
            if framework.cursor == len(framework.items) - 1:
                slots.turn_page(1)
                self.build()
        elif menu_key in (kb.K_LEFTARROW, kb.K_RIGHTARROW):
            slots.turn_page(-1 if menu_key == kb.K_LEFTARROW else 1)
            self.build()
            return qmenu.MENU_MOVE_SOUND
        elif menu_key in (kb.K_DEL, kb.K_BACKSPACE):
            self._ask_delete()
            return qmenu.MENU_MOVE_SOUND
        else:
            self._other().menu.cursor = framework.cursor
        return self.client.menus.stack.default_key(framework, key)

    def open(self) -> None:
        slots = self.client.menus.slots
        if self.saving and not self.engine.frame_state.server_state:
            return  # not in a game
        slots.turn_page(0)
        self.build()
        self.client.menus.stack.push_with_defaults(self.menu, self._key)


# -------------------------------------------------------------- credits

CREDITS_SIZE = 256


def credit_lines(text: str) -> list[str]:
    """A credits file's lines, as the C cuts them (at most CREDITS_SIZE - 1).

    A file ending with a carriage return loses its last line, and one
    without a newline at the end gets empty lines up to the limit, as the
    C's (which reads past the end there).
    """
    lines: list[str] = []
    position, end = 0, len(text)
    while len(lines) < CREDITS_SIZE - 1:
        start = position
        while position < end and text[position] not in "\r\n":
            position += 1
        line = text[start:position]
        if position < end and text[position] == "\r":
            position += 1
            if position == end:
                break
        lines.append(line)
        position += 1
        if position == end:
            break
    return lines


# The built in credits, when the game has no credits file. A + makes a line bold.

ID_CREDITS = (
    "+QUAKE II BY ID SOFTWARE",
    "",
    "+PROGRAMMING",
    "John Carmack",
    "John Cash",
    "Brian Hook",
    "",
    "+ART",
    "Adrian Carmack",
    "Kevin Cloud",
    "Paul Steed",
    "",
    "+LEVEL DESIGN",
    "Tim Willits",
    "American McGee",
    "Christian Antkow",
    "Jennell Jaquays",
    "Brandon James",
    "",
    "+BIZ",
    "Todd Hollenshead",
    "Barrett (Bear) Alexander",
    "Donna Jackson",
    "",
    "",
    "+SPECIAL THANKS",
    "Ben Donges for beta testing",
    "",
    "",
    "",
    "",
    "",
    "",
    "+ADDITIONAL SUPPORT",
    "",
    "+LINUX PORT AND CTF",
    "Zoid Kirsch",
    "",
    "+CINEMATIC SEQUENCES",
    "Ending Cinematic by Blur Studio - ",
    "Venice, CA",
    "",
    "Environment models for Introduction",
    "Cinematic by Karl Dolgener",
    "",
    "Assistance with environment design",
    "by Cliff Iwai",
    "",
    "+SOUND EFFECTS AND MUSIC",
    "Sound Design by Soundelux Media Labs.",
    "Music Composed and Produced by",
    "Soundelux Media Labs. Special thanks",
    "to Bill Brown, Tom Ozanich, Brian",
    "Celano, Jeff Eisner, and The Soundelux",
    "Players.",
    "",
    "\"Level Music\" by Sonic Mayhem",
    "www.sonicmayhem.com",
    "",
    "\"Quake II Theme Song\"",
    "(C) 1997 Rob Zombie. All Rights",
    "Reserved.",
    "",
    "Track 10 (\"Climb\") by Jer Sypult",
    "",
    "Voice of computers by",
    "Carly Staehlin-Taylor",
    "",
    "+THANKS TO ACTIVISION",
    "+IN PARTICULAR:",
    "",
    "John Tam",
    "Steve Rosenthal",
    "Marty Stratton",
    "Henk Hartong",
    "",
    "+PATCHES AUTHORS",
    "eliasm",
    "",
    "+YAMAGI QUAKE II BY",
    "Yamagi Burmeister",
    "Daniel Gibson",
    "Sander van Dijk",
    "Denis Pauk",
    "Bjorn Alfredsson",
    "Jaime Moreira",
    "",
    "Quake II(tm) (C)1997 Id Software, Inc.",
    "All Rights Reserved. Distributed by",
    "Activision, Inc. under license.",
    "Quake II(tm), the Id Software name,",
    "the \"Q II\"(tm) logo and id(tm)",
    "logo are trademarks of Id Software,",
    "Inc. Activision(R) is a registered",
    "trademark of Activision, Inc. All",
    "other trademarks and trade names are",
    "properties of their respective owners.",
)

XATRIX_CREDITS = (
    "+QUAKE II MISSION PACK: THE RECKONING",
    "+BY",
    "+XATRIX ENTERTAINMENT, INC.",
    "",
    "+DESIGN AND DIRECTION",
    "Drew Markham",
    "",
    "+PRODUCED BY",
    "Greg Goodrich",
    "",
    "+PROGRAMMING",
    "Rafael Paiz",
    "",
    "+LEVEL DESIGN / ADDITIONAL GAME DESIGN",
    "Alex Mayberry",
    "",
    "+LEVEL DESIGN",
    "Mal Blackwell",
    "Dan Koppel",
    "",
    "+ART DIRECTION",
    "Michael \"Maxx\" Kaufman",
    "",
    "+COMPUTER GRAPHICS SUPERVISOR AND",
    "+CHARACTER ANIMATION DIRECTION",
    "Barry Dempsey",
    "",
    "+SENIOR ANIMATOR AND MODELER",
    "Jason Hoover",
    "",
    "+CHARACTER ANIMATION AND",
    "+MOTION CAPTURE SPECIALIST",
    "Amit Doron",
    "",
    "+ART",
    "Claire Praderie-Markham",
    "Viktor Antonov",
    "Corky Lehmkuhl",
    "",
    "+INTRODUCTION ANIMATION",
    "Dominique Drozdz",
    "",
    "+ADDITIONAL LEVEL DESIGN",
    "Aaron Barber",
    "Rhett Baldwin",
    "",
    "+3D CHARACTER ANIMATION TOOLS",
    "Gerry Tyra, SA Technology",
    "",
    "+ADDITIONAL EDITOR TOOL PROGRAMMING",
    "Robert Duffy",
    "",
    "+ADDITIONAL PROGRAMMING",
    "Ryan Feltrin",
    "",
    "+PRODUCTION COORDINATOR",
    "Victoria Sylvester",
    "",
    "+SOUND DESIGN",
    "Gary Bradfield",
    "",
    "+MUSIC BY",
    "Sonic Mayhem",
    "",
    "",
    "",
    "+SPECIAL THANKS",
    "+TO",
    "+OUR FRIENDS AT ID SOFTWARE",
    "",
    "John Carmack",
    "John Cash",
    "Brian Hook",
    "Adrian Carmack",
    "Kevin Cloud",
    "Paul Steed",
    "Tim Willits",
    "Christian Antkow",
    "Jennell Jaquays",
    "Brandon James",
    "Todd Hollenshead",
    "Barrett (Bear) Alexander",
    "Zoid Kirsch",
    "Donna Jackson",
    "",
    "",
    "",
    "+THANKS TO ACTIVISION",
    "+IN PARTICULAR:",
    "",
    "Marty Stratton",
    "Henk \"The Original Ripper\" Hartong",
    "Kevin Kraff",
    "Jamey Gottlieb",
    "Chris Hepburn",
    "",
    "+AND THE GAME TESTERS",
    "",
    "Tim Vanlaw",
    "Doug Jacobs",
    "Steven Rosenthal",
    "David Baker",
    "Chris Campbell",
    "Aaron Casillas",
    "Steve Elwell",
    "Derek Johnstone",
    "Igor Krinitskiy",
    "Samantha Lee",
    "Michael Spann",
    "Chris Toft",
    "Juan Valdes",
    "",
    "+THANKS TO INTERGRAPH COMPUTER SYSTEMS",
    "+IN PARTICULAR:",
    "",
    "Michael T. Nicolaou",
    "",
    "",
    "Quake II Mission Pack: The Reckoning",
    "(tm) (C)1998 Id Software, Inc. All",
    "Rights Reserved. Developed by Xatrix",
    "Entertainment, Inc. for Id Software,",
    "Inc. Distributed by Activision Inc.",
    "under license. Quake(R) is a",
    "registered trademark of Id Software,",
    "Inc. Quake II Mission Pack: The",
    "Reckoning(tm), Quake II(tm), the Id",
    "Software name, the \"Q II\"(tm) logo",
    "and id(tm) logo are trademarks of Id",
    "Software, Inc. Activision(R) is a",
    "registered trademark of Activision,",
    "Inc. Xatrix(R) is a registered",
    "trademark of Xatrix Entertainment,",
    "Inc. All other trademarks and trade",
    "names are properties of their",
    "respective owners.",
)

ROGUE_CREDITS = (
    "+QUAKE II MISSION PACK 2: GROUND ZERO",
    "+BY",
    "+ROGUE ENTERTAINMENT, INC.",
    "",
    "+PRODUCED BY",
    "Jim Molinets",
    "",
    "+PROGRAMMING",
    "Peter Mack",
    "Patrick Magruder",
    "",
    "+LEVEL DESIGN",
    "Jim Molinets",
    "Cameron Lamprecht",
    "Berenger Fish",
    "Robert Selitto",
    "Steve Tietze",
    "Steve Thoms",
    "",
    "+ART DIRECTION",
    "Rich Fleider",
    "",
    "+ART",
    "Rich Fleider",
    "Steve Maines",
    "Won Choi",
    "",
    "+ANIMATION SEQUENCES",
    "Creat Studios",
    "Steve Maines",
    "",
    "+ADDITIONAL LEVEL DESIGN",
    "Rich Fleider",
    "Steve Maines",
    "Peter Mack",
    "",
    "+SOUND",
    "James Grunke",
    "",
    "+GROUND ZERO THEME",
    "+AND",
    "+MUSIC BY",
    "Sonic Mayhem",
    "",
    "+VWEP MODELS",
    "Brent \"Hentai\" Dill",
    "",
    "",
    "",
    "+SPECIAL THANKS",
    "+TO",
    "+OUR FRIENDS AT ID SOFTWARE",
    "",
    "John Carmack",
    "John Cash",
    "Brian Hook",
    "Adrian Carmack",
    "Kevin Cloud",
    "Paul Steed",
    "Tim Willits",
    "Christian Antkow",
    "Jennell Jaquays",
    "Brandon James",
    "Todd Hollenshead",
    "Barrett (Bear) Alexander",
    "Katherine Anna Kang",
    "Donna Jackson",
    "Zoid Kirsch",
    "",
    "",
    "",
    "+THANKS TO ACTIVISION",
    "+IN PARTICULAR:",
    "",
    "Marty Stratton",
    "Henk Hartong",
    "Mitch Lasky",
    "Steve Rosenthal",
    "Steve Elwell",
    "",
    "+AND THE GAME TESTERS",
    "",
    "The Ranger Clan",
    "Zoid Kirsch",
    "Nihilistic Software",
    "Robert Duffy",
    "",
    "And Countless Others",
    "",
    "",
    "",
    "Quake II Mission Pack 2: Ground Zero",
    "(tm) (C)1998 Id Software, Inc. All",
    "Rights Reserved. Developed by Rogue",
    "Entertainment, Inc. for Id Software,",
    "Inc. Distributed by Activision Inc.",
    "under license. Quake(R) is a",
    "registered trademark of Id Software,",
    "Inc. Quake II Mission Pack 2: Ground",
    "Zero(tm), Quake II(tm), the Id",
    "Software name, the \"Q II\"(tm) logo",
    "and id(tm) logo are trademarks of Id",
    "Software, Inc. Activision(R) is a",
    "registered trademark of Activision,",
    "Inc. Rogue(R) is a registered",
    "trademark of Rogue Entertainment,",
    "Inc. All other trademarks and trade",
    "names are properties of their",
    "respective owners.",
)


@dataclass(slots=True)
class Credits:
    lines: list[str] | tuple[str, ...] = ()
    start_time: int = 0


class GameMenus:
    """The game menu (new game, load, save) and the credits."""

    def __init__(self, client: "Client") -> None:
        self.engine = client.engine
        self.client = client

    def _start_game(self, skill: str) -> qmenu.Hook:
        def callback(_: object) -> None:
            self.engine.cvars.set("skill", skill, force=True)
            if self.client.persistent.state not in (state.ConnectionState.DISCONNECTED,
                                         state.ConnectionState.UNINITIALIZED):
                self.client.connection.disconnect()
            self.client.level.server_count = -1  # no updates; the cinematic starts
            self.client.menus.stack.force_menu_off()
            self.engine.cvars.set_value("deathmatch", 0)
            self.engine.cvars.set_value("coop", 0)
            self.engine.commands.add_text("loading ; killserver ; wait ; newgame\n")
            self.client.persistent.key_dest = state.KeyDest.GAME
        return callback

    def open_game(self) -> None:
        """The menu_game command."""
        game = self.client.menus.game
        mods = self.client.menus.mods
        mods.find_mods()
        game.x = int(vid.display.width * 0.50)
        game.items.clear()
        game.banner = "m_banner_game"
        blank = qmenu.Separator(type=T.SEPARATOR)
        rows: list[qmenu.MenuItem] = [
            qmenu.Action(name=name, y=row * 10, callback=self._start_game(skill))
            for row, (name, skill) in enumerate(
                (("easy", "0"), ("medium", "1"), ("hard", "2"), ("hard+", "3")))]
        rows += [
            blank,
            qmenu.Action(name="load game", y=50,
                         callback=lambda _: self.client.menus.load_menu.open()),
            qmenu.Action(name="save game", y=60,
                         callback=lambda _: self.client.menus.save_menu.open()),
            qmenu.Action(name="credits", y=70, callback=lambda _: self.open_credits()),
        ]
        if len(mods.mods) > 1:
            rows += [blank, qmenu.Action(name="mods", y=90,
                                         callback=lambda _: self.client.menus.mods.open())]
        for item in rows:
            if isinstance(item, qmenu.Action):
                item.type, item.flags = T.ACTION, F.LEFT_JUSTIFY
            qmenu.add_item(game, item)
        self.client.menus.widgets.center_menu(game)
        self.client.menus.stack.push_with_defaults(game)

    def _draw_credits(self, _: qmenu.MenuFramework) -> None:
        credits = self.client.menus.credits
        scale = self.client.screen.menu_scale()
        width, height = vid.display.width / scale, vid.display.height / scale
        y = int(height - (self.client.persistent.realtime - credits.start_time) / 40.0)
        for line in credits.lines:
            if y >= height:
                break
            if y > -8:
                # a + makes the line bold
                offset = 1 if line[:1] == "+" else 0
                bold = 128 if offset else 0
                for j, char in enumerate(line[offset:]):
                    x = int((width - len(line) * 8 - offset * 8) / 2 + (j + offset) * 8)
                    vid.draw_char_scaled(x * scale, y * scale, ord(char) + bold, scale)
            y += 10
        if y < 0:  # all scrolled past: again
            credits.start_time = self.client.persistent.realtime

    def _credits_key(self, _: qmenu.MenuFramework, key: int) -> None:
        if menu.menu_key(key) == kb.K_ESCAPE:
            self.client.menus.stack.pop_menu()

    def open_credits(self) -> None:
        """The menu_credits command: the game's credits file, or the built in ones."""
        credits = self.client.menus.credits
        credits_menu = self.client.menus.credits_menu
        count, data = self.engine.filesystem.load_file("credits")
        if count != -1:
            credits.lines = credit_lines(bytes(data[:count]).decode("latin-1"))
        elif menu.is_game(self.engine.cvars, "xatrix"):
            credits.lines = XATRIX_CREDITS
        elif menu.is_game(self.engine.cvars, "rogue"):
            credits.lines = ROGUE_CREDITS
        else:
            credits.lines = ID_CREDITS
        credits.start_time = self.client.persistent.realtime
        credits_menu.draw = self._draw_credits
        credits_menu.key = self._credits_key
        self.client.menus.stack.push_menu(credits_menu)

    def free(self) -> None:
        """At shutdown: forget the mods found."""
        mods = self.client.menus.mods
        mods.free()
