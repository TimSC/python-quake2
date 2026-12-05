# Drive the OGG music subsystem (client/sound/ogg.py, OpenAL stream source backend):
# track listing, play/pause/stop, save/recover state, volume and shutdown.
# Tracks 02 and 03 come from $Q2DATA/music/. Any that are missing are copied in
# from the repo's music/ (named by CD track, see music/README.md) and removed
# afterwards; music that was already there is left alone.
import atexit
import os
import shutil
import sys
import time

import soundfile

os.environ.setdefault("Q2PORT_NOMOUSE", "1")  # no mouse capture (tests)
sys.argv = ["main.py"] + sys.argv[1:]
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

Q2DATA = os.environ.get("Q2DATA", "/home/tim/dev/quake2data/Data")
MUSICDIR = os.path.join(Q2DATA, "music")
SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "music")

created_dir = not os.path.isdir(MUSICDIR)
staged = [] # files this test copied in, the only ones it removes
os.makedirs(MUSICDIR, exist_ok=True)

# a 1s mono ogg sample to exercise the S_LoadVorbis (.wav -> .ogg) fallback
SOUNDDIR = os.path.join(Q2DATA, "baseq2", "sound", "misc")
OGGSAMPLE = os.path.join(SOUNDDIR, "oggtest.ogg")
os.makedirs(SOUNDDIR, exist_ok=True)

def cleanup():
	for f in staged:
		if os.path.exists(f):
			os.remove(f)
	if created_dir and not os.listdir(MUSICDIR):
		os.rmdir(MUSICDIR)
	if os.path.exists(OGGSAMPLE):
		os.remove(OGGSAMPLE)

atexit.register(cleanup)
for name in ["02.ogg", "03.ogg"]:
	dst = os.path.join(MUSICDIR, name)
	if not os.path.exists(dst):
		shutil.copy(os.path.join(SRC, name), dst)
		staged.append(dst)
with soundfile.SoundFile(os.path.join(MUSICDIR, "02.ogg")) as source:
	samples = source.read(source.samplerate, dtype='float32', always_2d=True)
	soundfile.write(OGGSAMPLE, samples.mean(axis=1), source.samplerate, format='OGG', subtype='VORBIS')
print("ogg: music staged in", MUSICDIR)

from openal_py import SourceState

from quake2.platform import system
from quake2.client import main
from quake2.client.renderer.gl1 import sdl  # the gl1 frame swap (gl1_sdl.end_frame)
from quake2.client.sound import music
from quake2.client.sound import sound as sound_c
from quake2.client.sound.music import MusicStatus
from quake2.client.sound.sfx import Sfx
from quake2.engine.engine import engine

st = {"t0": None, "step": 0}

oe = sdl.end_frame
def EF(r):
	if main.cls.state.name == "ACTIVE":
		if st["t0"] is None:
			st["t0"] = time.time()
		t = time.time() - st["t0"]
		step = st["step"]
		if step == 0 and t > 2:
			if not music.player.started:
				music.player.init()
				music.player.init_track_list()
			assert music.player.maxfileindex >= 3, f"track list empty: {music.player.maxfileindex}"
			print("ogg: listed tracks up to", music.player.maxfileindex)
			# S_LoadVorbis: the .wav is missing, the .ogg is picked up
			assert sound_c.system.started, "OpenAL not started"
			s = Sfx()
			s.name = "misc/oggtest.wav"
			sc = sound_c.system.load_sound(s)
			assert sc is not None and sc.sound and not sc.sound.closed, "ogg sample not loaded"
			print("ogg: sample loaded into OpenAL buffer", sc.sound, "length", sc.length, "ms")
			music.player.play_track("2", True, True)
			assert music.player.status == MusicStatus.PLAY
			st["step"] = 1
			st["t0"] = time.time()
		elif step == 1 and t > 1:
			assert music.player.numsamples > 0, f"no samples read, pos {music.player.numsamples}"
			state = sound_c.system.backend.stream_source.state
			assert state == SourceState.PLAYING, f"stream source not playing: {state:#x}"
			print("ogg: playing track 2 at", music.player.numsamples, "samples,", sound_c.system.backend.active_buffers, "buffers queued")
			music.player.toggle_playback()
			assert music.player.status == MusicStatus.PAUSE
			music.player.toggle_playback()
			assert music.player.status == MusicStatus.PLAY
			engine.cvars.set_value("ogg_volume", 0.5)
			music.player.read() # the volume goes with the next samples (S_RawSamples)
			gain = sound_c.system.backend.stream_source.gain
			assert abs(gain - 0.5) < 0.01, f"volume {gain}"
			print("ogg: pause/resume ok, volume ok")
			music.player.save_state()
			assert music.player.saved
			music.player.stop()
			assert music.player.status == MusicStatus.STOP
			music.player.recover_state()
			assert music.player.status == MusicStatus.PLAY
			print("ogg: save/recover ok")
			st["step"] = 2
			st["t0"] = time.time()
		elif step == 2 and t > 1:
			st["old_backend"] = sound_c.system.backend
			engine.commands.add_text("snd_restart\n")
			st["step"] = 3
			st["t0"] = time.time()
		elif step == 3 and t > 2:
			assert sound_c.system.backend is not st["old_backend"]
			assert st["old_backend"].context.closed
			assert st["old_backend"].device.closed
			assert sound_c.system.backend.stream_source.state == SourceState.PLAYING
			assert sound_c.system.backend.underwater_filter is not None
			print("ogg: snd_restart recovered playback and effects")
			music.player.play_track("3", False, True)
			assert music.player.curfile == 3
			music.player.shutdown()
			assert music.player.status == MusicStatus.STOP and not music.player.started
			print("ogg: done")
			sys.stdout.flush()
			raise SystemExit(0) # system.main shuts down playback before exiting
	return oe(r)
sdl.end_frame = EF
system.main()
