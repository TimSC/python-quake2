"""The clock (Yamagi's g_misc.c): func_clock, which shows the time of day or
counts up or down on a target_string, and the target_character entities the
string is made of.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
import time
from typing import TYPE_CHECKING

from quake2.game import utils
from quake2.game.edict import (
    MOVETYPE_PUSH,
    SOLID_BSP,
    Edict,
)

if TYPE_CHECKING:
    from quake2.game.main import Game

# target_character's frames
TARGET_CHAR_DASH = 10

TARGET_CHAR_COLON = 11

TARGET_CHAR_BLANK = 12

# func_clock's spawnflags, styles and string
FUNC_CLOCK_SF_UP = 1

FUNC_CLOCK_SF_DOWN = 2

FUNC_CLOCK_SF_OFF = 4

FUNC_CLOCK_SF_MULUSE = 8

CLOCK_TYPE_S = 0

CLOCK_TYPE_MS = 1

CLOCK_TYPE_HMS = 2

CLOCK_MESSAGE_SIZE = 16

CLOCK_UP_DEFAULT = 3600


def _character_frame(c: str) -> int:
    if "0" <= c <= "9":
        return ord(c) - ord("0")
    if c == "-":
        return TARGET_CHAR_DASH
    if c == ":":
        return TARGET_CHAR_COLON
    return TARGET_CHAR_BLANK


def spawn_target_character(game: "Game", self: Edict) -> None:
    if not self:
        return
    self.movetype = MOVETYPE_PUSH
    game.gi.setmodel(self, self.model)
    self.solid = SOLID_BSP
    self.s.frame = TARGET_CHAR_BLANK
    game.gi.linkentity(self)


def _show_string(master: Edict, text: str | None) -> None:
    # each character of the team shows its place in the string
    length = len(text) if text else 0
    ent = master
    while ent and ent.inuse:
        if ent.count > 0:
            n = ent.count - 1
            ent.s.frame = _character_frame(text[n] if n < length else " ")
        ent = ent.teamchain


def target_string_use(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    _show_string(self.teammaster, self.message)


def spawn_target_string(game: "Game", self: Edict) -> None:
    self.use = target_string_use


def _clock_reset(self: Edict) -> None:
    if not self:
        return
    self.activator = None
    if self.spawnflags & FUNC_CLOCK_SF_UP:
        self.health = 0
    elif self.spawnflags & FUNC_CLOCK_SF_DOWN:
        self.health = self.count


def _clock_counter(style: int, t: int, size: int) -> str:
    if not size:
        return ""
    if style == CLOCK_TYPE_S:
        text = f"{t:2d}"
    elif style == CLOCK_TYPE_MS:
        text = f"{int(t / 60):2d}:{int(math.fmod(t, 60)):02d}"
    elif style == CLOCK_TYPE_HMS:
        hours = int(t / 3600)
        text = f"{hours:2d}:{int((t - hours * 3600) / 60):02d}:{int(math.fmod(t, 60)):02d}"
    else:
        text = ""
    return text[:size - 1]


def _clock_time_of_day(size: int) -> str:
    if not size:
        return ""
    now = time.localtime()
    return f"{now.tm_hour:2d}:{now.tm_min:02d}:{now.tm_sec:02d}"[:size - 1]


def ent_is_target_string(ent: Edict | None) -> bool:
    return bool(ent and ent.inuse and ent.classname and ent.classname == "target_string")


def _clock_string(game: "Game", self: Edict) -> bool:
    # the clock's target_string, found again if it went
    if ent_is_target_string(self.enemy):
        return True
    self.enemy = utils.find(game, None, "targetname", self.target)
    if not ent_is_target_string(self.enemy):
        self.enemy = None
        return False
    return True


def func_clock_think(game: "Game", self: Edict) -> None:
    if not self:
        return
    flags = self.spawnflags
    if _clock_string(game, self):
        if flags & (FUNC_CLOCK_SF_UP | FUNC_CLOCK_SF_DOWN):
            text = _clock_counter(self.style, self.health, CLOCK_MESSAGE_SIZE)
        else:
            text = _clock_time_of_day(CLOCK_MESSAGE_SIZE)
        _show_string(self.enemy.teammaster, text)
    if flags & FUNC_CLOCK_SF_UP:
        self.health += 1
    elif flags & FUNC_CLOCK_SF_DOWN:
        self.health -= 1
    finished = ((flags & FUNC_CLOCK_SF_UP and self.health > self.count)
                or (flags & FUNC_CLOCK_SF_DOWN and self.health < 0))
    if finished:
        if self.pathtarget:
            target, message = self.target, self.message
            self.target = self.pathtarget
            self.message = None
            utils.use_targets(game, self, self.activator)
            self.target, self.message = target, message
        if not flags & FUNC_CLOCK_SF_MULUSE:
            self.think = utils.free_edict
            self.nextthink = game.level.time + 1
            return
        _clock_reset(self)
        if flags & FUNC_CLOCK_SF_OFF:
            return
    self.nextthink = game.level.time + 1


def func_clock_use(game: "Game", self: Edict, other: Edict, activator: Edict | None) -> None:
    if not self or not self.think:
        return
    if not self.spawnflags & FUNC_CLOCK_SF_MULUSE:
        self.use = None
    if self.activator:
        return
    self.activator = activator
    self.think(game, self)


def spawn_func_clock(game: "Game", self: Edict) -> None:
    if not self:
        return
    origin = utils.vtos(self.s.origin)
    if not self.target:
        game.gi.dprintf("%s with no target at %s\n", self.classname, origin)
        utils.free_edict(game, self)
        return
    if self.spawnflags & FUNC_CLOCK_SF_DOWN and self.count <= 0:
        game.gi.dprintf("%s with no count at %s\n", self.classname, origin)
        utils.free_edict(game, self)
        return
    if self.spawnflags & FUNC_CLOCK_SF_UP and self.count <= 0:
        self.count = CLOCK_UP_DEFAULT
    _clock_reset(self)
    self.think = func_clock_think
    if self.spawnflags & FUNC_CLOCK_SF_OFF:
        self.use = func_clock_use
    else:
        self.nextthink = game.level.time + 1
