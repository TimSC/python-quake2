# Hold the attack button and trace every blaster bolt: spawn, touch/free, server frames sent, client receipt.
import os, sys, time
os.environ.setdefault("Q2PORT_NOMOUSE", "1")  # no mouse capture (tests)
sys.argv = ["main.py"] + sys.argv[1:]
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from quake2.platform import system
from quake2.client import main
pass
from quake2.game import main as g_main, utils
from quake2.game import shots
from quake2.game.player import client as p_client
from quake2.client import main
from quake2.client import state

st = {"t0": None, "bolts": {}, "seq": 0, "fired": 0}
def T(): return time.time() - st["t0"] if st["t0"] else 0

pass
from quake2.shared.movement import BUTTON_ATTACK
from quake2.server import entities
from quake2.server import context
from quake2.server import main as server_main
from quake2.engine.engine import Engine

engine = Engine()
o_tr = g_main.game.gi
_trace_log = []
def wrap_trace():
	o = g_main.game.gi.trace
	def tr(start, mins, maxs, end, passent, mask):
		r = o(start, mins, maxs, end, passent, mask)
		if passent is not None and passent.classname == "bolt" and r.fraction < 1.0:
			print("fire: %.2f bolt trace hit fraction %.3f startsolid %s ent %s (edict %s inuse %s) plane %s" % (T(), r.fraction, r.startsolid, r.ent.classname if r.ent else None, g_main.game.edicts.index(r.ent) if r.ent in g_main.game.edicts else "?", r.ent.inuse if r.ent else None, r.plane.normal))
		return r
	g_main.game.gi.trace = tr
o_fb = shots.fire_blaster
def fire_blaster(game, self, start, dir, damage, speed, effect, hyper):
	n_before = g_main.game.exports.num_edicts
	o_fb(game, self, start, dir, damage, speed, effect, hyper)
	st["fired"] += 1
	# find the bolt just spawned
	for i in range(1, g_main.game.exports.num_edicts):
		e = g_main.game.edicts[i]
		if e.inuse and e.classname == "bolt" and id(e) not in [b["id"] for b in st["bolts"].values() if b["alive"]]:
			st["seq"] += 1
			st["bolts"][st["seq"]] = {"id": id(e), "num": i, "alive": True, "t": T(), "sent": 0, "recv": 0,
                             "end": None}
			print("fire: %.2f bolt %d spawned edict %d origin %s" % (T(), st["seq"], i,
                                                            [round(float(x)) for x in e.s.origin]))
			break
	else:
		print("fire: %.2f fire_blaster called but no live bolt found (freed immediately?)" % T())
shots.fire_blaster = fire_blaster

o_free = utils.free_edict
def free_edict(game, ed):
	for k, b in st["bolts"].items():
		if b["alive"] and b["id"] == id(ed):
			b["alive"] = False; b["end"] = T()
			print("fire: %.2f bolt %d freed after %.2fs sent-in-frames %d received %d" % (T(), k,
                                                                                 b["end"] - b["t"], b["sent"], b["recv"]))
	return o_free(game, ed)
utils.free_edict = free_edict

o_think = p_client.client_think
def ClientThink(game, ent, ucmd):
	if engine.client.persistent.state.name == "ACTIVE":
		if st["t0"] is None: st["t0"] = time.time(); wrap_trace()
		if T() > 1 and T() < 5:
			ucmd.buttons |= BUTTON_ATTACK
	o_think(game, ent, ucmd)
	if st["t0"] and T() > 8:
		print("fire: done fired %d bolts tracked %d" % (st["fired"], len(st["bolts"])))
		sys.stdout.flush(); os._exit(0)
p_client.client_think = ClientThink

o_build = entities.ClientFrames.build_client_frame
def SV_BuildClientFrame(self, cl):
	o_build(self, cl)
	frame = cl.frames[engine.server.level.framenum & 15]
	nums = set()
	for i in range(frame.num_entities):
		s = engine.server.persistent.client_entities[(frame.first_entity + i) % engine.server.persistent.num_client_entities]
		nums.add(s.number)
	for b in st["bolts"].values():
		if b["alive"] and b["num"] in nums: b["sent"] += 1
entities.ClientFrames.build_client_frame = SV_BuildClientFrame

o_cf = engine.client.run_frame
def CL_Frame(*args):
	o_cf(*args)
	if engine.client.persistent.state.name != "ACTIVE": return
	fr = engine.client.level.frame
	nums = set()
	for i in range(fr.num_entities):
		s = engine.client.parse_entities[(fr.parse_entities + i) & (state.MAX_PARSE_ENTITIES - 1)]
		nums.add(s.number)
	for b in st["bolts"].values():
		if b["alive"] and b["num"] in nums: b["recv"] += 1
engine.client.run_frame = CL_Frame
system.main(engine)
