"""The keyboard and mouse codes the window reports: SDL 2's values, which
Yamagi's input code maps to Quake II's keys (`client.input.sdl2`).

A keycode is the key's character where it has one (``ord("a")``) and
otherwise a scancode with ``SCANCODE_MASK`` set, as SDL's.
"""

from enum import IntEnum, IntFlag

SCANCODE_MASK = 1 << 30


class Scancode(IntEnum):
    """Where the key is, named for the key in that place on a US keyboard."""

    UNKNOWN = 0
    A = 4
    B = 5
    C = 6
    D = 7
    E = 8
    F = 9
    G = 10
    H = 11
    I = 12  # noqa: E741 (the key)
    J = 13
    K = 14
    L = 15
    M = 16
    N = 17
    O = 18  # noqa: E741
    P = 19
    Q = 20
    R = 21
    S = 22
    T = 23
    U = 24
    V = 25
    W = 26
    X = 27
    Y = 28
    Z = 29
    DIGIT_1 = 30
    DIGIT_2 = 31
    DIGIT_3 = 32
    DIGIT_4 = 33
    DIGIT_5 = 34
    DIGIT_6 = 35
    DIGIT_7 = 36
    DIGIT_8 = 37
    DIGIT_9 = 38
    DIGIT_0 = 39
    RETURN = 40
    ESCAPE = 41
    BACKSPACE = 42
    TAB = 43
    SPACE = 44
    MINUS = 45
    EQUALS = 46
    LEFTBRACKET = 47
    RIGHTBRACKET = 48
    BACKSLASH = 49
    NONUSHASH = 50
    SEMICOLON = 51
    APOSTROPHE = 52
    GRAVE = 53
    COMMA = 54
    PERIOD = 55
    SLASH = 56
    CAPSLOCK = 57
    F1 = 58
    F2 = 59
    F3 = 60
    F4 = 61
    F5 = 62
    F6 = 63
    F7 = 64
    F8 = 65
    F9 = 66
    F10 = 67
    F11 = 68
    F12 = 69
    PRINTSCREEN = 70
    SCROLLLOCK = 71
    PAUSE = 72
    INSERT = 73
    HOME = 74
    PAGEUP = 75
    DELETE = 76
    END = 77
    PAGEDOWN = 78
    RIGHT = 79
    LEFT = 80
    DOWN = 81
    UP = 82
    NUMLOCKCLEAR = 83
    KP_DIVIDE = 84
    KP_MULTIPLY = 85
    KP_MINUS = 86
    KP_PLUS = 87
    KP_ENTER = 88
    KP_1 = 89
    KP_2 = 90
    KP_3 = 91
    KP_4 = 92
    KP_5 = 93
    KP_6 = 94
    KP_7 = 95
    KP_8 = 96
    KP_9 = 97
    KP_0 = 98
    KP_PERIOD = 99
    NONUSBACKSLASH = 100
    APPLICATION = 101
    POWER = 102
    KP_EQUALS = 103
    F13 = 104
    F14 = 105
    F15 = 106
    HELP = 117
    MENU = 118
    UNDO = 122
    INTERNATIONAL1 = 135
    INTERNATIONAL2 = 136
    INTERNATIONAL3 = 137
    INTERNATIONAL4 = 138
    INTERNATIONAL5 = 139
    INTERNATIONAL6 = 140
    INTERNATIONAL7 = 141
    INTERNATIONAL8 = 142
    INTERNATIONAL9 = 143
    SYSREQ = 154
    THOUSANDSSEPARATOR = 178
    DECIMALSEPARATOR = 179
    CURRENCYUNIT = 180
    CURRENCYSUBUNIT = 181
    LCTRL = 224
    LSHIFT = 225
    LALT = 226
    LGUI = 227
    RCTRL = 228
    RSHIFT = 229
    RALT = 230
    RGUI = 231
    MODE = 257


