"""Replay my work: turns the Recorder's events into an animation.

ReplayRenderer.frame(t) draws the replay at any time t (seconds). Because each frame is
computed from scratch, the player can scrub freely and the exporter can write
frames at any rate.

Without narration the steps play back-to-back with short pauses. With narration the replay
follows real time (so the drawing matches what you were saying), except that long silent
pauses are shortened.
"""
from __future__ import annotations

import base64
import json
import math
import os
from bisect import bisect_right
import subprocess
import tempfile
from collections import OrderedDict
from dataclasses import dataclass

import pymupdf
from PySide6.QtCore import QEasingCurve, QElapsedTimer, QPointF, QRectF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPolygonF, QTransform
try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
except ImportError:         # Linux without libpulse: replays play silently
    QAudioOutput = QMediaPlayer = None
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QProgressDialog, QPushButton,
    QSlider, QVBoxLayout, QWidget,
)

from . import audio
from .animations import Anim, tween
from .recorder import DRAW_KINDS, Event

INTRO, OUTRO, GAP, TURN = 0.8, 1.6, 0.22, 0.6
MAX_SILENCE = 2.5   # narrated replays: silent pauses longer than this are shortened to it
BG = QColor("#2b2d31")
_out_back = QEasingCurve(QEasingCurve.Type.OutBack)
_in_out = QEasingCurve(QEasingCurve.Type.InOutCubic)
_out_cubic = QEasingCurve(QEasingCurve.Type.OutCubic)

KIND_LABEL = {"ink": "Pen", "shape": "Shape", "markup": "Highlight", "note": "Note", "textbox": "Text box",
              "image": "Image", "move": "Move", "transform": "Resize / rotate", "erase": "Erase",
              "keyframe": "Edit"}


def clamp(x, lo=0.0, hi=1.0):
    return lo if x < lo else hi if x > hi else x


def _polyline_length(pts) -> float:
    return sum(math.dist(pts[k], pts[k + 1]) for k in range(len(pts) - 1))


