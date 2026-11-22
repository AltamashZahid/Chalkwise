"""Offline speech-to-text for narration clips (faster-whisper, runs on the CPU in a background thread).

The first use downloads the speech model once (~145 MB for "base") into the Hugging Face cache.
Results are caption-sized lines: [[start, end, text], ...] with times relative to the clip.
"""
from __future__ import annotations

import queue
import subprocess
import threading

from PySide6.QtCore import QObject, Signal

from . import audio

MODEL = "base"          # multilingual; "small" is more accurate but ~3x slower
MAX_CHARS = 48          # caption line length
MAX_PAUSE = 0.7         # a pause this long starts a new caption line


def available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except Exception:
        return False


def _pcm16k(wav: bytes):
    import numpy as np
    r = subprocess.run([audio._ffmpeg(), "-loglevel", "error", "-i", "-", "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
                       input=wav, capture_output=True, creationflags=audio._flags())
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode(errors="replace"))
    return np.frombuffer(r.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def caption_lines(words) -> list[list]:
    """Group timed words [(start, end, text)] into short caption lines, preferring to break at
    sentence ends and never leaving a lonely word like "goes." on its own line."""
    def flush(cur):
        return [float(cur[0][0]), float(cur[-1][1]), " ".join(x[2] for x in cur)]

    lines, cur = [], []
    for w in words:
        text = w[2].strip()
        if not text:
            continue
        if cur:
            length = len(" ".join(x[2] for x in cur))
            ends_sentence = text[-1] in ".?!"
            too_long = length + 1 + len(text) > MAX_CHARS
            if too_long and ends_sentence and length + 1 + len(text) <= MAX_CHARS + 14:
                too_long = False   # let the sentence finish on this line
            if too_long or w[0] - cur[-1][1] > MAX_PAUSE:
                lines.append(flush(cur))
                cur = []
        cur.append((float(w[0]), float(w[1]), text))
        if text[-1] in ".?!" and len(" ".join(x[2] for x in cur)) >= 18:
            lines.append(flush(cur))
            cur = []
    if cur:
        lines.append(flush(cur))
    # fold a short tail ("oxygen goes.") back into the line before it
    merged = []
    for ln in lines:
        prev = merged[-1] if merged else None
        if prev and len(ln[2].split()) <= 2 and ln[0] - prev[1] <= MAX_PAUSE \
                and prev[2][-1] not in ".?!" and len(prev[2]) + 1 + len(ln[2]) <= MAX_CHARS + 16:
            merged[-1] = [prev[0], ln[1], prev[2] + " " + ln[2]]
        else:
            merged.append(ln)
    return [[round(a, 2), round(b, 2), t] for a, b, t in merged]


class Transcriber(QObject):
    """submit(clip_id, wav) -> later emits done(clip_id, lines) or failed(clip_id, message)."""
    done = Signal(str, list)
    failed = Signal(str, str)
    status = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._jobs: queue.Queue = queue.Queue()
        self._model = None
        self._thread: threading.Thread | None = None
        self.pending: set[str] = set()

    def submit(self, clip_id: str, wav: bytes) -> None:
        if clip_id in self.pending:
            return
        self.pending.add(clip_id)
        self._jobs.put((clip_id, wav))
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._work, daemon=True, name="transcriber")
            self._thread.start()

    def _load(self):
        if self._model is None:
            from faster_whisper import WhisperModel
            self.status.emit("Loading the speech model (the first time it downloads ~145 MB)…")
            self._model = WhisperModel(MODEL, device="cpu", compute_type="int8")
        return self._model

    def transcribe_now(self, wav: bytes) -> list[list]:
        """Blocking transcription (used by the worker thread and by tests)."""
        model = self._load()
        segments, _info = model.transcribe(_pcm16k(wav), beam_size=1, word_timestamps=True,
                                           condition_on_previous_text=False)
        words = []
        for seg in segments:
            if seg.words:
                words.extend((w.start, w.end, w.word) for w in seg.words)
            elif seg.text.strip():
                words.append((seg.start, seg.end, seg.text))
        return caption_lines(words)

    def _work(self):
        while True:
            try:
                clip_id, wav = self._jobs.get(timeout=1.0)
            except queue.Empty:
                return
            try:
                lines = self.transcribe_now(wav)
                self.done.emit(clip_id, lines)
            except Exception as e:  # model download failed, ffmpeg problem...
                self.failed.emit(clip_id, f"{type(e).__name__}: {e}")
            finally:
                self.pending.discard(clip_id)
