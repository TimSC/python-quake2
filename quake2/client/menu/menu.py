"""The menu system: the stack of open menus, the menus' default keys and
drawing, and the menu commands. The menus themselves are in the modules
beside it."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from quake2.client import key_numbers as kb
from quake2.client import state
from quake2.client.input import sdl2
from quake2.client.menu import (
    qmenu,
)
from quake2.client.sound import music
from quake2.client.vid import vid
from quake2.engine import printing, protocol
from quake2.shared.game_api import CVAR_ARCHIVE, CVAR_LATCH, CVAR_SERVERINFO

if TYPE_CHECKING:
    from quake2.client.main import Client
    from quake2.engine.cvars import CvarRegistry

NUM_CURSOR_FRAMES = 15
MAX_MENU_DEPTH = 8


@dataclass(slots=True)
class MenuStack:
    """The open menus, the top one active."""

    client: "Client" = field(repr=False, compare=False)
    layers: list[qmenu.MenuFramework] = field(default_factory=list)
    enter_sound: bool = False  # played after the new menu is drawn
    cursor_width: int = 0  # the widest frame of the main menu's cursor
    cursor_cached: bool = False
    # the mods menu changed the game: the filesystem starts its demos
    start_demo_loop: bool = False

    def active_menu(self) -> qmenu.MenuFramework | None:
        # none at the C's full depth either: it keeps the menus in an array of 8
        depth = len(self.layers)
        return self.layers[-1] if 0 < depth < MAX_MENU_DEPTH else None

    def draw_banner(self, name: str | None) -> None:
        if not name:
            return
        scale = self.client.screen.menu_scale()
        width, _ = vid.pic_size(name)
        vid.draw_pic_scaled(vid.display.width / 2 - (width * scale) / 2,
                           vid.display.height / 2 - (110 * scale), name, scale)

    def _ogg_paused_with_game(self, status: int) -> bool:
        return (self.client.engine.cvars.value("ogg_pausewithgame") == 1
                and self.client.music.status == status
                and not self.client.level.attract_loop)

    def force_menu_off(self) -> None:
        """Closes every menu, back to the game."""
        popup = self.client.menus.popup
        for framework in reversed(self.layers):
            if framework.close:
                framework.close(framework)
        if self.client.menus.widgets.popup_active(popup):
            self.client.menus.widgets.close_popup(popup)
        self.layers.clear()
        self.client.persistent.key_dest = state.KeyDest.GAME
        self.client.keys.mark_all_up()
        self.client.engine.cvars.set("paused", "0")

    def pop_menu(self, silent: bool = False) -> None:
        """Closes the active menu (silently: without the sound, and leaving the
        game paused even if it was the last)."""
        if not self.layers:
            self.force_menu_off()
            return
        framework = self.active_menu()
        if framework and framework.close:
            framework.close(framework)
        self.layers.pop()
        if silent:
            return
        self.client.sound.start_local_sound(qmenu.MENU_OUT_SOUND)
        if not self.layers:
            self.force_menu_off()
            if self._ogg_paused_with_game(music.MusicStatus.PAUSE):
                self.client.engine.commands.add_text("ogg toggle\n")

    def push_with_defaults(self, framework: qmenu.MenuFramework,
                           key: qmenu.KeyHook = None) -> None:
        """Opens a menu drawn and given the keys the default way (or by key)."""
        framework.draw = self.default_draw
        framework.key = key or self.default_key
        self.push_menu(framework)

    def push_menu(self, framework: qmenu.MenuFramework | None) -> None:
        """Opens a menu; opening the active one closes it."""
        if framework is None:
            return
        engine = self.client.engine
        if engine.cvars.value("maxclients") == 1 and engine.frame_state.server_state:
            engine.cvars.set("paused", "1")
        if self._ogg_paused_with_game(music.MusicStatus.PLAY):
            self.client.engine.commands.add_text("ogg toggle\n")
        if self.active_menu() is framework:
            self.pop_menu()
            return

        # already open further down: drop back below it, so hotkeys don't stack
        # menus. The C pops one more (the menu under it too), and hangs when
        # the menu is the bottom one; this stops at an empty stack.
        if framework in self.layers:
            level = self.layers.index(framework)
            while level <= len(self.layers) and self.layers:
                self.pop_menu()

        if len(self.layers) >= MAX_MENU_DEPTH:
            printing.printf("Too many open menus!\n")
            return
        self.layers.append(framework)
        self.enter_sound = True
        self.client.persistent.key_dest = state.KeyDest.MENU

    def default_key(self, framework: qmenu.MenuFramework, key: int) -> str | None:
        """Moving, sliding and choosing; returns the sound to play."""
        popup = self.client.menus.popup
        if self.client.menus.widgets.popup_active(popup):
            self.client.menus.widgets.close_popup(popup)
            return None
        key_for_menu = menu_key(key)
        item = qmenu.item_at_cursor(framework)
        if item and item.type == qmenu.ItemType.FIELD and self.client.menus.widgets.field_key(item,
                                                                                              key):
            return None
        if key_for_menu == kb.K_ESCAPE:
            qmenu.reset_field_cursor(framework)
            self.pop_menu()
        elif key_for_menu in (kb.K_UPARROW, kb.K_DOWNARROW):
            direction = -1 if key_for_menu == kb.K_UPARROW else 1
            qmenu.reset_field_cursor(framework)
            framework.cursor += direction
            qmenu.adjust_cursor(framework, direction)
            return qmenu.MENU_MOVE_SOUND
        elif key_for_menu in (kb.K_LEFTARROW, kb.K_RIGHTARROW):
            if qmenu.slide_item(framework, -1 if key_for_menu == kb.K_LEFTARROW else 1,
                                 self.client.engine.cvars):
                return qmenu.MENU_MOVE_SOUND
        elif key_for_menu == kb.K_ENTER and qmenu.select_item(framework):
            return qmenu.MENU_MOVE_SOUND
        return None

    def default_draw(self, framework: qmenu.MenuFramework) -> None:
        popup = self.client.menus.popup
        self.draw_banner(framework.banner)
        self.client.menus.widgets.draw_menu(framework)
        self.client.menus.widgets.draw_popup(320, 240, popup)

    def draw_cursor(self, x: int, y: int, frame: int) -> None:
        """The main menu's spinning cursor, its point at x, y."""
        scale = self.client.screen.menu_scale()
        if not self.cursor_cached:
            for i in range(NUM_CURSOR_FRAMES):
                vid.find_pic(f"m_cursor{i}")
            self.cursor_cached = True
        vid.draw_pic_scaled(x * scale, y * scale, f"m_cursor{frame}", scale)

    def init(self) -> None:
        # each menu made when its command first opens it
        menus = self.client.menus
        commands = {
            "menu_main": lambda: menus.main_menus.open_main(),
            "menu_multiplayer": lambda: menus.main_menus.open_multiplayer(),
            "menu_quit": lambda: menus.main_menus.open_quit(),
            "menu_options": lambda: menus.options.open(),
            "menu_keys": lambda: menus.keys_menu.open(),
            "menu_multiplayer_keys": lambda: menus.multiplayer_keys_menu.open(),
            "menu_buttons": lambda: menus.buttons_menu.open(),
            "menu_altbuttons": lambda: menus.alt_buttons_menu.open(),
            "menu_sticks": lambda: menus.controller_menus.open_sticks(),
            "menu_gyro": lambda: menus.controller_menus.open_gyro(),
            "menu_joy": lambda: menus.controller_menus.open_joy(),
            "menu_game": lambda: menus.game_menus.open_game(),
            "menu_loadgame": lambda: menus.load_menu.open(),
            "menu_savegame": lambda: menus.save_menu.open(),
            "menu_credits": lambda: menus.game_menus.open_credits(),
            "menu_mods": lambda: menus.mods.open(),
            "menu_joinserver": lambda: menus.join_server.open(),
            "menu_addressbook": lambda: menus.address_book.open(),
            "menu_startserver": lambda: menus.start_server.open(),
            "menu_dmoptions": lambda: menus.dm_options.open(),
            "menu_downloadoptions": lambda: menus.download_options_menu.open(),
            "menu_playerconfig": lambda: menus.player_config.open(),
            "playermodels": lambda: menus.player_config.list_models(),
            "menu_video": lambda: menus.video.open(),
        }
        for name, function in commands.items():
            self.client.engine.commands.add_command(name, function)
        # the address book's cvars, so its entries are kept without opening it
        for index in range(state.NUM_ADDRESSBOOK_ENTRIES):
            self.client.engine.cvars.get(f"adr{index}", "", CVAR_ARCHIVE)
        for i in range(NUM_CURSOR_FRAMES):
            name = f"m_cursor{i}"
            vid.find_pic(name)
            self.cursor_width = max(self.cursor_width, vid.pic_size(name)[0])

    def draw(self) -> None:
        """The active menu, over the dimmed game (the screen calls it)."""
        if self.client.persistent.key_dest != state.KeyDest.MENU:
            return
        self.client.screen.dirty_screen()
        if self.client.level.cinematic_time > 0:
            vid.draw_fill(0, 0, vid.display.width, vid.display.height, 0)
        else:
            vid.draw_fade_screen()
        framework = self.active_menu()
        if framework and framework.draw:
            framework.draw(framework)
        # after the menu is drawn, so caching its pictures doesn't delay the sound
        if self.enter_sound:
            self.client.sound.start_local_sound(qmenu.MENU_IN_SOUND)
            self.enter_sound = False

    def keydown(self, key: int) -> None:
        framework = self.active_menu()
        if framework and framework.key:
            sound = framework.key(framework, key)
            if sound:
                self.client.sound.start_local_sound(sound)

    def free(self) -> None:
        """At shutdown."""
        self.client.menus.game_menus.free()
        self.client.menus.start_server.forget_maps()
        self.client.menus.player_config.free()