def _partial(pts, frac: float) -> list[QPointF]:
    """First `frac` (0..1) of a polyline, by length."""
    if not pts:
        return []
    if frac >= 1:
        return [QPointF(*p) for p in pts]
    target = _polyline_length(pts) * frac
    out = [QPointF(*pts[0])]
    for k in range(len(pts) - 1):
        a, b = pts[k], pts[k + 1]
        seg = math.dist(a, b)
        if seg >= target:
            t = target / seg if seg else 0
            out.append(QPointF(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
            return out
        target -= seg
        out.append(QPointF(*b))
    return out


def _qc(rgb, alpha: float = 1.0) -> QColor:
    c = QColor.fromRgbF(*rgb[:3])
    c.setAlphaF(clamp(alpha))
    return c


@dataclass
class Seg:
    start: float
    turn: float      # page-turn time before the event itself
    dur: float
    page: int
    ev: Event


def _lerp_rect(a, b, e) -> QRectF:
    r = [a[k] + (b[k] - a[k]) * e for k in range(4)]
    return QRectF(QPointF(r[0], r[1]), QPointF(r[2], r[3]))


def _transform_delta(d: dict, e: float) -> QTransform:
    """Page-space transform for a resize/rotate event at eased progress e (0..1)."""
    T = QTransform()
    r0 = d["rect0"]
    if d.get("rect1"):
        cur = _lerp_rect(r0, d["rect1"], e)
        w0, h0 = (r0[2] - r0[0]) or 1, (r0[3] - r0[1]) or 1
        T = (QTransform.fromTranslate(-r0[0], -r0[1]) * QTransform.fromScale(cur.width() / w0, cur.height() / h0)
             * QTransform.fromTranslate(cur.left(), cur.top()))
    if d.get("angle"):
        cx, cy = (r0[0] + r0[2]) / 2, (r0[1] + r0[3]) / 2
        T = T * QTransform.fromTranslate(-cx, -cy) * QTransform().rotate(d["angle"] * e) * QTransform.fromTranslate(cx, cy)
    return T


class ReplayRenderer:
    def __init__(self, start: bytes, events: list[Event], width: int = 800, clips: list[dict] | None = None):
        self.events = events
        self.clips = list(clips or [])
        self.narrated = bool(self.clips)
        self._track: bytes | None = None
        self._snap_bytes = [start] + [e.data["snapshot"] for e in events if e.kind == "keyframe"]
        self._docs: dict[int, pymupdf.Document] = {}
        self._base: dict[tuple, tuple] = {}
        self._images: dict[int, QImage] = {}

        first = self._doc(0)
        r = first[0].rect if first.page_count else pymupdf.Rect(0, 0, 595, 842)
        aspect = clamp(r.height / r.width, 0.5, 1.6)
        self.width = width - width % 4                        # rgb24 rows stay 4-byte aligned
        self.height = int(self.width * aspect) // 2 * 2      # even, for H.264
        self._build_timeline()
        self.captions = self.has_transcript   # draw subtitles into the frames

    # ---------------------------------------------------------------- timeline
    @staticmethod
    def _duration(ev: Event) -> float:
        d = ev.data
        if ev.kind == "ink":
            return clamp(_polyline_length(d["points"]) / 450, 0.35, 2.2)
        if ev.kind == "markup":
            return clamp(0.2 + sum(r[2] - r[0] for r in d["rects"]) / 700, 0.35, 1.6)
        if ev.kind == "textbox":
            return clamp(0.5 + len(d["text"]) * 0.035, 0.6, 2.5)
        if ev.kind == "keyframe" and d.get("quiet"):
            return 0.05
        return {"shape": 0.75, "note": 0.5, "image": 0.7, "move": 0.7, "transform": 0.7, "erase": 0.5,
                "keyframe": 0.7}.get(ev.kind, 0.5)

    def _build_timeline(self):
        if self.narrated:
            self._build_narrated()
            return
        self.clip_starts = []
        self.segs: list[Seg] = []
        t = INTRO
        page = next((e.page for e in self.events if e.page is not None), 0)
        self.first_page = page
        for ev in self.events:
            p = ev.page if ev.page is not None else page
            turn = TURN if p != page else 0.0
            dur = self._duration(ev)
            self.segs.append(Seg(t, turn, dur, p, ev))
            t += turn + dur + GAP
            page = p
        self.total = t + OUTRO

    def _build_narrated(self):
        """Real-time timeline: steps finish when they really finished, clips play when they were
        spoken; only silent gaps longer than MAX_SILENCE are squeezed."""
        evs = self.events
        durs = [self._duration(e) for e in evs]
        spans = [(c["t"], c["t"] + c["dur"]) for c in self.clips]
        pts = sorted({e.t - d for e, d in zip(evs, durs)} | {e.t for e in evs}
                     | {a for a, _ in spans} | {b for _, b in spans})
        xs, ys = [pts[0]], [INTRO]
        for a, b in zip(pts, pts[1:]):
            mid = (a + b) / 2
            spoken = any(ca <= mid <= cb for ca, cb in spans)
            xs.append(b)
            ys.append(ys[-1] + ((b - a) if spoken else min(b - a, MAX_SILENCE)))

        def m(x):
            if len(xs) == 1:
                return ys[0] + (x - xs[0])
            k = max(0, min(bisect_right(xs, x) - 1, len(xs) - 2))
            x0, x1, y0, y1 = xs[k], xs[k + 1], ys[k], ys[k + 1]
            return y0 + (x - x0) * ((y1 - y0) / (x1 - x0) if x1 > x0 else 1)

        self.segs = []
        page = next((e.page for e in evs if e.page is not None), 0)
        self.first_page = page
        prev_end = INTRO
        for ev, d in zip(evs, durs):
            p = ev.page if ev.page is not None else page
            end = m(ev.t)
            start = max(m(ev.t - d), prev_end)
            dur = max(end - start, 0.15)
            turn = 0.0
            if p != page:
                turn = min(TURN, start - prev_end)
                if turn < 0.2:   # no room to slide: cut straight to the page
                    turn = 0.0
            self.segs.append(Seg(start - turn, turn, dur, p, ev))
            prev_end = start + dur
            page = p
        self.clip_starts = [m(a) for a, _ in spans]
        self.total = max([prev_end] + [m(b) for _, b in spans]) + OUTRO

    # ---------------------------------------------------------------- transcript / captions
    @property
    def has_transcript(self) -> bool:
        return any(c.get("segments") for c in self.clips)

    def transcript(self) -> list[tuple[float, float, str]]:
        """(replay start, replay end, text) for every caption line."""
        out = []
        for start, c in zip(self.clip_starts, self.clips):
            for a, b, text in c.get("segments") or []:
                out.append((start + a, start + b, text))
        return sorted(out)

    def caption_at(self, t: float):
        """(text, opacity) of the caption showing at replay time t, or None."""
        for a, b, text in self.transcript():
            if a - 0.1 <= t <= b + 0.35:
                fade = clamp(min((t - a + 0.1) / 0.15, (b + 0.35 - t) / 0.2))
                return text, fade
        return None

    def vtt(self, speed: float = 1.0) -> str:
        def ts(x):
            x = max(0.0, x / speed)
            return f"{int(x // 3600):02d}:{int(x % 3600 // 60):02d}:{x % 60:06.3f}"
        cues = [f"{ts(a)} --> {ts(b + 0.3)}\n{text}" for a, b, text in self.transcript()]
        return "WEBVTT\n\n" + "\n\n".join(cues) + "\n"

    def steps(self) -> list[tuple[float, str, int]]:
        """(replay time, label, page) of each visible step."""
        return [(seg.start + seg.turn, KIND_LABEL.get(seg.ev.kind, seg.ev.kind), seg.page)
                for seg in self.segs if not (seg.ev.kind == "keyframe" and seg.ev.data.get("quiet"))]

    def audio_track(self) -> bytes | None:
        """One WAV covering the whole replay with every narration clip in place (cached)."""
        if not self.narrated:
            return None
        if self._track is None:
            self._track = audio.build_track(
                [(s, c["wav"]) for s, c in zip(self.clip_starts, self.clips)], self.total)
        return self._track

    def step_at(self, t: float) -> int:
        """Number of steps started at time t (for the UI)."""
        return sum(1 for s in self.segs if s.start <= t)

    # ---------------------------------------------------------------- state at time t
    def _state(self, t: float):
        snap, page = 0, self.first_page
        items: OrderedDict = OrderedDict()
        trans = None
        active = None
        for seg in self.segs:
            if t < seg.start:
                break
            if seg.turn and t < seg.start + seg.turn:
                trans = ("turn", page, seg.page, _in_out.valueForProgress((t - seg.start) / seg.turn))
                break
            page = seg.page
            ev, d = seg.ev, seg.ev.data
            p = clamp((t - seg.start - seg.turn) / seg.dur)
            if ev.kind == "keyframe":
                if p < 1:
                    trans = ("fade", snap, items, _in_out.valueForProgress(p))
                snap += 1
                items = OrderedDict()
            elif ev.kind in DRAW_KINDS:
                items[d["xref"]] = {"ev": ev, "page": seg.page, "p": p, "tf": QTransform(), "vanish": 0.0}
            elif ev.kind in ("move", "transform"):
                it = items.pop(d["old"], None)
                if it:
                    e = _in_out.valueForProgress(p)
                    delta = (QTransform.fromTranslate(d["dx"] * e, d["dy"] * e) if ev.kind == "move"
                             else _transform_delta(d, e))
                    items[d["new"]] = dict(it, tf=it["tf"] * delta)
            elif ev.kind == "erase":
                for x in d["xrefs"]:
                    if x in items:
                        if p >= 1:
                            del items[x]
                        else:
                            items[x] = dict(items[x], vanish=p)
            if p < 1:
                active = (ev, p, seg.page)
        return snap, page, items, trans, active

    # ---------------------------------------------------------------- rendering
    def _doc(self, idx: int) -> pymupdf.Document:
        if idx not in self._docs:
            self._docs[idx] = pymupdf.open(stream=self._snap_bytes[idx], filetype="pdf")
        return self._docs[idx]

    def _page_base(self, snap: int, page: int):
        """(page image, unrotated-points -> canvas transform, page rect on canvas)."""
        doc = self._doc(min(snap, len(self._snap_bytes) - 1))
        page = max(0, min(page, doc.page_count - 1))
        key = (snap, page)
        if key not in self._base:
            pg = doc[page]
            r = pg.rect
            m = 28
            s = min((self.width - 2 * m) / r.width, (self.height - 2 * m) / r.height)
            ox, oy = (self.width - r.width * s) / 2, (self.height - r.height * s) / 2
            pix = pg.get_pixmap(matrix=pymupdf.Matrix(s, s), alpha=False)
            page_img = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888)
            rect = QRectF(ox, oy, pix.width, pix.height)
            # pre-compose background + shadow + page once; each frame just copies it
            canvas = QImage(self.width, self.height, QImage.Format.Format_RGB888)
            canvas.fill(BG)
            p = QPainter(canvas)
            p.fillRect(rect.translated(3, 4), QColor(0, 0, 0, 90))
            p.drawImage(rect.topLeft(), page_img)
            p.end()
            rm = pg.rotation_matrix
            tr = QTransform(rm.a, rm.b, rm.c, rm.d, rm.e, rm.f) * QTransform.fromScale(s, s) * QTransform.fromTranslate(ox, oy)
            self._base[key] = (canvas, tr, rect)
        return self._base[key]

    def _image(self, ev: Event) -> QImage:
        k = id(ev)
        if k not in self._images:
            self._images[k] = QImage.fromData(ev.data["data"])
        return self._images[k]

    def _composite(self, snap, page, items, active=None) -> QImage:
        base, tr, rect = self._page_base(snap, page)
        img = base.copy()
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setClipRect(rect)
        p.setTransform(tr)
        tip = None
        for it in items.values():
            if it["page"] == page:
                t = self._draw_item(p, it)
                if active and it["ev"] is active[0]:
                    tip = t
        p.resetTransform()
        p.setClipping(False)
        if tip is not None and active[1] < 1:
            self._draw_pencil(p, tr.map(tip))
        p.end()
        return img

    def frame(self, t: float) -> QImage:
        snap, page, items, trans, active = self._state(t)
        if trans and trans[0] == "turn":
            _, a, b, q = trans
            A, B = self._composite(snap, a, items), self._composite(snap, b, items)
            out = QImage(self.width, self.height, QImage.Format.Format_RGB888)
            out.fill(BG)
            p = QPainter(out)
            direction = 1 if b > a else -1
            p.drawImage(QPointF(-q * self.width * direction, 0), A)
            p.drawImage(QPointF((1 - q) * self.width * direction, 0), B)
        elif trans and trans[0] == "fade":
            _, old_snap, old_items, q = trans
            out = self._composite(old_snap, page, old_items)
            p = QPainter(out)
            p.setOpacity(q)
            p.drawImage(0, 0, self._composite(snap, page, items))
            p.setOpacity(1)
        else:
            out = self._composite(snap, page, items, active)
            p = QPainter(out)
        self._draw_progress(p, t, active)
        if self.captions:
            self._draw_caption(p, t)
        p.end()
        return out

    def _draw_caption(self, p: QPainter, t: float):
        cap = self.caption_at(t)
        if not cap:
            return
        text, alpha = cap
        f = QFont()
        f.setPixelSize(max(14, self.width // 38))
        f.setWeight(QFont.Weight.DemiBold)
        p.setFont(f)
        maxw = self.width * 0.86
        br = p.fontMetrics().boundingRect(QRectF(0, 0, maxw, 400).toRect(),
                                          int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap), text)
        box = QRectF((self.width - br.width()) / 2 - 12, self.height - 40 - br.height() - 10,
                     br.width() + 24, br.height() + 12)
        p.save()
        p.setOpacity(alpha)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(15, 17, 22, 200))
        p.drawRoundedRect(box, 8, 8)
        p.setPen(QColor("white"))
        p.drawText(box, int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap), text)
        p.restore()

    def _draw_progress(self, p: QPainter, t: float, active):
        frac = clamp(t / self.total) if self.total else 1
        p.fillRect(QRectF(0, self.height - 4, self.width, 4), QColor(255, 255, 255, 40))
        p.fillRect(QRectF(0, self.height - 4, self.width * frac, 4), QColor(90, 160, 255))
        n = self.step_at(t)
        if n:
            label = f"Step {n}/{len(self.segs)}"
            if active:
                label += f"  ·  {KIND_LABEL.get(active[0].kind, '')}"
            f = QFont()
            f.setPixelSize(13)
            p.setFont(f)
            p.setPen(QColor(220, 224, 232))
            p.drawText(QRectF(10, self.height - 26, self.width - 20, 18), Qt.AlignmentFlag.AlignLeft, label)

    @staticmethod
    def _draw_pencil(p: QPainter, at: QPointF):
        """A small pencil whose tip sits on the point being drawn."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.translate(at)
        p.rotate(-45)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 60))
        p.drawRoundedRect(QRectF(12, -3, 34, 10), 2, 2)  # shadow
        tip = QPolygonF([QPointF(0, 0), QPointF(11, -5), QPointF(11, 5)])
        p.setBrush(QColor("#f1d3a3"))
        p.drawPolygon(tip)
        p.setBrush(QColor("#333"))
        p.drawPolygon(QPolygonF([QPointF(0, 0), QPointF(4, -1.8), QPointF(4, 1.8)]))
        p.setBrush(QColor("#ffc83d"))
        p.drawRect(QRectF(11, -5, 26, 10))
        p.setBrush(QColor("#c0c4cc"))
        p.drawRect(QRectF(37, -5, 4, 10))
        p.setBrush(QColor("#ff8fa3"))
        p.drawRoundedRect(QRectF(41, -5, 6, 10), 2, 2)
        p.restore()

    # ---------------------------------------------------------------- items
    @staticmethod
    def _bbox(ev: Event) -> QRectF:
        d = ev.data
        if ev.kind == "ink":
            xs, ys = [q[0] for q in d["points"]], [q[1] for q in d["points"]]
            return QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
        if ev.kind == "shape":
            return QRectF(QPointF(*d["p0"]), QPointF(*d["p1"])).normalized()
        if ev.kind == "markup":
            r = pymupdf.Rect(d["rects"][0])
            for x in d["rects"][1:]:
                r |= x
            return QRectF(r.x0, r.y0, r.width, r.height)
        r = d["rect"]
        return QRectF(r[0], r[1], r[2] - r[0], r[3] - r[1])

    def _draw_item(self, p: QPainter, it) -> QPointF | None:
        """Draw one recorded item at its progress; returns the 'pen tip' position."""
        ev, d, prog = it["ev"], it["ev"].data, it["p"]
        p.save()
        moved = not it["tf"].isIdentity()
        if moved:
            p.setTransform(it["tf"], True)
        if it["vanish"]:
            v = it["vanish"]
            c = self._bbox(ev).center()
            p.setOpacity(1 - v)
            p.translate(c)
            p.scale(1 - 0.5 * v, 1 - 0.5 * v)
            p.translate(-c)
        tip = None
        k = ev.kind
        if k == "ink":
            pts = _partial(d["points"], prog)
            p.setPen(QPen(_qc(d["color"], d.get("opacity", 1)), d["width"], Qt.PenStyle.SolidLine,
                          Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.setBrush(Qt.BrushStyle.NoBrush)
            if len(pts) > 1:
                p.drawPolyline(QPolygonF(pts))
            tip = pts[-1] if pts else None
        elif k == "shape":
            tip = self._draw_shape(p, d, prog)
        elif k == "markup":
            tip = self._draw_markup(p, d, prog)
        elif k == "note":
            r = self._bbox(ev)
            s = max(0.0, _out_back.valueForProgress(prog))
            c = r.center()
            p.translate(c)
            p.scale(s, s)
            p.translate(-c)
            p.setPen(QPen(QColor(0, 0, 0, 120), 0.6))
            p.setBrush(_qc(d["color"]))
            p.drawRoundedRect(r, 3, 3)
            p.setPen(QPen(QColor(255, 255, 255, 230), 1.2))
            for n in range(3):
                y = r.top() + r.height() * (0.3 + n * 0.2)
                p.drawLine(QPointF(r.left() + 4, y), QPointF(r.right() - 4, y))
        elif k == "textbox":
            r = self._bbox(ev)
            box_a = clamp(prog * 4)
            fill = d.get("fill") or (1, 1, 1)
            p.setPen(QPen(QColor(100, 100, 100, int(255 * box_a)), 0.5))
            p.setBrush(_qc(fill, box_a))
            p.drawRect(r)
            n = int(len(d["text"]) * clamp((prog - 0.15) / 0.85))
            f = QFont()
            f.setFamilies(["Helvetica", "Arial", "Liberation Sans", "DejaVu Sans"])
            f.setPixelSize(max(1, round(d.get("fontsize", 12))))
            p.setFont(f)
            p.setPen(QColor("black"))
            p.drawText(r.adjusted(3, 2, -3, -2), Qt.TextFlag.TextWordWrap, d["text"][:n])
        elif k == "image":
            r = self._bbox(ev)
            s = 0.75 + 0.25 * _out_back.valueForProgress(prog)
            c = r.center()
            p.setOpacity(p.opacity() * clamp(prog * 1.6))
            p.translate(c)
            p.scale(s, s)
            p.translate(-c)
            p.drawImage(r, self._image(ev))
        p.restore()
        if tip is not None and moved:
            tip = it["tf"].map(tip)
        return tip

    def _draw_shape(self, p: QPainter, d, prog) -> QPointF:
        color, w = _qc(d["color"]), d["width"]
        p.setPen(QPen(color, w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        (x0, y0), (x1, y1) = d["p0"], d["p1"]
        if d["kind"] in ("line", "arrow"):
            e = _out_cubic.valueForProgress(prog)
            tip = QPointF(x0 + (x1 - x0) * e, y0 + (y1 - y0) * e)
            p.drawLine(QPointF(x0, y0), tip)
            if d["kind"] == "arrow" and prog > 0.02:
                ang = math.atan2(y1 - y0, x1 - x0)
                size = 4 + w * 2.5
                head = QPolygonF([tip] + [tip + QPointF(math.cos(ang + da) * size, math.sin(ang + da) * size)
                                          for da in (2.7, -2.7)])
                p.setBrush(color)
                p.drawPolygon(head)
            return tip
        r = QRectF(QPointF(x0, y0), QPointF(x1, y1)).normalized()
        if d["kind"] == "rect":
            outline = [(r.left(), r.top()), (r.right(), r.top()), (r.right(), r.bottom()),
                       (r.left(), r.bottom()), (r.left(), r.top())]
        else:
            c, rx, ry = r.center(), r.width() / 2, r.height() / 2
            outline = [(c.x() + rx * math.cos(a), c.y() - ry * math.sin(a))
                       for a in (math.pi / 2 + 2 * math.pi * n / 72 for n in range(73))]
        if d.get("fill"):
            fa = clamp((prog - 0.6) / 0.4)
            if fa > 0:
                path = QPainterPath()
                if d["kind"] == "rect":
                    path.addRect(r)
                else:
                    path.addEllipse(r)
                p.fillPath(path, _qc(d["fill"], fa))
        pts = _partial(outline, _in_out.valueForProgress(prog))
        if len(pts) > 1:
            p.drawPolyline(QPolygonF(pts))
        return pts[-1]

    def _draw_markup(self, p: QPainter, d, prog) -> QPointF:
        rects = [pymupdf.Rect(r) for r in d["rects"]]
        total = sum(r.width for r in rects) or 1
        left = total * prog
        tip = None
        color = _qc(d["color"])
        for r in rects:
            if left <= 0:
                break
            w = min(r.width, left)
            left -= w
            if d["kind"] == "highlight":
                p.save()
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
                p.fillRect(QRectF(r.x0, r.y0, w, r.height), color)
                p.restore()
                tip = QPointF(r.x0 + w, r.y1)
            else:
                y = r.y1 - 1 if d["kind"] in ("underline", "squiggly") else (r.y0 + r.y1) / 2
                p.setPen(QPen(color, 1.3))
                p.drawLine(QPointF(r.x0, y), QPointF(r.x0 + w, y))
                tip = QPointF(r.x0 + w, y)
        return tip


# ==================================================================== export
def export_video(renderer: ReplayRenderer, path: str, speed: float = 1.0, progress=None,
                 with_audio: bool = True) -> bool:
    """Write the replay to .mp4 or .gif using the ffmpeg bundled with imageio-ffmpeg.
    MP4s include the narration. progress(done, total) -> False cancels. Returns False if cancelled."""
    import imageio_ffmpeg

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    gif = path.lower().endswith(".gif")
    fps = 30
    w, h = renderer.width, renderer.height
    target = path
    if gif:
        fd, target = tempfile.mkstemp(suffix=".mp4")
        os.close(fd)
    wav = None
    if with_audio and not gif and renderer.narrated:
        fd, wav = tempfile.mkstemp(suffix=".wav")
        with os.fdopen(fd, "wb") as f:
            f.write(renderer.audio_track())
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}",
           "-r", str(fps), "-i", "-"]
    if wav:
        cmd += ["-i", wav, "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "160k"]
        if speed != 1:
            cmd += ["-af", audio.atempo_chain(speed)]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "12" if gif else "18", "-movflags", "+faststart", target]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)
    n = int(renderer.total / speed * fps) + 1
    try:
        for k in range(n):
            img = renderer.frame(min(k * speed / fps, renderer.total)).convertToFormat(QImage.Format.Format_RGB888)
            try:
                proc.stdin.write(bytes(img.constBits())[: w * h * 3])
            except (BrokenPipeError, OSError):
                # ffmpeg quit early; report what it said instead of a bare "broken pipe"
                proc.wait()
                err = proc.stderr.read().decode(errors="replace").strip()
                raise RuntimeError(f"ffmpeg stopped unexpectedly (exit {proc.returncode}):\n{err or 'no message'}")
            if progress and progress(k + 1, n) is False:
                proc.kill()
                proc.wait()
                for f in {target, path}:
                    if os.path.exists(f):
                        os.remove(f)
                return False
        proc.stdin.close()
        err = proc.stderr.read().decode(errors="replace")
        if proc.wait() != 0:
            raise RuntimeError(f"ffmpeg failed:\n{err}")
        if gif:
            pal = target + ".png"
            vf = "fps=15,scale='min(720,iw)':-1:flags=lanczos"
            for c in ([ffmpeg, "-y", "-loglevel", "error", "-i", target, "-vf", f"{vf},palettegen=stats_mode=diff", pal],
                      [ffmpeg, "-y", "-loglevel", "error", "-i", target, "-i", pal, "-lavfi",
                       f"{vf}[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=4", "-loop", "0", path]):
                r = subprocess.run(c, capture_output=True, creationflags=flags)
                if r.returncode != 0:
                    raise RuntimeError(f"ffmpeg failed:\n{r.stderr.decode(errors='replace')}")
            os.remove(pal)
        return True
    finally:
        if gif and os.path.exists(target):
            os.remove(target)
        if wav and os.path.exists(wav):
            os.remove(wav)


HTML_TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
:root { --bg:#f6f7f9; --panel:#ffffff; --text:#1d2129; --muted:#667085; --line:#e4e7ec; --accent:#2f6fed; --hl:#eaf1ff; }
@media (prefers-color-scheme: dark) { :root { --bg:#16181d; --panel:#1f2229; --text:#e8eaef; --muted:#9aa3b2; --line:#2e333d; --accent:#6c9dff; --hl:#22324f; } }
* { box-sizing: border-box; }
body { margin:0; background:var(--bg); color:var(--text); font:15px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }
header { padding:18px 20px 6px; max-width:1200px; margin:0 auto; }
h1 { font-size:20px; margin:0; }
.meta { color:var(--muted); font-size:13px; }
main { display:flex; gap:16px; padding:12px 20px 24px; max-width:1200px; margin:0 auto; align-items:flex-start; }
.player { flex:1 1 auto; min-width:0; }
video { width:100%; border-radius:10px; background:#000; display:block; }
aside { flex:0 0 340px; background:var(--panel); border:1px solid var(--line); border-radius:10px; display:flex; flex-direction:column; max-height:80vh; }
.tabs { display:flex; border-bottom:1px solid var(--line); }
.tabs button { flex:1; background:none; border:0; padding:10px; color:var(--muted); font:inherit; cursor:pointer; border-bottom:2px solid transparent; }
.tabs button.on { color:var(--text); border-bottom-color:var(--accent); font-weight:600; }
.search { margin:10px; padding:7px 10px; border:1px solid var(--line); border-radius:8px; background:var(--bg); color:var(--text); font:inherit; }
ol { list-style:none; margin:0; padding:0 6px 10px; overflow:auto; }
li { display:flex; gap:10px; padding:7px 8px; border-radius:7px; cursor:pointer; }
li:hover { background:var(--hl); }
li.now { background:var(--hl); box-shadow: inset 3px 0 0 var(--accent); }
li time { color:var(--accent); font-variant-numeric:tabular-nums; flex:0 0 auto; }
.empty { color:var(--muted); padding:14px; }
footer { color:var(--muted); font-size:12px; text-align:center; padding:0 0 20px; }
@media (max-width: 820px) { main { flex-direction:column; padding:10px 16px; } aside { flex-basis:auto; width:100%; max-height:none; } header { padding:14px 16px 0; } }
</style>
</head>
<body>
<header><h1>__TITLE__</h1><div class="meta" id="meta"></div></header>
<main>
  <div class="player">
    <video id="v" controls playsinline preload="auto" src="data:video/mp4;base64,__VIDEO__">
      <track kind="subtitles" label="Captions" srclang="en" default src="data:text/vtt;base64,__VTT__">
    </video>
  </div>
  <aside>
    <div class="tabs"><button id="tTr" class="on">Transcript</button><button id="tSt">Steps</button></div>
    <input class="search" id="q" placeholder="Search what was said…" aria-label="Search transcript">
    <ol id="list"></ol>
  </aside>
</main>
<footer>Made with PDF Reader · Replay my work</footer>
<script>
const DATA = __DATA__;
const v = document.getElementById('v'), list = document.getElementById('list'), q = document.getElementById('q');
let tab = DATA.transcript.length ? 'tr' : 'st';
const fmt = s => { s = Math.max(0, s); return Math.floor(s / 60) + ':' + String(Math.floor(s % 60)).padStart(2, '0'); };
document.getElementById('meta').textContent =
  `${DATA.steps.length} steps · ${fmt(DATA.duration)}` + (DATA.transcript.length ? ' · narrated' : '');
function render() {
  document.getElementById('tTr').classList.toggle('on', tab === 'tr');
  document.getElementById('tSt').classList.toggle('on', tab === 'st');
  q.style.display = tab === 'tr' ? '' : 'none';
  list.textContent = '';
  const rows = tab === 'tr'
    ? DATA.transcript.filter(r => r[2].toLowerCase().includes(q.value.toLowerCase())).map(r => [r[0], r[1], r[2]])
    : DATA.steps.map((r, i) => [r[0], r[0], `${i + 1}. ${r[1]} · page ${r[2] + 1}`]);
  if (!rows.length) {
    const e = document.createElement('div'); e.className = 'empty';
    e.textContent = tab === 'tr' ? (DATA.transcript.length ? 'No matches.' : 'No narration transcript.') : 'No steps.';
    list.appendChild(e); return;
  }
  for (const [a, b, text] of rows) {
    const li = document.createElement('li'); li.dataset.a = a; li.dataset.b = b;
    const t = document.createElement('time'); t.textContent = fmt(a);
    const s = document.createElement('span'); s.textContent = text;
    li.append(t, s); li.onclick = () => { v.currentTime = a; v.play(); };
    list.appendChild(li);
  }
}
document.getElementById('tTr').onclick = () => { tab = 'tr'; render(); };
document.getElementById('tSt').onclick = () => { tab = 'st'; render(); };
q.oninput = render;
v.ontimeupdate = () => {
  let cur = null;
  for (const li of list.children) {
    if (!li.dataset) continue;
    const a = +li.dataset.a, b = +li.dataset.b;
    const on = tab === 'tr' ? (v.currentTime >= a && v.currentTime <= b + 0.3) : v.currentTime >= a;
    if (tab === 'st') { if (on) cur = li; li.classList.remove('now'); } else li.classList.toggle('now', on);
  }
  if (cur) cur.classList.add('now');
};
render();
</script>
</body>
</html>
"""


