# Save a game on base1, load it back, and check the level comes back with the player in it,
# the same entities, and the player's health and position.
# Writes the save to the port's own home directory (save/porttest), never to the game data.
import functools, os, sys, time
os.environ.setdefault("Q2PORT_NOMOUSE", "1")  # no mouse capture (tests)
sys.argv = ["main.py"] + sys.argv[1:]
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from quake2.platform import system
from quake2.client import main
from quake2.engine.engine import Engine
from quake2.server import context
from quake2.game import main as g_main
from quake2.server import main as server_main

engine = Engine()

st = {"phase": 0, "t": None, "n": 0}

def snapshot():
	ents = sorted((i, e.classname, e.inuse) for i,
               e in enumerate(g_main.game.edicts[:g_main.game.exports.num_edicts]) if e.inuse)
	player = g_main.game.edicts[1]
	return {"ents": ents, "health": player.health,
         "origin": [round(float(x)) for x in player.s.origin],
         "monsters": (g_main.game.level.total_monsters, g_main.game.level.killed_monsters)}

orig_frame = engine.client.run_frame
def CL_Frame(*args):
	orig_frame(*args)
	st["n"] += 1
	active = engine.client.persistent.state.name == "ACTIVE"
	now = time.time()
	if st["phase"] == 0 and active:
		st["phase"] = 1; st["t"] = now
	elif st["phase"] == 1 and now - st["t"] > 3:
		g_main.game.edicts[1].health = 57	# something the load must bring back
		# take the snapshot as the level is written, so nothing changes in between
		from quake2.game.savegame import savegame
		orig_write = savegame.write_level
		def WriteLevel(game, filename):
			st["before"] = snapshot()
			orig_write(game, filename)
		orig_read = savegame.read_level
		def ReadLevel(game, filename):
			orig_read(game, filename)
			st["loaded"] = snapshot()	# the entities, before the game runs on
		# (GetGameAPI picks these up from the module when the game restarts)
		savegame.write_level = WriteLevel
		savegame.read_level = ReadLevel
		engine.server.game.write_level = functools.partial(WriteLevel, g_main.game)
		engine.server.game.read_level = functools.partial(ReadLevel,
                                                  g_main.game)	# in case the load doesn't restart the game
		print("save_load: saving")
		engine.commands.add_text("save porttest\n")
		st["phase"] = 2; st["t"] = now
	elif st["phase"] == 2 and now - st["t"] > 2:
		print("save_load: loading")
		g_main.game.edicts[1].health = 100
		engine.commands.add_text("load porttest\n")
		st["phase"] = 3; st["t"] = now
	elif st["phase"] == 3 and active and "loaded" in st:
		print("save_load: back in game on %s, server state %s, loadgame %s" % (engine.server.level.name,
                                                                         engine.server.level.state.name, engine.server.level.loadgame))
		after, before = snapshot(), st["before"]
		ok = True
		if after["health"] != before["health"]:
			print("save_load: health %s, saved %s" % (after["health"], before["health"])); ok = False
		if max(abs(a - b) for a, b in zip(after["origin"], before["origin"])) > 2:
			print("save_load: player at %s, saved at %s" % (after["origin"], before["origin"])); ok = False
		if after["monsters"] != before["monsters"]:
			print("save_load: monsters %s, saved %s" % (after["monsters"], before["monsters"])); ok = False
		lost = set(before["ents"]) - set(st["loaded"]["ents"])
		if lost:
			print("save_load: %d entities not restored, e.g. %s" % (len(lost),
                                                           sorted(lost)[:5])); ok = False
		print("save_load: level contents %s" % ("restored" if ok else "NOT restored"))
		sys.stdout.flush(); os._exit(0 if ok else 1)
	if st["t"] is not None and now - st["t"] > 60:
		print("save_load: timed out in phase %d" % st["phase"])
		sys.stdout.flush(); os._exit(1)
engine.client.run_frame = CL_Frame
system.main(engine)
