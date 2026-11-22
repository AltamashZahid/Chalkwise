"""Save a lesson as a PDF handout: a title page, then one page per step with the picture at the end
of that step and what the narrator says. The lesson script is attached inside the PDF, so the
PDF Reader app can play the full animation again (Lesson → Play)."""
from __future__ import annotations

import json

import pymupdf
from PySide6.QtCore import QBuffer, QIODevice

LESSON_NAME = "pdf-reader-lesson.json"

W, H = 842, 595          # A4 landscape
MARGIN = 36


def _png(img) -> bytes:
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def save_handout(lesson, path: str, progress=None) -> None:
    doc = pymupdf.open()
    dark = (0.063, 0.071, 0.094)
    old_captions = lesson.captions
    lesson.captions = False
    try:
        # title page: the opening picture, big
        page = doc.new_page(width=W, height=H)
        page.draw_rect(page.rect, color=None, fill=dark)
        first = lesson.lesson_steps[0]
        img = lesson.frame(first.t1 - 0.05)
        iw = W - 2 * MARGIN
        ih = iw * 9 / 16
        page.insert_image(pymupdf.Rect(MARGIN, 40, MARGIN + iw, 40 + ih), stream=_png(img))
        page.insert_textbox(pymupdf.Rect(MARGIN, 52 + ih, W - MARGIN, H - 20),
                            f"{len(lesson.lesson_steps)} steps · about {lesson.total / 60:.0f} min.  "
                            "Open this PDF in PDF Reader and choose Lesson → Play to watch it animated, with voice.",
                            fontsize=10, color=(0.75, 0.78, 0.84), align=pymupdf.TEXT_ALIGN_CENTER)
        n = len(lesson.lesson_steps)
        for i, st in enumerate(lesson.lesson_steps):
            page = doc.new_page(width=W, height=H)
            img = lesson.frame(max(st.t0, st.t1 - 0.05))
            iw = W - 2 * MARGIN
            ih = iw * 9 / 16
            top = 30
            page.insert_image(pymupdf.Rect(MARGIN, top, MARGIN + iw, top + ih), stream=_png(img))
            y = top + ih + 14
            title = st.title or f"Step {i + 1}"
            page.insert_text((MARGIN, y + 10), f"{i + 1}. {title}", fontsize=13, fontname="hebo", color=(0.1, 0.1, 0.12))
            page.insert_textbox(pymupdf.Rect(MARGIN, y + 18, W - MARGIN, H - 22), st.say, fontsize=11,
                                fontname="helv", color=(0.2, 0.22, 0.26))
            page.insert_text((W - MARGIN - 40, H - 14), f"{i + 2} / {n + 1}", fontsize=8, color=(0.55, 0.57, 0.6))
            if progress:
                progress(i + 1, n)
        doc.set_metadata({"title": lesson.title, "creator": "PDF Reader (lesson)"})
        doc.embfile_add(LESSON_NAME, json.dumps(lesson.script, ensure_ascii=False, indent=1).encode("utf-8"),
                        filename=LESSON_NAME, desc="Animated lesson: open in PDF Reader, Lesson → Play")
        doc.save(path, garbage=3, deflate=True)
    finally:
        lesson.captions = old_captions
        doc.close()


def lesson_in(doc: pymupdf.Document) -> dict | None:
    """The lesson script attached to a PDF, if any."""
    try:
        if LESSON_NAME in doc.embfile_names():
            return json.loads(doc.embfile_get(LESSON_NAME).decode("utf-8"))
    except Exception:
        return None
    return None