def export_html(renderer: ReplayRenderer, path: str, title: str, speed: float = 1.0, progress=None) -> bool:
    """One self-contained .html file: the replay video (with voice), captions, a clickable
    transcript and step list. Opens in any browser, nothing to install."""
    import html as _html
    fd, mp4 = tempfile.mkstemp(suffix=".mp4")
    os.close(fd)
    old = renderer.captions
    renderer.captions = False   # the browser shows captions from the subtitle track instead
    try:
        if not export_video(renderer, mp4, speed, progress):
            return False
        with open(mp4, "rb") as f:
            video = base64.b64encode(f.read()).decode()
    finally:
        renderer.captions = old
        if os.path.exists(mp4):
            os.remove(mp4)
    data = {
        "duration": renderer.total / speed,
        "transcript": [[round(a / speed, 2), round(b / speed, 2), t] for a, b, t in renderer.transcript()],
        "steps": [[round(t / speed, 2), label, page] for t, label, page in renderer.steps()],
    }
    page = (HTML_TEMPLATE
            .replace("__TITLE__", _html.escape(title))
            .replace("__VTT__", base64.b64encode(renderer.vtt(speed).encode()).decode())
            .replace("__DATA__", json.dumps(data).replace("</", "<\\/"))
            .replace("__VIDEO__", video))
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)
    return True


