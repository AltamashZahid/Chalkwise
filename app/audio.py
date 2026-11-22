"""Voice narration: microphone capture (QAudioSource -> WAV bytes) and building one audio
track for the replay out of the recorded clips (via the ffmpeg bundled with imageio-ffmpeg)."""
from __future__ import annotations

import io
import os
import struct
import subprocess
import wave
from array import array

from PySide6.QtCore import QElapsedTimer, QObject, Signal
try:
    from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices
    HAVE_AUDIO = True
except ImportError:         # Linux without libpulse: the app runs, silently
    QAudioFormat = QAudioSource = QMediaDevices = None
    HAVE_AUDIO = False

TRACK_RATE = 44100   # replay track: 16-bit mono 44.1 kHz


def wav_bytes(pcm: bytes, rate: int, channels: int, bits: int, is_float: bool = False) -> bytes:
    """Wrap raw PCM in a WAV header (supports float samples, which the wave module doesn't)."""
    block = channels * bits // 8
    fmt = 3 if is_float else 1
    header = struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + len(pcm), b"WAVE", b"fmt ", 16, fmt, channels,
                         rate, rate * block, block, bits, b"data", len(pcm))
    return header + pcm


def _ffmpeg() -> str:
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def _flags():
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def decode_to_pcm16(wav: bytes) -> bytes:
    """Any WAV -> raw signed 16-bit mono PCM at TRACK_RATE."""
    r = subprocess.run([_ffmpeg(), "-loglevel", "error", "-i", "-", "-f", "s16le", "-ac", "1", "-ar",
                        str(TRACK_RATE), "-"], input=wav, capture_output=True, creationflags=_flags())
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode(errors="replace"))
    return r.stdout


def build_track(clips: list[tuple[float, bytes]], total: float) -> bytes:
    """[(start seconds, wav bytes)] -> one 16-bit mono WAV of `total` seconds with each clip in place."""
    n = int(total * TRACK_RATE)
    buf = bytearray(n * 2)
    for start, wav in clips:
        pcm = decode_to_pcm16(wav)
        off = max(0, int(start * TRACK_RATE)) * 2
        pcm = pcm[: max(0, len(buf) - off)]
        buf[off:off + len(pcm)] = pcm
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(TRACK_RATE)
        w.writeframes(bytes(buf))
    return out.getvalue()


def atempo_chain(speed: float) -> str:
    """ffmpeg's atempo only accepts 0.5..2, so chain it for bigger speed-ups."""
    parts = []
    while speed > 2.0:
        parts.append("atempo=2.0")
        speed /= 2.0
    while speed < 0.5:
        parts.append("atempo=0.5")
        speed /= 0.5
    parts.append(f"atempo={speed:g}")
    return ",".join(parts)


