"""Background music from Ogg Vorbis files (Yamagi's ogg.c).

``MusicPlayer`` finds the music tracks (``music/02.ogg``..., or the GOG and
ReRelease names), plays the CD track a map asks for (or a shuffled one), and
streams the decoded samples to the sound backend as raw samples.
"""

import os
from enum import Enum, IntEnum
from typing import TYPE_CHECKING

import numpy as np

from quake2.client import state as client_state
from quake2.client.sound.sfx import WavInfo
from quake2.client.sound.vorbis import VorbisError, VorbisStream
from quake2.engine import filesystem, printing, protocol
from quake2.shared import rand
from quake2.shared.game_api import CVAR_ARCHIVE, CVAR_LATCH, CVAR_SERVERINFO

if TYPE_CHECKING:
    from quake2.client.main import Client
    from quake2.engine.filesystem import EngineFileSystem

MAX_TRACKS = 128


class MusicStatus(IntEnum):
    PLAY = 0
    PAUSE = 1
    STOP = 2


class GameType(Enum):
    OTHER = 0  # including baseq2
    XATRIX = 1
    ROGUE = 2


# The Reckoning (xatrix) used a mix of baseq2 and rogue tracks: its CD track
# -> the GOG TrackXX.ogg.
XATRIX_TRACKS = {2: 9, 3: 13, 4: 14, 5: 7, 6: 16, 7: 2, 8: 15, 9: 3, 10: 4, 11: 18}


def gog_track(track: int, game: GameType) -> int:
    """The GOG release's TrackXX number for a CD track (0: no track).

    GOG ships music/Track02.ogg to Track21.ogg next to baseq2: 02-11 are the
    baseq2 CD tracks 2-11, 12-21 Ground Zero's (rogue).
    """
    if track <= 1:
        return 0  # 1 is the CD's data track
    if game is GameType.OTHER:
        return track
    if game is GameType.ROGUE:
        return track + 10
    return XATRIX_TRACKS.get(track, track)