# ==================================================================== player window
class _Canvas(QWidget):
    def __init__(self):
        super().__init__()
        self.image: QImage | None = None
        self.setMinimumSize(320, 240)

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), BG)
        if self.image is not None:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            s = min(self.width() / self.image.width(), self.height() / self.image.height())
            w, h = self.image.width() * s, self.image.height() * s
            p.drawImage(QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h), self.image)


class ReplayDialog(QDialog):
    SPEEDS = ["0.5×", "1×", "2×", "4×", "8×"]

    def __init__(self, renderer: ReplayRenderer, parent=None):
        super().__init__(parent)
        self.r = renderer
        self.setWindowTitle("Replay my work" + ("  ·  narrated" if renderer.narrated else ""))
        self.resize(900, 820)
        self.t = 0.0
        self.playing = False

        self.canvas = _Canvas()
        self.play_btn = QPushButton("Pause")
        self.play_btn.setFixedWidth(72)
        self.play_btn.clicked.connect(self.toggle)
        restart = QPushButton("Restart")
        restart.setFixedWidth(72)
        restart.setToolTip("Restart")
        restart.clicked.connect(self.restart)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, int(renderer.total * 1000))
        self.slider.sliderMoved.connect(self._scrub)
        self.time_label = QLabel()
        self.time_label.setMinimumWidth(90)
        self.speed = QComboBox()
        self.speed.addItems(self.SPEEDS)
        self.speed.setCurrentIndex(1)
        self.speed.currentIndexChanged.connect(self._speed_changed)
        export = QPushButton("Export video…")
        export.clicked.connect(self.export)
        share = QPushButton("Share as web page…")
        share.setToolTip("One .html file anyone can open in a browser: video, voice, captions and a clickable transcript")
        share.clicked.connect(self.share_html)
        self.cc = QCheckBox("CC")
        self.cc.setToolTip("Show captions of what you said")
        self.cc.setVisible(renderer.has_transcript)
        self.cc.setChecked(renderer.captions)
        self.cc.toggled.connect(self._cc_toggled)

        # narration playback
        self.player = None
        self._audio_file = None
        self.sound = QCheckBox("Voice")
        self.sound.setVisible(renderer.narrated)
        self.sound.setChecked(True)
        self.sound.toggled.connect(self._sound_toggled)
        if renderer.narrated:
            try:
                fd, self._audio_file = tempfile.mkstemp(suffix=".wav")
                with os.fdopen(fd, "wb") as f:
                    f.write(renderer.audio_track())
                self._audio_out = QAudioOutput(self)
                self.player = QMediaPlayer(self)
                self.player.setAudioOutput(self._audio_out)
                self.player.setSource(QUrl.fromLocalFile(self._audio_file))
            except Exception as e:  # no audio device / ffmpeg problem: play silently
                self.player = None
                self.sound.setEnabled(False)
                self.sound.setToolTip(f"Narration can't be played: {e}")

        bar = QHBoxLayout()
        bar.addWidget(restart)
        bar.addWidget(self.play_btn)
        bar.addWidget(self.slider, 1)
        bar.addWidget(self.time_label)
        bar.addWidget(QLabel("Speed"))
        bar.addWidget(self.speed)
        bar.addWidget(self.sound)
        bar.addWidget(self.cc)
        bar.addWidget(export)
        bar.addWidget(share)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.addWidget(self.canvas, 1)
        lay.addLayout(bar)

        self._clock = QElapsedTimer()
        self._timer = QTimer(self, interval=16)
        self._timer.timeout.connect(self._tick)
        self._show()
        self.play()

    def showEvent(self, e):
        super().showEvent(e)
        if Anim.enabled:  # window fades in
            self.setWindowOpacity(0.0)
            tween(self, 0.0, 1.0, 280, self.setWindowOpacity)

    def _speed(self) -> float:
        return float(self.speed.currentText().rstrip("×"))

    def play(self):
        if self.t >= self.r.total:
            self.t = 0.0
        self.playing = True
        self.play_btn.setText("Pause")
        self._clock.start()
        self._timer.start()
        self._sync_audio(force=True)

    def pause(self):
        self.playing = False
        self.play_btn.setText("Play")
        self._timer.stop()
        if self.player:
            self.player.pause()

    # ---- narration sync: the replay clock leads, the audio follows it
    def _sync_audio(self, force: bool = False):
        if not self.player:
            return
        if not (self.playing and self.sound.isChecked()):
            self.player.pause()
            return
        self.player.setPlaybackRate(self._speed())
        pos = self.player.position() / 1000
        if force or abs(pos - self.t) > 0.25:
            self.player.setPosition(int(self.t * 1000))
        if self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            self.player.play()

    def _cc_toggled(self, on: bool):
        self.r.captions = on
        self._show()

    def share_html(self):
        self.pause()
        doc_name = getattr(self.parent(), "pdf", None)
        name = os.path.splitext(doc_name.title)[0] if doc_name is not None and doc_name.is_open else "replay"
        path, _ = QFileDialog.getSaveFileName(self, "Share replay as a web page", f"{name} - replay.html",
                                              "Web page (*.html)")
        if not path:
            return
        if not path.lower().endswith(".html"):
            path += ".html"
        dlg = QProgressDialog("Building the web page…", "Cancel", 0, 100, self)
        dlg.setWindowTitle("Share")
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(0)

        def progress(done, total):
            dlg.setValue(int(done * 100 / total))
            QApplication.processEvents()
            return not dlg.wasCanceled()

        try:
            ok = export_html(self.r, path, f"{name} — replay", self._speed(), progress)
        except Exception as e:
            dlg.close()
            QMessageBox.critical(self, "Share failed", str(e))
            return
        dlg.close()
        if ok:
            btn = QMessageBox.question(self, "Share", f"Saved {path}\n\n"
                                       "Send this one file to anyone — it plays in any web browser.\n\nOpen it now?")
            if btn == QMessageBox.StandardButton.Yes:
                from .osutil import open_path
                open_path(path)

    def _speed_changed(self, _=None):
        self._sync_audio(force=True)

    def _sound_toggled(self, _=None):
        self._sync_audio(force=True)

    def closeEvent(self, e):
        self.pause()
        if self.player:
            self.player.stop()
            self.player.setSource(QUrl())
        super().closeEvent(e)

    def done(self, r):
        if self.player:
            self.player.stop()
            self.player.setSource(QUrl())
        if self._audio_file and os.path.exists(self._audio_file):
            try:
                os.remove(self._audio_file)
            except OSError:
                pass
        super().done(r)

    def toggle(self):
        self.pause() if self.playing else self.play()

    def restart(self):
        self.t = 0.0
        self._show()
        self.play()

    def _tick(self):
        self.t += self._clock.restart() / 1000 * self._speed()
        if self.t >= self.r.total:
            self.t = self.r.total
            self.pause()
        elif self.player:
            self._sync_audio()
        self._show()

    def _scrub(self, ms: int):
        self.t = ms / 1000
        self._show()
        if self.player and self.playing:
            self.player.setPosition(ms)

    def _show(self):
        self.canvas.image = self.r.frame(self.t)
        self.canvas.update()
        self.slider.blockSignals(True)
        self.slider.setValue(int(self.t * 1000))
        self.slider.blockSignals(False)
        self.time_label.setText(f"{self.t:5.1f} / {self.r.total:.1f}s")

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Space:
            self.toggle()
        else:
            super().keyPressEvent(e)

    def export(self):
        self.pause()
        mp4 = "MP4 video, with your voice (*.mp4)" if self.r.narrated else "MP4 video (*.mp4)"
        path, flt = QFileDialog.getSaveFileName(self, "Export replay", "replay.mp4",
                                                f"{mp4};;Animated GIF (*.gif)")
        if not path:
            return
        if not path.lower().endswith((".mp4", ".gif")):
            path += ".gif" if "GIF" in flt else ".mp4"
        dlg = QProgressDialog("Rendering replay…", "Cancel", 0, 100, self)
        dlg.setWindowTitle("Export")
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(0)

        def progress(done, total):
            dlg.setValue(int(done * 100 / total))
            QApplication.processEvents()
            return not dlg.wasCanceled()

        try:
            ok = export_video(self.r, path, self._speed(), progress, with_audio=self.sound.isChecked())
        except Exception as e:
            dlg.close()
            QMessageBox.critical(self, "Export failed", str(e))
            return
        dlg.close()
        if ok:
            QMessageBox.information(self, "Export", f"Saved {path}")
