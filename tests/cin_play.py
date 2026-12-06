# Play a cinematic in the real client and report decoded frames and decode time.
import os, sys, time
os.environ.setdefault("Q2PORT_NOMOUSE", "1")  # no mouse capture (tests)
sys.argv = ["main.py"] + sys.argv[1:]
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from quake2.platform import system
from quake2.client import cinematic
from quake2.client import main
from quake2.engine.engine import Engine

engine = Engine()
st = {"n": 0, "t": 0.0, "t0": time.time(), "none": 0}
cin = engine.client.cinematic
o = cin._next_frame
def H():
	t = time.perf_counter(); r = o(); st["t"] += time.perf_counter() - t
	if r is None: return r
	st["n"] += 1
	if st["n"] % 20 == 0: print("cin: %d frames decoded, avg %.1f ms, %d bytes/frame" % (st["n"], st["t"] / st["n"] * 1000, r.pixels.size))
	return r
cin._next_frame = H
o2 = cin.finish
def F():
	print("cin: finished after %d frames in %.1f s" % (st["n"], time.time() - st["t0"])); return o2()
cin.finish = F
system.main(engine)