class Narrator(QObject):
    """Records the default microphone. stop() returns (wav bytes, seconds)."""
    level = Signal(float)   # 0..1 loudness, for the live meter

    def __init__(self, parent=None):
        super().__init__(parent)
        self._src: QAudioSource | None = None
        self._io = None
        self._buf = bytearray()
        self._fmt: QAudioFormat | None = None
        self._clock = QElapsedTimer()

    @property
    def recording(self) -> bool:
        return self._src is not None

    def elapsed(self) -> float:
        return self._clock.elapsed() / 1000 if self.recording else 0.0

    @staticmethod
    def available() -> bool:
        return HAVE_AUDIO and not QMediaDevices.defaultAudioInput().isNull()

    def start(self) -> bool:
        if not HAVE_AUDIO:
            return False
        dev = QMediaDevices.defaultAudioInput()
        if dev.isNull():
            return False
        fmt = QAudioFormat()
        fmt.setSampleRate(TRACK_RATE)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not dev.isFormatSupported(fmt):
            fmt = dev.preferredFormat()
        self._fmt = fmt
        self._buf = bytearray()
        self._src = QAudioSource(dev, fmt, self)
        self._io = self._src.start()
        if self._io is None:
            self._src = None
            return False
        self._io.readyRead.connect(self._read)
        self._clock.start()
        return True

    def _read(self):
        if self._io is None:
            return
        data = bytes(self._io.readAll())
        if data:
            self._buf += data
            self.level.emit(self._level(data))

    def _level(self, data: bytes) -> float:
        sf = self._fmt.sampleFormat()
        SF = QAudioFormat.SampleFormat
        try:
            if sf == SF.Int16:
                a, full = array("h", data[: len(data) // 2 * 2]), 32768.0
            elif sf == SF.Int32:
                a, full = array("i", data[: len(data) // 4 * 4]), 2147483648.0
            elif sf == SF.Float:
                a, full = array("f", data[: len(data) // 4 * 4]), 1.0
            else:
                a, full = array("B", data), 128.0
                a = array("f", (x - 128 for x in a))
        except ValueError:
            return 0.0
        if not a:
            return 0.0
        peak = max(abs(x) for x in a[::7]) / full
        return min(1.0, peak * 1.6)

    def stop(self) -> tuple[bytes, float]:
        if self._src is None:
            return b"", 0.0
        self._read()
        dur = self._clock.elapsed() / 1000
        self._src.stop()
        self._src.deleteLater()
        self._src, self._io = None, None
        f = self._fmt
        SF = QAudioFormat.SampleFormat
        bits = {SF.UInt8: 8, SF.Int16: 16, SF.Int32: 32, SF.Float: 32}.get(f.sampleFormat(), 16)
        wav = wav_bytes(bytes(self._buf), f.sampleRate(), f.channelCount(), bits, f.sampleFormat() == SF.Float)
        frames = len(self._buf) / max(1, f.channelCount() * bits // 8)
        self._buf = bytearray()
        return wav, (frames / f.sampleRate() if f.sampleRate() else dur)

    def cancel(self) -> None:
        if self._src is not None:
            self._src.stop()
            self._src.deleteLater()
            self._src, self._io = None, None
            self._buf = bytearray()


class VoicePlayer(QObject):
    """Plays part of a narration clip ("hear what I said here"). position(t) reports the
    recording time being played, so the page can light up what was drawn at that moment."""
    position = Signal(float)
    stopped = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        from PySide6.QtCore import QTimer
        self._files: dict[str, str] = {}
        self._pending_offset: float | None = None
        self.clip: dict | None = None
        self._timer = QTimer(self, interval=60)
        self._timer.timeout.connect(self._tick)
        self._player = None
        if not HAVE_AUDIO:
            return
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        self._out = QAudioOutput(self)
        self._player = QMediaPlayer(self)
        self._player.setAudioOutput(self._out)
        self._player.mediaStatusChanged.connect(self._on_status)
        self._player.playbackStateChanged.connect(self._on_state)

    @property
    def playing(self) -> bool:
        return self.clip is not None

    def _file(self, clip: dict) -> str:
        import tempfile
        path = self._files.get(clip["id"])
        if path is None or not os.path.exists(path):
            fd, path = tempfile.mkstemp(suffix=".wav")
            with os.fdopen(fd, "wb") as f:
                f.write(clip["wav"])
            self._files[clip["id"]] = path
        return path

    def play(self, clip: dict, offset: float) -> None:
        from PySide6.QtCore import QUrl
        if self._player is None:
            self.stopped.emit()
            return
        from PySide6.QtMultimedia import QMediaPlayer
        same = self.clip is not None and self.clip.get("id") == clip.get("id")
        self.clip = clip
        if same and self._player.mediaStatus() in (QMediaPlayer.MediaStatus.LoadedMedia,
                                                   QMediaPlayer.MediaStatus.BufferedMedia,
                                                   QMediaPlayer.MediaStatus.EndOfMedia):
            self._player.setPosition(int(offset * 1000))
            self._player.play()
        else:
            self._pending_offset = offset
            self._player.setSource(QUrl.fromLocalFile(self._file(clip)))
            self._player.play()
        self._timer.start()

    def _on_status(self, status):
        from PySide6.QtMultimedia import QMediaPlayer
        if status in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia) \
                and self._pending_offset is not None:
            self._player.setPosition(int(self._pending_offset * 1000))
            self._pending_offset = None
        elif status == QMediaPlayer.MediaStatus.EndOfMedia:
            self.stop()

    def _on_state(self, state):
        from PySide6.QtMultimedia import QMediaPlayer
        if state == QMediaPlayer.PlaybackState.StoppedState and self.clip is not None \
                and self._pending_offset is None:
            self.stop()

    def _tick(self):
        if self.clip is not None:
            self.position.emit(self.clip["t"] + self._player.position() / 1000)

    def stop(self) -> None:
        if self.clip is None:
            return
        self.clip = None
        self._timer.stop()
        if self._player is not None:
            self._player.stop()
        self.stopped.emit()

    def cleanup(self) -> None:
        from PySide6.QtCore import QUrl
        self.stop()
        if self._player is not None:
            self._player.setSource(QUrl())
        for p in self._files.values():
            try:
                os.remove(p)
            except OSError:
                pass
        self._files.clear()
