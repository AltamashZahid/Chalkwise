"""`PDF Reader.exe --selftest [report.txt]`: checks that every part of an installed copy works
(maths typesetting, lesson engine, physics, PDF writing, voice, speech-to-text, AI client, video
tool) without opening any window, and writes a report. Useful when a tester says "it doesn't work"."""
from __future__ import annotations

import os
import sys
import tempfile
import time
import traceback


def run(report_path: str | None = None) -> int:
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv)
    lines, failures = [], 0

    def check(name, fn):
        nonlocal failures
        t = time.time()
        try:
            info = fn()
            lines.append(f"OK    {name} ({time.time() - t:.1f}s){': ' + str(info) if info else ''}")
        except Exception:
            failures += 1
            lines.append(f"FAIL  {name}\n" + "".join("      " + ln + "\n" for ln in traceback.format_exc().splitlines()))

    from .main_window import ROOT, SAMPLE_LESSON

    def maths():
        from .lesson.geometry import _tex_path
        path, _ = _tex_path(r"\frac{1}{2}m\vec{v}^2", True)
        assert path.elementCount() > 10
        return f"{path.elementCount()} outline points"

    def lesson():
        from .lesson.engine import Lesson
        with open(os.path.join(ROOT, "samples", "lessons", "elastic_collision.json"), encoding="utf-8") as f:
            L = Lesson(f.read(), voice=False)
        img = L.frame(30.0)
        assert not img.isNull()
        return f"{len(L.lesson_steps)} steps, {L.total:.0f}s, warnings={len(L.warnings)}"

    def handout():
        import pymupdf

        from .lesson.engine import Lesson
        from .lesson.handout import lesson_in, save_handout
        L = Lesson({"title": "t", "objects": {"c": {"type": "Circle", "at": [0, 0]}},
                    "steps": [{"say": "", "do": [{"Create": "c"}]}]}, voice=False)
        out = os.path.join(tempfile.gettempdir(), "pdfreader-selftest.pdf")
        save_handout(L, out)
        d = pymupdf.open(out)
        ok = lesson_in(d) is not None and d.page_count == 2
        d.close()
        os.remove(out)
        assert ok
        assert os.path.exists(SAMPLE_LESSON), "sample lesson PDF missing"

    def tour():
        from .welcome import SCENES
        from .lesson.engine import Lesson
        for key, s in SCENES.items():
            Lesson({"title": "", **s}, width=320, height=180, voice=False).frame(2.0)
        return f"{len(SCENES)} scenes"

    def system_voice():
        from .lesson import tts
        if not tts.system_voice_available():
            return "SKIP: no system voice (Linux: sudo apt install espeak-ng)"
        wav = tts.synthesize([f"Self test {time.time()}"], "system:Female")[0]
        assert wav, "no audio"
        return f"{tts.wav_seconds(wav):.1f}s of audio"

    def piper_voice():
        import piper  # noqa: F401
        from piper import PiperVoice  # noqa: F401
        from .lesson import tts
        ready = [v for v, _ in tts.VOICES if v.startswith("piper:") and tts.piper_ready(v)]
        if ready:
            wav = tts.synthesize([f"Self test {time.time()}"], ready[0])[0]
            assert wav
            return f"{ready[0]}: {tts.wav_seconds(wav):.1f}s of audio"
        return "engine loads (no voice downloaded yet)"

    def speech_to_text():
        import ctranslate2  # noqa: F401
        import faster_whisper  # noqa: F401
        return "library loads"

    def ai_client():
        import anthropic

        from .lesson import ai
        anthropic.Anthropic(api_key="test")
        return (f"anthropic {anthropic.__version__}, key stored: {'yes' if ai.get_key() else 'no'}, "
                f"kept in {ai.key_location()}")

    def study_tools():
        import pymupdf

        from .study import brief, cite, glossary, notes
        assert glossary.lookup("the ratio decidendi")[0] == "ratio decidendi"
        doc = pymupdf.open(os.path.join(os.path.dirname(SAMPLE_LESSON), "Sample judgment (fictional).pdf"))
        assert cite.paragraph_number(doc, 0, 700) is not None
        assert "=== Page 1 ===" in brief.document_text(doc, 0, 0)
        notes.collect(doc)
        return f"{len(glossary.terms())} glossary terms, citations and notes work"

    def read_aloud():
        from .osutil import multimedia_error
        if multimedia_error():
            return "SKIP: " + multimedia_error()
        from PySide6.QtTextToSpeech import QTextToSpeech

        from .readaloud import qt_speech_engine
        if qt_speech_engine():
            return f"system speech: {qt_speech_engine()} (listed: {', '.join(QTextToSpeech.availableEngines())})"
        return "no system speech engine; reads with the narrator voice instead"

    def video_tool():
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        assert os.path.exists(exe)
        return os.path.basename(exe)

    def main_window():
        from .main_window import MainWindow
        w = MainWindow()
        ok = w.open_file(SAMPLE_LESSON)
        w.pdf.modified = False
        w.close()
        assert ok
        return "opened the sample lesson PDF"

    for name, fn in [("maths typesetting", maths), ("lesson engine + physics", lesson), ("PDF handout", handout),
                     ("welcome tour scenes", tour), ("system voice", system_voice), ("Piper voice", piper_voice),
                     ("study tools", study_tools), ("read aloud", read_aloud), ("speech-to-text", speech_to_text), ("AI client", ai_client), ("video tool (ffmpeg)", video_tool),
                     ("main window", main_window)]:
        check(name, fn)
    head = f"PDF Reader self-test: {'all good' if not failures else f'{failures} problem(s)'}  (frozen={getattr(sys, 'frozen', False)})"
    text = head + "\n" + "\n".join(lines) + "\n"
    path = report_path or os.path.join(tempfile.gettempdir(), "pdfreader-selftest.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return 1 if failures else 0
