"""Offline narration voices for lessons.

- Piper (default): free neural voices that sound natural. Each voice (60–115 MB) downloads once
  from the Piper project on Hugging Face, then everything runs offline on the CPU.
- Windows: the built-in System.Speech voices. Instant and always available, but robotic.

Every sentence is cached by text + voice, so re-opening a lesson is instant.
Voice ids: "piper:<voice name>" or "windows:<Female|Male|voice name>".
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import tempfile
import threading
import wave

VOICES = [
    ("piper:en_US-lessac-medium", "Natural — US English, female (Piper, 60 MB download once)"),
    ("piper:en_US-ryan-high", "Natural — US English, male (Piper, 115 MB download once)"),
    ("piper:en_GB-alan-medium", "Natural — British English, male (Piper, 60 MB download once)"),
    ("windows:Female", "Windows voice — female (instant, robotic)"),
    ("windows:Male", "Windows voice — male (instant, robotic)"),
]
DEFAULT_VOICE = "piper:en_US-lessac-medium"

_PS = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$jobs = Get-Content -Raw -Encoding UTF8 $args[0] | ConvertFrom-Json
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$want = $args[1]
foreach ($v in $s.GetInstalledVoices()) {
  $info = $v.VoiceInfo
  if ($v.Enabled -and ($info.Gender.ToString() -eq $want -or $info.Name -like "*$want*")) { $s.SelectVoice($info.Name); break }
}
$s.Rate = [int]$args[2]
foreach ($j in $jobs) {
  $s.SetOutputToWaveFile($j.out)
  $s.Speak($j.text)
}
$s.SetOutputToNull()
"""

_piper_cache: dict = {}
_piper_lock = threading.Lock()


def base_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return os.path.join(base, "PDFReader")


def cache_dir() -> str:
    d = os.path.join(base_dir(), "tts")
    os.makedirs(d, exist_ok=True)
    return d


def voices_dir() -> str:
    d = os.path.join(base_dir(), "voices")
    os.makedirs(d, exist_ok=True)
    return d


def wav_seconds(data: bytes) -> float:
    with wave.open(io.BytesIO(data)) as w:
        return w.getnframes() / float(w.getframerate())


def _normalize(voice: str | None) -> str:
    if not voice:
        return DEFAULT_VOICE
    if ":" not in voice:            # old lessons: "Female" / "Male"
        return f"windows:{voice}"
    return voice


def _paths(texts, voice, rate):
    d = cache_dir()
    return [os.path.join(d, hashlib.sha1(f"{voice}|{rate}|{t}".encode()).hexdigest() + ".wav") for t in texts]


def missing(texts: list[str], voice: str | None = None, rate: int = 0) -> int:
    """How many of these sentences still need to be generated (0 = all cached)."""
    voice = _normalize(voice)
    return sum(1 for t, p in zip(texts, _paths(texts, voice, rate)) if t.strip() and not os.path.exists(p))


def piper_ready(voice: str) -> bool:
    name = voice.split(":", 1)[1]
    return os.path.exists(os.path.join(voices_dir(), name + ".onnx"))


def _piper_voice(name: str):
    with _piper_lock:
        if name not in _piper_cache:
            from pathlib import Path

            from piper import PiperVoice
            from piper.download_voices import download_voice
            d = Path(voices_dir())
            model = d / f"{name}.onnx"
            if not model.exists() or not (d / f"{name}.onnx.json").exists():
                download_voice(name, d)
            _piper_cache[name] = PiperVoice.load(str(model))
        return _piper_cache[name]


def _run_piper(name: str, todo: list[dict], progress=None):
    from piper import SynthesisConfig
    pv = _piper_voice(name)
    cfg = SynthesisConfig(length_scale=1.05)   # a touch slower: it's teaching
    for i, job in enumerate(todo):
        tmp = job["out"] + ".part"
        with wave.open(tmp, "wb") as w:
            pv.synthesize_wav(job["text"], w, cfg)
        os.replace(tmp, job["out"])
        if progress:
            progress(i + 1, len(todo))


def _run_windows(want: str, rate: int, todo: list[dict]):
    if os.name != "nt":
        return
    fd, jobs = tempfile.mkstemp(suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(todo, f)
    fd, script = tempfile.mkstemp(suffix=".ps1")
    with os.fdopen(fd, "w", encoding="utf-8-sig") as f:
        f.write(_PS)
    try:
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script, jobs,
                        want, str(rate)], capture_output=True, timeout=300,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        pass
    finally:
        for f in (jobs, script):
            try:
                os.remove(f)
            except OSError:
                pass


def synthesize(texts: list[str], voice: str | None = None, rate: int = 0, progress=None) -> list[bytes | None]:
    """One WAV (bytes) per text (None where speech isn't available).
    progress(done, total) is called while new sentences are generated.
    If a Piper voice can't be used (e.g. no internet for the first download), Windows' voice is used."""
    voice = _normalize(voice)
    paths = _paths(texts, voice, rate)
    todo = [{"text": t, "out": p} for t, p in zip(texts, paths) if t.strip() and not os.path.exists(p)]
    if todo:
        kind, name = voice.split(":", 1)
        if kind == "piper":
            try:
                _run_piper(name, todo, progress)
            except Exception:
                # fall back to the Windows voice for this run
                return synthesize(texts, "windows:Female", rate, progress)
        else:
            _run_windows(name, rate, todo)
    out = []
    for t, p in zip(texts, paths):
        if t.strip() and os.path.exists(p) and os.path.getsize(p) > 44:
            with open(p, "rb") as f:
                out.append(f.read())
        else:
            out.append(None)
    return out
