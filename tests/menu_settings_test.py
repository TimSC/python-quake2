# Open every menu in the running game and draw it, check that sliders and spin
# controls change their cvars, walk a menu with the keys, and press "apply" in
# the video menu (which restarts the renderer).
import os, sys, time
os.environ.setdefault("Q2PORT_NOMOUSE", "1")  # no mouse capture (tests)
sys.argv = ["main.py"] + sys.argv[1:]
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import OpenGL.GL as GL
from PIL import Image
from quake2.platform import system
from quake2.client.vid import window as game_window_module
from quake2.client.renderer.gl1 import sdl, buffer # the gl1 frame swap (gl1_sdl.end_frame)
from quake2.client import main
from quake2.client import key_numbers
from quake2.client.menu import controls, menu, qmenu, videomenu
from quake2.engine.engine import Engine

engine = Engine()
OUT = os.environ.get("OUT", "/tmp/q2tests")
st = {"t0": None, "step": 0, "menus": None, "frames": 0}

# the menus' console commands
MENUS = ["menu_main", "menu_game", "menu_loadgame", "menu_savegame", "menu_multiplayer",
	"menu_joinserver", "menu_addressbook", "menu_startserver", "menu_dmoptions",
	"menu_playerconfig", "menu_downloadoptions", "menu_options", "menu_keys",
	"menu_multiplayer_keys", "menu_joy", "menu_sticks", "menu_gyro",
	"menu_buttons", "menu_altbuttons", "menu_credits", "menu_mods",
	"menu_quit"]

def shot(r, name):
	vp = GL.glGetIntegerv(GL.GL_VIEWPORT); w, h = int(vp[2]), int(vp[3])
	GL.glReadBuffer(GL.GL_BACK)
	r.buffer.apply() # draw the batched 2D first (end_frame does it before the swap)
	Image.frombytes("RGB", (w, h), GL.glReadPixels(0, 0, w, h, GL.GL_RGB,
                                                GL.GL_UNSIGNED_BYTE)).transpose(Image.FLIP_TOP_BOTTOM).save(os.path.join(OUT, name))

def slide(item, dir_):
	cv = item.cvar if item.type == qmenu.ItemType.SLIDER else None
	before = engine.cvars.value(cv) if cv else item.curvalue
	if item.type == qmenu.ItemType.SLIDER: qmenu.slide_slider(item, dir_, engine.cvars)
	else: qmenu.slide_list(item, dir_)
	return before, (engine.cvars.value(cv) if cv else item.curvalue)

oe = sdl.Window.end_frame
def EF(r):
	if engine.client.persistent.state.name == "ACTIVE":
		if st["t0"] is None: st["t0"] = time.time()
		t = time.time() - st["t0"]
		s = st["step"]
		if s == 0 and t > 1:
			st["menus"] = list(MENUS); st["step"] = 1
		elif s == 1:
			# one menu per frame, so each is drawn before the next opens
			if st["menus"]:
				name = st["menus"].pop(0)
				engine.client.menus.stack.force_menu_off()
				engine.commands.functions[name]()
				top = engine.client.menus.stack.active_menu()
				print("ms: opened %-30s items %d" % (name, len(top.items) if top else -1))
				if name == "menu_options": shot(r, "options.png")
			else:
				engine.client.menus.stack.force_menu_off()
				print("ms: all menus opened")
				st["step"] = 2
		elif s == 2:
			engine.client.menus.options.open()
			print("ms: options volume %s -> %s" % slide(engine.client.menus.options.sfx_volume, 1))
			print("ms: options always run %s -> %s (cl_run %s)" % (*slide(engine.client.menus.options.always_run, 1), engine.cvars.value("cl_run")))
			slide(engine.client.menus.options.always_run, -1)
			# walk the menu with the keys
			m = engine.client.menus.stack.active_menu(); c0 = m.cursor
			engine.client.menus.stack.keydown(key_numbers.K_DOWNARROW); engine.client.menus.stack.keydown(key_numbers.K_DOWNARROW)
			print("ms: options cursor %d -> %d after two down arrows" % (c0, m.cursor))
			engine.client.menus.stack.keydown(key_numbers.K_ESCAPE)
			print("ms: after escape the menu depth is %d" % len(engine.client.menus.stack.layers))
			engine.client.menus.stack.force_menu_off()
			engine.client.menus.video.open()
			print("ms: video fov %s -> %s" % slide(engine.client.menus.video.fov, 1))
			slide(engine.client.menus.video.fov, -1)
			shot(r, "video.png")
			engine.client.menus.video.apply_changes()
			st["step"] = 3; st["t2"] = t
		elif s == 3 and t > st["t2"] + 6:
			print("ms: after renderer restart: r_mode %s, key_dest %s" % (engine.cvars.value("r_mode"),
                                                                 engine.client.persistent.key_dest.name))
			sys.stdout.flush(); os._exit(0)
	return oe(r)
sdl.Window.end_frame = EF
system.main(engine)
