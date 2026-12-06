"""The main menu, the multiplayer menu and the quit prompt."""

from collections.abc import Callable
from typing import TYPE_CHECKING

from quake2.client import key_numbers as kb
from quake2.client import state
from quake2.client.menu import (
    menu,
    qmenu,
)
from quake2.client.vid import vid

if TYPE_CHECKING:
    from quake2.client.main import Client
    from quake2.client.menu.menus import Menus

T = qmenu.ItemType
F = qmenu.ItemFlags


# The main menu's pictures, top to bottom, and the menus they open (each
# given the client's menus)
MAIN_ITEMS: list[tuple[str, Callable[["Menus"], None]]] = [
    ("m_main_game", lambda menus: menus.game_menus.open_game()),
    ("m_main_multiplayer", lambda menus: menus.main_menus.open_multiplayer()),
    ("m_main_options", lambda menus: menus.options.open()),
    ("m_main_video", lambda menus: menus.video.open()),
    ("m_main_quit", lambda menus: menus.main_menus.open_quit()),
]

MULTIPLAYER_ITEMS: list[tuple[str, Callable[["Menus"], None]]] = [
    (" join network server", lambda menus: menus.join_server.open()),
    (" start network server", lambda menus: menus.start_server.open()),
    (" player setup", lambda menus: menus.player_config.open()),
    (" customize controls", lambda menus: menus.multiplayer_keys_menu.open()),
]


class MainMenus:
    """The main, multiplayer and quit menus."""

    def __init__(self, client: "Client") -> None:
        self.client = client

    def _opener(self, open_menu: Callable[["Menus"], None]) -> qmenu.Hook:
        """An item's callback that opens its menu."""
        return lambda _: open_menu(self.client.menus)

    def _build_main(self) -> None:
        main = self.client.menus.main
        scale = self.client.screen.menu_scale()
        widest = max(vid.pic_size(name)[0] for name, _ in MAIN_ITEMS)
        x = int((vid.display.width / scale - widest + 70) / 2)
        y = int(vid.display.height / (2 * scale) - 110)
        cursor = main.cursor
        main.clear()
        main.cursor = cursor

        # the plaque and the logo, left of the cursor, which skips them
        width, height = vid.pic_size("m_main_plaque")
        left = x - (self.client.menus.stack.cursor_width + 5) - width
        for name, top in (("m_main_plaque", y), ("m_main_logo", y + height + 5)):
            qmenu.add_item(main, qmenu.Bitmap(type=T.BITMAP, flags=F.LEFT_JUSTIFY | F.INACTIVE,
                                              x=left, y=top, name=name))
        y += 10
        for name, open_menu in MAIN_ITEMS:
            qmenu.add_item(main, qmenu.Bitmap(type=T.BITMAP,
                                              flags=F.LEFT_JUSTIFY | F.HIGHLIGHT_IF_FOCUS,
                                              x=x, y=y, name=name, focuspic=f"{name}_sel",
                                              callback=self._opener(open_menu)))
            y += vid.pic_size(name)[1] + 8
        self.client.menus.widgets.center_menu(main)

    def _draw_main(self, framework: qmenu.MenuFramework) -> None:
        self.client.menus.widgets.draw_menu(framework)
        item = qmenu.item_at_cursor(framework)
        if item:
            frame = self.client.persistent.realtime // 100 % menu.NUM_CURSOR_FRAMES
            self.client.menus.stack.draw_cursor(item.x - self.client.menus.stack.cursor_width,
                                                item.y, frame)

    def open_main(self) -> None:
        """The menu_main command."""
        main = self.client.menus.main
        self._build_main()
        main.draw = self._draw_main
        main.key = self.client.menus.stack.default_key
        qmenu.adjust_cursor(main, 1)
        self.client.menus.stack.push_menu(main)

    def open_multiplayer(self) -> None:
        """The menu_multiplayer command."""
        multiplayer_menu = self.client.menus.multiplayer_menu
        scale = self.client.screen.menu_scale()
        multiplayer_menu.x = int(int(vid.display.width * 0.50) - 64 * scale)
        multiplayer_menu.items.clear()
        multiplayer_menu.banner = "m_banner_multiplayer"
        for row, (name, open_menu) in enumerate(MULTIPLAYER_ITEMS):
            action = qmenu.Action(type=T.ACTION, flags=F.LEFT_JUSTIFY, x=0, y=row * 10,
                                  name=name, callback=self._opener(open_menu))
            qmenu.add_item(multiplayer_menu, action)
        qmenu.set_status_bar(multiplayer_menu, None)
        self.client.menus.widgets.center_menu(multiplayer_menu)
        self.client.menus.stack.push_with_defaults(multiplayer_menu)

    def _quit_key(self, _: qmenu.MenuFramework, key: int) -> None:
        menu_key = menu.menu_key(key)
        if menu_key in (kb.K_ESCAPE, ord("n"), ord("N")):
            self.client.menus.stack.pop_menu()
        elif menu_key in (kb.K_ENTER, ord("Y"), ord("y")):
            self.client.persistent.key_dest = state.KeyDest.CONSOLE
            self.client.quit_game()

    def _draw_quit(self, _: qmenu.MenuFramework) -> None:
        scale = self.client.screen.menu_scale()
        width, height = vid.pic_size("quit")
        vid.draw_pic_scaled((vid.display.width - width * scale) / 2,
                           (vid.display.height - height * scale) / 2, "quit", scale)

    def open_quit(self) -> None:
        """The menu_quit command."""
        quit_prompt = self.client.menus.quit_prompt
        quit_prompt.draw = self._draw_quit
        quit_prompt.key = self._quit_key
        self.client.menus.stack.push_menu(quit_prompt)
