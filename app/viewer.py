"""Continuous-scroll PDF page view: reading, text selection, annotation and paint tools,
with animated zoom / scrolling / effects."""
from __future__ import annotations

import math
import time
from bisect import bisect_right
from collections import OrderedDict

import pymupdf
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRect, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import (
    QColor, QCursor, QFont, QGuiApplication, QImage, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient,
    QTransform,
)
from PySide6.QtWidgets import (
    QColorDialog, QFileDialog, QGraphicsItem, QGraphicsScene, QGraphicsView, QInputDialog, QMenu,
)

from .animations import Anim, Ease, fade_out, tween
from .document import PdfDocument
from .popups import DictionaryCard, SelectionBar, Toast, web_search

PAGE_GAP = 14
MIN_ZOOM, MAX_ZOOM = 0.1, 8.0
CACHE_SIZE = 30
IMAGE_FILTER = "Images (*.png *.jpg *.jpeg *.bmp *.gif *.webp *.tif *.tiff);;All files (*)"


class Tool:
    SELECT = "select"
    BOX = "box"
    HAND = "hand"
    HIGHLIGHT = "highlight"
    UNDERLINE = "underline"
    STRIKEOUT = "strikeout"
    NOTE = "note"
    TEXTBOX = "textbox"
    EDIT = "edit"
    PEN = "pen"
    MARKER = "marker"
    LINE = "line"
    ARROW = "arrow"
    RECT = "rect"
    ELLIPSE = "ellipse"
    ERASER = "eraser"
    IMAGE = "image"
    LASER = "laser"   # presentation mode pointer


MARKUP_TOOLS = {Tool.HIGHLIGHT, Tool.UNDERLINE, Tool.STRIKEOUT}
SHAPE_TOOLS = {Tool.LINE, Tool.ARROW, Tool.RECT, Tool.ELLIPSE}
FREEHAND_TOOLS = {Tool.PEN, Tool.MARKER}
RECT_DRAG_TOOLS = {Tool.BOX, Tool.TEXTBOX, Tool.IMAGE}

SELECTION_COLOR = QColor(0, 120, 215, 70)
HIT_COLOR = QColor(255, 200, 0, 110)
CURRENT_HIT_COLOR = QColor(255, 110, 0, 150)
ACCENT = QColor(0, 120, 215)
MARKER_OPACITY = 0.35
HANDLE_PX = 4.5        # half-size of resize handles, in screen pixels
ROT_OFFSET_PX = 26     # rotate knob distance above the box, in screen pixels
LASER_TRAIL = 0.45     # seconds a laser trail stays visible
SPOKEN_COLOR = QColor(255, 214, 0, 120)
BADGE_PX = 8           # radius of the speaker ("hear what I said") badge, in screen pixels
VOICE_GLOW = 2.5       # seconds around the playing moment in which drawings light up
HANDLE_CURSORS = {
    "tl": Qt.CursorShape.SizeFDiagCursor, "br": Qt.CursorShape.SizeFDiagCursor,
    "tr": Qt.CursorShape.SizeBDiagCursor, "bl": Qt.CursorShape.SizeBDiagCursor,
    "t": Qt.CursorShape.SizeVerCursor, "b": Qt.CursorShape.SizeVerCursor,
    "l": Qt.CursorShape.SizeHorCursor, "r": Qt.CursorShape.SizeHorCursor,
}


def clamp01(x: float) -> float:
    return 0.0 if x < 0 else 1.0 if x > 1 else x


def to_qcolor(rgb) -> QColor:
    return QColor.fromRgbF(*rgb[:3])


def _eraser_cursor() -> QCursor:
    pm = QPixmap(22, 22)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor(40, 40, 40), 1.5))
    p.setBrush(QColor(255, 255, 255, 170))
    p.drawEllipse(2, 2, 18, 18)
    p.end()
    return QCursor(pm, 11, 11)


