"""Read aloud without a system speech service, using the lesson narrator voices (Piper / espeak-ng).

Qt's QTextToSpeech needs a platform engine: always there on Windows and macOS, but on Linux only
when speech-dispatcher is installed. This reader is the fallback. It cuts the text into short
sentences, synthesizes them one by one in a background thread (so speech starts after the first
sentence), plays them and estimates which word is being spoken from the playback position.
"""
from __future__ import annotations

import re
import threading

from PySide6.QtCore import QObject, QSettings, QTimer, QUrl, Signal
try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
except ImportError:         # Linux without libpulse
    QAudioOutput = QMediaPlayer = None


def qt_speech_engine() -> str | None:
    """Name of a QTextToSpeech engine that can actually talk here, or None."""
    global _QT_ENGINE
    if _QT_ENGINE is None:
        _QT_ENGINE = ""
        try:
            from PySide6.QtTextToSpeech import QTextToSpeech
        except ImportError:
            return None
        # Listing isn't enough: on Linux "speechd" is listed even when speech-dispatcher isn't
        # installed, and then fails to load. Create each engine and see whether it is usable.
        for name in QTextToSpeech.availableEngines():
            if name == "mock":
                continue
            t = QTextToSpeech(name)
            ok = t.state() != QTextToSpeech.State.Error
            t.deleteLater()
            if ok:
                _QT_ENGINE = name
                break
    return _QT_ENGINE or None


def qt_speech_works() -> bool:
    return qt_speech_engine() is not None


_QT_ENGINE: str | None = None


def _chunks(words: list[str], max_words: int = 28) -> list[tuple[int, int]]:
    """(start, end) word ranges ending at sentence breaks, so each piece sounds natural."""
    out, start = [], 0
    for i, w in enumerate(words):
        n = i - start + 1
        if re.search(r"[.!?;:]['\")\]]*$", w) and n >= 4 or n >= max_words:
            out.append((start, i + 1))
            start = i + 1
    if start < len(words):
        out.append((start, len(words)))
    return out


class OfflineReader(QObject):
    word = Signal(int)          # index into the word list being spoken
    finished = Signal()
    status = Signal(str)
    _ready = Signal(int, int, str)   # generation, chunk index, wav path (from the worker thread)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.player = None
        if QMediaPlayer is not None:
            self.player = QMediaPlayer(self)
            self.out = QAudioOutput(self)
            self.player.setAudioOutput(self.out)
            self.player.mediaStatusChanged.connect(self._media_status)
        self._ready.connect(self._on_ready)
        self.timer = QTimer(self, interval=40)
        self.timer.timeout.connect(self._tick)
        self._gen = 0
        self._words: list[str] = []
        self._chunks: list[tuple[int, int]] = []
        self._files: dict[int, str] = {}
        self._cur = -1
        self._waiting = False

    @staticmethod
    def voice() -> str:
        from .lesson import tts
        return tts.normalize(QSettings("PdfReader", "PdfReader").value("lessonVoice", tts.DEFAULT_VOICE))

    def start(self, words: list[str]):
        if self.player is None:
            from .osutil import multimedia_error
            QTimer.singleShot(0, lambda: (self.status.emit(multimedia_error() or "Sound is off"),
                                          self.finished.emit()))
            return
        self.stop(emit=False)
        self._gen += 1
        self._words = words
        self._chunks = _chunks(words)
        self._files = {}
        self._cur = -1
        self._waiting = True
        gen, voice = self._gen, self.voice()
        texts = [" ".join(words[a:b]) for a, b in self._chunks]

        def work():
            from .lesson import tts
            if voice.startswith("piper:") and not tts.piper_ready(voice):
                self.status.emit("Downloading the narrator voice (once, about 60 MB)…")
            for k, text in enumerate(texts):
                if gen != self._gen:
                    return
                try:
                    wav = tts.synthesize([text], voice)[0]
                    path = tts._paths([text], tts.normalize(voice), 0)[0] if wav else ""
                except Exception:
                    path = ""
                if gen != self._gen:
                    return
                self._ready.emit(gen, k, path)

        threading.Thread(target=work, daemon=True).start()

    def stop(self, emit: bool = True):
        was = self._cur >= 0 or self._waiting
        self._gen += 1
        self._waiting = False
        self._cur = -1
        self.timer.stop()
        if self.player is not None:
            self.player.stop()
        if emit and was:
            self.finished.emit()

    def _on_ready(self, gen: int, k: int, path: str):
        if gen != self._gen:
            return      # from a reading that was stopped
        self._files[k] = path
        if self._waiting and k == self._cur + 1:
            self._play(k)

    def _play(self, k: int):
        if k >= len(self._chunks):
            self.stop()
            return
        if k not in self._files:
            self._waiting = True       # still being synthesized
            self._cur = k - 1
            return
        self._waiting = False
        self._cur = k
        path = self._files[k]
        if not path:
            if not any(self._files.values()):
                self.status.emit("No voice available. Install espeak-ng or pick a voice in Lesson → AI settings")
                self.stop()
                return
            self._play(k + 1)
            return
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.play()
        self.timer.start()

    def _media_status(self, st):
        if st == QMediaPlayer.MediaStatus.EndOfMedia and self._cur >= 0:
            self._play(self._cur + 1)

    def _tick(self):
        if self._cur < 0:
            return
        dur = self.player.duration()
        if dur <= 0:
            return
        a, b = self._chunks[self._cur]
        frac = min(1.0, self.player.position() / dur)
        # character-weighted position inside the sentence
        lens = [len(w) + 1 for w in self._words[a:b]]
        target, acc = frac * sum(lens), 0
        for i, n in enumerate(lens):
            acc += n
            if acc >= target:
                self.word.emit(a + i)
                return
        self.word.emit(b - 1)
