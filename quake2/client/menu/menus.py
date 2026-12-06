"""The client's menus: each keeps its state (its cursor, the entries it
filled in) between openings, as the C's statics do.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import functools
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from quake2.client.menu import (
        controls,
        game_menu,
        menu,
        multiplayer,
        player_config,
        qmenu,
        videomenu,
    )


class Menus:
    """The menus. Each is made when first used: the menus' modules import
    the client's main, which holds this."""

    @functools.cached_property
    def stack(self) -> "menu.MenuStack":
        """The open menus, the top one drawn and given the keys."""
        from quake2.client.menu import menu

        return menu.MenuStack()

    @functools.cached_property
    def popup(self) -> "qmenu.Popup":
        """The message box over any menu."""
        from quake2.client.menu import qmenu

        return qmenu.Popup()

    @functools.cached_property
    def main(self) -> "qmenu.MenuFramework":
        """The main menu."""
        from quake2.client.menu import qmenu

        return qmenu.MenuFramework()

    @functools.cached_property
    def multiplayer_menu(self) -> "qmenu.MenuFramework":
        from quake2.client.menu import qmenu

        return qmenu.MenuFramework()

    @functools.cached_property
    def quit_prompt(self) -> "qmenu.MenuFramework":
        from quake2.client.menu import qmenu

        return qmenu.MenuFramework()

    @functools.cached_property
    def game(self) -> "qmenu.MenuFramework":
        """The single player game menu."""
        from quake2.client.menu import qmenu

        return qmenu.MenuFramework()

    @functools.cached_property
    def mods(self) -> "game_menu.ModsMenu":
        from quake2.client.menu import game_menu

        return game_menu.ModsMenu()

    @functools.cached_property
    def slots(self) -> "game_menu.SaveSlots":
        """The save slots' names, for the load and save menus."""
        from quake2.client.menu import game_menu

        return game_menu.SaveSlots()

    @functools.cached_property
    def load_menu(self) -> "game_menu.SaveMenu":
        from quake2.client.menu import game_menu

        return game_menu.SaveMenu(saving=False)

    @functools.cached_property
    def save_menu(self) -> "game_menu.SaveMenu":
        from quake2.client.menu import game_menu

        return game_menu.SaveMenu(saving=True)

    @functools.cached_property
    def credits(self) -> "game_menu.Credits":
        from quake2.client.menu import game_menu

        return game_menu.Credits()

    @functools.cached_property
    def credits_menu(self) -> "qmenu.MenuFramework":
        from quake2.client.menu import qmenu

        return qmenu.MenuFramework()

    @functools.cached_property
    def player_config(self) -> "player_config.PlayerConfigMenu":
        from quake2.client.menu import player_config

        return player_config.PlayerConfigMenu()

    @functools.cached_property
    def join_server(self) -> "multiplayer.JoinServerMenu":
        from quake2.client.menu import multiplayer

        return multiplayer.JoinServerMenu()

    @functools.cached_property
    def address_book_menu(self) -> "qmenu.MenuFramework":
        from quake2.client.menu import qmenu

        return qmenu.MenuFramework()

    @functools.cached_property
    def address_book(self) -> "multiplayer.AddressBook":
        from quake2.client.menu import multiplayer

        return multiplayer.AddressBook()

    @functools.cached_property
    def start_server(self) -> "multiplayer.StartServerMenu":
        from quake2.client.menu import multiplayer

        return multiplayer.StartServerMenu()

    @functools.cached_property
    def dm_options(self) -> "multiplayer.DMOptionsMenu":
        from quake2.client.menu import multiplayer

        return multiplayer.DMOptionsMenu()

    @functools.cached_property
    def download_options(self) -> "qmenu.MenuFramework":
        from quake2.client.menu import qmenu

        return qmenu.MenuFramework()

    @functools.cached_property
    def capture(self) -> "controls.KeyCapture":
        """A key being bound."""
        from quake2.client.menu import controls

        return controls.KeyCapture()

    @functools.cached_property
    def keys_menu(self) -> "controls.BindingMenu":
        from quake2.client.menu import controls

        return controls.BindingMenu(controls.KEY_BINDINGS, controls.Filter.KEYBOARD_MOUSE, False,
                                    "press a key or button for this action")

    @functools.cached_property
    def multiplayer_keys_menu(self) -> "controls.BindingMenu":
        from quake2.client.menu import controls

        return controls.BindingMenu(controls.MULTIPLAYER_KEY_BINDINGS, controls.Filter.ALL, False,
                                    "press a key or button for this action")

    @functools.cached_property
    def buttons_menu(self) -> "controls.BindingMenu":
        from quake2.client.menu import controls

        return controls.BindingMenu(controls.CONTROLLER_BINDINGS, controls.Filter.CONTROLLER, True,
                                    "press a button for this action")

    @functools.cached_property
    def alt_buttons_menu(self) -> "controls.BindingMenu":
        from quake2.client.menu import controls

        return controls.BindingMenu(controls.CONTROLLER_ALT_BINDINGS,
                                    controls.Filter.CONTROLLER_ALT, True,
                                    "press a button for this action")

    @functools.cached_property
    def sticks(self) -> "qmenu.MenuFramework":
        from quake2.client.menu import qmenu

        return qmenu.MenuFramework()

    @functools.cached_property
    def gyro(self) -> "qmenu.MenuFramework":
        from quake2.client.menu import qmenu

        return qmenu.MenuFramework()

    @functools.cached_property
    def joy(self) -> "qmenu.MenuFramework":
        from quake2.client.menu import qmenu

        return qmenu.MenuFramework()

    @functools.cached_property
    def options(self) -> "controls.OptionsMenu":
        from quake2.client.menu import controls

        return controls.OptionsMenu()

    @functools.cached_property
    def video(self) -> "videomenu.VideoMenu":
        from quake2.client.menu import videomenu

        return videomenu.VideoMenu()
