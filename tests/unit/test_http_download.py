"""Downloads over HTTP: the queue, the file lists' rules, and real transfers from
a local server."""

import functools
import http.server
import os
import threading
import time
from types import SimpleNamespace

import pytest

# imported the way the game imports the client (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.client import main
from quake2.client.curl import download
from quake2.engine.engine import engine


def value(v, string=""):
    return SimpleNamespace(value=v, string=string)


@pytest.fixture
def game(tmp_path, monkeypatch):
    """The downloads, with the client around them stubbed; what they asked for in log."""
    log = []
    gamedir = tmp_path / "game"
    gamedir.mkdir()
    fs = download.filesystem
    monkeypatch.setattr(fs, "gamedir", lambda: str(gamedir))
    monkeypatch.setattr(engine.filesystem, "file_in_gamedir", lambda path: False)
    monkeypatch.setattr(fs, "create_path",
                        lambda path: os.makedirs(os.path.dirname(path), exist_ok=True))
    monkeypatch.setattr(engine.filesystem, "add_pak_from_gamedir", lambda path: log.append(f"pak {path}"))
    monkeypatch.setattr(download.protocol, "file_exists", lambda path: False)
    monkeypatch.setattr(download.download, "check_or_download",
                        lambda path: log.append(f"check {path}"))
    monkeypatch.setattr(download.download, "request_next_download",
                        lambda: log.append("next"))
    monkeypatch.setattr(main.client, "precacher",
                        SimpleNamespace(reset=lambda: log.append("reset")))
    monkeypatch.setattr(download.main, "cls", SimpleNamespace(
        state=download.client_h.ConnectionState.CONNECTED))
    printed = []
    monkeypatch.setattr(download.printing, "printf",
                        lambda fmt, *args: printed.append(fmt % args if args else fmt))
    monkeypatch.setattr(download.qcurl, "initialized", True)
    http = download.HttpDownloads()
    http.cvars = download.HttpCvars(
        verifypeer=value(1), proxy=value(0, ""), filelists=value(1), downloads=value(1),
        max_connections=value(4), show_dw_progress=value(0), bw_limit_rate=value(0),
        bw_limit_tmout=value(0))
    yield SimpleNamespace(http=http, dir=gamedir, log=log, printed=printed)
    http.cleanup(False)


@pytest.fixture
def server(tmp_path):
    """A local HTTP server for tmp_path/www; the paths asked for in requests."""
    root = tmp_path / "www"
    root.mkdir()
    requests = []

    class Handler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):  # noqa: N802 (the base class's name)
            requests.append(self.path)
            if self.path.startswith("/broken"):
                self.send_error(500)
            else:
                super().do_GET()

    httpd = http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), functools.partial(Handler, directory=str(root)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def add(path, data):
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)

    yield SimpleNamespace(url=f"http://127.0.0.1:{httpd.server_address[1]}/", add=add,
                          requests=requests)
    httpd.shutdown()
    httpd.server_close()


def run(http):
    deadline = time.monotonic() + 10
    while http.pending() and time.monotonic() < deadline:
        http.run()
        time.sleep(0.002)
    http.run()


def test_escape_path():
    assert download.escape_path("/baseq2/maps/a b%.bsp") == "/baseq2/maps/a%20b%25.bsp"
    assert download.escape_path("/x/./y/../z") == "/x/y/.z"  # every ./ goes
    assert download.escape_path("/é") == "/%e9"


def test_only_http_servers(game):
    game.http.set_server("file:///etc/")
    assert game.http.server == "" and "isn't http://" in game.printed[0]
    game.http.set_server("HTTPS://example.com/q2/")
    assert game.http.server == "HTTPS://example.com/q2"


def test_queue_asks_for_the_file_lists(game):
    http = game.http
    http.set_server("http://example.com")
    http.quirks.gamedir = "baseq2"
    assert http.queue_file("maps/base1.bsp", True)
    assert http.queue_file("maps/base1.bsp", True)  # once only
    # as the C: the game directory's list has no slash before .filelist
    assert [entry.path for entry in http.queue] == [
        "maps/base1.bsp", "/baseq2.filelist", "/baseq2/maps/base1.filelist"]
    assert http.pending_count == 3 and not http.quirks.filelist
    http.cvars.downloads.value = 0
    assert not http.queue_file("sound/x.wav")


