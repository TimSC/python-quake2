#!/usr/bin/env python3
"""Headless-ish smoke tests for the port.

Each game test runs the real game for a short time and checks its log for
Python tracebacks, engine errors and an expected line. The game data is read
from ``Q2DATA`` (never copied into the repo).

    tests/run_all.py [name ...]        (from the repo root)

``RENDERER`` (default gl1) is the renderer every test runs. The frame hook is
common, but vid_restart reads gl1/gl3 state and particle_test needs gl3, so
those are skipped when it is another. The C collision/pmove comparison is
separate: ``tests/harness/run.sh``.

Environment:

``Q2DATA``    the game data directory (default ``~/dev/quake2data/Data``).
              Without it the game tests are skipped; the unit tests run anyway.
``PY``        the interpreter to run the tests with (default ``venv/bin/python``).
``RENDERER``  ``gl1`` (default), ``gl3`` or ``vkpt``.
``RTX_MEDIA`` the RTX media pack (e.g. ``.../q2rtx_media.pkz``), passed as
              ``+set rtx_media``. The engine accepts ``+set`` for a cvar no
              renderer has registered, so this is harmless under gl1 and gl3.
``VSYNC``     ``r_vsync`` (default ``0``). With vsync on, a blanked monitor
              lets the driver swap about once a second, and the cinematic
              (which shows one frame per client frame when it falls behind)
              then outlasts cin_play's timeout.
``AUDIO``     ``1`` to run the ogg_music (audio) test; it needs a sound device.
``OUT``       where logs and screenshots go (default ``/tmp/q2tests``).
"""
import glob
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
Q2DATA = os.environ.get("Q2DATA", os.path.expanduser("~/dev/quake2data/Data"))
PY = os.environ.get("PY", "venv/bin/python")
OUT = os.environ.get("OUT", "/tmp/q2tests")
os.makedirs(OUT, exist_ok=True)
os.environ["OUT"] = OUT
os.environ["SHOT"] = os.environ.get("SHOT", os.path.join(OUT, "vr_t%d.png"))
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
os.environ["Q2PORT_NOMOUSE"] = "1"  # no mouse capture while the tests run
os.environ["Q2PORT_NOFOCUS"] = "1"  # the game windows don't take the focus
# The download test keeps its own config dirs (the client and the server must
# not share one), derived from the suite's.
os.environ["Q2_DLTEST_CFGDIR"] = ".yq2py-tests-dltest"

RENDERER = os.environ.get("RENDERER", "gl1")
RTX_MEDIA = os.environ.get("RTX_MEDIA", "")
VSYNC = os.environ.get("VSYNC", "0")
AUDIO = os.environ.get("AUDIO", "0")

NOPAUSE = "+set vid_pauseonfocuslost 1"  # nor pause when it goes elsewhere
NOVSYNC = "+set r_vsync " + VSYNC
NOSOUND = "+set s_initsound 0"  # don't open the audio device while the tests run

# own config dir (~/.yq2py-tests), so the runs neither read nor overwrite the
# player's config and saves
CFG = ["-cfgdir", ".yq2py-tests", "+set", "vid_renderer", RENDERER,
	   NOPAUSE, NOVSYNC]
if RTX_MEDIA:
	# engine-wide: the Vulkan renderer reads rtx_media through cvar_get, and
	# the engine creates a cvar for a +set no renderer knows yet
	CFG += ["+set", "rtx_media", RTX_MEDIA]

# gl3's particles: fire the blaster, and the particles must be drawn
NOEXT = ["+set", "gl_ext_multitexture", "0", "+set", "gl_ext_pointparameters",
		 "0", "+set", "gl_ext_palettedtexture", "0", "+set",
		 "gl_ext_swapinterval", "0", "+set", "gl_ext_compiled_vertex_array",
		 "0"]

fail = 0
ONLY = sys.argv[1:]
# the renderers the current run_for gates on; None means every renderer
RENDER_GATE: list[str] | None = None


def run(name: str, timeout: int, want: str, *args: str) -> None:
	global fail
	if ONLY and name not in ONLY:
		return
	if RENDER_GATE is not None and RENDERER not in RENDER_GATE:
		print(f"skip {name}  (needs RENDERER={','.join(RENDER_GATE)})")
		return
	if not os.path.isdir(os.path.join(Q2DATA, "baseq2")):
		print(f"skip {name}  (no game data in {Q2DATA})")
		return
	log = os.path.join(OUT, name + ".log")
	argv = ["timeout", "-k", "10", str(timeout), PY, "-u",
			os.path.join("tests", name + ".py"), *args]
	with open(log, "w") as out:
		subprocess.run(argv, cwd=ROOT, stdout=out, stderr=subprocess.STDOUT)
	text = open(log, errors="replace").read()
	if "Traceback" in text or "Error:" in text or not re.search(want, text):
		print(f"FAIL {name}  (log: {log})")
		fail = 1
	else:
		print(f"ok   {name}")


def run_for(renderers: str, name: str, timeout: int, want: str,
			*args: str) -> None:
	"""Run one test only under the listed renderers (comma separated)."""
	global RENDER_GATE
	RENDER_GATE = renderers.split(",")
	run(name, timeout, want, *args)
	RENDER_GATE = None


