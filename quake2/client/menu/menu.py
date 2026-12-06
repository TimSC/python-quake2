"""The menu system: the stack of open menus, the menus' default keys and
drawing, and the menu commands. The menus themselves are in the modules
beside it."""

from dataclasses import dataclass, field

from quake2.client import key_numbers as kb
from quake2.client import main, screen, state
from quake2.client.input import sdl2
from quake2.client.menu import (
    controls,
    game_menu,
    main_menu,
    multiplayer,
    player_config,
    qmenu,
    videomenu,
)
from quake2.client.sound.music import MusicStatus
from quake2.client.vid import vid
from quake2.engine import printing, protocol, shared
from quake2.engine.engine import engine

NUM_CURSOR_FRAMES = 15
MAX_MENU_DEPTH = 8


@dataclass(slots=True)
class MenuStack:
    """The open menus, the top one active."""

    layers: list[qmenu.MenuFramework] = field(default_factory=list)
    enter_sound: bool = False  # played after the new menu is drawn
    cursor_width: int = 0  # the widest frame of the main menu's cursor
    cursor_cached: bool = False
    # the mods menu changed the game: the filesystem starts its demos
    start_demo_loop: bool = False


def active_menu() -> qmenu.MenuFramework | None:
    # none at the C's full depth either: it keeps the menus in an array of 8
    stack = main.client.menus.stack
    depth = len(stack.layers)
    return stack.layers[-1] if 0 < depth < MAX_MENU_DEPTH else None


def is_game(name: str) -> bool:
    """Whether the game directory is name ("" is the base game)."""
    game = engine.cvars.get("game", "", shared.CVAR_LATCH | shared.CVAR_SERVERINFO)
    return game.string == name or (name == protocol.BASEDIRNAME and game.string == "")


def draw_banner(name: str | None) -> None:
    if not name:
        return
    scale = screen.menu_scale()
    width, _ = vid.pic_size(name)
    vid.draw_pic_scaled(vid.display.width / 2 - (width * scale) / 2,
                       vid.display.height / 2 - (110 * scale), name, scale)


def _ogg_paused_with_game(status: int) -> bool:
    return (engine.cvars.value("ogg_pausewithgame") == 1 and main.client.music.status == status
            and not main.cl.attract_loop)


def force_menu_off() -> None:
    """Closes every menu, back to the game."""
    popup = main.client.menus.popup
    stack = main.client.menus.stack
    for framework in reversed(stack.layers):
        if framework.close:
            framework.close(framework)
    if qmenu.popup_active(popup):
        qmenu.close_popup(popup)
    stack.layers.clear()
    main.cls.key_dest = state.KeyDest.GAME
    main.client.keys.mark_all_up()
    engine.cvars.set("paused", "0")


def pop_menu(silent: bool = False) -> None:
    """Closes the active menu (silently: without the sound, and leaving the
    game paused even if it was the last)."""
    stack = main.client.menus.stack
    if not stack.layers:
        force_menu_off()
        return
    framework = active_menu()
    if framework and framework.close:
        framework.close(framework)
    stack.layers.pop()
    if silent:
        return
    main.client.sound.start_local_sound(qmenu.MENU_OUT_SOUND)
    if not stack.layers:
        force_menu_off()
        if _ogg_paused_with_game(MusicStatus.PAUSE):
            engine.commands.add_text("ogg toggle\n")


def push_menu(framework: qmenu.MenuFramework | None) -> None:
    """Opens a menu; opening the active one closes it."""
    stack = main.client.menus.stack
    if framework is None:
        return
    if engine.cvars.value("maxclients") == 1 and printing.server_state():
        engine.cvars.set("paused", "1")
    if _ogg_paused_with_game(MusicStatus.PLAY):
        engine.commands.add_text("ogg toggle\n")
    if active_menu() is framework:
        pop_menu()
        return

    # already open further down: drop back below it, so hotkeys don't stack
    # menus. The C pops one more (the menu under it too), and hangs when
    # the menu is the bottom one; this stops at an empty stack.
    if framework in stack.layers:
        level = stack.layers.index(framework)
        while level <= len(stack.layers) and stack.layers:
            pop_menu()

    if len(stack.layers) >= MAX_MENU_DEPTH:
        printing.printf("Too many open menus!\n")
        return
    stack.layers.append(framework)
    stack.enter_sound = True
    main.cls.key_dest = state.KeyDest.MENU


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


