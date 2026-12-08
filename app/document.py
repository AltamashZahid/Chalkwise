"""PDF document model: wraps a PyMuPDF document and owns every modification.

All coordinates passed to / returned from this class are *unrotated* PDF page
coordinates (points, origin top-left), which is what PyMuPDF uses for text
extraction and annotations. The viewer converts to on-screen ("display")
coordinates with to_display_* / from_display_point.
"""
from __future__ import annotations

import math
import os
import re
import tempfile
from contextlib import contextmanager

import pymupdf
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QImage, QTransform

from .recorder import Recorder


# Text extraction expands typographic ligatures ("fi" stored as one glyph), so search, selection,
# quotes, notes and the AI see "finding", not "ﬁnding".
WORD_FLAGS = pymupdf.TEXTFLAGS_WORDS & ~pymupdf.TEXT_PRESERVE_LIGATURES
TEXT_FLAGS = pymupdf.TEXTFLAGS_TEXT & ~pymupdf.TEXT_PRESERVE_LIGATURES
SEARCH_FLAGS = pymupdf.TEXTFLAGS_SEARCH & ~pymupdf.TEXT_PRESERVE_LIGATURES


class PasswordRequired(Exception):
    """Raised by PdfDocument.load when the file is encrypted."""


MARKUP_KINDS = ("highlight", "underline", "strikeout", "squiggly")
REPLAY_NAME = "pdf-reader-replay.zip"   # embedded file that carries the replay recording
VERTEX_TYPES = {"Ink", "Line", "Polygon", "PolyLine"}


def remove_embfile(doc: pymupdf.Document, name: str) -> None:
    """Remove one attached file. MuPDF's embfile_del can leave another attachment's name pointing at
    the deleted file's data (seen with two attachments), so rebuild the list without it instead."""
    names = doc.embfile_names()
    if name not in names:
        return
    keep = []
    for n in names:
        if n != name:
            info = doc.embfile_info(n)
            keep.append((n, doc.embfile_get(n), info.get("filename") or n, info.get("description") or ""))
    while doc.embfile_count():
        doc.embfile_del(0)
    for n, data, filename, desc in keep:
        doc.embfile_add(n, data, filename=filename, desc=desc)


def _bytes(doc: pymupdf.Document) -> bytes:
    # no_new_id keeps output stable so two snapshots of an unchanged doc compare equal
    return doc.tobytes(no_new_id=True)


def _skip_pdf_string(s: str, i: int) -> int:
    """s[i] == '(' -> index just past the matching ')' (handles nesting and escapes)."""
    depth = 0
    while i < len(s):
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return i


def _split_pdf_array(s: str) -> list[str]:
    """'[12 0 R <</Type/Annot ...>>]' -> ['12 0 R', '<</Type/Annot ...>>'] (top-level items only)."""
    body = s.strip()[1:-1]
    items, i, n = [], 0, len(body)
    while i < n:
        if body[i].isspace():
            i += 1
        elif body.startswith("<<", i):
            depth, j = 0, i
            while j < n:
                if body.startswith("<<", j):
                    depth += 1
                    j += 2
                elif body.startswith(">>", j):
                    depth -= 1
                    j += 2
                    if depth == 0:
                        break
                elif body[j] == "(":
                    j = _skip_pdf_string(body, j)
                elif body[j] == "<":          # hex string
                    j = body.find(">", j) + 1 or n
                else:
                    j += 1
            items.append(body[i:j])
            i = j
        else:
            m = re.match(r"\d+\s+\d+\s+R|\S+", body[i:])
            items.append(m.group(0))
            i += m.end()
    return items


def _lift_inline_annots(doc: pymupdf.Document) -> bool:
    """Annotations written inline in a page's /Annots array (PDFium does this) are valid PDF but
    have no xref, so MuPDF can't list, move or erase them. Turn each one into its own object."""
    changed = False
    for page in doc:
        kind, val = doc.xref_get_key(page.xref, "Annots")
        arr_xref = 0
        if kind == "xref":
            arr_xref = int(val.split()[0])
            val = doc.xref_object(arr_xref, compressed=True)
        elif kind != "array":
            continue
        if "<<" not in val:
            continue
        out = []
        for item in _split_pdf_array(val):
            if item.startswith("<<"):
                if not re.search(r"/P\s+\d+\s+\d+\s+R", item):
                    item = item[:-2] + f"/P {page.xref} 0 R>>"
                x = doc.get_new_xref()
                doc.update_object(x, item)
                item = f"{x} 0 R"
            out.append(item)
        new = "[" + " ".join(out) + "]"
        if arr_xref:
            doc.update_object(arr_xref, new)
        else:
            doc.xref_set_key(page.xref, "Annots", new)
        changed = True
    return changed