class MusicPlayer:
    """The music: the track list, what plays, and the saved state."""

    def __init__(self, client: "Client") -> None:
        self.engine = client.engine
        self.client = client
        self.pausewithgame = None  # cvars
        self.enabled = None
        self.shuffle = None
        self.ignoretrack0 = None
        self.volume = None
        self.curfile = 0           # the track playing (-1: none yet)
        self.numbufs = 0           # OpenAL buffers to keep queued
        self.numsamples = 0        # samples read from the current file
        self.mapcdtrack = 0        # the map's CD track
        self.status = MusicStatus.STOP  # or PLAY, PAUSE
        self.file: VorbisStream | None = None  # the current file's decoder
        self.started = False
        self.muted = False
        self.tracks: list[str | None] = [None] * MAX_TRACKS
        self.maxfileindex = 0
        self.saved = False         # the state kept over a sound restart
        self.saved_curfile = 0
        self.saved_numsamples = 0

    # ------------------------------------------------------------ the tracks

    def init_track_list(self) -> None:
        """Find the music files: $mod/music/02.ogg..., or GOG's TrackXX.ogg,
        or the ReRelease's trackXX.ogg, in the raw search paths."""
        self.tracks = [None] * MAX_TRACKS
        self.maxfileindex = 0
        game = self.engine.cvars.get("game", "", CVAR_LATCH | CVAR_SERVERINFO).string
        base = protocol.BASEDIRNAME
        if game in ("", base):
            music_dirs = [base + "/music/", "music/"]  # baseq2/music/, the GOG music dir
        else:
            music_dirs = [game + "/music/", "music/", base + "/music/"]
        game_type = {"xatrix": GameType.XATRIX, "rogue": GameType.ROGUE}.get(game,
                                                                              GameType.OTHER)
        for music_dir in music_dirs:
            raw_path = self.engine.filesystem.next_raw_path(None)
            while raw_path is not None:
                directory = f"{raw_path}/{music_dir}"
                if os.path.isdir(directory):
                    if os.path.isfile(directory + "02.ogg"):  # $mod/music/02.ogg - 11.ogg ...
                        self.tracks[2] = directory + "02.ogg"
                        self._collect(lambda i, d=directory: f"{d}{i:02d}.ogg", 3)
                        return
                    for pattern in ("Track", "track"):  # GOG, ReRelease
                        probe = f"{directory}{pattern}{gog_track(8, game_type):02d}.ogg"
                        if os.path.isfile(probe):
                            self._collect(lambda i, d=directory, p=pattern:
                                          f"{d}{p}{gog_track(i, game_type):02d}.ogg", 2)
                            return
                raw_path = self.engine.filesystem.next_raw_path(raw_path)
        printing.printf("No Ogg Vorbis music tracks have been found, so there will be no music.\n")

    def _collect(self, name_of, first: int) -> None:
        for i in range(first, MAX_TRACKS):
            name = name_of(i)
            if os.path.isfile(name):
                self.tracks[i] = name
                self.maxfileindex = i

    # -------------------------------------------------------------- playing

    def read(self) -> None:
        """Decode a block of the current file and queue it."""
        samples = np.zeros(4096, dtype=np.int16)
        volume = 0.0 if self.muted else self.volume.value
        count = self.file.read(samples)
        if count > 0:
            self.numsamples += count
            self.client.sound.raw_samples(count, self.file.sample_rate, 2, self.file.channels,
                                   samples.tobytes(), volume)
        else:
            # Not stop(): that would flush the queued samples (about 12 seconds
            # of music). The next file's samples queue after them instead.
            self.file.close()
            self.status = MusicStatus.STOP
            self.numbufs = 0
            self.numsamples = 0
            self.play_track(f"{self.curfile}", False, False)

    def stream(self) -> None:
        """Keep the music queued (each frame)."""
        if not self.started:
            return
        # Music was disabled: shut down, so nothing plays or starts.
        if self.enabled.value != 1:
            self.shutdown()
            return
        if self.pausewithgame.modified:
            if ((self.pausewithgame.value == 0 and self.status == MusicStatus.PAUSE)
                    or (self.pausewithgame.value == 1 and self.status == MusicStatus.PLAY)):
                self.toggle_playback()
            self.pausewithgame.modified = False

        if self.status == MusicStatus.PLAY and self.client.sound.started:
            # Keep 256 OpenAL buffers (about 12 seconds) more than the ones
            # active, against underruns; active_buffers counts sfx and music.
            backend = self.client.sound.backend
            if self.numbufs == 0 or backend.active_buffers < self.numbufs - 256:
                self.numbufs = backend.active_buffers + 256
            while backend.active_buffers <= self.numbufs:
                self.read()

        if self.status == MusicStatus.PLAY and self.shuffle.modified:
            self.shuffle.modified = False  # changed before the last track finished
        elif self.status == MusicStatus.STOP and self.shuffle.modified:
            if self.client.persistent.state == client_state.ConnectionState.DISCONNECTED:
                self.mapcdtrack = 0  # the full screen console: track 0, no music
            # playback stopped and shuffle changed: play the map's track
            self.shuffle.modified = False
            self.play_track(f"{self.mapcdtrack}", True, True)

    def play_track(self, track: str, cdtrack: bool, immediate: bool) -> None:
        """Play the file music/<track> if there is one, else CD track number
        <track> (or, with ogg_shuffle, the next or a random one)."""
        if not self.client.sound.started or not self.started:
            return

        path = None
        while (path := self.engine.filesystem.next_path(path)) is not None:
            name = f"{path}/music/{track}"
            f = filesystem.open_regular(name, "rb")
            if f is None:
                continue
            if self.status == MusicStatus.PLAY:
                self.stop()
            try:
                self.file = VorbisStream(f, True)
            except VorbisError as err:
                printing.printf(f"OGG_PlayTrack: '{name}' is not a valid Ogg Vorbis file "
                                f"(error {err.code}).\n")
                return
            self.curfile = 0
            self.numsamples = 0
            self.status = MusicStatus.PLAY
            return

        try:
            number = int(track)  # the C's strtol: 0 on failure
        except ValueError:
            number = 0

        if number == 0:  # track 0 means "stop music"
            if self.ignoretrack0.value == 0:
                self.stop()
                return
            # With ogg_ignoretrack0 the music goes on; but after a restart
            # (curfile not set yet) a random track is shuffled below.
            if self.curfile > 0:
                return

        if cdtrack:
            self.mapcdtrack = number

        playback = self.shuffle.value
        state = self.client.persistent.state
        connstate = client_state.ConnectionState
        # Loading a map, restarting sound or video, the console or nothing
        # played yet: play the asked track, and shuffle from it next time.
        if ((not immediate and state in (connstate.CONNECTING, connstate.CONNECTED))
                or immediate or self.curfile == -1):
            current = number
            playback = 0
        else:
            current = self.curfile

        last = self.maxfileindex
        if playback == 0:      # default (these match the options menu)
            new = current
        elif playback == 1:    # play once
            return
        elif playback == 2:    # sequential
            new = current + 1 if (current + 1) % (last + 1) != 0 else 2
        elif playback == 3:    # random
            new = rand.randk() % (last - 1) + 2
            new = new + 1 if new == current else new
            new = 2 if new > last else new
        else:
            new = 0
        number = new

        if last == -1:
            return  # no music at all: no warnings every time
        if number < 2 or number > last:
            printing.printf("OGG_PlayTrack: %d out of range.\n", number)
            return
        if self.tracks[number] is None:
            printing.printf("OGG_PlayTrack: Don't have a .ogg file for track %d\n", number)

        if self.status == MusicStatus.PLAY:
            if self.curfile == number:
                return
            self.stop()

        if self.tracks[number] is None:
            printing.printf("OGG_PlayTrack: I don't have a file for track %d!\n", number)
            return

        f = filesystem.open_regular(self.tracks[number], "rb")
        if f is None:
            printing.printf("%s: could not open file %s for track %d: %s.\n", "OGG_PlayTrack",
                            self.tracks[number], number, "No such file or directory")
            self.tracks[number] = None
            return
        try:
            self.file = VorbisStream(f, True)
        except VorbisError as err:
            printing.printf("%s: '%s' is not a valid Ogg Vorbis file (error %i).\n",
                            "OGG_PlayTrack", self.tracks[number], err.code)
            return
        self.curfile = number
        self.numsamples = 0
        self.status = MusicStatus.PLAY

    def stop(self) -> None:
        if self.status == MusicStatus.STOP:
            return
        backend = self.client.sound.backend
        if backend is not None:
            backend.unqueue_raw_samples()
        self.file.close()
        self.status = MusicStatus.STOP
        self.numbufs = 0

    def toggle_playback(self) -> None:
        """Pause or resume."""
        if self.status == MusicStatus.PLAY:
            self.status = MusicStatus.PAUSE
            self.numbufs = 0
            backend = self.client.sound.backend
            if backend is not None:
                backend.unqueue_raw_samples()
        elif self.status == MusicStatus.PAUSE:
            self.status = MusicStatus.PLAY

    # -------------------------------------------------------- the console

    def info(self) -> None:
        """ogg info: the tracks and the playback state."""
        printing.printf("Tracks:\n")
        for i in range(2, self.maxfileindex + 1):
            printing.printf(" - %02d %s\n", i, self.tracks[i] if self.tracks[i] else "<none>")
        printing.printf("Total: %d Ogg/Vorbis files.\n", self.maxfileindex + 1)
        if self.status in (MusicStatus.PLAY, MusicStatus.PAUSE):
            state = "Playing" if self.status == MusicStatus.PLAY else "Paused"
            printing.printf("State: %s file %d (%s) at %i samples.\n", state, self.curfile,
                            self.tracks[self.curfile], self.file.tell())
        elif self.status == MusicStatus.STOP:
            if self.curfile == -1:
                printing.printf("State: Stopped.\n")
            else:
                printing.printf("State: Stopped file %d (%s).\n", self.curfile,
                                self.tracks[self.curfile])

    def command(self, args: list[str]) -> None:
        """The 'ogg' console command."""
        sub = args[1].lower() if len(args) > 1 else None
        if sub == "info":
            self.info()
        elif sub == "mute":
            self.muted = not self.muted
        elif sub == "play":
            if len(args) != 3:
                printing.printf("ogg play <track> : Play <track>")
                return
            self.play_track(args[2], False, True)
        elif sub == "skip":
            current = f"{self.curfile}"
            self.stop()
            self.play_track(current, False, False)
        elif sub == "stop":
            self.stop()
        elif sub == "toggle":
            self.toggle_playback()
        else:
            printing.printf("Unknown sub command %s\n\n", args[1] if len(args) > 1 else "")
            printing.printf("Commands:\n")
            printing.printf(" - info: Print information about playback state and tracks\n")
            printing.printf(" - play <track>: Play track number <track>\n")
            printing.printf(" - stop: Stop playback\n")
            printing.printf(" - toggle: Toggle pause\n")
            printing.printf(" - mute: Mute playback\n")

    # ------------------------------------------------------ save / recover

    def save_state(self) -> None:
        """Keep what plays over a sound restart. (enabled is None when init
        never ran, e.g. with sound off: the C dereferences NULL here.)"""
        if self.enabled is None or self.enabled.value != 1 or self.status != MusicStatus.PLAY:
            self.saved = False
            return
        self.saved = True
        self.saved_curfile = self.curfile
        self.saved_numsamples = self.numsamples

    def recover_state(self) -> None:
        if self.enabled is None or self.enabled.value != 1 or not self.saved:
            return
        # play_track() shuffles; switch shuffle off while recovering
        shuffle = self.shuffle.value
        self.engine.cvars.set_value("ogg_shuffle", 0)
        self.play_track(f"{self.saved_curfile}", False, True)
        self.file.seek(self.saved_numsamples)
        self.numsamples = self.saved_numsamples
        self.engine.cvars.set_value("ogg_shuffle", shuffle)

    # ------------------------------------------------------- start / stop

    def init(self) -> None:
        self.pausewithgame = self.engine.cvars.get("ogg_pausewithgame", "0", CVAR_ARCHIVE)
        self.shuffle = self.engine.cvars.get("ogg_shuffle", "0", CVAR_ARCHIVE)
        self.ignoretrack0 = self.engine.cvars.get("ogg_ignoretrack0", "0", CVAR_ARCHIVE)
        self.volume = self.engine.cvars.get("ogg_volume", "0.7", CVAR_ARCHIVE)
        self.enabled = self.engine.cvars.get("ogg_enable", "1", CVAR_ARCHIVE)
        if self.enabled.value != 1:
            return
        self.engine.commands.add_command("ogg", lambda: self.command(
            [self.engine.commands.arg(i) for i in range(self.engine.commands.argc())]))
        self.curfile = -1
        self.numsamples = 0
        self.status = MusicStatus.STOP
        self.mapcdtrack = 0
        self.muted = False
        self.started = True

    def shutdown(self) -> None:
        if not self.started:
            return
        self.stop()
        self.tracks = [None] * MAX_TRACKS
        self.maxfileindex = 0
        self.engine.commands.remove_command("ogg")
        self.started = False


def load_as_wav(fs: "EngineFileSystem", filename: str):
    """A whole .ogg file decoded into a wavinfo_t and 16-bit samples (for
    sounds given as .ogg); (None, None) if it can't be."""
    size, data = fs.load_file(filename)
    if data is None:
        return None, None
    info = buffer = None
    try:
        decoder = VorbisStream.from_bytes(data[:size])
    except VorbisError:
        decoder = None
    if decoder is not None and decoder.channels > 0:
        info = WavInfo()
        info.rate = decoder.sample_rate
        info.width = 2
        info.channels = decoder.channels
        info.loop_start = -1
        info.samples = len(decoder) * info.channels
        info.data_offset = 0
        samples = np.zeros(info.samples, dtype=np.int16)
        count = decoder.read(samples)
        if count > 0:
            if count * info.channels != info.samples:
                printing.dprintf("%s: incorrect size: %d != %d\n", filename,
                                           info.samples, count * info.channels)
                info.samples = count * info.channels
            buffer = samples[:info.samples].tobytes()
    if decoder is not None:
        decoder.close()
    fs.free_file(data)
    return info, buffer


