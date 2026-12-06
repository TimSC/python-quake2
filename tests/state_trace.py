# Report client state changes and the server message types parsed, for a local game.
import os, sys, collections
os.environ.setdefault("Q2PORT_NOMOUSE", "1")  # no mouse capture (tests)
sys.argv = ["main.py"] + sys.argv[1:]
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from quake2.platform import system
from quake2.client import main, parse
from quake2.server import entities, send
from quake2.client import main
from quake2.engine.messages import SizeBuffer
from quake2.engine.engine import Engine

engine = Engine()
seen = {"state": None, "n": 0}
msgs = collections.Counter()
calls = collections.Counter()
orig_frame = engine.client.run_frame
def CL_Frame(*args):
	orig_frame(*args)
	seen["n"] += 1
	st = (engine.client.persistent.state, engine.client.persistent.key_dest, engine.client.level.refresh_prepped, engine.client.persistent.disable_screen)
	if st != seen["state"]:
		print("state_trace: frame %d state %s key_dest %s refresh_prepped %s disable_screen %s" % (seen["n"], st[0].name, st[1].name, st[2], st[3]))
		seen["state"] = st
	import time
	if "t0" not in seen: seen["t0"] = time.time(); seen["next"] = 10
	if time.time() - seen["t0"] > seen["next"]:
		seen["next"] += 10
		print("state_trace: %ds frame %d calls %s" % (seen["next"]-10, seen["n"], dict(calls)))
	if time.time() - seen["t0"] > 40:
		sys.stdout.flush(); os._exit(0)
engine.client.run_frame = CL_Frame
orig_rb = SizeBuffer.read_byte
for name in ("parse_frame",):
	o = getattr(parse.ServerMessageParser, name)
	def w(*a, _o=o, _n=name):
		calls[_n] += 1; return _o(*a)
	setattr(parse.ServerMessageParser, name, w)
for name in ("write_frame_to_client", "build_client_frame", "_send_client_datagram"):
	mod = entities.ClientFrames if hasattr(entities.ClientFrames, name) else send.Sender
	o = getattr(mod, name)
	def w(*a, _o=o, _n=name):
		calls[_n] += 1; return _o(*a)
	setattr(mod, name, w)
system.main(engine)
