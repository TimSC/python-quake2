"""The main menu, the multiplayer menu and the quit prompt."""

from quake2.client import key_numbers as kb
from quake2.client import main as cl_main
from quake2.client import screen, state
from quake2.client.menu import (
    game_menu,
    menu,
    qmenu,
    videomenu,
)
from quake2.client.vid import vid

T = qmenu.ItemType
F = qmenu.ItemFlags


# The main menu's pictures, top to bottom, and the menus they open
MAIN_ITEMS: list[tuple[str, qmenu.Hook]] = [
    ("m_main_game", lambda _: game_menu.open_game()),
    ("m_main_multiplayer", lambda _: open_multiplayer()),
    ("m_main_options", lambda _: cl_main.client.menus.options.open()),
    ("m_main_video", lambda _: videomenu.open_menu()),
    ("m_main_quit", lambda _: open_quit()),
]

MULTIPLAYER_ITEMS: list[tuple[str, qmenu.Hook]] = [
    (" join network server", lambda _: cl_main.client.menus.join_server.open()),
    (" start network server", lambda _: cl_main.client.menus.start_server.open()),
    (" player setup", lambda _: cl_main.client.menus.player_config.open()),
    (" customize controls", lambda _: cl_main.client.menus.multiplayer_keys_menu.open()),
]


def _build_main() -> None:
    main = cl_main.client.menus.main
    scale = screen.menu_scale()
    widest = max(vid.pic_size(name)[0] for name, _ in MAIN_ITEMS)
    x = int((vid.display.width / scale - widest + 70) / 2)
    y = int(vid.display.height / (2 * scale) - 110)
    cursor = main.cursor
    main.clear()
    main.cursor = cursor

    # the plaque and the logo, left of the cursor, which skips them
    width, height = vid.pic_size("m_main_plaque")
    left = x - (cl_main.client.menus.stack.cursor_width + 5) - width
    for name, top in (("m_main_plaque", y), ("m_main_logo", y + height + 5)):
        qmenu.add_item(main, qmenu.Bitmap(type=T.BITMAP, flags=F.LEFT_JUSTIFY | F.INACTIVE,
                                          x=left, y=top, name=name))
    y += 10
    for name, callback in MAIN_ITEMS:
        qmenu.add_item(main, qmenu.Bitmap(type=T.BITMAP,
                                          flags=F.LEFT_JUSTIFY | F.HIGHLIGHT_IF_FOCUS,
                                          x=x, y=y, name=name, callback=callback,
                                          focuspic=f"{name}_sel"))
        y += vid.pic_size(name)[1] + 8
    qmenu.center_menu(main)


def _draw_main(framework: qmenu.MenuFramework) -> None:
    qmenu.draw_menu(framework)
    item = qmenu.item_at_cursor(framework)
    if item:
        frame = cl_main.cls.realtime // 100 % menu.NUM_CURSOR_FRAMES
        menu.draw_cursor(item.x - cl_main.client.menus.stack.cursor_width, item.y, frame)


def open_main() -> None:
    """The menu_main command."""
    main = cl_main.client.menus.main
    _build_main()
    main.draw = _draw_main
    main.key = menu.default_key
    qmenu.adjust_cursor(main, 1)
    menu.push_menu(main)


def open_multiplayer() -> None:
    """The menu_multiplayer command."""
    multiplayer_menu = cl_main.client.menus.multiplayer_menu
    scale = screen.menu_scale()
    multiplayer_menu.x = int(int(vid.display.width * 0.50) - 64 * scale)
    multiplayer_menu.items.clear()
    multiplayer_menu.banner = "m_banner_multiplayer"
    for row, (name, callback) in enumerate(MULTIPLAYER_ITEMS):
        qmenu.add_item(multiplayer_menu, qmenu.Action(type=T.ACTION, flags=F.LEFT_JUSTIFY, x=0,
                                                      y=row * 10, name=name, callback=callback))
    qmenu.set_status_bar(multiplayer_menu, None)
    qmenu.center_menu(multiplayer_menu)
    multiplayer_menu.draw = menu.default_draw
    multiplayer_menu.key = menu.default_key
    menu.push_menu(multiplayer_menu)


def _quit_key(_: qmenu.MenuFramework, key: int) -> None:
    menu_key = menu.menu_key(key)
    if menu_key in (kb.K_ESCAPE, ord("n"), ord("N")):
        menu.pop_menu()
    elif menu_key in (kb.K_ENTER, ord("Y"), ord("y")):
        cl_main.cls.key_dest = state.KeyDest.CONSOLE
        cl_main.quit_game()


def _draw_quit(_: qmenu.MenuFramework) -> None:
    scale = screen.menu_scale()
    width, height = vid.pic_size("quit")
    vid.draw_pic_scaled((vid.display.width - width * scale) / 2,
                       (vid.display.height - height * scale) / 2, "quit", scale)


def open_quit() -> None:
    """The menu_quit command."""
    quit_prompt = cl_main.client.menus.quit_prompt
    quit_prompt.draw = _draw_quit
    quit_prompt.key = _quit_key
    menu.push_menu(quit_prompt)


COMMANDS = {"menu_main": open_main, "menu_multiplayer": open_multiplayer,
            "menu_quit": open_quit}