def default_key(framework: qmenu.MenuFramework, key: int) -> str | None:
    """Moving, sliding and choosing; returns the sound to play."""
    popup = main.client.menus.popup
    if qmenu.popup_active(popup):
        qmenu.close_popup(popup)
        return None
    key_for_menu = menu_key(key)
    item = qmenu.item_at_cursor(framework)
    if item and item.type == qmenu.ItemType.FIELD and qmenu.field_key(item, key):
        return None
    if key_for_menu == kb.K_ESCAPE:
        qmenu.reset_field_cursor(framework)
        pop_menu()
    elif key_for_menu in (kb.K_UPARROW, kb.K_DOWNARROW):
        direction = -1 if key_for_menu == kb.K_UPARROW else 1
        qmenu.reset_field_cursor(framework)
        framework.cursor += direction
        qmenu.adjust_cursor(framework, direction)
        return qmenu.MENU_MOVE_SOUND
    elif key_for_menu in (kb.K_LEFTARROW, kb.K_RIGHTARROW):
        if qmenu.slide_item(framework, -1 if key_for_menu == kb.K_LEFTARROW else 1):
            return qmenu.MENU_MOVE_SOUND
    elif key_for_menu == kb.K_ENTER and qmenu.select_item(framework):
        return qmenu.MENU_MOVE_SOUND
    return None


def default_draw(framework: qmenu.MenuFramework) -> None:
    popup = main.client.menus.popup
    draw_banner(framework.banner)
    qmenu.draw_menu(framework)
    qmenu.draw_popup(320, 240, popup)


def draw_cursor(x: int, y: int, frame: int) -> None:
    """The main menu's spinning cursor, its point at x, y."""
    stack = main.client.menus.stack
    scale = screen.menu_scale()
    if not stack.cursor_cached:
        for i in range(NUM_CURSOR_FRAMES):
            vid.find_pic(f"m_cursor{i}")
        stack.cursor_cached = True
    vid.draw_pic_scaled(x * scale, y * scale, f"m_cursor{frame}", scale)


def init() -> None:
    stack = main.client.menus.stack
    commands = (main_menu.COMMANDS | controls.COMMANDS | game_menu.COMMANDS
                | multiplayer.COMMANDS | player_config.COMMANDS
                | {"menu_video": videomenu.open_menu})
    for name, function in commands.items():
        engine.commands.add_command(name, function)
    # the address book's cvars, so its entries are kept without opening it
    for index in range(state.NUM_ADDRESSBOOK_ENTRIES):
        engine.cvars.get(f"adr{index}", "", shared.CVAR_ARCHIVE)
    for i in range(NUM_CURSOR_FRAMES):
        name = f"m_cursor{i}"
        vid.find_pic(name)
        stack.cursor_width = max(stack.cursor_width, vid.pic_size(name)[0])


def draw() -> None:
    """The active menu, over the dimmed game (the screen calls it)."""
    stack = main.client.menus.stack
    if main.cls.key_dest != state.KeyDest.MENU:
        return
    screen.dirty_screen()
    if main.cl.cinematic_time > 0:
        vid.draw_fill(0, 0, vid.display.width, vid.display.height, 0)
    else:
        vid.draw_fade_screen()
    framework = active_menu()
    if framework and framework.draw:
        framework.draw(framework)
    # after the menu is drawn, so caching its pictures doesn't delay the sound
    if stack.enter_sound:
        main.client.sound.start_local_sound(qmenu.MENU_IN_SOUND)
        stack.enter_sound = False


def keydown(key: int) -> None:
    framework = active_menu()
    if framework and framework.key:
        sound = framework.key(framework, key)
        if sound:
            main.client.sound.start_local_sound(sound)


def free() -> None:
    """At shutdown."""
    game_menu.free()
    main.client.menus.start_server.forget_maps()
    main.client.menus.player_config.free()
