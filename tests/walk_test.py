# Reproduce the fall-through bug: teleport the player beside base1's func_wall *9 ledge
# and drive scripted movement into it on the server, logging position and overlap.
# usage: walk_test.py <start x y z> <yaw> <forwardmove> <seconds> <game args...>
import os
import sys
import time

os.environ.setdefault("Q2PORT_NOMOUSE", "1")  # no mouse capture (tests)
sx, sy, sz, yaw, fwd, secs = [float(v) for v in sys.argv[1:7]]
sys.argv = ["main.py"] + sys.argv[7:]
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from quake2.client import main
from quake2.platform import system

pass
from quake2.client import main
from quake2.shared.contents import MASK_PLAYERSOLID
from quake2.shared.vectors import angle_to_short, to_short
from quake2.game import main as g_main
from quake2.game.player import client as p_client
from quake2.server import context
from quake2.server import main as server_main
from quake2.engine.engine import Engine

engine = Engine()

st = {"phase": 0, "t0": None, "n": 0, "last": None}
o_think = p_client.client_think
def ClientThink(game, ent, ucmd):
	if engine.client.persistent.state.name == "ACTIVE":
		if st["phase"] == 0:
			# teleport
			for i in range(3):
				ent.s.origin[i] = (sx, sy, sz)[i]
				ent.velocity[i] = 0
				ent.client.ps.pmove.origin[i] = int((sx, sy, sz)[i]*8)
				ent.client.ps.pmove.velocity[i] = 0
			g_main.game.gi.linkentity(ent)
			st["phase"] = 1; st["t0"] = time.time()
		ucmd.forwardmove = int(fwd); ucmd.sidemove = 0; ucmd.upmove = 0
		ucmd.angles[0] = to_short(-int(ent.client.ps.pmove.delta_angles[0]))
		ucmd.angles[1] = to_short(angle_to_short(yaw) - int(ent.client.ps.pmove.delta_angles[1]))
		ucmd.angles[2] = 0
	o_think(game, ent, ucmd)
	if st["phase"] == 1:
		st["n"] += 1
		mins = ent.mins; maxs = ent.maxs
		tr = engine.server.world.trace(ent.s.origin, mins, maxs, ent.s.origin, ent, MASK_PLAYERSOLID)
		ge = ent.groundentity
		row = ([round(float(x), 1) for x in ent.s.origin], ge.classname if ge else None,
         bool(tr.startsolid), tr.ent.classname if tr.startsolid and tr.ent else "")
		if row != st["last"] or st["n"] % 20 == 0:
			print("walk: %.2f n %d org %s vel %s ground %s insolid %s %s" % (time.time()-st["t0"], st["n"],
                                                                    row[0], [round(float(x),1) for x in ent.velocity], row[1], row[2], row[3]))
			st["last"] = row
		if time.time() - st["t0"] > secs or ent.s.origin[2] < -500:
			ok = not row[2] and ent.s.origin[2] > sz - 64
			print("walk: %s (end z %.1f, start z %.1f, in solid %s)" % ("passed" if ok else "FELL",
                                                               ent.s.origin[2], sz, row[2]))
			sys.stdout.flush(); os._exit(0)
p_client.client_think = ClientThink

system.main(engine)
