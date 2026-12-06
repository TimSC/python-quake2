"""The game's server commands: the IP filter list, and banning by it when a
client connects."""

from types import SimpleNamespace

import pytest

# imported the way the game imports the server (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.engine.infostring import value_for_key
from quake2.game import main
from quake2.game import server_commands
from quake2.game.player import client as p_client


@pytest.fixture
def sv(monkeypatch, tmp_path):
    printed = []
    args = []
    gi = SimpleNamespace(cprintf=lambda ent, level, text: printed.append(text),
                         argc=lambda: len(args), argv=lambda i: args[i] if i < len(args) else "",
                         cvar=lambda name, value, flags: SimpleNamespace(string="mygame"))
    monkeypatch.setattr(main.game, "gi", gi, raising=False)
    monkeypatch.setattr(main.game, "filterban", SimpleNamespace(value=1), raising=False)
    monkeypatch.setattr(server_commands, "ip_filters", server_commands.IpFilterList())
    monkeypatch.chdir(tmp_path)

    def run(*words):
        args[:] = ["sv", *words]
        printed.clear()
        server_commands.server_command(main.game)
        return "".join(printed)

    return SimpleNamespace(run=run, printed=printed)


def test_parsing_a_filter():
    f = server_commands.string_to_filter(main.game, "192.168.0")
    assert f == server_commands.IpFilter(mask=0x00FFFF, compare=0x00A8C0)
    assert server_commands.string_to_filter(main.game,
                                            "10.300.1.2").compare == 0x0201_2C0A  # 300 wraps, as C


def test_bad_filters(sv):
    assert sv.run("addip", "1.x") == "Bad filter address: x\n"
    assert sv.run("addip") == "Usage:  addip <ip-mask>\n"
    assert sv.run("removeip") == "Usage:  sv removeip <ip-mask>\n"
    # a bad addip takes a slot, but leaves it free for the next
    sv.run("addip", "5.6")
    assert len(server_commands.ip_filters.filters) == 1


def test_banning(sv):
    sv.run("addip", "192.168")
    filters = server_commands.ip_filters
    assert filters.is_banned(main.game, "192.168.4.7:27901")
    assert not filters.is_banned(main.game, "10.0.0.1")
    assert not filters.is_banned(main.game, "loopback")
    main.game.filterban.value = 0  # only the filtered may come in
    assert not filters.is_banned(main.game, "192.168.4.7:27901") and filters.is_banned(main.game,
                                                                                       "10.0.0.1")


def test_list_remove_and_write(sv, tmp_path):
    sv.run("addip", "10.0.0.1")
    sv.run("addip", "192.168")
    assert sv.run("listip") == "Filter list:\n 10.  0.  0.  1\n192.168.  0.  0\n"
    assert sv.run("removeip", "10.0.0.2") == "Didn't find 10.0.0.2.\n"
    assert sv.run("removeip", "10.0.0.1") == "Removed.\n"
    (tmp_path / "mygame").mkdir()
    assert sv.run("writeip") == "Writing mygame/listip.cfg.\n"
    written = (tmp_path / "mygame/listip.cfg").read_text()
    assert written == "set filterban 1\nsv addip 192.168.0.0\n"
    assert sv.run("TEST") == "Svcmd_Test_f()\n"
    assert sv.run("frob") == 'Unknown server command "frob"\n'


def test_writing_to_a_missing_directory(sv):
    assert sv.run("writeip").endswith("Couldn't open mygame/listip.cfg\n")


def test_a_banned_client_is_refused(sv, monkeypatch):
    sv.run("addip", "10.1")
    ok, userinfo = p_client.client_connect(main.game, object(), "\\name\\x\\ip\\10.1.2.3:27901")
    assert not ok and value_for_key(userinfo, "rejmsg") == "Banned."
