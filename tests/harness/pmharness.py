# Python counterpart of pmharness.c: same stdin format and output, using qcommon/pmove.py and cmodel.py.
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import numpy as np

pass
from quake2.engine import collision, printing
from quake2.shared import vectors
from quake2.shared.contents import MASK_PLAYERSOLID
from quake2.shared.movement import Pmove, UserCmd
from quake2.engine.engine import Engine

engine = Engine()
printing.install(engine.output)


def FS_LoadFile(path):
	d = open(os.environ["BSP"], "rb").read()
	return len(d), d
engine.filesystem.load_file = FS_LoadFile
engine.collision.load_map("maps/x.bsp", False)

WORLD, MODEL = object(), object()
models = []
origin0 = np.zeros((3,), dtype=np.float32)

def H_Trace(start, mins, maxs, end):
	tr = engine.collision.box_trace(start, end, mins, maxs, 0, MASK_PLAYERSOLID)
	tr.ent = WORLD
	if tr.fraction == 0:
		return tr
	for m in models:
		if tr.allsolid:
			return tr
		t = engine.collision.transformed_box_trace(start, end, mins, maxs, engine.collision.inline_model("*%d" % m).headnode, MASK_PLAYERSOLID, origin0, vectors.ORIGIN)
		if t.allsolid or t.startsolid or t.fraction < tr.fraction:
			t.ent = MODEL
			if tr.startsolid:
				tr = t; tr.startsolid = True
			else:
				tr = t
		elif t.startsolid:
			tr.startsolid = True
	return tr

def H_PointContents(p):
	return engine.collision.point_contents(p, 0)

toks = sys.stdin.read().split()
while toks:
	v = [int(x) for x in toks[:24]]; toks = toks[24:]
	nm = v[23]; models[:] = [int(x) for x in toks[:nm]]; toks = toks[nm:]
	pm = Pmove()
	pm.s.pm_type = v[0]
	for i in range(3):
		pm.s.origin[i] = v[1+i]; pm.s.velocity[i] = v[4+i]; pm.s.delta_angles[i] = v[10+i]
	pm.s.pm_flags = v[7]; pm.s.pm_time = v[8]; pm.s.gravity = v[9]
	for f in range(v[22]):
		c = UserCmd()
		c.msec = v[13]; c.buttons = v[14]; c.angles = [v[15], v[16], v[17]]
		c.forwardmove = v[18]; c.sidemove = v[19]; c.upmove = v[20]
		pm.cmd = c
		pm.snapinitial = bool(v[21]) if f == 0 else False
		pm.trace = H_Trace; pm.pointcontents = H_PointContents
		engine.movement.run(pm)
		g = "None" if pm.groundentity is None else ("world" if pm.groundentity is WORLD else "model")
		print("f %d origin %d %d %d velocity %d %d %d flags %d time %d ground %s" % (f, pm.s.origin[0], pm.s.origin[1], pm.s.origin[2],
			pm.s.velocity[0], pm.s.velocity[1], pm.s.velocity[2], pm.s.pm_flags, pm.s.pm_time, g))
