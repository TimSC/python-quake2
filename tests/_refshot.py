# Render one fixed frame (early, static camera, frozen time) for regression diffing.
import os, sys, time
os.environ.setdefault("Q2PORT_NOMOUSE", "1")  # no mouse capture (tests)
sys.argv = ["main.py"] + sys.argv[1:]
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import OpenGL.GL as GL
import numpy as np
from PIL import Image
from quake2.platform import system
from quake2.client.vid import window as game_window_module
from quake2.client.renderer.gl1 import sdl, buffer # the gl1 frame swap (gl1_sdl.end_frame)
from quake2.client import main
from quake2.client.renderer.gl1 import main as gl1_main
from quake2.client.renderer.gl1 import surf
from quake2.engine.engine import Engine

engine = Engine()
frame=[0]; done=[False]; frozen=[None,None]
out=os.environ.get("SHOT","/tmp/refshot.png"); CAP=int(os.environ.get("CAPFRAME","12"))
Q2CONSOLE=os.environ.get("Q2CONSOLE")
if Q2CONSOLE:
    from quake2.client import screen
orv=gl1_main.Gl1Renderer.render_view
def RV(r, fd):
    if done[0]:
        fd.vieworg[:] = frozen[0]; fd.viewangles[:] = frozen[1]
        fd.time = 0.0; fd.blend[:] = (0.0,0.0,0.0,0.0)
    return orv(r, fd)
gl1_main.Gl1Renderer.render_view=RV
oe=sdl.Window.end_frame
def EF(r):
    if engine.client.persistent.state.name=="ACTIVE" and not done[0]:
        frame[0]+=1
        if frame[0]==CAP:
            frozen[0]=np.array(r.view.refdef.vieworg,dtype=np.float32)
            frozen[1]=np.array(r.view.refdef.viewangles,dtype=np.float32)
            r.view.refdef.time=0.0; r.view.refdef.blend[:]=(0,0,0,0)
            if Q2CONSOLE:
                engine.client.screen.conlines=0.75
            vp=GL.glGetIntegerv(GL.GL_VIEWPORT); w,h=int(vp[2]),int(vp[3])
            GL.glReadBuffer(GL.GL_BACK)
            r.buffer.apply() # draw the batched 2D first (end_frame does it before the swap)
            Image.frombytes("RGB",(w,h),GL.glReadPixels(0,0,w,h,GL.GL_RGB,GL.GL_UNSIGNED_BYTE)).transpose(Image.FLIP_TOP_BOTTOM).save(out)
            print("refshot %s -> %s" % (os.path.basename(out), out)); done[0]=True
            if os.environ.get("Q2LMDUMP"):
                base=r.state.lightmap_textures
                for li in range(1,8):
                    GL.glBindTexture(GL.GL_TEXTURE_2D, base+li)
                    buf=GL.glGetTexImage(GL.GL_TEXTURE_2D,0,GL.GL_RGBA,GL.GL_UNSIGNED_BYTE)
                    a=np.frombuffer(buf,dtype=np.uint8).reshape(-1,4)[:,:3].astype(np.int32).mean()
                    print ("Q2LMDUMP lm%d mean=%.1f" % (li, a))
    return oe(r)
sdl.Window.end_frame=EF
system.main(engine)