class PdfDocument(QObject):
    changed = Signal(object)  # list[int] of changed page indices, or None = all pages
    reloaded = Signal()       # whole document replaced / page structure changed
    flash = Signal(int, object)  # (page, unrotated Rect) of something just added/moved - for animations

    MAX_UNDO = 30
    MOVABLE_TYPES = {"Ink", "Line", "Square", "Circle", "FreeText", "Text", "Stamp", "Polygon", "PolyLine"}
    RESIZABLE_TYPES = MOVABLE_TYPES - {"Text"}
    ROTATABLE_TYPES = RESIZABLE_TYPES - {"FreeText"}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.doc: pymupdf.Document | None = None
        self.path: str | None = None
        self.modified = False
        self._undo: list[bytes] = []
        self._redo: list[bytes] = []
        self._words: dict[int, list] = {}
        self._mats: dict[int, tuple] = {}
        self._voice: dict[int, list] = {}
        self.reload_reason = "edit"  # "open" while a freshly opened document is being announced
        self.recorder = Recorder()   # records the session for "Replay my work"
        self.embed_replay = True     # save the recording inside the PDF
        self.replay_restored = False # True if the last load found a recording in the file

    # ------------------------------------------------------------------ basics
    @property
    def is_open(self) -> bool:
        return self.doc is not None

    @property
    def page_count(self) -> int:
        return self.doc.page_count if self.doc else 0

    @property
    def title(self) -> str:
        return os.path.basename(self.path) if self.path else "Untitled"

    def page_size(self, i: int) -> tuple[float, float]:
        r = self.doc[i].rect
        return r.width, r.height

    # --------------------------------------------------------- load / save
    def load(self, path: str, password: str | None = None) -> None:
        # Read into memory so the file is never locked and can be overwritten on save.
        with open(path, "rb") as f:
            data = f.read()
        doc = pymupdf.open(stream=data, filetype="pdf")
        if doc.needs_pass and not (password and doc.authenticate(password)):
            doc.close()
            raise PasswordRequired(path)
        self.path = os.path.abspath(path)
        self.modified = False
        self._undo.clear()
        self._redo.clear()
        self.replay_restored = False
        if _lift_inline_annots(doc):
            # PDFium-made files (our phone app, Chrome...) keep annotations inline; give them xrefs
            data = doc.tobytes(no_new_id=True)
            doc.close()
            doc = pymupdf.open(stream=data, filetype="pdf")
        blob = None
        if REPLAY_NAME in doc.embfile_names():
            # take our replay out of the document; it is put back on save
            try:
                blob = doc.embfile_get(REPLAY_NAME)
            except Exception:
                blob = None
            remove_embfile(doc, REPLAY_NAME)
            data = doc.tobytes(garbage=1, no_new_id=True)
            doc.close()
            doc = pymupdf.open(stream=data, filetype="pdf")
        elif password:
            data = _bytes(doc)
        self.recorder.reset(data)
        if blob:
            self.replay_restored = self.recorder.restore(blob, data)
        self._set_doc(doc, reason="open")

    def new_blank(self, width: float = 595, height: float = 842) -> None:
        """Start an empty one-page document - a blank canvas to paint on."""
        doc = pymupdf.open()
        doc.new_page(width=width, height=height)
        self.path = None
        self.modified = False
        self._undo.clear()
        self._redo.clear()
        self.recorder.reset(_bytes(doc))
        self._set_doc(doc, reason="open")

    def close(self) -> None:
        if self.doc:
            self.doc.close()
        self.doc = None
        self.path = None
        self.modified = False
        self._undo.clear()
        self._redo.clear()
        self.recorder.reset(None)
        self._clear_caches()
        self.reloaded.emit()

    def save(self, path: str | None = None) -> None:
        path = os.path.abspath(path or self.path)
        fd, tmp = tempfile.mkstemp(suffix=".pdf", dir=os.path.dirname(path))
        os.close(fd)
        rec = self.recorder
        try:
            if self.embed_replay and rec.start is not None and rec.has_content:
                # save a copy that carries the recording, so the live document stays clean
                out = pymupdf.open(stream=_bytes(self.doc), filetype="pdf")
                remove_embfile(out, REPLAY_NAME)
                out.embfile_add(REPLAY_NAME, rec.to_bytes(), filename=REPLAY_NAME,
                                desc="Drawing replay + narration recorded by PDF Reader")
                out.save(tmp, garbage=3, deflate=True)
                out.close()
            else:
                self.doc.save(tmp, garbage=3, deflate=True)
            os.replace(tmp, path)
        except Exception:
            if os.path.exists(tmp):
                os.remove(tmp)
            raise
        self.path = path
        self.modified = False

    def _set_doc(self, doc: pymupdf.Document, reason: str = "edit") -> None:
        old, self.doc = self.doc, doc
        if old is not None and old is not doc:
            old.close()
        self._clear_caches()
        self.reload_reason = reason
        try:
            self.reloaded.emit()
        finally:
            self.reload_reason = "edit"

    def _clear_caches(self) -> None:
        self._words.clear()
        self._mats.clear()
        self._voice.clear()

    # ------------------------------------------------------------ undo / redo
    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    def snapshot(self) -> None:
        """Call before modifying the document so the change can be undone."""
        self._push_undo(_bytes(self.doc))

    def _push_undo(self, data: bytes) -> None:
        self._undo.append(data)
        if len(self._undo) > self.MAX_UNDO:
            self._undo.pop(0)
        self._redo.clear()

    def _restore(self, data: bytes) -> None:
        self.modified = True
        doc = pymupdf.open(stream=data, filetype="pdf")
        self.recorder.keyframe(data)
        self._set_doc(doc)

    def _keyframe(self, page: int | None) -> None:
        """Record a full snapshot for a change the replay can't redraw stroke by stroke."""
        if self.recorder.active:
            self.recorder.keyframe(_bytes(self.doc), page)

    def undo(self) -> bool:
        if not self._undo:
            return False
        self._redo.append(_bytes(self.doc))
        self._restore(self._undo.pop())
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._undo.append(_bytes(self.doc))
        self._restore(self._redo.pop())
        return True

    def _touch(self, pages: list[int] | None) -> None:
        self.modified = True
        if pages is None:
            self._clear_caches()
        else:
            for i in pages:
                self._words.pop(i, None)
                self._voice.pop(i, None)
        self.changed.emit(pages)

    @contextmanager
    def transaction(self):
        """Wrap arbitrary user code (plugins / console). Records one undo step
        if the document changed, and refreshes the views."""
        if not self.doc:
            yield None
            return
        before = _bytes(self.doc)
        count = self.doc.page_count
        try:
            yield self.doc
        finally:
            if self.doc and not self.doc.is_closed and _bytes(self.doc) != before:
                self._push_undo(before)
                self.modified = True
                self._clear_caches()
                self._keyframe(None)
                if self.doc.page_count != count:
                    self.reloaded.emit()
                else:
                    self.changed.emit(None)

    # ------------------------------------------------------------ coordinates
    def _matrices(self, i: int):
        m = self._mats.get(i)
        if m is None:
            page = self.doc[i]
            m = self._mats[i] = (page.rotation_matrix, page.derotation_matrix)
        return m

    def to_display_rect(self, i: int, rect) -> QRectF:
        r = (pymupdf.Rect(rect) * self._matrices(i)[0]).normalize()
        return QRectF(r.x0, r.y0, r.width, r.height)

    def to_display_point(self, i: int, x: float, y: float) -> QPointF:
        p = pymupdf.Point(x, y) * self._matrices(i)[0]
        return QPointF(p.x, p.y)

    def from_display_point(self, i: int, x: float, y: float) -> tuple[float, float]:
        p = pymupdf.Point(x, y) * self._matrices(i)[1]
        return p.x, p.y

    # --------------------------------------------------------------- reading
    def render(self, i: int, scale: float, invert: bool = False) -> QImage:
        pix = self.doc[i].get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
        if invert:
            pix.invert_irect(pix.irect)
        img = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888)
        return img.copy()  # detach from PyMuPDF's buffer

    def words(self, i: int) -> list:
        """(x0, y0, x1, y1, word, block_no, line_no, word_no) tuples."""
        w = self._words.get(i)
        if w is None:
            w = self._words[i] = self.doc[i].get_text("words", flags=WORD_FLAGS)
        return w

    def search(self, text: str) -> list[tuple[int, pymupdf.Rect]]:
        hits = []
        for i in range(self.page_count):
            hits.extend((i, r) for r in self.doc[i].search_for(text, flags=SEARCH_FLAGS))
        return hits

    def span_at(self, i: int, x: float, y: float) -> dict | None:
        p = pymupdf.Point(x, y)
        for block in self.doc[i].get_text("dict")["blocks"]:
            if block.get("type") != 0:
                continue
            for line in block["lines"]:
                for span in line["spans"]:
                    if span["text"].strip() and pymupdf.Rect(span["bbox"]).contains(p):
                        return span
        return None

    def toc(self) -> list:
        return self.doc.get_toc() if self.doc else []

    # ------------------------------------------------------------ annotations
    def _annot_info(self, i: int, a) -> dict:
        return {
            "page": i,
            "xref": a.xref,
            "type": a.type[1],
            "content": a.info.get("content", ""),
            "subject": a.info.get("subject", ""),
            "rect": pymupdf.Rect(a.rect),
            "color": (a.colors or {}).get("stroke") or (a.colors or {}).get("fill"),
        }

    def annot_at(self, i: int, x: float, y: float) -> dict | None:
        p = pymupdf.Point(x, y)
        found = None
        for a in self.doc[i].annots():
            if (a.rect + (-3, -3, 3, 3)).contains(p):
                found = self._annot_info(i, a)  # keep last = topmost
        return found

    def annotations(self) -> list[dict]:
        out = []
        for i in range(self.page_count):
            page = self.doc[i]
            for a in page.annots():
                info = self._annot_info(i, a)
                if info["type"] in ("Highlight", "Underline", "StrikeOut", "Squiggly"):
                    info["text"] = page.get_text("text", clip=a.rect, flags=TEXT_FLAGS).strip()
                out.append(info)
        return out

    def add_markup(self, i: int, kind: str, rects: list, color, text: str = "", subject: str = "") -> None:
        self.snapshot()
        page = self.doc[i]
        quads = [pymupdf.Rect(r).quad for r in rects]
        add = {
            "highlight": page.add_highlight_annot,
            "underline": page.add_underline_annot,
            "strikeout": page.add_strikeout_annot,
            "squiggly": page.add_squiggly_annot,
        }[kind]
        annot = add(quads)
        annot.set_colors(stroke=color)
        if subject:         # case label (Facts, Issue, Holding…): kept in the standard /Subj field
            annot.set_info(subject=subject)
        annot.update()
        self._done(i, annot.rect, draw=("markup", annot.xref, dict(
            kind=kind, rects=[tuple(pymupdf.Rect(r)) for r in rects], color=tuple(color))))

    def _done(self, i: int, rect=None, draw=None, recorded: bool = False) -> None:
        """Finish an edit. draw=(kind, xref, data) records an animatable drawing for the replay;
        otherwise (unless the caller already recorded it) the change becomes a replay keyframe."""
        if draw:
            self.recorder.drawn(draw[0], i, draw[1], **draw[2])
            self._tag_time(draw[1], self.recorder.now())
        elif not recorded:
            self._keyframe(i)
        self._touch([i])
        if rect is not None:
            self.flash.emit(i, pymupdf.Rect(rect))

    def add_note(self, i: int, x: float, y: float, text: str, color) -> None:
        self.snapshot()
        page = self.doc[i]
        annot = page.add_text_annot((x, y), text, icon="Comment")
        annot.set_colors(stroke=color)
        annot.update()
        self._done(i, annot.rect, draw=("note", annot.xref, dict(rect=tuple(annot.rect), color=tuple(color))))

    def add_textbox(self, i: int, rect, text: str, fontsize: float = 12, fill=None) -> None:
        self.snapshot()
        page = self.doc[i]
        annot = page.add_freetext_annot(
            pymupdf.Rect(rect), text, fontsize=fontsize, text_color=(0, 0, 0),
            fill_color=fill, border_width=0.5, rotate=page.rotation,
        )
        annot.update()
        self._done(i, annot.rect, draw=("textbox", annot.xref, dict(
            rect=tuple(pymupdf.Rect(rect)), text=text, fontsize=fontsize, fill=tuple(fill) if fill else None)))

    def add_ink(self, i: int, points: list[tuple[float, float]], color, width: float = 2,
                opacity: float = 1.0) -> None:
        """Freehand stroke (pen, or marker when opacity < 1)."""
        self.snapshot()
        page = self.doc[i]
        annot = page.add_ink_annot([points])
        annot.set_colors(stroke=color)
        annot.set_border(width=width)
        if opacity < 1:
            annot.set_opacity(opacity)
        annot.update()
        self._done(i, annot.rect, draw=("ink", annot.xref, dict(
            points=[tuple(p) for p in points], color=tuple(color), width=width, opacity=opacity)))

    def add_shape(self, i: int, kind: str, p0, p1, color, width: float = 2, fill=None) -> None:
        """kind: 'line' | 'arrow' | 'rect' | 'ellipse'. Points are unrotated page coords."""
        self.snapshot()
        page = self.doc[i]
        if kind in ("line", "arrow"):
            annot = page.add_line_annot(p0, p1)
            if kind == "arrow":
                annot.set_line_ends(pymupdf.PDF_ANNOT_LE_NONE, pymupdf.PDF_ANNOT_LE_CLOSED_ARROW)
            annot.set_colors(stroke=color, fill=color)
        else:
            rect = pymupdf.Rect(p0, p1).normalize()
            annot = (page.add_rect_annot if kind == "rect" else page.add_circle_annot)(rect)
            annot.set_colors(stroke=color, fill=fill)
        annot.set_border(width=width)
        annot.update()
        self._done(i, annot.rect, draw=("shape", annot.xref, dict(
            kind=kind, p0=tuple(p0), p1=tuple(p1), color=tuple(color), width=width,
            fill=tuple(fill) if fill else None)))

    def add_image(self, i: int, rect, data: bytes) -> None:
        """Place an image (PNG/JPEG/... bytes) as a stamp annotation, so it can be moved and erased."""
        self.snapshot()
        page = self.doc[i]
        annot = page.add_stamp_annot(pymupdf.Rect(rect), stamp=data)
        annot.update()
        self._done(i, annot.rect, draw=("image", annot.xref, dict(rect=tuple(annot.rect), data=data)))

    # ------------------------------------------------------------ links to the narration
    # Every drawing is tagged with the recording session and the moment it was drawn, so
    # clicking it later can play what was being said. Tags live in the PDF and survive saving.
    def _tag_time(self, xref: int, t: float | None) -> None:
        if t is None or self.recorder.start is None:
            return
        self.doc.xref_set_key(xref, "PRt", f"{t:.3f}")
        self.doc.xref_set_key(xref, "PRs", f"({self.recorder.session})")

    def annot_time(self, xref: int) -> float | None:
        """Recording time this annotation was drawn, if it belongs to the current recording."""
        try:
            typ, sess = self.doc.xref_get_key(xref, "PRs")
            if typ != "string" or sess != self.recorder.session:
                return None
            return float(self.doc.xref_get_key(xref, "PRt")[1])
        except (ValueError, TypeError):
            return None

    def voice_marks(self, i: int) -> list[tuple[int, object, float]]:
        """(xref, rect, time) of annotations on page i that belong to the current recording."""
        marks = self._voice.get(i)
        if marks is None:
            marks = []
            page = self.doc[i]
            for a in page.annots():
                t = self.annot_time(a.xref)
                if t is not None:
                    marks.append((a.xref, pymupdf.Rect(a.rect), t))
            self._voice[i] = marks
        return marks

    def marks_near(self, t: float, window: float = 4.0) -> list[tuple[int, object]]:
        """(page, rect) of drawings made within `window` seconds of recording time t, closest first."""
        found = []
        for i in range(self.page_count):
            for _x, r, at in self.voice_marks(i):
                if abs(at - t) <= window:
                    found.append((abs(at - t), i, r))
        return [(i, r) for _, i, r in sorted(found, key=lambda f: f[0])]

    # ------------------------------------------------------------ move / resize / rotate
    def annot_info(self, i: int, xref: int) -> dict | None:
        page = self.doc[i]
        a = page.load_annot(xref)
        return self._annot_info(i, a) if a else None

    @staticmethod
    def _copy_style(src: dict, new) -> None:
        colors = src["colors"]
        new.set_colors(stroke=colors.get("stroke") or None, fill=colors.get("fill") or None)
        if src["width"] and src["width"] > 0:
            new.set_border(width=src["width"])
        if src["opacity"] is not None and 0 <= src["opacity"] < 1:
            new.set_opacity(src["opacity"])
        if src["content"]:
            new.set_info(content=src["content"])
        new.update()

    @staticmethod
    def _style_of(a) -> dict:
        return {"colors": a.colors or {}, "width": (a.border or {}).get("width", 1), "opacity": a.opacity,
                "content": a.info.get("content", ""), "ends": a.line_ends, "kind": a.type[1]}

    def _rebuild_vertices(self, page, a, fn):
        """Ink / Line / Polygon have no settable geometry: recreate them with every vertex mapped by fn."""
        st, verts = self._style_of(a), a.vertices
        page.delete_annot(a)
        kind = st["kind"]
        if kind == "Ink":
            new = page.add_ink_annot([[fn(x, y) for x, y in s] for s in verts])
        elif kind == "Line":
            new = page.add_line_annot(fn(*verts[0]), fn(*verts[-1]))
            if st["ends"]:
                new.set_line_ends(*st["ends"])
        elif kind == "Polygon":
            new = page.add_polygon_annot([fn(x, y) for x, y in verts])
        else:
            new = page.add_polyline_annot([fn(x, y) for x, y in verts])
        self._copy_style(st, new)
        return new

    def _shape_to_polygon(self, page, a, fn):
        """A rectangle/ellipse can't be rotated, so it becomes a polygon with the same look."""
        st = self._style_of(a)
        r = pymupdf.Rect(a.rect)
        inset = (st["width"] or 1) / 2
        r = r + (inset, inset, -inset, -inset)
        if st["kind"] == "Square":
            pts = [(r.x0, r.y0), (r.x1, r.y0), (r.x1, r.y1), (r.x0, r.y1)]
        else:
            cx, cy, rx, ry = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2, r.width / 2, r.height / 2
            pts = [(cx + rx * math.cos(t), cy + ry * math.sin(t)) for t in (2 * math.pi * n / 72 for n in range(72))]
        page.delete_annot(a)
        new = page.add_polygon_annot([fn(x, y) for x, y in pts])
        self._copy_style(st, new)
        return new

    # images remember their original picture + angle, so repeated rotation never loses quality
    def _stamp_source(self, a):
        doc = self.doc
        typ, val = doc.xref_get_key(a.xref, "PRSrc")
        if typ == "xref":
            try:
                src = int(val.split()[0])
                angle = float(doc.xref_get_key(a.xref, "PRAngle")[1])
                w, h = (float(v) for v in doc.xref_get_key(a.xref, "PRSize")[1].strip("[]").split())
                return src, doc.xref_stream(src), angle, w, h
            except (ValueError, TypeError, IndexError):
                pass
        pix = a.get_pixmap(matrix=pymupdf.Matrix(2, 2), alpha=True)
        data = pix.tobytes("png")
        src = doc.get_new_xref()
        doc.update_object(src, "<<>>")
        doc.update_stream(src, data)
        return src, data, 0.0, a.rect.width, a.rect.height

    def _tag_stamp(self, xref: int, src: int, angle: float, w: float, h: float) -> None:
        self.doc.xref_set_key(xref, "PRSrc", f"{src} 0 R")
        self.doc.xref_set_key(xref, "PRAngle", f"{angle:g}")
        self.doc.xref_set_key(xref, "PRSize", f"[{w:g} {h:g}]")

    def _rotate_stamp(self, page, a, angle: float):
        src, data, total, w, h = self._stamp_source(a)
        total = (total + angle) % 360
        c = (a.rect.tl + a.rect.br) / 2
        img = QImage.fromData(data)
        if abs(total) > 0.01:
            img = img.transformed(QTransform().rotate(total), Qt.TransformationMode.SmoothTransformation)
        rad = math.radians(total)
        bw = abs(w * math.cos(rad)) + abs(h * math.sin(rad))
        bh = abs(w * math.sin(rad)) + abs(h * math.cos(rad))
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        img.save(buf, "PNG")
        content = a.info.get("content", "")
        page.delete_annot(a)
        new = page.add_stamp_annot(pymupdf.Rect(c.x - bw / 2, c.y - bh / 2, c.x + bw / 2, c.y + bh / 2), stamp=bytes(ba))
        if content:
            new.set_info(content=content)
        new.update()
        self._tag_stamp(new.xref, src, total, w, h)
        return new

    def move_annot(self, i: int, xref: int, dx: float, dy: float) -> int:
        """Returns the annotation's (possibly new) xref."""
        self.snapshot()
        animatable = self.recorder.can_animate([xref])
        t = self.annot_time(xref)
        page = self.doc[i]
        a = page.load_annot(xref)
        if a.type[1] in VERTEX_TYPES:
            a = self._rebuild_vertices(page, a, lambda x, y: (x + dx, y + dy))
        else:
            a.set_rect(a.rect + (dx, dy, dx, dy))
            a.update()
        if animatable:
            self.recorder.moved(i, xref, a.xref, dx, dy)
        new = a.xref
        if new != xref:
            self._tag_time(new, t)
        self._done(i, a.rect, recorded=animatable)
        return new

    def transform_annot(self, i: int, xref: int, new_rect=None, angle: float = 0.0) -> int:
        """Resize to new_rect (unrotated page coords) and/or rotate by `angle` degrees clockwise
        about the centre. Returns the annotation's (possibly new) xref."""
        self.snapshot()
        animatable = self.recorder.can_animate([xref])
        t = self.annot_time(xref)
        page = self.doc[i]
        a = page.load_annot(xref)
        kind = a.type[1]
        old = pymupdf.Rect(a.rect)
        if new_rect is not None:
            n = pymupdf.Rect(new_rect).normalize()
            sx, sy = n.width / (old.width or 1), n.height / (old.height or 1)
            if kind in VERTEX_TYPES:
                # map the vertices' own box so that, with the stroke padding added back, the result fills n
                pts = [p for s in a.vertices for p in s] if kind == "Ink" else list(a.vertices)
                vx0, vy0 = min(p[0] for p in pts), min(p[1] for p in pts)
                vx1, vy1 = max(p[0] for p in pts), max(p[1] for p in pts)
                tx0, ty0 = n.x0 + (vx0 - old.x0), n.y0 + (vy0 - old.y0)
                tx1, ty1 = n.x1 - (old.x1 - vx1), n.y1 - (old.y1 - vy1)
                kx = (tx1 - tx0) / (vx1 - vx0) if vx1 > vx0 and tx1 > tx0 else sx
                ky = (ty1 - ty0) / (vy1 - vy0) if vy1 > vy0 and ty1 > ty0 else sy
                a = self._rebuild_vertices(page, a, lambda x, y: (tx0 + (x - vx0) * kx, ty0 + (y - vy0) * ky))
            else:
                if kind == "Stamp" and self.doc.xref_get_key(a.xref, "PRSrc")[0] == "xref":
                    src, _, ang, w, h = self._stamp_source(a)
                    self._tag_stamp(a.xref, src, ang, w * sx, h * sy)
                a.set_rect(n)
                a.update()
        if angle:
            cx, cy = (old.x0 + old.x1) / 2, (old.y0 + old.y1) / 2
            co, si = math.cos(math.radians(angle)), math.sin(math.radians(angle))

            def rot(x, y):
                return cx + (x - cx) * co - (y - cy) * si, cy + (x - cx) * si + (y - cy) * co

            kind = a.type[1]
            if kind in VERTEX_TYPES:
                a = self._rebuild_vertices(page, a, rot)
            elif kind in ("Square", "Circle"):
                a = self._shape_to_polygon(page, a, rot)
            elif kind == "Stamp":
                a = self._rotate_stamp(page, a, angle)
        if animatable:
            self.recorder.transformed(i, xref, a.xref, old, new_rect, angle)
        new = a.xref
        if new != xref:
            self._tag_time(new, t)
        self._done(i, a.rect, recorded=animatable)
        return new

    def delete_annot(self, i: int, xref: int) -> None:
        self.delete_annots(i, [xref])

    def delete_annots(self, i: int, xrefs) -> None:
        self.snapshot()
        xrefs = list(xrefs)
        animatable = self.recorder.can_animate(xrefs)
        page = self.doc[i]
        for xref in xrefs:
            annot = page.load_annot(xref)
            if annot:
                page.delete_annot(annot)
        if animatable:
            self.recorder.erased(i, xrefs)
        else:
            self._keyframe(i)
        self._touch([i])

    def set_annot_content(self, i: int, xref: int, text: str) -> None:
        self.snapshot()
        page = self.doc[i]
        annot = page.load_annot(xref)
        annot.set_info(content=text)
        annot.update()
        self._keyframe(i)
        self._touch([i])

    def set_annot_color(self, i: int, xref: int, color) -> None:
        self.snapshot()
        page = self.doc[i]
        annot = page.load_annot(xref)
        kind = annot.type[1]
        if kind == "FreeText":
            annot.update(fill_color=color)
        elif kind == "Stamp":
            pass  # images have no colour
        else:
            fill = color if kind == "Line" or (annot.colors or {}).get("fill") else None
            annot.set_colors(stroke=color, fill=fill)
            annot.update()
        self._done(i, annot.rect)

    # ------------------------------------------------------------ text editing
    @staticmethod
    def _base14_font(span: dict) -> str:
        name = span.get("font", "").lower()
        flags = span.get("flags", 0)
        bold = bool(flags & 16) or "bold" in name
        italic = bool(flags & 2) or "italic" in name or "oblique" in name
        if flags & 8 or "courier" in name or "mono" in name:
            names = ("cour", "cobo", "coit", "cobi")
        elif flags & 4 or "times" in name:
            names = ("tiro", "tibo", "tiit", "tibi")
        else:
            names = ("helv", "hebo", "heit", "hebi")
        return names[bold + 2 * italic]

    def replace_span(self, i: int, span: dict, new_text: str) -> None:
        """Erase a run of page text and write new text in its place.
        The original embedded font can't be reused, so a similar standard font is used."""
        self.snapshot()
        page = self.doc[i]
        r = pymupdf.Rect(span["bbox"])
        pad = r.height * 0.15  # shrink vertically so neighbouring lines survive
        page.add_redact_annot(pymupdf.Rect(r.x0, r.y0 + pad, r.x1, r.y1 - pad))
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
        if new_text:
            page.insert_text(span["origin"], new_text, fontsize=span["size"],
                             fontname=self._base14_font(span),
                             color=pymupdf.sRGB_to_pdf(span["color"]),
                             rotate=page.rotation)
        self._keyframe(i)
        self._touch([i])

    def insert_text(self, i: int, x: float, y: float, text: str, fontsize: float = 12, color=(0, 0, 0)) -> None:
        self.snapshot()
        page = self.doc[i]
        page.insert_text((x, y), text, fontsize=fontsize, fontname="helv", color=color,
                         rotate=page.rotation)
        self._keyframe(i)
        self._touch([i])

    # ------------------------------------------------------------ page ops
    def _structure_changed(self, page: int | None) -> None:
        self.modified = True
        self._clear_caches()
        self._keyframe(page)
        self.reloaded.emit()

    def rotate_page(self, i: int, delta: int) -> None:
        self.snapshot()
        page = self.doc[i]
        page.set_rotation((page.rotation + delta) % 360)
        self._structure_changed(i)

    def delete_page(self, i: int) -> None:
        if self.page_count <= 1:
            return
        self.snapshot()
        self.doc.delete_page(i)
        self._structure_changed(min(i, self.page_count - 1))

    def insert_blank_page(self, after: int) -> None:
        self.snapshot()
        w, h = self.page_size(after) if self.page_count else (595, 842)
        self.doc.new_page(after + 1, width=w, height=h)
        self._structure_changed(after + 1)
