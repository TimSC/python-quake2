"""Yamagi's KISS numbers: the same sequence as the C (tests/harness checks it
against the C itself; these are its first numbers)."""

import pytest

from tests.unit.shared_engine import engine
from quake2.shared import rand


def test_a_fresh_generator():
    kiss = rand.Kiss()
    kiss.seed()
    assert [kiss.randk() for _ in range(5)] == [1232907477, 60243072, 924983441, 2006688285,
                                                1485950727]


def test_a_seeded_state_and_the_floats():
    kiss = rand.Kiss()
    kiss.cng = 12345
    kiss.seed()
    assert [kiss.randk() for _ in range(3)] == [2090863181, 77647534, 1813736345]


def test_the_module_functions(monkeypatch):
    kiss = rand.Kiss()
    kiss.cng = 12345
    kiss.seed()
    for _ in range(8):
        kiss.randk()
    monkeypatch.setattr(rand, "generator", lambda: kiss)
    assert [round(rand.frandk(), 6) for _ in range(3)] == [0.166448, 0.013276, 0.238075]
    assert [round(rand.crandk(), 6) for _ in range(3)] == [-0.047823, 0.45909, -0.771233]
    assert all(0 <= rand.randk() <= 0x7FFFFFFF for _ in range(100))


def test_a_second_seed_carries_on():
    first, second = rand.Kiss(), rand.Kiss()
    first.seed()
    second.seed()
    second.seed()
    assert first.randk() != second.randk()


@pytest.mark.parametrize("value, expected", [(0x80000000, -0x80000000), (0xFFFFFFFF, 1),
                                             (5, 5)])
def test_the_c_abs_of_an_int(monkeypatch, value, expected):
    kiss = rand.Kiss()
    monkeypatch.setattr(kiss, "next", lambda: value)
    assert kiss.randk() == expected


def test_the_engine_draws_from_the_same_generator():
    assert engine.random is rand.generator()
