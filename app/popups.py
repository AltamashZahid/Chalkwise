"""Floating widgets over the page view: selection toolbar, dictionary card, toast."""
from __future__ import annotations

import html
import json

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QGuiApplication, QIcon, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMenu, QTextBrowser, QToolButton, QVBoxLayout, QWidget

from .animations import fade_in, fade_out
from .study import glossary
from .study.labels import LABELS

DICT_API = "https://api.dictionaryapi.dev/api/v2/entries/en/"

CARD_STYLE = """
QFrame#card { background: #ffffff; border: 1px solid #c9ced6; border-radius: 10px; }
QToolButton { border: none; padding: 5px 8px; border-radius: 6px; color: #1f2328; font-size: 13px; }
QToolButton:hover { background: #e8eefc; }
QToolButton:pressed { background: #d0dcf8; }
"""


def web_search(text: str, prefix: str = "") -> None:
    q = QUrl.toPercentEncoding(f"{prefix}{text}".strip()).data().decode()
    QDesktopServices.openUrl(QUrl(f"https://www.google.com/search?q={q}"))


def clamp_into(widget: QWidget, pos: QPoint) -> QPoint:
    """Keep a child widget fully inside its parent."""
    p = widget.parentWidget().rect()
    x = min(max(pos.x(), 6), p.width() - widget.width() - 6)
    y = min(max(pos.y(), 6), p.height() - widget.height() - 6)
    return QPoint(x, y)