class Keycode(IntEnum):
    """The keys with no character (and the few with one that the input code names)."""

    UNKNOWN = 0
    RETURN = 13
    ESCAPE = 27
    BACKSPACE = 8
    TAB = 9
    SPACE = 32
    QUOTE = 39
    QUOTEDBL = 34
    DELETE = 127
    CAPSLOCK = Scancode.CAPSLOCK | SCANCODE_MASK
    F1 = Scancode.F1 | SCANCODE_MASK
    F2 = Scancode.F2 | SCANCODE_MASK
    F3 = Scancode.F3 | SCANCODE_MASK
    F4 = Scancode.F4 | SCANCODE_MASK
    F5 = Scancode.F5 | SCANCODE_MASK
    F6 = Scancode.F6 | SCANCODE_MASK
    F7 = Scancode.F7 | SCANCODE_MASK
    F8 = Scancode.F8 | SCANCODE_MASK
    F9 = Scancode.F9 | SCANCODE_MASK
    F10 = Scancode.F10 | SCANCODE_MASK
    F11 = Scancode.F11 | SCANCODE_MASK
    F12 = Scancode.F12 | SCANCODE_MASK
    PRINTSCREEN = Scancode.PRINTSCREEN | SCANCODE_MASK
    SCROLLLOCK = Scancode.SCROLLLOCK | SCANCODE_MASK
    PAUSE = Scancode.PAUSE | SCANCODE_MASK
    INSERT = Scancode.INSERT | SCANCODE_MASK
    HOME = Scancode.HOME | SCANCODE_MASK
    PAGEUP = Scancode.PAGEUP | SCANCODE_MASK
    END = Scancode.END | SCANCODE_MASK
    PAGEDOWN = Scancode.PAGEDOWN | SCANCODE_MASK
    RIGHT = Scancode.RIGHT | SCANCODE_MASK
    LEFT = Scancode.LEFT | SCANCODE_MASK
    DOWN = Scancode.DOWN | SCANCODE_MASK
    UP = Scancode.UP | SCANCODE_MASK
    NUMLOCKCLEAR = Scancode.NUMLOCKCLEAR | SCANCODE_MASK
    KP_DIVIDE = Scancode.KP_DIVIDE | SCANCODE_MASK
    KP_MULTIPLY = Scancode.KP_MULTIPLY | SCANCODE_MASK
    KP_MINUS = Scancode.KP_MINUS | SCANCODE_MASK
    KP_PLUS = Scancode.KP_PLUS | SCANCODE_MASK
    KP_ENTER = Scancode.KP_ENTER | SCANCODE_MASK
    KP_1 = Scancode.KP_1 | SCANCODE_MASK
    KP_2 = Scancode.KP_2 | SCANCODE_MASK
    KP_3 = Scancode.KP_3 | SCANCODE_MASK
    KP_4 = Scancode.KP_4 | SCANCODE_MASK
    KP_5 = Scancode.KP_5 | SCANCODE_MASK
    KP_6 = Scancode.KP_6 | SCANCODE_MASK
    KP_7 = Scancode.KP_7 | SCANCODE_MASK
    KP_8 = Scancode.KP_8 | SCANCODE_MASK
    KP_9 = Scancode.KP_9 | SCANCODE_MASK
    KP_0 = Scancode.KP_0 | SCANCODE_MASK
    KP_PERIOD = Scancode.KP_PERIOD | SCANCODE_MASK
    APPLICATION = Scancode.APPLICATION | SCANCODE_MASK
    POWER = Scancode.POWER | SCANCODE_MASK
    KP_EQUALS = Scancode.KP_EQUALS | SCANCODE_MASK
    F13 = Scancode.F13 | SCANCODE_MASK
    F14 = Scancode.F14 | SCANCODE_MASK
    F15 = Scancode.F15 | SCANCODE_MASK
    HELP = Scancode.HELP | SCANCODE_MASK
    MENU = Scancode.MENU | SCANCODE_MASK
    UNDO = Scancode.UNDO | SCANCODE_MASK
    SYSREQ = Scancode.SYSREQ | SCANCODE_MASK
    LCTRL = Scancode.LCTRL | SCANCODE_MASK
    LSHIFT = Scancode.LSHIFT | SCANCODE_MASK
    LALT = Scancode.LALT | SCANCODE_MASK
    LGUI = Scancode.LGUI | SCANCODE_MASK
    RCTRL = Scancode.RCTRL | SCANCODE_MASK
    RSHIFT = Scancode.RSHIFT | SCANCODE_MASK
    RALT = Scancode.RALT | SCANCODE_MASK
    RGUI = Scancode.RGUI | SCANCODE_MASK
    MODE = Scancode.MODE | SCANCODE_MASK


class KeyMod(IntFlag):
    """The modifier keys held, and the lock keys on."""

    NONE = 0x0000
    LSHIFT = 0x0001
    RSHIFT = 0x0002
    LCTRL = 0x0040
    RCTRL = 0x0080
    LALT = 0x0100
    RALT = 0x0200
    LGUI = 0x0400
    RGUI = 0x0800
    NUM = 0x1000
    CAPS = 0x2000
    MODE = 0x4000
    SCROLL = 0x8000
    CTRL = LCTRL | RCTRL
    SHIFT = LSHIFT | RSHIFT
    ALT = LALT | RALT
    GUI = LGUI | RGUI


class MouseButton(IntEnum):
    LEFT = 1
    MIDDLE = 2
    RIGHT = 3
    X1 = 4
    X2 = 5
