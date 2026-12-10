"""Make scanned pages searchable: recognise the text in page images and lay it, invisibly, over them.

Uses the Tesseract engine that is built into PyMuPDF; it only needs the language data file, which
ships with the app (app/study/tessdata/eng.traineddata, about 4 MB). Nothing goes online.

The recognition runs in a separate process on a copy of the document (MuPDF can't be used from
two threads at once). The worker sends back word boxes; the GUI then writes them
into the open PDF as invisible text (render mode 3), each word stretched to cover its box exactly,
so selection, search, Cite, notes and the case brief all work as on a born-digital PDF. The page
looks exactly as before, and the text is saved in the file, so this only has to be done once.
"""
from __future__ import annotations

import os
import sys

import pymupdf
from PySide6.QtCore import QObject, Signal

DPI = 300
LANGUAGE = "eng"
_FONT = None


def tessdata_dir() -> str | None:
    """The bundled language data, else a system Tesseract install, else None."""
    here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tessdata")
    if os.path.exists(os.path.join(here, f"{LANGUAGE}.traineddata")):
        return here
    try:
        found = pymupdf.get_tessdata()
        if found and os.path.exists(os.path.join(found, f"{LANGUAGE}.traineddata")):
            return found
    except Exception:
        pass
    return None


def needs_ocr(page: pymupdf.Page) -> bool:
    """A page with (almost) no text but with a picture on it: a scan or a photo of a page."""
    if len(page.get_text("text").strip()) >= 25:
        return False
    try:
        return bool(page.get_images(full=False))
    except Exception:
        return False


def scanned_pages(doc: pymupdf.Document) -> list[int]:
    return [i for i in range(doc.page_count) if needs_ocr(doc[i])]


def recognise(page: pymupdf.Page, tessdata: str) -> list[tuple]:
    """Word boxes (x0, y0, x1, y1, word). All words of a line share the line's top and bottom, so
    highlights come out as even bars rather than following each word's letter heights."""
    tp = page.get_textpage_ocr(dpi=DPI, full=True, tessdata=tessdata, language=LANGUAGE)
    words = [w for w in page.get_text("words", textpage=tp) if w[4].strip()]
    lines: dict = {}
    for w in words:
        top, bot = lines.get((w[5], w[6]), (w[1], w[3]))
        lines[(w[5], w[6])] = (min(top, w[1]), max(bot, w[3]))
    out = []
    for w in words:
        top, bot = lines[(w[5], w[6])]
        out.append((w[0], top, w[2], bot, w[4]))
    return out


def _font() -> pymupdf.Font:
    global _FONT
    if _FONT is None:
        _FONT = pymupdf.Font("helv")
    return _FONT


def _clean(word: str) -> str:
    """Helvetica (base-14) covers Latin-1; swap the few common characters outside it."""
    table = {"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-",
             "ﬁ": "fi", "ﬂ": "fl", "…": "..."}
    word = "".join(table.get(c, c) for c in word)
    return "".join(c if ord(c) < 256 else "?" for c in word)


def add_text_layer(page: pymupdf.Page, words: list[tuple]) -> int:
    """Write the words as invisible text, each stretched to its box. Returns how many were written."""
    font = _font()
    asc, desc = font.ascender, font.descender
    tw_count = 0
    for x0, y0, x1, y1, word in words:
        word = _clean(word)
        h, w = y1 - y0, x1 - x0
        if h <= 0 or w <= 0 or not word.strip():
            continue
        size = h / (asc - desc)
        natural = font.text_length(word, fontsize=size)
        if natural <= 0:
            continue
        base = pymupdf.Point(x0, y1 + desc * size)       # descender is negative
        page.insert_text(base, word, fontsize=size, fontname="helv", render_mode=3,
                         morph=(base, pymupdf.Matrix(w / natural, 1)))
        tw_count += 1
    return tw_count


