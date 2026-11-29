"""The command line's arguments, and the info strings' printing."""

import pytest

from common import argproc


def test_the_arguments():
    line = argproc.CommandLine()
    line.load(["quake2", "+set", "game", "ctf", "x" * 1024, "+map", "q2dm1"])
    assert line.count == 7 and line.get(2) == "game" and line.get(4) == ""  # too long
    line.clear(1)
    assert line.get(1) == "" and line.get(-1) == "" and line.get(7) == ""


def test_an_info_string(monkeypatch):
    printed = []
    monkeypatch.setattr(argproc.clientserver, "Com_Printf",
                        lambda fmt, *a: printed.append(fmt % a))
    argproc.info_print("\\name\\Player\\skin\\male/grunt\\")
    assert "".join(printed) == "name                Player\nskin                male/grunt\n"
    printed.clear()
    argproc.info_print("\\hand")
    assert "".join(printed) == "hand                MISSING VALUE\n"


def test_too_many_arguments(monkeypatch):
    def error(code, text):
        raise RuntimeError(text)

    monkeypatch.setattr(argproc.clientserver, "Com_Error", error)
    with pytest.raises(RuntimeError, match="MAX_NUM_ARGVS"):
        argproc.CommandLine().load(["x"] * 51)