def selected(name: str) -> bool:
	return not ONLY or name in ONLY


if selected("static"):
	if subprocess.run([PY, "tests/check_static.py"], cwd=ROOT,
					  stdout=open(os.path.join(OUT, "static.log"), "w"),
					  stderr=subprocess.STDOUT).returncode:
		print(f"FAIL static  (log: {OUT}/static.log)")
		fail = 1
	else:
		print("ok   static")
	# module-level undefined names too (pyflakes, if installed in the venv)
	if subprocess.run([PY, "-m", "pyflakes", "--version"],
					  stdout=subprocess.DEVNULL).returncode == 0:
		out = subprocess.run([PY, "-m", "pyflakes", "quake2", "tests"],
							 cwd=ROOT, capture_output=True, text=True)
		bad = [line for line in out.stdout.splitlines()
			   if "undefined name" in line]
		with open(os.path.join(OUT, "pyflakes.log"), "w") as f:
			f.write("\n".join(bad))
		if bad:
			print(f"FAIL pyflakes  (log: {OUT}/pyflakes.log)")
			fail = 1
		else:
			print("ok   pyflakes")

if selected("unit"):
	ok = True
	for u in glob.glob(os.path.join(ROOT, "tests", "unit_*.py")):
		log = os.path.join(OUT, os.path.basename(u)[:-3] + ".log")
		with open(log, "w") as out:
			rc = subprocess.run([PY, u], cwd=ROOT, stdout=out,
								stderr=subprocess.STDOUT).returncode
		if rc:
			print(f"FAIL {os.path.basename(u)}  (log: {log})")
			ok = False
	if os.path.isdir(os.path.join(ROOT, "tests", "unit")) or \
			os.path.isdir(os.path.join(ROOT, "tests", "q2data")):
		# tests/unit and tests/q2data
		with open(os.path.join(OUT, "pytest.log"), "w") as out:
			rc = subprocess.run([PY, "-m", "pytest", "-q"], cwd=ROOT,
								stdout=out, stderr=subprocess.STDOUT).returncode
		# exit code 5: no tests collected yet
		if rc not in (0, 5):
			print(f"FAIL pytest  (log: {OUT}/pytest.log)")
			ok = False
	if ok:
		print("ok   unit")

BASE = ["+set", "basedir", Q2DATA]
run("state_trace", 90, "40s|30s frame", *BASE, *CFG, NOSOUND, "+map", "base1")
run("monster_all", 240, r"mon: finished calls .* errors 0", *BASE, *CFG,
	NOSOUND, "+skill", "2", "+set", "g_select_empty", "1", "+map", "base1")
# walk into base1's func_wall *9 ledge (the old fall-through-the-floor bug)
run("walk_test", 90, "walk: passed", "-427.6", "108.4", "-23.9", "-50", "200",
	"4", *BASE, *CFG, NOSOUND, "+map", "base1")
run("fire_test", 90, "fire: done", *BASE, *CFG, NOSOUND, "+map", "base1")
run("cin_play", 60, "cin: finished", *BASE, *CFG, NOSOUND, "+map", "idlog.cin")
# ogg_music drives the audio subsystem, so it keeps sound on
if AUDIO == "1":
	run("ogg_music", 90, "ogg: done", *BASE, *CFG, "+map", "base1")
# the menu test is renderer-agnostic (game state, best-effort shots);
# vid_restart reads gl1/gl3 brush state, so it is skipped under vkpt
run("menu_settings_test", 120, "ms: after renderer restart", *BASE, *CFG,
	NOSOUND, "+map", "base1")
run_for("gl1,gl3", "vidrestart_shot", 60, r"vr: t=12 polys [1-9]", *BASE,
	*CFG, NOSOUND, "+map", "base1")
run_for("gl3", "particle_test", 90, "particle: passed", *BASE, *CFG, NOSOUND,
	"+map", "base1")
run("dedicated", 60, r"dedicated: .* state GAME, map base1", *BASE, *CFG,
	NOSOUND, "+set", "dedicated", "1", "+map", "base1")
run("save_load", 120, "save_load: level contents restored", *BASE, *CFG,
	NOSOUND, "+map", "base1")
# a dedicated server with a map and a sound the client doesn't have:
# downloaded over UDP. No CFG: the test runs its own client and server with
# their own config dirs (Q2_DLTEST_CFGDIR above).
run("download_test", 120, "download: passed", *BASE)
# the map run again with every GL extension off
if selected("noext"):
	if not os.path.isdir(os.path.join(Q2DATA, "baseq2")):
		print("skip noext  (no game data in " + Q2DATA + ")")
	else:
		log = os.path.join(OUT, "noext.log")
		argv = ["timeout", "-k", "10", "90", PY, "-u", "tests/state_trace.py",
				*BASE, *CFG, NOSOUND, *NOEXT, "+map", "base1"]
		with open(log, "w") as out:
			subprocess.run(argv, cwd=ROOT, stdout=out, stderr=subprocess.STDOUT)
		text = open(log, errors="replace").read()
		if "Traceback" in text or "Error:" in text or \
				not re.search("30s frame", text):
			print(f"FAIL noext  (log: {log})")
			fail = 1
		else:
			print("ok   noext")

sys.exit(1 if fail else 0)