def is_game(cvars: "CvarRegistry", name: str) -> bool:
    """Whether the game directory is name ("" is the base game)."""
    game = cvars.get("game", "", CVAR_LATCH | CVAR_SERVERINFO)
    return game.string == name or (name == protocol.BASEDIRNAME and game.string == "")


# The keys every menu reads alike: the gamepad's, the mouse buttons and the
# keypad (when it isn't typing numbers)
MENU_KEYS = {
    kb.K_UPARROW: kb.K_UPARROW, kb.K_DPAD_UP: kb.K_UPARROW,
    kb.K_DOWNARROW: kb.K_DOWNARROW, kb.K_DPAD_DOWN: kb.K_DOWNARROW,
    kb.K_LEFTARROW: kb.K_LEFTARROW, kb.K_DPAD_LEFT: kb.K_LEFTARROW,
    kb.K_SHOULDER_LEFT: kb.K_LEFTARROW,
    kb.K_RIGHTARROW: kb.K_RIGHTARROW, kb.K_DPAD_RIGHT: kb.K_RIGHTARROW,
    kb.K_SHOULDER_RIGHT: kb.K_RIGHTARROW,
    **dict.fromkeys((kb.K_MOUSE1, kb.K_MOUSE2, kb.K_MOUSE3, kb.K_MOUSE4, kb.K_MOUSE5,
                     kb.K_KP_ENTER, kb.K_ENTER), kb.K_ENTER),
    kb.K_DEL: kb.K_DEL,
    kb.K_BACKSPACE: kb.K_BACKSPACE, kb.K_BTN_NORTH: kb.K_BACKSPACE,
    kb.K_INS: kb.K_INS,
}
# with the numpad off; tab too (the C's falls into the keypad's case)
NUMPAD_MENU_KEYS = {
    kb.K_KP_UPARROW: kb.K_UPARROW, kb.K_KP_DOWNARROW: kb.K_DOWNARROW, kb.K_TAB: kb.K_DOWNARROW,
    kb.K_KP_LEFTARROW: kb.K_LEFTARROW, kb.K_KP_RIGHTARROW: kb.K_RIGHTARROW,
    kb.K_KP_DEL: kb.K_DEL, kb.K_KP_INS: kb.K_INS,
}


def menu_key(key: int) -> int:
    """The key as the menus read it."""
    if key in NUMPAD_MENU_KEYS:
        return key if sdl2.numpad_is_on() else NUMPAD_MENU_KEYS[key]
    if key in (kb.K_BTN_SOUTH, kb.K_BTN_EAST):
        # confirm and cancel swap places for Japanese pads
        swapped = sdl2.backend.japanese_confirm
        return kb.K_ENTER if (key == kb.K_BTN_SOUTH) != swapped else kb.K_ESCAPE
    return MENU_KEYS.get(key, key)