def worker_main(args: list[str]) -> int:
    """Child process:  --ocr-worker IN.pdf OUT.jsonl TESSDATA 0,1,2

    One JSON line per page as it's done, then {"done": true} (or {"error": ...})."""
    import json
    src, out, tess, pages = args[0], args[1], args[2], [int(x) for x in args[3].split(",") if x]
    with open(out, "ab") as f:          # binary: exact byte offsets for the reader, on every OS
        def put(msg):
            f.write(json.dumps(msg).encode("utf-8") + b"\n")
            f.flush()
        try:
            doc = pymupdf.open(src)
            for i in pages:
                put({"page": i, "words": recognise(doc[i], tess)})
            put({"done": True})
            return 0
        except Exception as e:
            put({"error": f"{type(e).__name__}: {e}"})
            return 1


def _command(args: list[str]) -> tuple[str, list[str]]:
    """How to start this app again as an OCR worker (frozen build or source checkout)."""
    if getattr(sys, "frozen", False):
        return sys.executable, ["--ocr-worker", *args]
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return sys.executable, [os.path.join(root, "main.py"), "--ocr-worker", *args]


class OcrJob(QObject):
    """Runs the recognition in a separate process and reports pages as they finish.

    A process, not a thread: MuPDF's shared context isn't safe to use from two threads at once,
    and the window keeps drawing pages while the OCR runs. Results come back through a file
    because a windowed app build has no usable standard output."""
    page_done = Signal(int, list)          # page index, word boxes
    progress = Signal(int, int)            # done, total
    finished = Signal()
    failed = Signal(str)

    def __init__(self, data: bytes, pages: list[int], tessdata: str, parent=None):
        super().__init__(parent)
        import tempfile
        from PySide6.QtCore import QProcess, QTimer
        self.pages, self.count, self.over, self.cancelled = pages, 0, False, False
        self.tmp = tempfile.mkdtemp(prefix="chalkwise-ocr-")
        src = os.path.join(self.tmp, "in.pdf")
        self.out = os.path.join(self.tmp, "out.jsonl")
        with open(src, "wb") as f:
            f.write(data)
        open(self.out, "w").close()
        self.pos = 0
        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.proc.finished.connect(self._exited)
        self.proc.errorOccurred.connect(self._error)
        self.timer = QTimer(self, interval=200)
        self.timer.timeout.connect(self._read)
        prog, args = _command([src, self.out, tessdata, ",".join(map(str, pages))])
        self.proc.start(prog, args)
        self.timer.start()

    def cancel(self):
        """Stop after the pages done so far (they're kept)."""
        if not self.over:
            self.cancelled = True
            self.proc.kill()

    def _read(self) -> bool:
        """Handle complete new lines; True once the worker reported the end."""
        import json
        try:
            with open(self.out, "rb") as f:
                f.seek(self.pos)
                chunk = f.read()
        except OSError:
            return False
        end = chunk.rfind(b"\n")
        if end < 0:
            return False
        self.pos += end + 1
        for line in chunk[:end].splitlines():
            msg = json.loads(line.decode("utf-8"))
            if "page" in msg:
                self.count += 1
                self.page_done.emit(msg["page"], [tuple(w) for w in msg["words"]])
                self.progress.emit(self.count, len(self.pages))
            elif "error" in msg:
                self._end(msg["error"])
                return True
            elif msg.get("done"):
                self._end(None)
                return True
        return False

    def _exited(self, code, _status):
        if self.over or self._read():
            return
        if self.cancelled or self.count >= len(self.pages):
            self._end(None)
        else:
            out = bytes(self.proc.readAll()).decode("utf-8", "replace").strip()[-600:]
            self._end(f"The text-recognition process stopped (exit code {code}). {out}".strip())

    def _error(self, err):
        from PySide6.QtCore import QProcess
        if err == QProcess.ProcessError.FailedToStart and not self.over:
            self._end("Could not start the text-recognition process.")

    def _end(self, error: str | None):
        if self.over:
            return
        self.over = True
        self.timer.stop()
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)
        if error:
            self.failed.emit(error)
        else:
            self.finished.emit()


def start(pdf, pages: list[int], parent) -> OcrJob:
    tess = tessdata_dir()
    if not tess:
        raise RuntimeError("The OCR language data (eng.traineddata) is missing.")
    return OcrJob(pdf.doc.tobytes(garbage=0), pages, tess, parent)