def test_nothing_queued_without_a_server(game):
    assert not game.http.queue_file("maps/base1.bsp") and not game.http.pending()


@pytest.mark.parametrize(("line", "result"), [
    ("maps/have.bsp", "check maps/have.bsp"),
    ("@pics/local.pcx", "queued pics/local.pcx"),
    ("pak5.pak", "queued pak5.pak"),
    ("bad.exe", "Illegal file type 'exe' in filelist"),
    ("../evil.pcx", "Illegal path '../evil.pcx' in filelist"),
    ("sub/pak.pak", "Illegal path 'sub/pak.pak' in filelist"),
    ("plain.pcx", "Illegal path 'plain.pcx' in filelist"),
    ("@pak6.pak", "@ prefix used on a pak file '@pak6.pak' in filelist"),
    ("noext", None),
    ("x" * 70 + ".pcx", None),
])
def test_file_list_lines(game, line, result):
    http = game.http
    http.set_server("http://example.com")
    http.quirks.filelist = False
    http._check_and_queue(line)
    queued = [f"queued {entry.path}" for entry in http.queue]
    said = game.log + queued + [text.removeprefix("HTTP download: ").rstrip("\n")
                                for text in game.printed if "Queued" not in text]
    assert said == ([result] if result else [])


def test_a_pak_already_here_is_not_queued(game):
    (game.dir / "pak5.pak").write_bytes(b"PACK")
    game.http.set_server("http://example.com")
    game.http._check_and_queue("pak5.pak")
    assert game.http.queue == []


def test_downloads_files_and_lists(game, server):
    server.add("baseq2/maps/test.bsp", b"BSP" * 1000)
    server.add("baseq2/maps/test.filelist", b"sound/a.wav\n@pics/b.pcx\nbad.exe")
    server.add("baseq2/pics/b.pcx", b"picture")
    server.add("baseq2/pak1.pak", b"PACK")
    server.add(".filelist", b"pak1.pak\n")
    http = game.http
    http.set_server(server.url)
    http.quirks.gamedir = "baseq2"
    http.queue_file("maps/test.bsp")
    http.queue_file("sound/missing.wav")
    run(http)
    assert (game.dir / "maps/test.bsp").read_bytes() == b"BSP" * 1000
    assert (game.dir / "pics/b.pcx").read_bytes() == b"picture"
    assert (game.dir / "pak1.pak").read_bytes() == b"PACK"
    assert not list(game.dir.rglob("*.tmp"))
    assert "pak pak1.pak" in game.log and "check sound/a.wav" in game.log
    assert game.log[-1] == "next"
    assert "HTTP download: sound/missing.wav - File Not Found\n" in game.printed
    assert http.quirks.error  # the missing file: the precacher tries UDP
    assert sorted(server.requests) == [
        "/.filelist", "/baseq2/maps/test.bsp", "/baseq2/maps/test.filelist",
        "/baseq2/pak1.pak", "/baseq2/pics/b.pcx", "/baseq2/sound/missing.wav"]
    assert http.queue == [] and not http.pending()


def test_a_broken_server_stops_the_downloads(game, server):
    http = game.http
    http.set_server(server.url + "broken")
    http.quirks.filelist = False
    http.cvars.max_connections.value = 1
    http.queue_file("maps/one.bsp")
    http.queue_file("maps/two.bsp")
    run(http)
    assert "HTTP download: maps/one.bsp - Server broken, aborting\n" in game.printed
    assert game.log[:1] == ["reset"]
    assert http.server == "" and http.server_retry == server.url + "broken"
    assert server.requests == ["/broken/maps/one.bsp"]
    assert not [path for path in game.dir.rglob("*") if path.is_file()]
    assert not http.queue_file("maps/three.bsp")


def test_soft_cancel_finishes_the_running_download(game, server):
    server.add("sound/a.wav", b"a")
    server.add("sound/b.wav", b"b")
    http = game.http
    http.set_server(server.url)
    http.quirks.filelist = False
    http.cvars.max_connections.value = 1
    http.queue_file("sound/a.wav")
    http.queue_file("sound/b.wav")
    http.run()  # starts a.wav
    http.cancel(False)
    run(http)
    assert [p.name for p in game.dir.rglob("*.wav")] == ["a.wav"]
    assert http.abort == download.Abort.NONE and http.server == server.url.rstrip("/")
