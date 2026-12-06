# Run a dedicated server on base1 for a few seconds of server frames and report.
import os, sys, time
os.environ.setdefault("Q2PORT_NOMOUSE", "1")  # no mouse capture (tests)
sys.argv = ["main.py"] + sys.argv[1:]
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from quake2.platform import system
from quake2.server import main
from quake2.server import context
st = {"n": 0, "t0": None}
o = main.server.run_frame
def run_frame(usec):
	o(usec)
	st["n"] += 1
	if st["t0"] is None: st["t0"] = time.time()
	if time.time() - st["t0"] > 8:
		print("dedicated: %d calls, server framenum %d, state %s, map %s" % (st["n"], main.server.level.framenum, main.server.level.state.name, main.server.level.name))
		sys.stdout.flush(); os._exit(0)
main.server.run_frame = run_frame
system.main()
