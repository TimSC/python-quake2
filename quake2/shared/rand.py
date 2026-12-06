"""Yamagi's KISS pseudorandom numbers (George Marsaglia's KISS, from Shinobu's
public domain version): a 64-bit multiply-with-carry over a 2M table, a
congruential generator and a xorshift, added.

The numbers must be Yamagi's exactly: the game's randomness (monsters,
gibs, spread) and the demos follow them, and tests/harness checks them
against the C. Python's ints are unbounded, so every 64-bit result is masked.

KISS PRNG (c) 2011 Shinobu, modified by the Yamagi Quake II developers;
public domain.
"""

import functools

import numpy as np

U64 = 0xFFFFFFFFFFFFFFFF
QSIZE = 0x200000
CNG_A = 6906969069
CNG_C = 13579


class Kiss:
    """The generator's state; zero to start with, as the C's statics."""

    def __init__(self) -> None:
        self.table = np.zeros(QSIZE, dtype=np.uint64)
        self.index = 0
        self.carry = 0
        self.xs = 0
        self.cng = 0

    def _congruential(self) -> int:
        self.cng = (CNG_A * self.cng + CNG_C) & U64
        return self.cng

    def _xorshift(self) -> int:
        xs = self.xs
        xs ^= (xs << 13) & U64
        xs ^= xs >> 17
        xs ^= (xs << 43) & U64
        self.xs = xs
        return xs

    def _multiply_with_carry(self) -> int:
        self.index = (self.index + 1) & (QSIZE - 1)
        x = int(self.table[self.index])
        t = ((x << 28) + self.carry) & U64
        self.carry = ((x >> 36) - (1 if t < x else 0)) & U64
        result = (t - x) & U64
        self.table[self.index] = result
        return result

    def next(self) -> int:
        """The next 64 bits (the C's KISS, in its order of evaluation)."""
        return (self._multiply_with_carry() + self._congruential() + self._xorshift()) & U64

    def randk(self) -> int:
        """A pseudorandom int, 0 or more: the C's abs((int)KISS), where
        INT_MIN stays negative."""
        r = self.next() & 0xFFFFFFFF
        if r >= 0x80000000:
            r -= 0x100000000
        r = -r if r < 0 else r
        if r > 0x7FFFFFFF:
            r -= 0x100000000
        return r

    def frandk(self) -> float:
        """0 to 1."""
        return (self.randk() & 32767) * (1.0 / 32767)

    def crandk(self) -> float:
        """-1 to 1."""
        return (self.randk() & 32767) * (2.0 / 32767) - 1

    def seed(self) -> None:
        """Fills the table with CNG + XS, then warms up. A second seed
        carries on from the state the first left, as the C."""
        # xs is never seeded, so XS is always 0, and the CNG after k steps is
        # A^k * cng + C * (A^0 + ... + A^(k-1)): numpy's uint64 wraps modulo
        # 2^64, as the C's does
        assert self.xs == 0
        a, c = np.uint64(CNG_A), np.uint64(CNG_C)
        with np.errstate(over="ignore"):
            powers = np.empty(QSIZE + 1, dtype=np.uint64)
            powers[0] = 1
            powers[1:] = np.cumprod(np.full(QSIZE, a, dtype=np.uint64))
            sums = np.cumsum(powers[:QSIZE])
            self.table[:] = powers[1:] * np.uint64(self.cng) + c * sums
        self.cng = int(self.table[QSIZE - 1])
        for _ in range(256):
            self.randk()


@functools.cache
def generator() -> Kiss:
    """The engine's generator (the process's), made when first used (its
    table is 16 MB). The game has its own (``Game.random``), as Yamagi's game
    library links its own copy of rand.c."""
    return Kiss()


def randk() -> int:
    return generator().randk()


def frandk() -> float:
    """0 to 1."""
    return generator().frandk()


def crandk() -> float:
    """-1 to 1."""
    return generator().crandk()


def randk_seed() -> None:
    generator().seed()