def _rotate_cursor() -> QCursor:
    pm = QPixmap(24, 24)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    for color, w in ((QColor("white"), 4.0), (QColor(30, 30, 30), 1.8)):
        p.setPen(QPen(color, w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(QRectF(4, 4, 16, 16), 30 * 16, 280 * 16)
        p.drawLine(QPointF(17.5, 4.5), QPointF(20.5, 9))
        p.drawLine(QPointF(17.5, 4.5), QPointF(13, 6))
    p.end()
    return QCursor(pm, 12, 12)


class PageItem(QGraphicsItem):
    """One page. Rendering happens lazily in paint(), i.e. only for visible pages."""

    def __init__(self, view: "PdfView", index: int, w: float, h: float, fade: bool):
        super().__init__()
        self.view, self.index, self.w, self.h = view, index, w, h
        self.reveal = 0.0 if fade else 1.0
        self._fading = False

    def boundingRect(self) -> QRectF:
        return QRectF(-30, -30, self.w + 60, self.h + 60)  # room for effects that grow past the page

    def _set_reveal(self, v):
        self.reveal = v
        try:
            self.update()
        except RuntimeError:  # item deleted while animating
            pass

    def paint(self, painter: QPainter, option, widget=None):
        rect = QRectF(0, 0, self.w, self.h)
        painter.fillRect(rect.translated(1.5, 2.5), QColor(0, 0, 0, 70))  # drop shadow
        scale = option.levelOfDetailFromTransform(painter.worldTransform())
        if widget is not None:
            scale *= widget.devicePixelRatioF()
        img = self.view.page_image(self.index, scale)
        if self.reveal < 1.0:
            # first appearance: page fades in and rises slightly
            painter.fillRect(rect, QColor("white"))
            if not self._fading:
                self._fading = True
                tween(self.view, 0.0, 1.0, 420, self._set_reveal)
            painter.save()
            painter.setOpacity(self.reveal)
            painter.translate(0, (1 - self.reveal) * 10)
            painter.drawImage(rect, img)
            painter.restore()
        else:
            painter.drawImage(rect, img)
        painter.save()
        painter.setClipRect(QRectF(-30, -30, self.w + 60, self.h + 60))
        self.view.paint_overlays(painter, self.index)
        painter.restore()


class PdfView(QGraphicsView):
    page_changed = Signal(int)
    zoom_changed = Signal(float)
    selection_changed = Signal(str)
    search_changed = Signal(int, int)  # current index, total
    exit_presentation = Signal()
    speaking_changed = Signal(bool)
    hear_requested = Signal(float)   # recording time of a drawing whose narration should play

    def __init__(self, pdf: PdfDocument, parent=None):
        super().__init__(parent)
        self.pdf = pdf
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setBackgroundBrush(QColor("#3c3f44"))
        self.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
        self.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setAcceptDrops(False)
        self.viewport().setAcceptDrops(False)  # let the main window handle file drops

        self.zoom = 1.0
        self.night_mode = False
        self.tool = Tool.SELECT
        self.color = (1.0, 0.86, 0.2)  # current colour (RGB 0..1)
        self.stroke_width = 2.0
        self.fill_shapes = False
        self.current_page = 0

        self.pages: list[PageItem] = []
        self._tops: list[float] = []
        self._cache: OrderedDict = OrderedDict()

        # interaction state
        self._press = None          # (page, display QPointF, unrotated (x, y))
        self._gesture = None        # tool in use for the current drag (Alt+drag in Select = box)
        self._dragging = False
        self.selection = None       # (page, [word tuples])
        self.selected_annot = None  # annotation info dict
        self._stroke = None         # (page, [unrotated points]) for pen/marker
        self._shape = None          # (page, display p0, display p1) for shape tools
        self._drag_rect = None      # (page, display QRectF)
        self._move = None           # (annot info, display start, display delta)
        self._erase = None          # (page, {xref: rect})
        self._handle = None         # resize/rotate drag: {annot, kind, rect0, start, cur, shift}
        self._handles_t = 1.0       # pop-in animation of the handles
        self.search_hits: list = []
        self.search_index = -1
        self._effects: list[dict] = []

        # animation state
        self._zooming = False
        self._zoom_under_mouse = False
        self._zoom_target = 1.0
        self._zoom_anim = QVariantAnimation(self)
        self._zoom_anim.setDuration(220)
        self._zoom_anim.setEasingCurve(Ease.OutCubic)
        self._zoom_anim.valueChanged.connect(lambda v: self._apply_zoom(v, self._zoom_under_mouse))
        self._zoom_anim.finished.connect(self._zoom_finished)
        self._scroll_anim = QVariantAnimation(self)
        self._scroll_anim.setDuration(420)
        self._scroll_anim.setEasingCurve(Ease.OutCubic)
        self._scroll_anim.valueChanged.connect(self._apply_scroll)
        self._ants = 0.0
        self._ants_timer = QTimer(self, interval=60)
        self._ants_timer.timeout.connect(self._tick_ants)
        self._idle_phase = 0.0
        self._idle_timer = QTimer(self, interval=33)
        self._idle_timer.timeout.connect(self._tick_idle)
        self._idle_timer.start()

        # presentation mode + laser pointer
        self.presenting = False
        self._laser: list[tuple[QPointF, float]] = []
        self._laser_timer = QTimer(self, interval=16)
        self._laser_timer.timeout.connect(self._tick_laser)

        # narration links
        self.show_voice = True
        self.voice_now = None       # recording time of the narration playing right now
        self._voice_phase = 0.0
        self._voice_timer = QTimer(self, interval=40)
        self._voice_timer.timeout.connect(self._tick_voice)

        # read aloud
        self._tts = None
        self._offline = None        # OfflineReader when there is no system speech engine (Linux)
        self._speak = None          # (page, words, char offsets)
        self._spoken = None         # (page, unrotated rect) of the word being spoken

        # floating widgets
        self.toast = Toast(self)
        self.sel_bar = SelectionBar(self)
        self.sel_bar.copy.connect(self.copy_selection)
        self.sel_bar.markup.connect(self.markup_selection)
        self.sel_bar.meaning.connect(self.lookup_meaning)
        self.sel_bar.search.connect(lambda: web_search(self.selected_text()))
        self.sel_bar.speak.connect(self.read_aloud)
        self.sel_bar.label.connect(self.label_selection)
        self.sel_bar.cite.connect(self.copy_with_citation)
        self.dict_card = DictionaryCard(self)

        self.verticalScrollBar().valueChanged.connect(self._on_scrolled)
        self.horizontalScrollBar().valueChanged.connect(self._on_scrolled)
        pdf.reloaded.connect(self.rebuild)
        pdf.changed.connect(self.invalidate)
        pdf.flash.connect(self._on_flash)

    # ================================================================ layout
    def rebuild(self):
        keep = 0 if self.pdf.reload_reason == "open" else self.current_page
        fade = Anim.enabled and self.pdf.reload_reason == "open"
        self._scene.clear()
        self.pages, self._tops = [], []
        self._cache.clear()
        self._effects.clear()
        self.selection = self.selected_annot = self._stroke = self._shape = None
        self._drag_rect = self._move = self._erase = self._handle = None
        self.stop_reading()
        self.search_hits, self.search_index = [], -1
        self.sel_bar.hide()
        if not self.pdf.is_open:
            self._scene.setSceneRect(QRectF())
            self.dict_card.hide()
            self._idle_timer.start()
            return
        self._idle_timer.stop()
        y, max_w = 0.0, 0.0
        for i in range(self.pdf.page_count):
            w, h = self.pdf.page_size(i)
            item = PageItem(self, i, w, h, fade)
            item.setPos(-w / 2, y)
            self._scene.addItem(item)
            self.pages.append(item)
            self._tops.append(y)
            y += h + PAGE_GAP
            max_w = max(max_w, w)
        self._scene.setSceneRect(-max_w / 2 - 20, -20, max_w + 40, y + 20)
        self.goto_page(min(keep, len(self.pages) - 1))

    def invalidate(self, pages=None):
        if pages is None:
            self._cache.clear()
        else:
            for key in [k for k in self._cache if k[0] in pages]:
                del self._cache[key]
        self.selected_annot = None
        self.viewport().update()

    def page_image(self, i: int, scale: float):
        if self._zooming:
            # during animated zoom reuse any cached rendering (scaled) instead of re-rendering every frame
            best = None
            for (pi, s, night), img in self._cache.items():
                if pi == i and night == self.night_mode and (best is None or abs(s - scale) < abs(best[0] - scale)):
                    best = (s, img)
            if best:
                return best[1]
        s = min(max(round(scale, 2), 0.05), MAX_ZOOM * 3)
        key = (i, s, self.night_mode)
        img = self._cache.get(key)
        if img is None:
            img = self._cache[key] = self.pdf.render(i, s, self.night_mode)
            while len(self._cache) > CACHE_SIZE:
                self._cache.popitem(last=False)
        else:
            self._cache.move_to_end(key)
        return img

    def set_night_mode(self, on: bool):
        self.night_mode = on
        self.invalidate()

    # ================================================================ navigation / zoom
    def _page_at_y(self, y: float) -> int:
        return max(0, bisect_right(self._tops, y) - 1)

    def _on_scrolled(self):
        self._update_current_page()
        self._place_sel_bar(follow=True)

    def _update_current_page(self):
        if not self.pages:
            return
        y = self.mapToScene(self.viewport().rect().center()).y()
        i = self._page_at_y(y)
        if i != self.current_page:
            self.current_page = i
            self.page_changed.emit(i)

    def goto_page(self, i: int, animate: bool = False):
        if not self.pages:
            return
        i = max(0, min(i, len(self.pages) - 1))
        vb = self.verticalScrollBar()
        target = vb.value() + self.mapFromScene(QPointF(0, self.pages[i].y() - 8)).y()
        if animate:
            self.scroll_to(self.horizontalScrollBar().value(), target)
        else:
            self._scroll_anim.stop()
            vb.setValue(target)
        self.current_page = i
        self.page_changed.emit(i)

    def scroll_to(self, h: float, v: float):
        hb, vb = self.horizontalScrollBar(), self.verticalScrollBar()
        v = min(max(v, vb.minimum()), vb.maximum())
        h = min(max(h, hb.minimum()), hb.maximum())
        if not Anim.enabled:
            self._apply_scroll(QPointF(h, v))
            return
        self._scroll_anim.stop()
        self._scroll_anim.setStartValue(QPointF(hb.value(), vb.value()))
        self._scroll_anim.setEndValue(QPointF(h, v))
        self._scroll_anim.start()

    def _apply_scroll(self, p: QPointF):
        self.horizontalScrollBar().setValue(round(p.x()))
        self.verticalScrollBar().setValue(round(p.y()))

    def _apply_zoom(self, z: float, under_mouse: bool = False):
        self.setTransformationAnchor(
            QGraphicsView.ViewportAnchor.AnchorUnderMouse if under_mouse
            else QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setTransform(QTransform.fromScale(z, z))
        self.zoom = z
        self.zoom_changed.emit(z)
        self._place_sel_bar(follow=True)

    def set_zoom(self, z: float):
        """Immediate zoom (no animation)."""
        self._zoom_anim.stop()
        self._zooming = False
        self._zoom_target = max(MIN_ZOOM, min(z, MAX_ZOOM))
        self._apply_zoom(self._zoom_target)

    def zoom_to(self, z: float, under_mouse: bool = False):
        """Animated zoom."""
        z = max(MIN_ZOOM, min(z, MAX_ZOOM))
        if not Anim.enabled or not self.pages:
            self.set_zoom(z)
            return
        self._zoom_under_mouse = under_mouse
        self._zoom_target = z
        self._zoom_anim.stop()
        self._zoom_anim.setStartValue(self.zoom)
        self._zoom_anim.setEndValue(z)
        self._zooming = True
        self._zoom_anim.start()

    def zoom_by(self, factor: float, under_mouse: bool = False):
        running = self._zoom_anim.state() == QVariantAnimation.State.Running
        self.zoom_to((self._zoom_target if running else self.zoom) * factor, under_mouse)

    def _zoom_finished(self):
        self._zooming = False
        self.viewport().update()  # now render sharp

    def _fit_width_zoom(self) -> float:
        return (self.viewport().width() - 4) / self._scene.sceneRect().width()

    def fit_width(self, animate: bool = True):
        if self.pages:
            (self.zoom_to if animate else self.set_zoom)(self._fit_width_zoom())

    def fit_page(self):
        if self.pages:
            p = self.pages[self.current_page]
            vp = self.viewport()
            self.zoom_to(min(self._fit_width_zoom(), (vp.height() - 4) / (p.h + PAGE_GAP + 4)))

    def wheelEvent(self, e):
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom_by(1.2 ** (e.angleDelta().y() / 120), under_mouse=True)
        else:
            super().wheelEvent(e)

    # ================================================================ hit testing / coords
    def _hit(self, pos):
        """viewport pos -> (page, display point, unrotated point) or None."""
        if not self.pages:
            return None
        sp = self.mapToScene(pos)
        i = self._page_at_y(sp.y())
        item = self.pages[i]
        local = sp - item.pos()
        if 0 <= local.x() <= item.w and 0 <= local.y() <= item.h:
            return i, local, self.pdf.from_display_point(i, local.x(), local.y())
        return None

    def _local(self, pos, i: int):
        """viewport pos -> point on page i, clamped to the page."""
        item = self.pages[i]
        local = self.mapToScene(pos) - item.pos()
        local = QPointF(min(max(local.x(), 0), item.w), min(max(local.y(), 0), item.h))
        return local, self.pdf.from_display_point(i, local.x(), local.y())

    def _unrot_rect(self, i: int, display_rect: QRectF) -> pymupdf.Rect:
        a = self.pdf.from_display_point(i, display_rect.left(), display_rect.top())
        b = self.pdf.from_display_point(i, display_rect.right(), display_rect.bottom())
        return pymupdf.Rect(a, b).normalize()

    def _page_rect_to_view(self, i: int, unrot_rect) -> QRect:
        """Unrotated page rect -> rectangle in this widget's coordinates (for floating widgets)."""
        dr = self.pdf.to_display_rect(i, unrot_rect).translated(self.pages[i].pos())
        vr = self.mapFromScene(dr).boundingRect()
        return vr.translated(self.viewport().pos())

    # ================================================================ text selection
    @staticmethod
    def _nearest_word(words, x, y) -> int:
        best, best_d = 0, float("inf")
        for n, w in enumerate(words):
            dx = max(w[0] - x, 0, x - w[2])
            dy = max(w[1] - y, 0, y - w[3])
            d = dx + dy * 4  # being on the right line matters most
            if d < best_d:
                best, best_d = n, d
                if d == 0:
                    break
        return best

    def _select_range(self, i, p0, p1):
        words = self.pdf.words(i)
        if not words:
            return
        a, b = self._nearest_word(words, *p0), self._nearest_word(words, *p1)
        if a > b:
            a, b = b, a
        self._set_selection((i, words[a:b + 1]))

    def _select_in_box(self, i, display_rect: QRectF):
        box = self._unrot_rect(i, display_rect)
        words = [w for w in self.pdf.words(i) if box.intersects(pymupdf.Rect(w[:4]))]
        self._set_selection((i, words) if words else None)

    def _set_selection(self, sel):
        old = self.selection
        self.selection = sel
        for s in (old, sel):
            if s and s[0] < len(self.pages):
                self.pages[s[0]].update()
        if not sel:
            self.sel_bar.hide()
        self.selection_changed.emit(self.selected_text())

    def clear_selection(self):
        if self.selection:
            self._set_selection(None)
        self.sel_bar.hide()

    def _selection_bounds(self):
        if not self.selection:
            return None
        rects = self.line_rects(self.selection[1])
        u = pymupdf.Rect(rects[0])
        for r in rects[1:]:
            u |= r
        return self._page_rect_to_view(self.selection[0], u)

    def _place_sel_bar(self, follow=False):
        bounds = self._selection_bounds()
        if bounds is None:
            return
        if follow:
            self.sel_bar.follow(bounds)
        else:
            self.sel_bar.show_at(bounds, short_text=len(self.selection[1]) <= 6)

    @staticmethod
    def line_rects(words) -> list:
        lines: OrderedDict = OrderedDict()
        for w in words:
            key = (w[5], w[6])
            r = pymupdf.Rect(w[:4])
            lines[key] = lines[key] | r if key in lines else r
        return list(lines.values())

    def selected_text(self) -> str:
        if not self.selection:
            return ""
        out, last = [], None
        for w in self.selection[1]:
            key = (w[5], w[6])
            if last is not None:
                out.append("\n" if key != last else " ")
            out.append(w[4])
            last = key
        return "".join(out)

    def copy_selection(self):
        text = self.selected_text()
        if text:
            QGuiApplication.clipboard().setText(text)
            self.toast.show_message("Copied")

    def select_all_on_page(self):
        if self.pages:
            words = self.pdf.words(self.current_page)
            if words:
                self._set_selection((self.current_page, list(words)))
                self._place_sel_bar()

    def markup_selection(self, kind: str):
        if self.selection:
            i, words = self.selection
            self.pdf.add_markup(i, kind, self.line_rects(words), self.color)
            self.clear_selection()

    def lookup_meaning(self):
        text = self.selected_text()
        if not text:
            self.toast.show_message("Select a word first (double-click it)")
            return
        bounds = self._selection_bounds()
        self.sel_bar.hide()
        self.dict_card.lookup(" ".join(text.split()[:8]), bounds)

    def label_selection(self, label: str):
        """Highlight the selection as a case label (Facts, Issue, Holding…)."""
        if not self.selection:
            self.toast.show_message("Select some text first")
            return
        from .study.labels import color_of
        i, words = self.selection
        self.pdf.add_markup(i, "highlight", self.line_rects(words), color_of(label), subject=label)
        self.clear_selection()
        self.toast.show_message(label, 900)

    def copy_with_citation(self, quote: bool = True):
        """Copy the selection with its citation (or just the citation) in the chosen style.

        Plain text and HTML go on the clipboard together, so word processors get the case name in
        italics and plain editors get clean text."""
        text = self.selected_text()
        if not text:
            self.toast.show_message("Select the passage to quote first" if quote
                                    else "Select the passage you're citing first")
            return
        from PySide6.QtCore import QMimeData, QSettings
        from .study.cite import cite
        style = QSettings("PdfReader", "PdfReader").value("citeStyle", "Simple")
        i, words = self.selection
        plain, rich = cite(text, self.pdf.doc, self.pdf.path, i, min(w[1] for w in words), style, quote)
        if QGuiApplication.platformName() == "offscreen":
            QGuiApplication.clipboard().setText(plain)     # its clipboard crashes on exit with QMimeData
        else:
            mime = QMimeData()
            mime.setText(plain)
            mime.setHtml(rich)
            QGuiApplication.clipboard().setMimeData(mime)
        self.sel_bar.hide()
        what = "Copied with citation" if quote else "Citation copied"
        self.toast.show_message(what if style == "Simple" else f"{what} ({style})", 1600)

    def copy_citation_only(self):
        self.copy_with_citation(quote=False)

    # ================================================================ effects (animations on the page)
    def effect(self, i: int, unrot_rect, kind: str = "ripple", color: QColor | None = None, ms: int = 650):
        if not Anim.enabled or i >= len(self.pages):
            return
        e = {"page": i, "rect": self.pdf.to_display_rect(i, unrot_rect), "kind": kind,
             "color": QColor(color or to_qcolor(self.color)), "t": 0.0}
        self._effects.append(e)

        def step(v, e=e):
            e["t"] = v
            if e["page"] < len(self.pages):
                self.pages[e["page"]].update()

        def done(e=e):
            if e in self._effects:
                self._effects.remove(e)
            if e["page"] < len(self.pages):
                self.pages[e["page"]].update()

        tween(self, 0.0, 1.0, ms, step, Ease.OutCubic, done)

    def _on_flash(self, i, rect):
        self.effect(i, rect, "ripple")

    def _paint_effects(self, painter: QPainter, i: int):
        for e in self._effects:
            if e["page"] != i:
                continue
            t, r, c = e["t"], QRectF(e["rect"]), QColor(e["color"])
            if e["kind"] == "ripple":   # ring that grows and fades
                g = 3 + 22 * t
                c.setAlphaF(0.85 * (1 - t))
                painter.setPen(QPen(c, 3.5 * (1 - t) + 0.5))
                fill = QColor(c)
                fill.setAlphaF(0.22 * (1 - t))
                painter.setBrush(fill)
                painter.drawRoundedRect(r.adjusted(-g, -g, g, g), 6, 6)
            elif e["kind"] == "vanish":  # shrink + fade (erased)
                s = 0.5 * t
                rr = r.adjusted(r.width() * s / 2, r.height() * s / 2, -r.width() * s / 2, -r.height() * s / 2)
                c.setAlphaF(0.55 * (1 - t))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(c)
                painter.drawRoundedRect(rr, 4, 4)
            elif e["kind"] == "pulse":   # search hit: glow that swells then settles
                a = math.sin(math.pi * t)
                g = 6 * a
                c.setAlphaF(0.6 * a)
                painter.setPen(QPen(c, 2))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(r.adjusted(-g, -g, g, g), 3, 3)

    def _tick_ants(self):
        self._ants = (self._ants + 1) % 16
        if self._drag_rect and self._drag_rect[0] < len(self.pages):
            self.pages[self._drag_rect[0]].update()

    def _tick_idle(self):
        if self.pages:
            self._idle_timer.stop()
            return
        self._idle_phase = (self._idle_phase + 0.012) % 1.0
        self.viewport().update()

    def drawForeground(self, painter: QPainter, rect):
        if self.pages:
            if self.presenting and self.tool == Tool.LASER and self._laser:
                self._paint_laser(painter)
            return
        # animated welcome screen
        painter.save()
        painter.resetTransform()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        vp = self.viewport().rect()
        c = QPointF(vp.center().x(), vp.center().y() - 30)
        s = math.sin(self._idle_phase * 2 * math.pi) if Anim.enabled else 0
        for k, alpha in ((2, 18), (1, 30), (0, 45)):
            r = 52 + k * 22 + s * (4 + 4 * k)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(120, 170, 255, int(alpha + 12 * s)))
            painter.drawEllipse(c, r, r)
        bob = s * 4
        doc = QRectF(c.x() - 22, c.y() - 29 + bob, 44, 58)
        path = QPainterPath()
        path.moveTo(doc.topLeft())
        path.lineTo(doc.right() - 13, doc.top())
        path.lineTo(doc.right(), doc.top() + 13)
        path.lineTo(doc.bottomRight())
        path.lineTo(doc.bottomLeft())
        path.closeSubpath()
        painter.setBrush(QColor("white"))
        painter.drawPath(path)
        painter.setPen(QPen(QColor(120, 140, 170), 2))
        for n in range(4):
            yy = doc.top() + 22 + n * 8
            painter.drawLine(QPointF(doc.left() + 8, yy), QPointF(doc.right() - 8 - (n % 2) * 8, yy))
        painter.setPen(QColor(235, 238, 245))
        f = QFont(self.font())
        f.setPointSize(15)
        f.setBold(True)
        painter.setFont(f)
        painter.drawText(QRectF(0, c.y() + 100, vp.width(), 30), Qt.AlignmentFlag.AlignHCenter, "Open a PDF  ·  Ctrl+O")
        f.setPointSize(10)
        f.setBold(False)
        painter.setFont(f)
        painter.setPen(QColor(170, 176, 188))
        painter.drawText(QRectF(0, c.y() + 132, vp.width(), 24), Qt.AlignmentFlag.AlignHCenter,
                         "or drop a file here  ·  Ctrl+N for a blank canvas to draw on")
        painter.restore()

    # ================================================================ overlays
    def paint_overlays(self, painter: QPainter, i: int):
        pdf = self.pdf
        if self.selection and self.selection[0] == i:
            for r in self.line_rects(self.selection[1]):
                painter.fillRect(pdf.to_display_rect(i, r), SELECTION_COLOR)
        for n, (pi, r) in enumerate(self.search_hits):
            if pi == i:
                painter.fillRect(pdf.to_display_rect(i, r),
                                 CURRENT_HIT_COLOR if n == self.search_index else HIT_COLOR)
        if self._spoken and self._spoken[0] == i:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(SPOKEN_COLOR)
            painter.drawRoundedRect(pdf.to_display_rect(i, self._spoken[1]).adjusted(-2, -1, 2, 1), 3, 3)
        if self.selected_annot and self.selected_annot["page"] == i:
            painter.setPen(QPen(ACCENT, 0, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(pdf.to_display_rect(i, self.selected_annot["rect"]).adjusted(-2, -2, 2, 2))
            if self._handle:
                self._paint_handle_preview(painter)
            elif not (self._move and self._dragging) and self.tool == Tool.SELECT:
                self._paint_handles(painter, self.selected_annot)
        self._paint_voice(painter, i)
        if self._move and self._move[0]["page"] == i and self._dragging:
            annot, _, delta = self._move
            ghost = pdf.to_display_rect(i, annot["rect"]).translated(delta)
            painter.setPen(QPen(ACCENT, 0, Qt.PenStyle.DashLine))
            painter.setBrush(QColor(0, 120, 215, 40))
            painter.drawRect(ghost)
        if self._erase and self._erase[0] == i:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(230, 50, 50, 90))
            for r in self._erase[1].values():
                painter.drawRect(pdf.to_display_rect(i, r))
        if self._stroke and self._stroke[0] == i and len(self._stroke[1]) > 1:
            path = QPainterPath()
            pts = [pdf.to_display_point(i, *p) for p in self._stroke[1]]
            path.moveTo(pts[0])
            for p in pts[1:]:
                path.lineTo(p)
            c = to_qcolor(self.color)
            width = self.stroke_width
            if self.tool == Tool.MARKER:
                c.setAlphaF(MARKER_OPACITY)
                width = self._marker_width()
            painter.setPen(QPen(c, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
        if self._shape and self._shape[0] == i:
            self._paint_shape_preview(painter, *self._shape[1:])
        if self._drag_rect and self._drag_rect[0] == i:
            pen = QPen(ACCENT, 0, Qt.PenStyle.CustomDashLine)
            pen.setDashPattern([5, 3])
            pen.setDashOffset(-self._ants)  # marching ants
            painter.setPen(pen)
            painter.setBrush(QColor(0, 120, 215, 25))
            painter.drawRect(self._drag_rect[1])
        self._paint_effects(painter, i)

    def _marker_width(self) -> float:
        return max(8.0, self.stroke_width * 5)

    def _paint_shape_preview(self, painter: QPainter, p0: QPointF, p1: QPointF):
        c = to_qcolor(self.color)
        painter.setPen(QPen(c, self.stroke_width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                            Qt.PenJoinStyle.RoundJoin))
        fill = self._fill_color()
        painter.setBrush(to_qcolor(fill) if fill and self.tool in (Tool.RECT, Tool.ELLIPSE)
                         else Qt.BrushStyle.NoBrush)
        if self.tool in (Tool.LINE, Tool.ARROW):
            painter.drawLine(p0, p1)
            if self.tool == Tool.ARROW:
                ang = math.atan2(p1.y() - p0.y(), p1.x() - p0.x())
                size = 6 + self.stroke_width * 2.5
                head = QPainterPath(p1)
                for da in (2.7, -2.7):
                    head.lineTo(p1 + QPointF(math.cos(ang + da) * size, math.sin(ang + da) * size))
                head.closeSubpath()
                painter.setBrush(c)
                painter.drawPath(head)
        elif self.tool == Tool.RECT:
            painter.drawRect(QRectF(p0, p1).normalized())
        else:
            painter.drawEllipse(QRectF(p0, p1).normalized())

    def _fill_color(self):
        return tuple(0.72 + c * 0.28 for c in self.color) if self.fill_shapes else None

    # ================================================================ tools
    def set_tool(self, tool: str):
        self.tool = tool
        self._press = None
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag if tool == Tool.HAND
                         else QGraphicsView.DragMode.NoDrag)
        if tool != Tool.SELECT:
            self._select_annot(None)
        self._apply_tool_cursor()

    def _apply_tool_cursor(self):
        cs = Qt.CursorShape
        cursors = {
            Tool.SELECT: cs.IBeamCursor, Tool.BOX: cs.CrossCursor, Tool.HIGHLIGHT: cs.IBeamCursor,
            Tool.UNDERLINE: cs.IBeamCursor, Tool.STRIKEOUT: cs.IBeamCursor, Tool.NOTE: cs.PointingHandCursor,
            Tool.TEXTBOX: cs.CrossCursor, Tool.EDIT: cs.IBeamCursor, Tool.PEN: cs.CrossCursor,
            Tool.MARKER: cs.CrossCursor, Tool.LINE: cs.CrossCursor, Tool.ARROW: cs.CrossCursor,
            Tool.RECT: cs.CrossCursor, Tool.ELLIPSE: cs.CrossCursor, Tool.IMAGE: cs.CrossCursor,
        }
        if self.tool == Tool.HAND:
            self.viewport().unsetCursor()
        elif self.tool == Tool.LASER:
            self.viewport().setCursor(Qt.CursorShape.BlankCursor)
        elif self.tool == Tool.ERASER:
            self.viewport().setCursor(_eraser_cursor())
        else:
            self.viewport().setCursor(cursors[self.tool])

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.tool in (Tool.SELECT, Tool.HAND, Tool.LASER):
            t = self._badge_at(e.position().toPoint())
            if t is not None:
                self.hear_requested.emit(t)
                return
        if self.tool == Tool.LASER:
            if e.button() == Qt.MouseButton.LeftButton:
                self.goto_page(self.current_page + 1, True)
            return
        if self.tool == Tool.HAND or e.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(e)
            return
        self.sel_bar.hide()
        if self.tool == Tool.SELECT and self.selected_annot:
            a = self.selected_annot
            local = self.mapToScene(e.position().toPoint()) - self.pages[a["page"]].pos()
            kind = self._handle_at(a, local)
            if kind:
                self._handle = {"annot": a, "kind": kind, "start": local, "cur": local, "shift": False,
                                "rect0": self.pdf.to_display_rect(a["page"], a["rect"])}
                return
        hit = self._hit(e.position().toPoint())
        if not hit:
            self.clear_selection()
            self._select_annot(None)
            return
        i, dpt, upt = hit
        self._press = (i, dpt, upt)
        self._dragging = False
        g = self.tool
        if g == Tool.SELECT and e.modifiers() & Qt.KeyboardModifier.AltModifier:
            g = Tool.BOX
        self._gesture = g
        if g == Tool.SELECT:
            self.clear_selection()
            annot = self.pdf.annot_at(i, *upt)
            self._select_annot(annot)
            # movable things (shapes, ink, images, notes) get dragged; otherwise drag selects text
            movable = annot and annot["type"] in self.pdf.MOVABLE_TYPES
            self._move = (annot, dpt, QPointF()) if movable else None
        elif g in MARKUP_TOOLS:
            self.clear_selection()
        elif g in FREEHAND_TOOLS:
            self._stroke = (i, [upt])
        elif g in SHAPE_TOOLS:
            self._shape = (i, dpt, dpt)
        elif g in RECT_DRAG_TOOLS:
            if g == Tool.BOX:
                self.clear_selection()
            self._drag_rect = (i, QRectF(dpt, dpt))
            self._ants_timer.start()
        elif g == Tool.ERASER:
            self._erase = (i, {})
            self._erase_at(i, upt)

    def mouseMoveEvent(self, e):
        if self.tool == Tool.LASER:
            self._laser.append((e.position(), time.monotonic()))
            if not self._laser_timer.isActive():
                self._laser_timer.start()
            return
        if self._handle:
            h = self._handle
            h["cur"] = self.mapToScene(e.position().toPoint()) - self.pages[h["annot"]["page"]].pos()
            h["shift"] = bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self.pages[h["annot"]["page"]].update()
            return
        if self.tool == Tool.HAND:
            super().mouseMoveEvent(e)
            return
        if not self._press:
            self._hover(e.position().toPoint())
            super().mouseMoveEvent(e)
            return
        i, dpt0, upt0 = self._press
        dpt, upt = self._local(e.position().toPoint(), i)
        if not self._dragging and (dpt - dpt0).manhattanLength() * self.zoom < 4:
            return
        self._dragging = True
        g = self._gesture
        shift = e.modifiers() & Qt.KeyboardModifier.ShiftModifier
        if g == Tool.SELECT and self._move:
            self._move = (self._move[0], self._move[1], dpt - self._move[1])
            self.pages[i].update()
        elif g == Tool.SELECT or g in MARKUP_TOOLS:
            self._select_range(i, upt0, upt)
        elif g in FREEHAND_TOOLS:
            self._stroke[1].append(upt)
            self.pages[i].update()
        elif g in SHAPE_TOOLS:
            if shift:
                dpt = self._constrain(dpt0, dpt, g)
            self._shape = (i, dpt0, dpt)
            self.pages[i].update()
        elif g in RECT_DRAG_TOOLS:
            self._drag_rect = (i, QRectF(dpt0, dpt).normalized())
            if g == Tool.BOX:
                self._select_in_box(i, self._drag_rect[1])
            self.pages[i].update()
        elif g == Tool.ERASER:
            self._erase_at(i, upt)

    def mouseReleaseEvent(self, e):
        if self._handle:
            self._finish_handle()
            return
        if self.tool == Tool.HAND or not self._press:
            super().mouseReleaseEvent(e)
            return
        i, dpt0, upt0 = self._press
        self._press = None
        self._ants_timer.stop()
        g = self._gesture
        if g == Tool.SELECT:
            if self._move:
                annot, start, delta = self._move
                self._move = None
                if self._dragging:
                    a = self.pdf.from_display_point(i, start.x(), start.y())
                    b = self.pdf.from_display_point(i, start.x() + delta.x(), start.y() + delta.y())
                    new = self.pdf.move_annot(i, annot["xref"], b[0] - a[0], b[1] - a[1])
                    self._select_annot(self.pdf.annot_info(i, new), pop=False)
                self.pages[i].update()
            elif self.selection:
                self._place_sel_bar()
        elif g in MARKUP_TOOLS:
            if self._dragging:
                self.markup_selection(g)
        elif g == Tool.NOTE:
            self.add_note_at(i, upt0)
        elif g in FREEHAND_TOOLS:
            stroke, self._stroke = self._stroke, None
            if stroke and len(stroke[1]) > 1:
                if g == Tool.MARKER:
                    self.pdf.add_ink(i, stroke[1], self.color, self._marker_width(), MARKER_OPACITY)
                else:
                    self.pdf.add_ink(i, stroke[1], self.color, self.stroke_width)
            self.pages[i].update()
        elif g in SHAPE_TOOLS:
            shape, self._shape = self._shape, None
            self.pages[i].update()
            if shape and self._dragging:
                _, p0, p1 = shape
                kind = {Tool.LINE: "line", Tool.ARROW: "arrow", Tool.RECT: "rect", Tool.ELLIPSE: "ellipse"}[g]
                self.pdf.add_shape(i, kind, self.pdf.from_display_point(i, p0.x(), p0.y()),
                                   self.pdf.from_display_point(i, p1.x(), p1.y()),
                                   self.color, self.stroke_width, self._fill_color())
        elif g in RECT_DRAG_TOOLS:
            drag, self._drag_rect = self._drag_rect, None
            r = drag[1] if (drag and self._dragging) else QRectF()
            self.pages[i].update()
            if g == Tool.BOX:
                if self.selection:
                    self._place_sel_bar()
            elif g == Tool.TEXTBOX:
                if r.width() < 15 or r.height() < 10:
                    r = QRectF(dpt0.x(), dpt0.y(), 200, 50)
                self.add_textbox(i, r)
            elif g == Tool.IMAGE:
                self.insert_image_dialog(i, r if r.width() > 10 and r.height() > 10 else None, dpt0)
        elif g == Tool.ERASER:
            erase, self._erase = self._erase, None
            if erase and erase[1]:
                for rect in erase[1].values():
                    self.effect(i, rect, "vanish", QColor(230, 60, 60), 420)
                self.pdf.delete_annots(i, list(erase[1]))
            self.pages[i].update()
        elif g == Tool.EDIT:
            self.edit_text_at(i, upt0)

    @staticmethod
    def _constrain(p0: QPointF, p1: QPointF, tool) -> QPointF:
        d = p1 - p0
        if tool in (Tool.RECT, Tool.ELLIPSE):  # square / circle
            s = max(abs(d.x()), abs(d.y()))
            return p0 + QPointF(math.copysign(s, d.x() or 1), math.copysign(s, d.y() or 1))
        ang = round(math.atan2(d.y(), d.x()) / (math.pi / 4)) * (math.pi / 4)  # 45° steps
        length = math.hypot(d.x(), d.y())
        return p0 + QPointF(math.cos(ang) * length, math.sin(ang) * length)

    def _erase_at(self, i, upt):
        a = self.pdf.annot_at(i, *upt)
        if a and a["xref"] not in self._erase[1]:
            self._erase[1][a["xref"]] = a["rect"]
            self.pages[i].update()

    def _hover(self, pos):
        if self.tool != Tool.SELECT:
            return
        if self._badge_at(pos) is not None:
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
            self.viewport().setToolTip("Click to hear what you said when you drew this")
            return
        self.viewport().setToolTip("")
        a = self.selected_annot
        if a and a["page"] < len(self.pages):
            kind = self._handle_at(a, self.mapToScene(pos) - self.pages[a["page"]].pos())
            if kind:
                self.viewport().setCursor(_rotate_cursor() if kind == "rot" else HANDLE_CURSORS[kind])
                return
        hit = self._hit(pos)
        annot = self.pdf.annot_at(hit[0], *hit[2]) if hit else None
        if annot and annot["type"] in self.pdf.MOVABLE_TYPES:
            self.viewport().setCursor(Qt.CursorShape.SizeAllCursor)
        elif annot:
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.viewport().setCursor(Qt.CursorShape.IBeamCursor)

    def mouseDoubleClickEvent(self, e):
        if self.tool != Tool.SELECT or e.button() != Qt.MouseButton.LeftButton:
            super().mouseDoubleClickEvent(e)
            return
        hit = self._hit(e.position().toPoint())
        if not hit:
            return
        i, _, (x, y) = hit
        annot = self.pdf.annot_at(i, x, y)
        if annot:
            if annot["type"] != "Stamp":
                self.edit_annot_content(annot)
            return
        for w in self.pdf.words(i):  # select the word under the cursor
            if w[0] <= x <= w[2] and w[1] <= y <= w[3]:
                self._set_selection((i, [w]))
                self._place_sel_bar()
                break

    def keyPressEvent(self, e):
        K = Qt.Key
        if self.presenting:
            if e.key() in (K.Key_Right, K.Key_Down, K.Key_PageDown, K.Key_Space, K.Key_Return):
                self.goto_page(self.current_page + 1, True)
                return
            if e.key() in (K.Key_Left, K.Key_Up, K.Key_PageUp, K.Key_Backspace):
                self.goto_page(self.current_page - 1, True)
                return
            if e.key() == K.Key_Escape:
                if self.tool != Tool.LASER:
                    self.set_tool(Tool.LASER)
                    self.toast.show_message("Laser pointer · Esc again to leave the presentation", 1400)
                else:
                    self.exit_presentation.emit()
                return
        arrows = {K.Key_Left: (-1, 0), K.Key_Right: (1, 0), K.Key_Up: (0, -1), K.Key_Down: (0, 1)}
        if e.key() in arrows and self.selected_annot and self.tool == Tool.SELECT \
                and self.selected_annot["type"] in self.pdf.MOVABLE_TYPES:
            step = 10 if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
            dx, dy = arrows[e.key()]
            self.nudge_selected(dx * step, dy * step)
            return
        if e.key() == K.Key_Escape:
            self.clear_selection()
            self._select_annot(None)
            self.stop_reading()
            fade_out(self.dict_card)
        else:
            super().keyPressEvent(e)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place_sel_bar(follow=True)

    def contextMenuEvent(self, e):
        if self.presenting:
            self.goto_page(self.current_page - 1, True)
            return
        hit = self._hit(e.pos())
        if not hit:
            return
        i, dpt, upt = hit
        menu = QMenu(self)
        annot = self.pdf.annot_at(i, *upt)
        if annot:
            self._select_annot(annot)
            if annot["type"] != "Stamp":
                menu.addAction(f"Edit {annot['type']} comment…", lambda: self.edit_annot_content(annot))
                menu.addAction("Change colour…", lambda: self.change_annot_color(annot))
            t = self.pdf.annot_time(annot["xref"])
            if t is not None and self.pdf.recorder.clip_at(t):
                menu.addAction("Hear what I said here", lambda: self.hear_requested.emit(t))
            if annot["type"] in self.pdf.ROTATABLE_TYPES:
                menu.addAction("Rotate 90° ↻", lambda: self.rotate_annot(annot, 90))
                menu.addAction("Rotate 90° ↺", lambda: self.rotate_annot(annot, -90))
            menu.addAction("Delete", lambda: self.delete_annot(annot))
            menu.addSeparator()
        if self.selection and self.selection[0] == i:
            menu.addAction("Copy", self.copy_selection)
            menu.addAction("Look up meaning", self.lookup_meaning)
            menu.addAction("Read aloud", self.read_aloud)
            menu.addAction("Search the web", lambda: web_search(self.selected_text()))
            menu.addSeparator()
            menu.addAction("Highlight", lambda: self.markup_selection("highlight"))
            menu.addAction("Underline", lambda: self.markup_selection("underline"))
            menu.addAction("Strike out", lambda: self.markup_selection("strikeout"))
            menu.addAction("Squiggly", lambda: self.markup_selection("squiggly"))
            menu.addSeparator()
        menu.addAction("Add note here…", lambda: self.add_note_at(i, upt))
        menu.addAction("Insert image here…", lambda: self.insert_image_dialog(i, None, dpt))
        menu.addAction("Edit / insert text here…", lambda: self.edit_text_at(i, upt))
        menu.exec(e.globalPos())

    # ================================================================ actions
    def _select_annot(self, annot, pop: bool = True):
        old = self.selected_annot
        self.selected_annot = annot
        if annot and pop and Anim.enabled and (not old or old["xref"] != annot["xref"]):
            def step(v, pg=annot["page"]):
                self._handles_t = v
                if pg < len(self.pages):
                    self.pages[pg].update()
            self._handles_t = 0.0
            tween(self, 0.0, 1.0, 220, step, Ease.OutBack)
        for a in (old, annot):
            if a and a["page"] < len(self.pages):
                self.pages[a["page"]].update()

    def delete_annot(self, annot):
        self.effect(annot["page"], annot["rect"], "vanish", QColor(230, 60, 60), 420)
        self.selected_annot = None
        self.pdf.delete_annot(annot["page"], annot["xref"])

    def delete_selected_annot(self) -> bool:
        if not self.selected_annot:
            return False
        self.delete_annot(self.selected_annot)
        return True

    def edit_annot_content(self, annot):
        text, ok = QInputDialog.getMultiLineText(self, f"{annot['type']} annotation", "Comment:",
                                                 annot["content"])
        if ok:
            self.pdf.set_annot_content(annot["page"], annot["xref"], text)

    def change_annot_color(self, annot):
        initial = to_qcolor(annot["color"]) if annot.get("color") else to_qcolor(self.color)
        c = QColorDialog.getColor(initial, self, "Colour")
        if c.isValid():
            self.pdf.set_annot_color(annot["page"], annot["xref"], (c.redF(), c.greenF(), c.blueF()))

    def add_note_at(self, i, upt):
        text, ok = QInputDialog.getMultiLineText(self, "Add note", "Note text:")
        if ok and text.strip():
            self.pdf.add_note(i, upt[0], upt[1], text, self.color)

    def add_textbox(self, i, display_rect: QRectF):
        text, ok = QInputDialog.getMultiLineText(self, "Add text box", "Text:")
        if ok and text.strip():
            light = tuple(0.75 + c * 0.25 for c in self.color)  # pastel version of current colour
            self.pdf.add_textbox(i, self._unrot_rect(i, display_rect), text, fill=light)

    def edit_text_at(self, i, upt):
        span = self.pdf.span_at(i, *upt)
        if span:
            text, ok = QInputDialog.getText(self, "Edit text",
                                            f"Replace text  (font: {span['font']}, {span['size']:.1f}pt):",
                                            text=span["text"])
            if ok and text != span["text"]:
                self.pdf.replace_span(i, span, text)
        else:
            text, ok = QInputDialog.getText(self, "Insert text", "Text to insert at this point:")
            if ok and text:
                self.pdf.insert_text(i, upt[0], upt[1], text, color=self.color)

    # ---------------------------------------------------------------- resize / rotate handles
    def _handle_points(self, annot) -> dict:
        """Handle name -> position in page display coords."""
        i, t = annot["page"], annot["type"]
        r = self.pdf.to_display_rect(i, annot["rect"]).adjusted(-2, -2, 2, 2)
        pts = {}
        if t in self.pdf.RESIZABLE_TYPES:
            cx, cy = r.center().x(), r.center().y()
            pts = {"tl": r.topLeft(), "t": QPointF(cx, r.top()), "tr": r.topRight(), "r": QPointF(r.right(), cy),
                   "br": r.bottomRight(), "b": QPointF(cx, r.bottom()), "bl": r.bottomLeft(), "l": QPointF(r.left(), cy)}
        if t in self.pdf.ROTATABLE_TYPES:
            pts["rot"] = QPointF(r.center().x(), r.top() - ROT_OFFSET_PX / self.zoom)
        return pts

    def _handle_at(self, annot, local: QPointF):
        if annot["type"] not in self.pdf.RESIZABLE_TYPES:
            return None
        tol = (HANDLE_PX + 3) / self.zoom
        for name, pt in self._handle_points(annot).items():
            if abs(pt.x() - local.x()) <= tol and abs(pt.y() - local.y()) <= tol:
                return name
        return None

    def _paint_handles(self, painter: QPainter, annot):
        pts = self._handle_points(annot)
        if not pts:
            return
        s = max(0.0, self._handles_t)
        hs = HANDLE_PX / self.zoom * s
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if "rot" in pts:
            painter.setPen(QPen(ACCENT, 1.2 / self.zoom))
            top = pts.get("t", pts["rot"])
            painter.drawLine(top, pts["rot"])
            painter.setBrush(QColor("white"))
            painter.drawEllipse(pts["rot"], hs * 1.25, hs * 1.25)
        painter.setPen(QPen(ACCENT, 1.2 / self.zoom))
        painter.setBrush(QColor("white"))
        for name, pt in pts.items():
            if name != "rot":
                painter.drawRect(QRectF(pt.x() - hs, pt.y() - hs, 2 * hs, 2 * hs))
        painter.restore()

    def _resized_rect(self, h) -> QRectF:
        r0, d, k = QRectF(h["rect0"]), h["cur"] - h["start"], h["kind"]
        left, right, top, bottom = r0.left(), r0.right(), r0.top(), r0.bottom()
        if k in ("tl", "l", "bl"):
            left += d.x()
        if k in ("tr", "r", "br"):
            right += d.x()
        if k in ("tl", "t", "tr"):
            top += d.y()
        if k in ("bl", "b", "br"):
            bottom += d.y()
        # corners keep the aspect ratio for images (Shift frees it) and for everything else with Shift
        keep = len(k) == 2 and (h["shift"] != (h["annot"]["type"] == "Stamp"))
        if keep and r0.width() > 0 and r0.height() > 0:
            s = max(abs(right - left) / r0.width(), abs(bottom - top) / r0.height())
            w, hh = r0.width() * s, r0.height() * s
            if "l" in k:
                left = right - w
            else:
                right = left + w
            if "t" in k:
                top = bottom - hh
            else:
                bottom = top + hh
        r = QRectF(QPointF(left, top), QPointF(right, bottom)).normalized()
        if r.width() < 4:
            r.setWidth(4)
        if r.height() < 4:
            r.setHeight(4)
        return r

    def _rot_angle(self, h) -> float:
        c = h["rect0"].center()
        a0 = math.atan2(h["start"].y() - c.y(), h["start"].x() - c.x())
        a1 = math.atan2(h["cur"].y() - c.y(), h["cur"].x() - c.x())
        ang = (math.degrees(a1 - a0) + 180) % 360 - 180
        if h["shift"]:
            ang = round(ang / 15) * 15
        return ang

    def _paint_handle_preview(self, painter: QPainter):
        h = self._handle
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(ACCENT, 1.2 / self.zoom, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(QColor(0, 120, 215, 35))
        if h["kind"] == "rot":
            ang, c = self._rot_angle(h), h["rect0"].center()
            painter.translate(c)
            painter.rotate(ang)
            painter.drawRect(h["rect0"].translated(-c))
            painter.resetTransform()
            label = f"{ang:+.0f}°"
        else:
            r = self._resized_rect(h)
            painter.drawRect(r)
            w, hh = self._unrot_rect(h["annot"]["page"], r).width, self._unrot_rect(h["annot"]["page"], r).height
            label = f"{w:.0f} × {hh:.0f}"
        painter.restore()
        # size / angle badge next to the cursor, drawn in screen pixels
        painter.save()
        f = QFont(self.font())
        f.setPixelSize(max(1, round(12 / self.zoom)))
        painter.setFont(f)
        at = h["cur"] + QPointF(14 / self.zoom, 18 / self.zoom)
        br = painter.fontMetrics().boundingRect(label)
        box = QRectF(at.x(), at.y(), br.width() + 10 / self.zoom, br.height() + 4 / self.zoom)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(30, 34, 40, 220))
        painter.drawRoundedRect(box, 4 / self.zoom, 4 / self.zoom)
        painter.setPen(QColor("white"))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, label)
        painter.restore()

    def _finish_handle(self):
        h, self._handle = self._handle, None
        a = h["annot"]
        i = a["page"]
        if (h["cur"] - h["start"]).manhattanLength() * self.zoom < 2:
            self.pages[i].update()
            return
        if h["kind"] == "rot":
            ang = self._rot_angle(h)
            new = self.pdf.transform_annot(i, a["xref"], angle=ang) if abs(ang) >= 0.5 else a["xref"]
        else:
            new = self.pdf.transform_annot(i, a["xref"], new_rect=self._unrot_rect(i, self._resized_rect(h)))
        self._select_annot(self.pdf.annot_info(i, new), pop=False)
        self.pages[i].update()

    def rotate_annot(self, annot, angle: float):
        new = self.pdf.transform_annot(annot["page"], annot["xref"], angle=angle)
        self._select_annot(self.pdf.annot_info(annot["page"], new), pop=False)

    def nudge_selected(self, dx_display: float, dy_display: float):
        a = self.selected_annot
        i = a["page"]
        p0 = self.pdf.from_display_point(i, 0, 0)
        p1 = self.pdf.from_display_point(i, dx_display, dy_display)
        new = self.pdf.move_annot(i, a["xref"], p1[0] - p0[0], p1[1] - p0[1])
        self._select_annot(self.pdf.annot_info(i, new), pop=False)

    # ---------------------------------------------------------------- narration badges
    def _voice_badges(self, i: int) -> list[tuple[QPointF, float, QRectF]]:
        """(badge centre, recording time, display rect) for drawings on page i that have narration."""
        rec = self.pdf.recorder
        if not (self.show_voice and rec.clips and self.pdf.is_open):
            return []
        out = []
        for _x, r, t in self.pdf.voice_marks(i):
            if rec.clip_at(t):
                dr = self.pdf.to_display_rect(i, r)
                out.append((QPointF(dr.right() + 16 / self.zoom, dr.top()), t, dr))
        return out

    def _badge_at(self, pos):
        if not self.pages or not self.pdf.recorder.clips:
            return None
        sp = self.mapToScene(pos)
        i = self._page_at_y(sp.y())
        local = sp - self.pages[i].pos()
        rad = (BADGE_PX + 2) / self.zoom
        for c, t, _r in self._voice_badges(i):
            if (local - c).manhattanLength() <= rad * 1.4:
                return t
        return None

    def _paint_voice(self, painter: QPainter, i: int):
        badges = self._voice_badges(i)
        if not badges:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        z = self.zoom
        pulse = 0.5 + 0.5 * math.sin(self._voice_phase * 2 * math.pi)
        for c, t, dr in badges:
            live = self.voice_now is not None and abs(t - self.voice_now) <= VOICE_GLOW
            if live:   # this drawing is what you're talking about right now
                g = (3 + 5 * pulse) / z
                glow = QColor(255, 170, 0, int(70 + 90 * pulse))
                painter.setPen(QPen(glow, 3 / z))
                painter.setBrush(QColor(255, 200, 0, int(25 + 30 * pulse)))
                painter.drawRoundedRect(dr.adjusted(-g, -g, g, g), 5 / z, 5 / z)
            rad = BADGE_PX / z * (1 + (0.18 * pulse if live else 0))
            painter.setPen(QPen(QColor("white"), 1.2 / z))
            painter.setBrush(QColor(255, 140, 0) if live else ACCENT)
            painter.drawEllipse(c, rad, rad)
            # speaker glyph
            u = rad / 8
            spk = QPainterPath()
            spk.moveTo(c + QPointF(-4.5 * u, -1.6 * u))
            spk.lineTo(c + QPointF(-2.4 * u, -1.6 * u))
            spk.lineTo(c + QPointF(0.4 * u, -4 * u))
            spk.lineTo(c + QPointF(0.4 * u, 4 * u))
            spk.lineTo(c + QPointF(-2.4 * u, 1.6 * u))
            spk.lineTo(c + QPointF(-4.5 * u, 1.6 * u))
            spk.closeSubpath()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("white"))
            painter.drawPath(spk)
            painter.setPen(QPen(QColor("white"), 1.1 * u, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawArc(QRectF(c.x() - 1.5 * u, c.y() - 2.8 * u, 5 * u, 5.6 * u), -50 * 16, 100 * 16)
        painter.restore()

    def set_voice_now(self, t):
        """Highlight drawings made around recording time t while their narration plays (None = stop)."""
        self.voice_now = t
        if t is None:
            self._voice_timer.stop()
        elif not self._voice_timer.isActive() and Anim.enabled:
            self._voice_timer.start()
        self.viewport().update()

    def _tick_voice(self):
        self._voice_phase = (self._voice_phase + 0.04) % 1.0
        self.viewport().update()

    # ---------------------------------------------------------------- read aloud
    def _speech(self):
        if self._tts is None:
            from PySide6.QtTextToSpeech import QTextToSpeech

            from .readaloud import qt_speech_engine
            self._tts = QTextToSpeech(qt_speech_engine(), self)
            self._tts.sayingWord.connect(self._on_saying_word)
            self._tts.stateChanged.connect(self._on_speech_state)
        return self._tts

    @property
    def speaking(self) -> bool:
        return self._speak is not None

    def read_aloud(self):
        """Speak the selected text (or the current page), highlighting each word as it is read."""
        if self.speaking:
            self.stop_reading()
            return
        if not self.pages:
            return
        if self.selection:
            i, words = self.selection
        else:
            i = self.current_page
            words = list(self.pdf.words(i))
        if not words:
            self.toast.show_message("No text to read on this page")
            return
        offsets, parts, pos = [], [], 0
        for w in words:
            offsets.append(pos)
            parts.append(w[4])
            pos += len(w[4]) + 1
        self._speak = (i, words, offsets)
        self.sel_bar.hide()
        from .readaloud import OfflineReader, qt_speech_works
        if qt_speech_works():
            self._speech().say(" ".join(parts))
        else:
            if self._offline is None:
                self._offline = OfflineReader(self)
                self._offline.word.connect(self._on_offline_word)
                self._offline.finished.connect(self.stop_reading)
                self._offline.status.connect(lambda m: self.toast.show_message(m, 3000))
            self._offline.start(parts)
        self.speaking_changed.emit(True)
        self.toast.show_message("Reading aloud · Esc to stop", 1400)

    def stop_reading(self):
        if self._tts is not None and self._speak is not None:
            self._tts.stop()
        if self._offline is not None and self._speak is not None:
            self._offline.stop(emit=False)
        was = self._speak is not None
        self._speak = None
        old, self._spoken = self._spoken, None
        if old and old[0] < len(self.pages):
            self.pages[old[0]].update()
        if was:
            self.speaking_changed.emit(False)

    def _on_saying_word(self, word, _id, start, length):
        if not self._speak:
            return
        i, words, offsets = self._speak
        self._show_spoken(max(0, bisect_right(offsets, start) - 1))

    def _on_offline_word(self, k: int):
        if self._speak:
            self._show_spoken(k)

    def _show_spoken(self, k: int):
        i, words, offsets = self._speak
        w = words[min(k, len(words) - 1)]
        self._spoken = (i, pymupdf.Rect(w[:4]))
        if i < len(self.pages):
            self.pages[i].update()
            vr = self._page_rect_to_view(i, w[:4])
            if not self.viewport().rect().adjusted(20, 40, -20, -40).contains(vr.translated(-self.viewport().pos())):
                d = vr.center() - self.viewport().rect().center()
                self.scroll_to(self.horizontalScrollBar().value() + d.x(), self.verticalScrollBar().value() + d.y())

    def _on_speech_state(self, state):
        from PySide6.QtTextToSpeech import QTextToSpeech
        if state in (QTextToSpeech.State.Ready, QTextToSpeech.State.Error) and self._speak is not None:
            self.stop_reading()

    # ---------------------------------------------------------------- presentation / laser
    def set_presenting(self, on: bool):
        self.presenting = on
        policy = Qt.ScrollBarPolicy.ScrollBarAlwaysOff if on else Qt.ScrollBarPolicy.ScrollBarAsNeeded
        self.setVerticalScrollBarPolicy(policy)
        self.setHorizontalScrollBarPolicy(policy)
        self.setBackgroundBrush(QColor("#000000") if on else QColor("#3c3f44"))
        self._laser.clear()
        self.clear_selection()
        self._select_annot(None)
        self.set_tool(Tool.LASER if on else Tool.SELECT)

    def _tick_laser(self):
        now = time.monotonic()
        if len(self._laser) > 1:
            # keep the recent trail; the newest point (the dot itself) always stays
            self._laser = [(p, t) for p, t in self._laser[:-1] if now - t < LASER_TRAIL] + [self._laser[-1]]
        self.viewport().update()
        if len(self._laser) <= 1 and self._laser and now - self._laser[-1][1] > LASER_TRAIL:
            self._laser_timer.stop()

    def _paint_laser(self, painter: QPainter):
        now = time.monotonic()
        painter.save()
        painter.resetTransform()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pts = self._laser
        for (a, ta), (b, _) in zip(pts, pts[1:]):
            age = clamp01((now - ta) / LASER_TRAIL)
            c = QColor(255, 40, 40, int(200 * (1 - age)))
            painter.setPen(QPen(c, 7 * (1 - age) + 1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(a, b)
        at = pts[-1][0]
        g = QRadialGradient(at, 18)
        g.setColorAt(0.0, QColor(255, 255, 255, 255))
        g.setColorAt(0.18, QColor(255, 60, 60, 255))
        g.setColorAt(0.45, QColor(255, 30, 30, 120))
        g.setColorAt(1.0, QColor(255, 0, 0, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(g)
        painter.drawEllipse(at, 18, 18)
        painter.restore()

    # ---------------------------------------------------------------- images
    def insert_image_dialog(self, i: int, display_rect: QRectF | None = None, at: QPointF | None = None):
        path, _ = QFileDialog.getOpenFileName(self, "Insert image", "", IMAGE_FILTER)
        if path:
            img = QImage(path)
            if img.isNull():
                self.toast.show_message("Couldn't read that image")
                return
            with open(path, "rb") as f:
                data = f.read()
            if not path.lower().endswith((".png", ".jpg", ".jpeg")):
                data = self._png_bytes(img)  # normalise less common formats to PNG
            self.insert_image(img, data, i, display_rect, at)

    def paste_image(self) -> bool:
        img = QGuiApplication.clipboard().image()
        if img.isNull():
            return False
        self.insert_image(img, self._png_bytes(img), self.current_page)
        return True

    @staticmethod
    def _png_bytes(img: QImage) -> bytes:
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        img.save(buf, "PNG")
        return bytes(ba)

    def insert_image(self, img: QImage, data: bytes, i: int, display_rect: QRectF | None = None,
                     at: QPointF | None = None):
        """Place an image on page i: fitted into display_rect, centred on `at`, or centred in view."""
        if not self.pages:
            return
        page = self.pages[i]
        iw, ih = img.width() * 0.75, img.height() * 0.75  # px -> pt at 96 dpi
        if display_rect is not None:
            s = min(display_rect.width() / iw, display_rect.height() / ih)
            w, h = iw * s, ih * s
            c = display_rect.center()
        else:
            s = min(1.0, page.w * 0.6 / iw, page.h * 0.6 / ih)
            w, h = iw * s, ih * s
            if at is None:
                at = self.mapToScene(self.viewport().rect().center()) - page.pos()
                if not (0 <= at.x() <= page.w and 0 <= at.y() <= page.h):
                    at = QPointF(page.w / 2, page.h / 2)  # page not under view centre: use its middle
            c = at
        x = min(max(c.x() - w / 2, 0), max(page.w - w, 0))
        y = min(max(c.y() - h / 2, 0), max(page.h - h, 0))
        self.pdf.add_image(i, self._unrot_rect(i, QRectF(x, y, w, h)), data)
        self.toast.show_message("Image added — drag it with Select to move, Del to remove")

    # ================================================================ search
    def search(self, text: str) -> int:
        self.search_hits = self.pdf.search(text) if text and self.pdf.is_open else []
        self.search_index = 0 if self.search_hits else -1
        self.viewport().update()
        if self.search_hits:
            self._show_hit()
        self.search_changed.emit(self.search_index, len(self.search_hits))
        return len(self.search_hits)

    def search_step(self, delta: int):
        if not self.search_hits:
            return
        self.search_index = (self.search_index + delta) % len(self.search_hits)
        self.viewport().update()
        self._show_hit()
        self.search_changed.emit(self.search_index, len(self.search_hits))

    def clear_search(self):
        self.search("")

    def _show_hit(self):
        i, r = self.search_hits[self.search_index]
        sr = self.pdf.to_display_rect(i, r).translated(self.pages[i].pos())
        vr = self.mapFromScene(sr).boundingRect()
        if not self.viewport().rect().adjusted(40, 60, -40, -60).contains(vr):
            d = vr.center() - self.viewport().rect().center()
            self.scroll_to(self.horizontalScrollBar().value() + d.x(), self.verticalScrollBar().value() + d.y())
        self.effect(i, r, "pulse", CURRENT_HIT_COLOR, 700)