# ---------------------------------------------------------------- toast
class Toast(QLabel):
    """Short message that fades in at the bottom of the view and fades away."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setStyleSheet("background: rgba(25,27,31,215); color: white; border-radius: 15px;"
                           "padding: 7px 16px; font-size: 13px;")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()
        self._timer = QTimer(self, singleShot=True, interval=1400)
        self._timer.timeout.connect(lambda: fade_out(self, 300))

    def show_message(self, text: str, ms: int = 1400) -> None:
        self.setText(text)
        self.adjustSize()
        p = self.parentWidget()
        self.move((p.width() - self.width()) // 2, p.height() - self.height() - 36)
        fade_in(self, 200, dy=14)
        self._timer.start(ms)


# ---------------------------------------------------------------- selection toolbar
class SelectionBar(QFrame):
    """Floating toolbar shown above selected text."""
    copy = Signal()
    markup = Signal(str)
    meaning = Signal()
    search = Signal()
    label = Signal(str)     # case label highlight
    cite = Signal()
    speak = Signal()

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("card")
        self.setStyleSheet(CARD_STYLE)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 3, 4, 3)
        lay.setSpacing(1)

        def btn(text, tip, slot):
            b = QToolButton(self)
            b.setText(text)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            lay.addWidget(b)
            return b

        btn("⧉ Copy", "Copy (Ctrl+C)", self.copy.emit)
        btn("Highlight", "Highlight", lambda: self.markup.emit("highlight"))
        lab = btn("Label", "Highlight as Facts, Issue, Rule, Holding… (Alt+1 to Alt+7)", lambda: None)
        menu = QMenu(lab)
        for k, (name, hexcol, hint) in enumerate(LABELS, 1):
            a = menu.addAction(f"{name}	Alt+{k}", lambda n=name: self.label.emit(n))
            a.setToolTip(hint)
            sw = QPixmap(12, 12)
            sw.fill(QColor(hexcol))
            a.setIcon(QIcon(sw))
        lab.setMenu(menu)
        lab.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        btn("U̲", "Underline", lambda: self.markup.emit("underline"))
        btn("S̶", "Strike out", lambda: self.markup.emit("strikeout"))
        self.meaning_btn = btn("Meaning", "Look up the meaning (Ctrl+D)", self.meaning.emit)
        btn("Cite", "Copy with citation: the quote plus page and paragraph (Ctrl+Shift+C)", self.cite.emit)
        btn("Listen", "Read aloud (Ctrl+Shift+Space)", self.speak.emit)
        btn("Web", "Search the web", self.search.emit)
        self.hide()

    def show_at(self, anchor: QRect, short_text: bool) -> None:
        """anchor: selection bounds in parent coordinates."""
        self.meaning_btn.setVisible(short_text)
        self.adjustSize()
        x = anchor.center().x() - self.width() // 2
        y = anchor.top() - self.height() - 8
        if y < 6:
            y = anchor.bottom() + 8
        was_visible = self.isVisible()
        self.move(clamp_into(self, QPoint(x, y)))
        if not was_visible:
            fade_in(self, 170, dy=8)

    def follow(self, anchor: QRect) -> None:
        if self.isVisible():
            x = anchor.center().x() - self.width() // 2
            y = anchor.top() - self.height() - 8
            if y < 6:
                y = anchor.bottom() + 8
            self.move(clamp_into(self, QPoint(x, y)))


# ---------------------------------------------------------------- dictionary card
class DictionaryCard(QFrame):
    """Looks a word up on dictionaryapi.dev and shows the definitions."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("card")
        self.setStyleSheet(CARD_STYLE + "QLabel#word { font-size: 18px; font-weight: 600; color: #1d3f8f; }"
                           "QLabel#phon { color: #6b7280; font-size: 13px; }"
                           "QTextBrowser { border: none; background: transparent; font-size: 13px; }")
        self.setFixedWidth(360)
        self.nam = QNetworkAccessManager(self)
        self._cache: dict[str, str] = {}
        self._reply = None
        self.word = ""

        self.word_label = QLabel(objectName="word")
        self.phon_label = QLabel(objectName="phon")
        close = QToolButton(self)
        close.setText("✕")
        close.clicked.connect(lambda: fade_out(self))
        head = QHBoxLayout()
        head.addWidget(self.word_label)
        head.addWidget(self.phon_label)
        head.addStretch()
        head.addWidget(close)

        self.body = QTextBrowser(self)
        self.body.setOpenLinks(False)
        self.body.anchorClicked.connect(self._anchor)
        self.body.setMinimumHeight(70)

        foot = QHBoxLayout()
        b_copy = QToolButton(self)
        b_copy.setText("⧉ Copy")
        b_copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.body.toPlainText()))
        b_web = QToolButton(self)
        b_web.setText("Search web")
        b_web.clicked.connect(lambda: web_search(self.word, "define "))
        foot.addStretch()
        foot.addWidget(b_copy)
        foot.addWidget(b_web)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 10, 8)
        lay.addLayout(head)
        lay.addWidget(self.body, 1)
        lay.addLayout(foot)
        self.resize(360, 300)
        self.hide()

        self._dots = 0
        self._loading_timer = QTimer(self, interval=280)
        self._loading_timer.timeout.connect(self._tick_loading)

    def _anchor(self, url: QUrl) -> None:
        if url.scheme() == "dict":
            self.lookup(url.path(), None, glossary_first=False)
        else:
            QDesktopServices.openUrl(url)

    def _place(self, anchor: QRect | None) -> None:
        if anchor is None:
            return
        x = anchor.left()
        y = anchor.bottom() + 10
        if y + self.height() > self.parentWidget().height() - 6:
            y = anchor.top() - self.height() - 10
        self.move(clamp_into(self, QPoint(x, y)))
        fade_in(self, 220, dy=16)

    # --- public
    def lookup(self, word: str, anchor: QRect | None, glossary_first: bool = True) -> None:
        """anchor None: reuse the card where it is (e.g. "general dictionary" from a glossary entry)."""
        if glossary_first:
            hit = glossary.lookup(word)
            if hit:
                term, entry = hit
                self.word = term
                self.word_label.setText(html.escape(term))
                self.phon_label.setText(f"Legal glossary{' · ' + entry['lang'] if entry.get('lang') else ''}")
                see = f"<p style='color:#6b7280'>Short for <i>{html.escape(entry['see'])}</i>.</p>"                     if entry.get("see") else ""
                self._loading_timer.stop()
                self.body.setHtml(f"{see}<p>{html.escape(entry['def'])}</p><p><a href='dict:"
                                  f"{html.escape(term.split()[0])}'>General English dictionary</a></p>")
                self._place(anchor)
                return
        word = " ".join(word.split()[:4])
        word = word.strip().strip(".,;:!?\"'()[]{}“”‘’«»").strip()
        if not word:
            return
        self.word = word
        self.word_label.setText(html.escape(word))
        self.phon_label.setText("")
        self._place(anchor)

        key = word.lower()
        if key in self._cache:
            self._show(*json.loads(self._cache[key]))
            return
        if self._reply is not None:
            self._reply.abort()
        self._dots = 0
        self._tick_loading()
        self._loading_timer.start()
        url = QUrl(DICT_API + QUrl.toPercentEncoding(key).data().decode())
        reply = self.nam.get(QNetworkRequest(url))
        reply.finished.connect(lambda r=reply, k=key: self._on_reply(r, k))
        self._reply = reply

    # --- internals
    def _tick_loading(self) -> None:
        self._dots = (self._dots + 1) % 4
        self.body.setHtml(f"<p style='color:#6b7280'>Looking up{'.' * self._dots}</p>")

    def _on_reply(self, reply: QNetworkReply, key: str) -> None:
        reply.deleteLater()
        if reply is self._reply:
            self._reply = None
        if reply.error() == QNetworkReply.NetworkError.OperationCanceledError:
            return
        self._loading_timer.stop()
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        if status == 404:
            self._show("", f"<p>No definition found for <b>{html.escape(key)}</b>.</p>"
                           "<p style='color:#6b7280'>Try <i>Search web</i> below.</p>", cache_key=None)
            return
        if reply.error() != QNetworkReply.NetworkError.NoError:
            self._show("", f"<p>Couldn't reach the dictionary.</p><p style='color:#6b7280'>"
                           f"{html.escape(reply.errorString())}</p>", cache_key=None)
            return
        try:
            data = json.loads(bytes(reply.readAll()).decode("utf-8"))
            phon, body = self._format(data)
        except Exception as e:  # unexpected payload
            phon, body = "", f"<p>Couldn't read the dictionary response ({html.escape(str(e))}).</p>"
        self._show(phon, body, cache_key=key)

    def _show(self, phon: str, body: str, cache_key: str | None = None) -> None:
        if cache_key:
            self._cache[cache_key] = json.dumps([phon, body])
        self.phon_label.setText(html.escape(phon))
        self.body.setHtml(body)

    @staticmethod
    def _format(data) -> tuple[str, str]:
        phon = ""
        parts = []
        for entry in data:
            phon = phon or entry.get("phonetic") or next(
                (p.get("text") for p in entry.get("phonetics", []) if p.get("text")), "")
            for m in entry.get("meanings", []):
                items = []
                for d in m.get("definitions", [])[:3]:
                    li = html.escape(d.get("definition", ""))
                    if d.get("example"):
                        li += f"<br><span style='color:#6b7280'>“{html.escape(d['example'])}”</span>"
                    items.append(f"<li style='margin-bottom:4px'>{li}</li>")
                syn = m.get("synonyms", [])[:6]
                syn_html = (f"<p style='margin-top:0;color:#2f6f3e'>≈ {html.escape(', '.join(syn))}</p>"
                            if syn else "")
                parts.append(f"<p style='margin-bottom:2px'><i style='color:#b4540a'>"
                             f"{html.escape(m.get('partOfSpeech', ''))}</i></p>"
                             f"<ol style='margin-top:0'>{''.join(items)}</ol>{syn_html}")
        return phon, "".join(parts) or "<p>No definitions.</p>"


