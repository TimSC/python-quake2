"""The zone's bookkeeping: tagged blocks, freed one at a time or by tag."""

import pytest

from common import zone


class Fatal(Exception):
    pass


@pytest.fixture
def memory(monkeypatch):
    printed = []
    monkeypatch.setattr(zone.clientserver, "Com_Printf", lambda fmt, *a: printed.append(fmt % a))

    def error(code, fmt, *a):
        raise Fatal(fmt % a)

    monkeypatch.setattr(zone.clientserver, "Com_Error", error)
    memory = zone.Zone()
    memory.printed = printed
    return memory


def test_blocks_by_tag(memory):
    level = [memory.malloc(100, 766) for _ in range(3)]
    game = memory.malloc(20, 765)
    assert memory.count == 4 and memory.bytes == 3 * 108 + 28
    memory.free(level[0])
    memory.free_tags(766)
    assert memory.count == 1 and memory.bytes == 28
    memory.print_stats()
    assert memory.printed == ["28 bytes in 1 blocks\n"]
    memory.free(game)
    assert memory.count == 0


def test_bad_blocks_are_fatal(memory):
    block = memory.malloc(4)
    memory.free(block)
    with pytest.raises(Fatal, match="not a valid memory block"):
        memory.free(block)
    with pytest.raises(Fatal, match="bad allocation size"):
        memory.malloc(0)
