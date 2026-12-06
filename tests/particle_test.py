"""
Fire the blaster and check that GL3 particles reach the framebuffer.

Usage: python tests/particle_test.py -datadir /path/to/Data -cfgdir /tmp/q2particles
       +set vid_renderer gl3 +set s_initsound 0 +map base1
"""
from __future__ import annotations

import os
import sys
import time

os.environ.setdefault("Q2PORT_NOMOUSE", "1")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.argv = ["main.py"] + sys.argv[1:]

from quake2.platform import system
import OpenGL.GL as GL
from quake2.shared.movement import BUTTON_ATTACK
from quake2.client import main
from quake2.client.renderer.gl3 import entities
from quake2.game.player import client as p_client
from quake2.engine.engine import Engine

engine = Engine()

t0 = None
particle_frames = 0
visible_frames = 0
draw_particles = entities.EntityDrawing.draw_particles
client_think = p_client.client_think


def DrawParticles(r):

	global particle_frames, visible_frames

	if not r.view.refdef.num_particles:
		return draw_particles(r)

	query = int(GL.glGenQueries(1)[0])
	GL.glBeginQuery(GL.GL_SAMPLES_PASSED, query)
	draw_particles(r)
	GL.glEndQuery(GL.GL_SAMPLES_PASSED)
	samples = int(GL.glGetQueryObjectuiv(query, GL.GL_QUERY_RESULT))
	GL.glDeleteQueries(1, [query])
	particle_frames += 1
	if samples > 0:
		visible_frames += 1


def ClientThink(game, ent, ucmd):

	global t0

	if engine.client.persistent.state.name == "ACTIVE":

		if t0 is None:
			t0 = time.monotonic()
		elapsed = time.monotonic() - t0
		if 1 < elapsed < 4:
			ucmd.buttons |= BUTTON_ATTACK
		if elapsed > 6:

			passed = particle_frames > 0 and visible_frames > 0
			print("particle: {} ({} submitted frames, {} visible frames)".format(
				"passed" if passed else "FAILED", particle_frames, visible_frames), flush=True)
			os._exit(0 if passed else 1)

	client_think(game, ent, ucmd)


entities.EntityDrawing.draw_particles = DrawParticles
p_client.client_think = ClientThink
system.main(engine)