# ---------------------------------------------------------------- voice bar
class VoiceBar(QFrame):
    """'Now playing' card for narration: live caption + time + stop button."""
    stop = Signal()

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("voice")
        self.setStyleSheet(
            "QFrame#voice { background: rgba(22,24,29,232); border-radius: 14px; }"
            "QLabel { color: white; font-size: 14px; }"
            "QLabel#time { color: #ffb84d; font-size: 12px; }"
            "QToolButton { color: white; border: none; border-radius: 12px; padding: 4px 10px; font-size: 13px;"
            " background: rgba(255,255,255,30); }"
            "QToolButton:hover { background: rgba(255,255,255,60); }")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 8, 8, 8)
        lay.setSpacing(10)
        self.icon = QLabel("●")
        self.time = QLabel()
        self.time.setObjectName("time")
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setMinimumWidth(260)
        self.text.setMaximumWidth(560)
        b = QToolButton(self)
        b.setText("Stop")
        b.clicked.connect(self.stop.emit)
        lay.addWidget(self.icon)
        lay.addWidget(self.time)
        lay.addWidget(self.text, 1)
        lay.addWidget(b)
        self.hide()
        self._blink = QTimer(self, interval=450)
        self._blink.timeout.connect(lambda: self.icon.setText("○" if self.icon.text() == "●" else "●"))

    def start(self, caption: str = "") -> None:
        self.update_caption(caption, "")
        fade_in(self, 200, dy=14)
        self._blink.start()

    def update_caption(self, caption: str, time_text: str) -> None:
        self.text.setText(caption or "<i style='color:#aab'>Playing what you said here…</i>")
        self.time.setText(time_text)
        self.adjustSize()
        p = self.parentWidget()
        self.move((p.width() - self.width()) // 2, p.height() - self.height() - 30)

    def finish(self) -> None:
        self._blink.stop()
        if self.isVisible():
            fade_out(self, 250)
