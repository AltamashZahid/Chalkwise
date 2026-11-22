"""Left sidebar: page thumbnails, document outline, annotation list and narration transcript."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QIcon, QPixmap
from PySide6.QtWidgets import (
    QHBoxLayout, QLineEdit, QListView, QListWidget, QListWidgetItem, QPushButton, QTabWidget, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

from .document import PdfDocument

THUMB_W = 120


def _mmss(t: float) -> str:
    t = max(0, int(t))
    return f"{t // 60}:{t % 60:02d}"


class Sidebar(QTabWidget):
    page_requested = Signal(int)
    play_requested = Signal(float)      # recording time to play narration from
    transcribe_requested = Signal()

    def __init__(self, pdf: PdfDocument, parent=None):
        super().__init__(parent)
        self.pdf = pdf

        self.thumbs = QListWidget()
        self.thumbs.setViewMode(QListView.ViewMode.IconMode)
        self.thumbs.setFlow(QListView.Flow.TopToBottom)
        self.thumbs.setWrapping(False)
        self.thumbs.setMovement(QListView.Movement.Static)
        self.thumbs.setResizeMode(QListView.ResizeMode.Adjust)
        self.thumbs.setIconSize(QSize(THUMB_W, int(THUMB_W * 1.42)))
        self.thumbs.setSpacing(6)
        self.thumbs.itemClicked.connect(lambda it: self.page_requested.emit(self.thumbs.row(it)))

        self.outline = QTreeWidget()
        self.outline.setHeaderHidden(True)
        self.outline.itemClicked.connect(self._outline_clicked)

        self.annots = QListWidget()
        self.annots.setWordWrap(True)
        self.annots.itemClicked.connect(lambda it: self.page_requested.emit(it.data(Qt.ItemDataRole.UserRole)))

        self.addTab(self.thumbs, "Pages")
        self.addTab(self.outline, "Outline")
        self.addTab(self.annots, "Annotations")

        # narration transcript: search what you said, click a line to hear it
        self.narr = QWidget()
        lay = QVBoxLayout(self.narr)
        lay.setContentsMargins(4, 4, 4, 4)
        self.narr_search = QLineEdit()
        self.narr_search.setPlaceholderText("Search what you said…")
        self.narr_search.setClearButtonEnabled(True)
        self.narr_search.textChanged.connect(lambda _: self.refresh_narration())
        self.narr_list = QListWidget()
        self.narr_list.setWordWrap(True)
        self.narr_list.itemClicked.connect(self._narr_clicked)
        row = QHBoxLayout()
        self.transcribe_btn = QPushButton("📝 Transcribe")
        self.transcribe_btn.setToolTip("Turn the narration into text (offline)")
        self.transcribe_btn.clicked.connect(self.transcribe_requested.emit)
        copy = QPushButton("⧉ Copy text")
        copy.setToolTip("Copy the whole transcript")
        copy.clicked.connect(self._copy_transcript)
        row.addWidget(self.transcribe_btn)
        row.addWidget(copy)
        lay.addWidget(self.narr_search)
        lay.addWidget(self.narr_list, 1)
        lay.addLayout(row)
        self.addTab(self.narr, "🎙 Narration")
        self.pending: set[str] = set()   # clip ids being transcribed (set by the main window)

        self._pending: list[int] = []
        self._timer = QTimer(self, interval=0)
        self._timer.timeout.connect(self._render_some)
        self._annots_dirty = True
        self.currentChanged.connect(lambda _: self._refresh_annots_if_visible())

        pdf.reloaded.connect(self.rebuild)
        pdf.reloaded.connect(self.refresh_narration)
        pdf.changed.connect(self.on_changed)

    # ------------------------------------------------------------ rebuild
    def rebuild(self):
        self.thumbs.clear()
        self.outline.clear()
        self._pending = []
        self._annots_dirty = True
        if not self.pdf.is_open:
            self.annots.clear()
            return
        blank = QPixmap(self.thumbs.iconSize())
        blank.fill(QColor("white"))
        for i in range(self.pdf.page_count):
            self.thumbs.addItem(QListWidgetItem(QIcon(blank), str(i + 1)))
        self._pending = list(range(self.pdf.page_count))
        self._timer.start()
        self._build_outline()
        self._refresh_annots_if_visible()

    def on_changed(self, pages):
        todo = range(self.pdf.page_count) if pages is None else pages
        self._pending.extend(p for p in todo if p not in self._pending)
        self._timer.start()
        self._annots_dirty = True
        self._refresh_annots_if_visible()

    def set_current_page(self, i: int):
        if 0 <= i < self.thumbs.count():
            self.thumbs.setCurrentRow(i)

    # ------------------------------------------------------------ thumbnails
    def _render_some(self):
        for _ in range(3):
            if not self._pending or not self.pdf.is_open:
                self._timer.stop()
                return
            i = self._pending.pop(0)
            if i >= self.thumbs.count():
                continue
            w, _h = self.pdf.page_size(i)
            img = self.pdf.render(i, THUMB_W / w)
            self.thumbs.item(i).setIcon(QIcon(QPixmap.fromImage(img)))

    # ------------------------------------------------------------ outline
    def _build_outline(self):
        stack = [(0, self.outline.invisibleRootItem())]
        for level, title, page, *_ in self.pdf.toc():
            while stack and stack[-1][0] >= level:
                stack.pop()
            parent = stack[-1][1] if stack else self.outline.invisibleRootItem()
            item = QTreeWidgetItem(parent, [title])
            item.setData(0, Qt.ItemDataRole.UserRole, page - 1)
            stack.append((level, item))
        if self.outline.topLevelItemCount() == 0:
            QTreeWidgetItem(self.outline, ["(no outline)"]).setDisabled(True)

    def _outline_clicked(self, item):
        page = item.data(0, Qt.ItemDataRole.UserRole)
        if page is not None and page >= 0:
            self.page_requested.emit(page)

    # ------------------------------------------------------------ annotations
    def _refresh_annots_if_visible(self):
        if self.currentWidget() is self.annots and self._annots_dirty:
            self._annots_dirty = False
            self.annots.clear()
            if not self.pdf.is_open:
                return
            for a in self.pdf.annotations():
                detail = a.get("text") or a["content"]
                text = f"p.{a['page'] + 1}  ·  {a['type']}"
                if detail:
                    text += f"\n{detail[:160]}"
                item = QListWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, a["page"])
                if a.get("color"):
                    sw = QPixmap(12, 12)
                    sw.fill(QColor.fromRgbF(*a["color"][:3]))
                    item.setIcon(QIcon(sw))
                self.annots.addItem(item)
            if self.annots.count() == 0:
                self.annots.addItem("(no annotations)")

    # ------------------------------------------------------------ narration
    def refresh_narration(self):
        lst = self.narr_list
        lst.clear()
        rec = self.pdf.recorder
        clips = sorted(rec.clips, key=lambda c: c["t"]) if self.pdf.is_open else []
        q = self.narr_search.text().strip().lower()
        bold = QFont(self.font())
        bold.setBold(True)
        for n, c in enumerate(clips, 1):
            segs = c.get("segments") or []
            if q:
                for a, _b, text in segs:
                    if q in text.lower():
                        self._narr_item(f"{_mmss(c['t'] + a)}   {text}", c["t"] + a)
                continue
            head = self._narr_item(f"🎙 Clip {n}  ·  at {_mmss(c['t'])}  ·  {c['dur']:.0f}s", c["t"])
            head.setFont(bold)
            if segs:
                for a, _b, text in segs:
                    self._narr_item(f"   {_mmss(c['t'] + a)}   {text}", c["t"] + a)
            else:
                state = "transcribing…" if c.get("id") in self.pending else "not transcribed yet"
                it = self._narr_item(f"   ({state})", c["t"])
                it.setForeground(QColor("#888"))
        if lst.count() == 0:
            msg = ("No matches." if q else
                   "No narration yet.\n\nPress F6 (🎙 Narrate) and talk while you draw. "
                   "Then click any line here to hear it again.")
            it = QListWidgetItem(msg)
            it.setFlags(Qt.ItemFlag.NoItemFlags)
            lst.addItem(it)
        untranscribed = any(not c.get("segments") and c.get("id") not in self.pending for c in clips)
        self.transcribe_btn.setEnabled(untranscribed)

    def _narr_item(self, text: str, t: float) -> QListWidgetItem:
        it = QListWidgetItem(text)
        it.setData(Qt.ItemDataRole.UserRole, t)
        it.setToolTip("Click to hear this")
        self.narr_list.addItem(it)
        return it

    def _narr_clicked(self, item):
        t = item.data(Qt.ItemDataRole.UserRole)
        if t is not None:
            self.play_requested.emit(float(t))

    def _copy_transcript(self):
        lines = [f"[{_mmss(a)}] {text}" for a, _b, text, _c in self.pdf.recorder.transcript()]
        QGuiApplication.clipboard().setText("\n".join(lines))
