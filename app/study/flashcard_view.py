"""Flashcard review window: question, flip, grade (Again / Hard / Good / Easy).

Keys: Space or Enter shows the answer; 1-4 grade it. The card turns over with a flip animation
(the face is squashed to nothing and the back opens out), unless animations are switched off.
"""
from __future__ import annotations

import html
import math
import os

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
                               QVBoxLayout, QWidget)

from ..animations import Anim, Ease, tween
from . import flashcards as F
from .labels import LABELS

_COLORS = {n: h for n, h, _ in LABELS}


class _Flip(QWidget):
    """Paints a snapshot of the card squashed horizontally, for the turn-over animation."""

    def __init__(self, parent):
        super().__init__(parent)
        self.front = self.back = None
        self.t = 0.0
        self.hide()

    def paintEvent(self, _):
        pix = self.front if self.t < 0.5 else self.back
        if pix is None:
            return
        sx = abs(math.cos(math.pi * self.t))
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, self.palette().window())     # hide the real card while it turns
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.translate(w / 2, h / 2)
        p.scale(max(sx, 0.001), 1 - 0.04 * math.sin(math.pi * self.t))
        p.drawPixmap(QRectF(-w / 2, -h / 2, w, h), pix, QRectF(pix.rect()))


class ReviewDialog(QDialog):
    def __init__(self, main, deck: dict, current_case: str | None = None):
        super().__init__(main)
        self.main, self.deck = main, deck
        self.setWindowTitle("Flashcards")
        self.resize(720, 520)

        self.pick = QComboBox()
        self.pick.currentIndexChanged.connect(self._restart)
        self.count = QLabel()
        self.count.setStyleSheet("color:#6b7280")
        top = QHBoxLayout()
        top.addWidget(QLabel("Review"))
        top.addWidget(self.pick, 1)
        top.addWidget(self.count)

        self.card = QFrame()
        self.card.setObjectName("card")
        self.card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.chip = QLabel()
        self.case = QLabel()
        self.case.setStyleSheet("color:#6b7280; font-size:13px")
        self.text = QLabel(wordWrap=True, alignment=Qt.AlignmentFlag.AlignCenter)
        self.text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.text.setStyleSheet("font-size:19px; padding:8px")
        self.where = QLabel()
        self.where.setStyleSheet("color:#6b7280; font-size:12px")
        self.where.linkActivated.connect(self._open_source)
        head = QHBoxLayout()
        head.addWidget(self.chip)
        head.addStretch()
        head.addWidget(self.case)
        cl = QVBoxLayout(self.card)
        cl.setContentsMargins(22, 16, 22, 14)
        cl.addLayout(head)
        cl.addStretch()
        cl.addWidget(self.text)
        cl.addStretch()
        cl.addWidget(self.where, 0, Qt.AlignmentFlag.AlignRight)
        self.flip = _Flip(self.card)

        self.show_btn = QPushButton("Show answer   (Space)")
        self.show_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.show_btn.clicked.connect(self.reveal)
        self.grade_btns = []
        grades = QHBoxLayout()
        tints = {"Again": "#ef4444", "Hard": "#f59e0b", "Good": "#22c55e", "Easy": "#3b82f6"}
        for k, g in enumerate(F.GRADES, 1):
            b = QPushButton()
            b.setStyleSheet(f"QPushButton {{ border-bottom: 3px solid {tints[g]}; padding:8px 14px }}")
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)       # Space must not press a grade
            b.clicked.connect(lambda _=False, g=g: self.grade(g))
            grades.addWidget(b)
            self.grade_btns.append(b)
            QShortcut(QKeySequence(str(k)), self, activated=lambda g=g: self.grade(g))
        for key in ("Space", "Return", "Enter"):
            QShortcut(QKeySequence(key), self, activated=self.reveal)
        self.grades = QWidget()
        self.grades.setLayout(grades)
        grades.setContentsMargins(0, 0, 0, 0)

        hint = QLabel("Cards come from your case-label highlights (Alt+1 to Alt+7). Space shows the answer, "
                      "1 to 4 grade it. Cards you know well come back less often.", wordWrap=True)
        hint.setStyleSheet("color:#6b7280; font-size:12px")

        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.card, 1)
        lay.addWidget(self.show_btn)
        lay.addWidget(self.grades)
        lay.addWidget(hint)
        self._style_card(None)

        cases = F.cases(deck)
        self.pick.blockSignals(True)
        self.pick.addItem(f"All cases ({len(F.due(deck))} due)", None)
        for c in cases:
            self.pick.addItem(f"{c} ({len(F.due(deck, c))} due)", c)
        if current_case in cases and F.due(deck, current_case):
            self.pick.setCurrentIndex(cases.index(current_case) + 1)
        self.pick.blockSignals(False)
        self._restart()

    # ---------------------------------------------------------------- flow
    def _restart(self, *_):
        self.queue = F.due(self.deck, self.pick.currentData())
        self.n_done = 0
        self._next(animate=False)

    def _next(self, animate=True):
        self.revealed = False
        self.cur = self.queue[0] if self.queue else None
        left = len(self.queue)
        self.count.setText(f"{left} to go · {self.n_done} done" if (left or self.n_done) else "")
        self._fill(front=True)
        self.show_btn.setVisible(self.cur is not None)
        self.grades.setVisible(False)
        if animate and self.cur is not None:
            from ..animations import fade_in
            fade_in(self.card, 200, 12)

    def reveal(self):
        if self.cur is None or self.revealed:
            return
        self.revealed = True
        self._turn(lambda: self._fill(front=False))
        for b, g in zip(self.grade_btns, F.GRADES):
            days, _ = F.next_interval(self.cur, g)
            b.setText(f"{g}   ·   {F.when(days)}")
        self.show_btn.setVisible(False)
        self.grades.setVisible(True)

    def grade(self, g: str):
        if self.cur is None or not self.revealed:
            return
        card = self.queue.pop(0)
        F.answer(card, g)
        if g == "Again":
            self.queue.append(card)          # see it again before the session ends
        else:
            self.n_done += 1
        F.save(self.deck)
        self._next()

    # ---------------------------------------------------------------- drawing
    def _turn(self, swap):
        if not Anim.enabled:
            swap()
            return
        self.flip.setGeometry(self.card.rect())
        self.flip.front = self.card.grab()
        swap()
        self.flip.back = self.card.grab()
        self.flip.t = 0.0
        self.flip.show()
        self.flip.raise_()

        def step(v):
            self.flip.t = v
            self.flip.update()

        tween(self, 0.0, 1.0, 420, step, Ease.InOutCubic, on_done=self.flip.hide)

    def _style_card(self, label):
        col = QColor(_COLORS.get(label, "#9ca3af"))
        self.card.setStyleSheet(
            f"#card {{ background: palette(base); border: 1px solid {col.darker(115).name()}; "
            f"border-top: 6px solid {col.name()}; border-radius: 12px; }}")
        self.chip.setText(f"<span style='background:{col.name()}; color:#111; padding:2px 8px; "
                          f"border-radius:6px'>&nbsp;{html.escape(label or '')}&nbsp;</span>" if label else "")

    def _fill(self, front: bool):
        c = self.cur
        if c is None:
            self._style_card(None)
            nxt = F.next_due(self.deck, self.pick.currentData())
            msg = "<b>All done for now.</b>" if self.n_done else "<b>Nothing due right now.</b>"
            if nxt:
                from datetime import date
                days = (date.fromisoformat(nxt) - date.today()).days
                msg += f"<br><br><span style='color:#6b7280; font-size:14px'>Next card is due in " \
                       f"{F.when(days)}. Come back then.</span>" if days > 0 else ""
            self.text.setText(msg)
            self.case.setText("")
            self.where.setText("")
            return
        self._style_card(c["label"])
        self.case.setText(html.escape(c["case"]))
        if front:
            self.text.setText(html.escape(c["front"]).replace("\n", "<br>"))
            self.text.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.where.setText("")
        else:
            body = html.escape(c["back"])
            for w in c.get("hidden", []):
                body = body.replace(html.escape(w), f"<b><u>{html.escape(w)}</u></b>", 1)
            size = "16px" if len(c["back"]) > 300 else "18px"
            self.text.setText(f"<div style='font-size:{size}'>{body.replace(chr(10), '<br>')}</div>")
            self.text.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
                                   if len(c["back"]) > 120 else Qt.AlignmentFlag.AlignCenter)
            link = "" if not (c.get("path") and os.path.exists(c["path"])) else \
                "  ·  <a href='open'>open in the PDF</a>"
            self.where.setText(f"{html.escape(c['where'])}{link}")

    def _open_source(self, _):
        c = self.cur
        if not c or not c.get("path"):
            return
        m = self.main
        same = m.pdf.path and os.path.abspath(m.pdf.path) == c["path"]
        if same or m.open_file(c["path"]):
            m.view.goto_page(c.get("page", 0), animate=True)
            m.raise_()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.flip.setGeometry(self.card.rect())
