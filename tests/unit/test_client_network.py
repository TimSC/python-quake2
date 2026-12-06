"""The client's connectionless commands and the packet command's text."""

# imported the way the game imports the client (through the platform layer)
import quake2.platform.system  # noqa: F401
from tests.unit.shared_engine import engine
from quake2.client import main, network


def test_packet_text_turns_backslash_n_into_newlines():
    assert network.packet_text("status\\nmore") == b"\xff\xff\xff\xffstatus\nmore"
    assert network.packet_text("a\\\\nb") == b"\xff\xff\xff\xffa\\\nb"
    assert network.packet_text("café") == b"\xff\xff\xff\xffcaf\xe9"  # latin-1


def test_every_connectionless_command_has_a_handler():
    assert set(network.Connection(engine.client).connectionless) == {
        "client_connect", "info", "cmd", "print", "ping", "challenge", "echo"}
