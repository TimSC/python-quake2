# Restart the video system while standing still, then screenshot and count world polygons drawn.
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
pass
from quake2.engine.engine import Engine
from quake2.client import main

engine = Engine()
t0 = [None]; st = {"restart": False, "shot": False}
oe = sdl.Window.end_frame
def EF(r):
	if engine.client.persistent.state.name == "ACTIVE":
		if t0[0] is None: t0[0] = time.time()
		t = time.time() - t0[0]
		if t > 2 and not st["restart"]:
			engine.commands.add_text("vid_restart\n"); st["restart"] = True; t0[0] = time.time(); t = 0
			print("vr: vid_restart issued")
		elif st["restart"] and int(t) in (3, 6, 9, 12) and st.get("last") != int(t):
			st["last"] = int(t)
			vp = GL.glGetIntegerv(GL.GL_VIEWPORT); w, h = int(vp[2]), int(vp[3])
			GL.glReadBuffer(GL.GL_BACK)
			r.buffer.apply() # draw the batched 2D first (end_frame does it before the swap)
			Image.frombytes("RGB", (w, h), GL.glReadPixels(0, 0, w, h, GL.GL_RGB, GL.GL_UNSIGNED_BYTE)).transpose(Image.FLIP_TOP_BOTTOM).save(os.environ.get("SHOT", "/tmp/q2tests/vr_t%d.png") % int(t))
			from quake2.client import screen
			from quake2.client import console
			print("vr: t=%d polys %d viewcluster %s old %s key_dest %s con.current %.0f vid %dx%d refdef %dx%d" % (t, r.view.brush_polys, r.view.cluster, r.view.old_cluster, engine.client.persistent.key_dest.name, engine.client.screen.con_current, r.vid.width, r.vid.height, engine.client.level.refdef.width, engine.client.level.refdef.height))
			if int(t) == 12: sys.stdout.flush(); os._exit(0)
	return oe(r)
sdl.Window.end_frame = EF
system.main(engine)
