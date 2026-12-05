# Restart the video system while standing still, then screenshot and count world polygons drawn.
import os, sys, time
os.environ.setdefault("Q2PORT_NOMOUSE", "1")  # no mouse capture (tests)
sys.argv = ["main.py"] + sys.argv[1:]
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import OpenGL.GL as GL
from PIL import Image
from backends.unix import system
from client.vid import window as game_window_module
from client.refresh.gl1 import gl1_sdl, gl1_buffer # the gl1 frame swap (gl1_sdl.end_frame)
from client import cl_main
pass
from client.refresh.gl1 import gl1_main as gl_rmain
from common.engine import engine
from client import cl_main
t0 = [None]; st = {"restart": False, "shot": False}
oe = gl1_sdl.end_frame
def EF():
	if cl_main.cls.state.name == "ACTIVE":
		if t0[0] is None: t0[0] = time.time()
		t = time.time() - t0[0]
		if t > 2 and not st["restart"]:
			engine.commands.add_text("vid_restart\n"); st["restart"] = True; t0[0] = time.time(); t = 0
			print("vr: vid_restart issued")
		elif st["restart"] and int(t) in (3, 6, 9, 12) and st.get("last") != int(t):
			st["last"] = int(t)
			vp = GL.glGetIntegerv(GL.GL_VIEWPORT); w, h = int(vp[2]), int(vp[3])
			GL.glReadBuffer(GL.GL_BACK)
			gl1_buffer.buffer.apply() # draw the batched 2D first (end_frame does it before the swap)
			Image.frombytes("RGB", (w, h), GL.glReadPixels(0, 0, w, h, GL.GL_RGB, GL.GL_UNSIGNED_BYTE)).transpose(Image.FLIP_TOP_BOTTOM).save(os.environ.get("SHOT", "/tmp/q2tests/vr_t%d.png") % int(t))
			from client import cl_screen
			from client import cl_console
			print("vr: t=%d polys %d viewcluster %s old %s key_dest %s con.current %.0f vid %dx%d refdef %dx%d" % (t, gl_rmain.view.brush_polys, gl_rmain.view.cluster, gl_rmain.view.old_cluster, cl_main.cls.key_dest.name, cl_screen.screen.con_current, gl_rmain.vid.width, gl_rmain.vid.height, cl_main.cl.refdef.width, cl_main.cl.refdef.height))
			if int(t) == 12: sys.stdout.flush(); os._exit(0)
	return oe()
gl1_sdl.end_frame = EF
system.main()
