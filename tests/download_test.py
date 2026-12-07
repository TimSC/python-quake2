# Downloads a level over the game connection (UDP): a dedicated server runs a map the client
# doesn't have, from a game directory built here (a box room from the unit test builders,
# and a generated sound), and the client connects, downloads them, and enters the level.
# A sound the server doesn't have either is asked for twice and then skipped.
# usage: download_test.py <game args...>   (the game data's -datadir or +set basedir)
import os, shutil, socket, subprocess, sys, tempfile, time
os.environ.setdefault("Q2PORT_NOMOUSE", "1")  # no mouse capture (tests)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from q2data import bsp, wav
from tests.q2data import builders

# The runner (run_all) sets Q2_DLTEST_CFGDIR, so it owns the download test's
# config dir; the test keeps it to itself (~/.yq2py-dltest), apart from the
# other tests'. The dedicated server gets its own, so the two never share a
# config.cfg.
dltest_cfgdir = os.environ.get("Q2_DLTEST_CFGDIR", ".yq2py-dltest")
server_cfgdir = dltest_cfgdir + "-server"

args = sys.argv[1:]
datadir = None
for flag in ("-datadir", "basedir"):
	if flag in args:
		datadir = args[args.index(flag) + 1]
if not datadir or not os.path.isdir(os.path.join(datadir, "baseq2")):
	print("download: no game data"); sys.exit(1)

work = tempfile.mkdtemp(prefix="q2dl")
server_data = os.path.join(work, "server")
game = os.path.join(server_data, "dltest")
os.makedirs(os.path.join(game, "maps"))
os.makedirs(os.path.join(game, "sound", "dltest"))
# the server's data: the real baseq2 (linked, not copied), and the test's game directory
os.symlink(os.path.join(os.path.abspath(datadir), "baseq2"), os.path.join(server_data, "baseq2"))
entities = ('{\n"classname" "worldspawn"\n"message" "download test"\n}\n'
	'{\n"classname" "info_player_start"\n"origin" "0 0 -100"\n"angle" "90"\n}\n'
	'{\n"classname" "target_speaker"\n"origin" "0 0 0"\n"noise" "dltest/beep.wav"\n"spawnflags" "1"\n}\n'
	'{\n"classname" "target_speaker"\n"origin" "0 0 0"\n"noise" "dltest/missing.wav"\n"spawnflags" "1"\n}\n')
map_bytes = bsp.write_bsp(builders.box_room(entities=entities))
open(os.path.join(game, "maps", "dlbox.bsp"), "wb").write(map_bytes)
sound_bytes = wav.write_wav(bytes(range(256)) * 40, 11025, 1, 1)
open(os.path.join(game, "sound", "dltest", "beep.wav"), "wb").write(sound_bytes)

with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
	s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
server = subprocess.Popen([sys.executable, "-u", os.path.join(ROOT, "main.py"), "-datadir", server_data,
	"-cfgdir", server_cfgdir, "+set", "dedicated", "1", "+set", "port", str(port),
	"+set", "game", "dltest", "+set", "allow_download", "1", "+set", "allow_download_maps", "1",
	"+set", "allow_download_sounds", "1", "+map", "dlbox"],
	stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=ROOT)
client_home = os.path.join(os.path.expanduser("~"), dltest_cfgdir)
shutil.rmtree(os.path.join(client_home, "dltest"), ignore_errors=True)

def finish(ok, message):
	print("download: %s (%s)" % ("passed" if ok else "FAILED", message))
	server.kill()
	out = server.communicate()[0].decode("latin-1")
	if not ok:
		print("--- server ---\n" + out[-3000:])
	shutil.rmtree(work, ignore_errors=True)
	sys.stdout.flush(); os._exit(0)

sys.argv = ["main.py"] + args + ["-cfgdir", dltest_cfgdir, "+set", "s_initsound", "0", "+set", "vid_pauseonfocuslost", "1",
	"+connect", "127.0.0.1:%d" % port]
from quake2.platform import system
from quake2.client import main
from _framehook import on_frame
from quake2.engine.engine import Engine

engine = Engine()
t0 = time.time()
def EF(r):
	gamedir = os.path.join(client_home, "dltest")
	if engine.client.persistent.state.name == "ACTIVE" and engine.client.level.configstrings[33] == "maps/dlbox.bsp":
		got_map = open(os.path.join(gamedir, "maps", "dlbox.bsp"), "rb").read() == map_bytes
		got_sound = open(os.path.join(gamedir, "sound", "dltest", "beep.wav"), "rb").read() == sound_bytes
		no_missing = not os.path.exists(os.path.join(gamedir, "sound", "dltest", "missing.wav"))
		finish(got_map and got_sound and no_missing,
			"in the level; map %s, sound %s, missing skipped %s" % (got_map, got_sound, no_missing))
	if time.time() - t0 > 60:
		finish(False, "not in the level after 60 s, state %s" % engine.client.persistent.state.name)
on_frame(EF)
time.sleep(4)  # the server's start
system.main(engine)
