"""First-run welcome tour: a few cards, each with a small looping animation drawn by the lesson
engine itself (so the tour shows off the animation style while it explains the features)."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)

from .animations import Anim, fade_in

# ------------------------------------------------------------------ the little scenes (lesson scripts)
_PAGE = {"type": "Rectangle", "at": [0, 0], "width": 6.2, "height": 7.2, "corner_radius": 0.12,
         "color": "LIGHT_GREY", "stroke_width": 3, "fill_opacity": 0.06}


def _lines(y0, n, x0=-2.4, x1=2.4, gap=0.55, color="DARK_GREY"):
    return {f"ln{i}": {"type": "Line", "start": [x0, y0 - i * gap], "end": [x1 - (i % 3) * 0.6, y0 - i * gap],
                       "color": color, "stroke_width": 5} for i in range(n)}


SCENES = {
    "read": {
        "objects": {"page": _PAGE, **_lines(2.6, 5),
                    "ax": {"type": "Axes", "at": [0, -1.4], "x_range": [-3, 3, 1], "y_range": [-1.2, 1.2, 1],
                           "width": 4.6, "height": 1.8},
                    "wave": {"type": "Graph", "axes": "ax", "fn": "sin(2*x)", "color": "YELLOW", "stroke_width": 6},
                    "circ": {"type": "Ellipse", "at": [1.2, 2.05], "width": 2.6, "height": 0.9, "color": "RED",
                             "stroke_width": 5},
                    "hl": {"type": "Rectangle", "at": [-0.9, 1.5], "width": 3.2, "height": 0.42, "color": "YELLOW",
                           "stroke_width": 0, "fill_opacity": 0.35}},
        "steps": [{"say": "", "do": [{"Create": "page"}, [{"Create": [f"ln{i}" for i in range(5)]}],
                                     {"GrowFromCenter": "hl"}, {"Create": "circ"}, {"Create": "wave", "run_time": 1.6},
                                     {"Wait": 1.4}, {"FadeOut": "all"}]}],
    },
    "replay": {
        "objects": {"page": _PAGE,
                    "tri": {"type": "Polygon", "points": [[-1.8, -1.6], [1.8, -1.6], [-1.8, 1.6]], "color": "BLUE",
                            "stroke_width": 6, "fill_opacity": 0.18},
                    "ang": {"type": "Angle", "at": [-1.8, -1.6], "from": [1, 0], "to": [0, 1], "radius": 0.5,
                            "color": "YELLOW"},
                    "eq": {"type": "MathTex", "tex": ["a^2", "+", "b^2", "=", "c^2"],
                           "colors": {"a": "BLUE", "b": "GREEN", "c": "ORANGE"}, "size": 0.75, "at": [0, 2.45]},
                    "play": {"type": "Polygon", "points": [[2.0, -2.7], [2.0, -3.3], [2.55, -3.0]], "color": "WHITE",
                             "fill_opacity": 1, "stroke_width": 0}},
        "steps": [{"say": "", "do": [[{"FadeIn": "page"}, {"GrowFromCenter": "play"}], {"Create": "tri"},
                                     {"Create": "ang"}, {"Write": "eq"}, {"Indicate": "eq"}, {"Wait": 1.2},
                                     {"FadeOut": "all"}]}],
    },
    "narrate": {
        "objects": {"ax": {"type": "Axes", "at": [0, 0.2], "x_range": [-6, 6, 1], "y_range": [-2, 2, 1],
                           "width": 11, "height": 4, "color": "DARK_GREY"},
                    "wave": {"type": "Graph", "axes": "ax", "fn": "1.6*sin(5*x + 3*time)*exp(-0.08*x*x)",
                             "color": "TEAL", "stroke_width": 6},
                    "cap": {"type": "Text", "text": "\"...and freeze, right at contact\"", "size": 0.5,
                            "color": "LIGHT_GREY", "at": [0, -2.6]},
                    "dot": {"type": "Circle", "at": [0, 2.9], "radius": 0.28, "color": "RED", "fill_opacity": 1}},
        "steps": [{"say": "", "do": [[{"Create": "ax"}, {"GrowFromCenter": "dot"}], {"Create": "wave"},
                                     {"Write": "cap"}, {"Indicate": "dot"}, {"Wait": 2.5}, {"FadeOut": "all"}]}],
    },
    "lesson": {
        "physics": {"gravity": [0, 0]},
        "objects": {"A": {"type": "Circle", "at": [-5, 0.2], "radius": 0.7, "mass": 2, "v": [3, 0], "color": "BLUE",
                          "fill_opacity": 0.35, "trail": True},
                    "B": {"type": "Circle", "at": [2.2, -0.25], "radius": 0.7, "mass": 1, "v": [-1.5, 0],
                          "color": "ORANGE", "fill_opacity": 0.35, "trail": True},
                    "vA": {"type": "Arrow", "from": "A", "vec": "A.v", "scale": 0.5, "color": "BLUE"},
                    "vB": {"type": "Arrow", "from": "B", "vec": "B.v", "scale": 0.5, "color": "ORANGE"},
                    "n": {"type": "DashedLine", "through": "contact.point", "direction": "contact.n", "length": 5,
                          "color": "RED"},
                    "eq": {"type": "MathTex", "tex": ["m_1", "\\vec{v}_1", "+", "m_2", "\\vec{v}_2", "=",
                                                      "\\text{const}"],
                           "colors": {"_1": "BLUE", "_2": "ORANGE"}, "size": 0.6, "at": [0, 3.35]}},
        "steps": [{"say": "", "do": [[{"Create": ["A", "B"]}, {"Write": "eq"}], [{"Create": "vA"}, {"Create": "vB"}],
                                     {"Simulate": ["A", "B"], "until": "contact"}, {"Flash": "contact.point"},
                                     {"Create": "n"}, {"Wait": 0.8}, {"Simulate": ["A", "B"], "until": 0.7},
                                     {"Wait": 0.6}, {"FadeOut": "all"}]}],
    },
    "phone": {
        "objects": {"pc": {"type": "Rectangle", "at": [-3, 0.4], "width": 5, "height": 3.2, "corner_radius": 0.15,
                           "color": "LIGHT_GREY", "stroke_width": 4},
                    "stand": {"type": "Line", "start": [-4.2, -1.7], "end": [-1.8, -1.7], "color": "LIGHT_GREY",
                              "stroke_width": 6},
                    "ph": {"type": "Rectangle", "at": [3.6, 0], "width": 1.9, "height": 3.6, "corner_radius": 0.25,
                           "color": "LIGHT_GREY", "stroke_width": 4},
                    "doc1": {"type": "Rectangle", "at": [-3, 0.4], "width": 1.3, "height": 1.7, "color": "BLUE",
                             "fill_opacity": 0.4, "label": "\\text{PDF}", "label_size": 0.4},
                    "doc2": {"type": "Rectangle", "at": [3.6, 0], "width": 1.3, "height": 1.7, "color": "BLUE",
                             "fill_opacity": 0.4, "label": "\\text{PDF}", "label_size": 0.4},
                    "arr": {"type": "Arrow", "start": [-0.2, 0.9], "end": [2.3, 0.9], "color": "TEAL"},
                    "arr2": {"type": "Arrow", "start": [2.3, -0.5], "end": [-0.2, -0.5], "color": "TEAL"}},
        "steps": [{"say": "", "do": [[{"Create": ["pc", "stand"]}, {"Create": "ph"}], {"GrowFromCenter": "doc1"},
                                     {"Create": "arr"}, {"FadeIn": "doc2", "shift": "LEFT"}, {"Create": "arr2"},
                                     {"Wait": 1.4}, {"FadeOut": "all"}]}],
    },
}

CARDS = [
    ("read", "A PDF reader you can paint on",
     "Read, highlight and write on any PDF. Pens, shapes, text boxes and images, with move, resize and rotate "
     "handles. Select text and choose Meaning to look up a word.",
     ["Ctrl+O open", "P pen", "H highlight", "B box select"]),
    ("replay", "Replay my work",
     "Everything you draw is recorded. Press F5 to watch it play back as an animation: strokes draw themselves "
     "and equations write themselves. Export it as an MP4 or a web page.",
     ["F5 replay"]),
    ("narrate", "Talk while you draw",
     "Press F6 and explain as you draw. The replay follows your voice, captions are written offline, and anyone "
     "can click a drawing to hear what you said at that moment.",
     ["F6 narrate"]),
    ("lesson", "Animated lessons, made by AI",
     "Type a topic and get a narrated lesson in the visual-explainer style, with real physics and maths that "
     "writes itself. Save it as a PDF that plays inside this app.",
     ["Ctrl+Shift+L new lesson", "F7 play lesson"]),
    ("phone", "Your PDFs, everywhere",
     "Everything is saved inside the PDF itself, so it opens in any viewer. The phone app opens the same files, "
     "drawings included.",
     ["Ctrl+S save"]),
]


class SceneView(QWidget):
    """Plays one small lesson script on a loop, silently."""

    def __init__(self, script: dict, parent=None):
        super().__init__(parent)
        from .lesson.engine import Lesson
        self.lesson = Lesson({"title": "", **script}, width=640, height=360, voice=False)
        self.lesson.captions = False
        self.t = 0.0
        self.image = self.lesson.frame(0)
        self.timer = QTimer(self, interval=33)
        self.timer.timeout.connect(self._tick)
        self.setMinimumSize(480, 270)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def start(self):
        self.t = 0.0
        if Anim.enabled:
            self.timer.start()
        else:   # animations off: show a finished picture
            self.image = self.lesson.frame(max(0.0, self.lesson.total - 1.6))
            self.update()

    def stop(self):
        self.timer.stop()

    def _tick(self):
        self.t += 0.033
        if self.t > self.lesson.total + 0.4:
            self.t = 0.0
        self.image = self.lesson.frame(min(self.t, self.lesson.total))
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        w, h = self.width(), self.height()
        s = min(w / 16, h / 9)
        r = QRectF((w - 16 * s) / 2, (h - 9 * s) / 2, 16 * s, 9 * s)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#101218"))
        p.drawRoundedRect(r, 14, 14)
        p.drawImage(r.adjusted(4, 4, -4, -4), self.image)


class _Dots(QWidget):
    def __init__(self, n, parent=None):
        super().__init__(parent)
        self.n, self.i = n, 0
        self.setFixedHeight(14)
        self.setMinimumWidth(n * 22)

    def set(self, i):
        self.i = i
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        x = (self.width() - self.n * 22) / 2
        for k in range(self.n):
            on = k == self.i
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#5AB4E5") if on else QColor(128, 128, 128, 110))
            w = 18 if on else 8
            p.drawRoundedRect(QRectF(x + k * 22 + (18 - w) / 2, 3, w, 8), 4, 4)


class WelcomeTour(QDialog):
    open_sample = Signal()
    new_lesson = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Welcome to PDF Reader")
        self.resize(980, 600)
        self.stack = QStackedWidget()
        self.scenes = []
        for key, title, text, keys in CARDS:
            page = QWidget()
            scene = SceneView(SCENES[key])
            self.scenes.append(scene)
            t = QLabel(title)
            f = t.font()
            f.setPointSize(f.pointSize() + 9)
            f.setBold(True)
            t.setFont(f)
            t.setWordWrap(True)
            body = QLabel(text)
            body.setWordWrap(True)
            bf = body.font()
            bf.setPointSize(bf.pointSize() + 2)
            body.setFont(bf)
            chips = QHBoxLayout()
            for k in keys:
                c = QLabel(k)
                c.setStyleSheet("QLabel { border: 1px solid palette(mid); border-radius: 6px; padding: 3px 8px; }")
                chips.addWidget(c)
            chips.addStretch(1)
            side = QVBoxLayout()
            side.addStretch(1)
            side.addWidget(t)
            side.addSpacing(10)
            side.addWidget(body)
            side.addSpacing(14)
            side.addLayout(chips)
            side.addStretch(2)
            lay = QHBoxLayout(page)
            lay.addWidget(scene, 3)
            lay.addSpacing(18)
            lay.addLayout(side, 2)
            self.stack.addWidget(page)

        self.dots = _Dots(len(CARDS))
        self.skip = QPushButton("Skip")
        self.skip.setFlat(True)
        self.skip.clicked.connect(self.accept)
        self.back = QPushButton("Back")
        self.back.clicked.connect(lambda: self.go(self.stack.currentIndex() - 1))
        self.next = QPushButton("Next")
        self.next.setDefault(True)
        self.next.clicked.connect(lambda: self.go(self.stack.currentIndex() + 1))
        self.sample = QPushButton("Watch the sample lesson")
        self.sample.clicked.connect(self._sample)
        self.make = QPushButton("Make a lesson")
        self.make.clicked.connect(self._make)
        self.start = QPushButton("Start")
        self.start.clicked.connect(self.accept)
        bar = QHBoxLayout()
        bar.addWidget(self.skip)
        bar.addStretch(1)
        bar.addWidget(self.dots)
        bar.addStretch(1)
        for b in (self.back, self.next, self.sample, self.make, self.start):
            bar.addWidget(b)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 22, 22, 16)
        lay.addWidget(self.stack, 1)
        lay.addSpacing(8)
        lay.addLayout(bar)
        self.go(0)

    def go(self, i: int):
        i = max(0, min(len(CARDS) - 1, i))
        for s in self.scenes:
            s.stop()
        self.stack.setCurrentIndex(i)
        self.scenes[i].start()
        fade_in(self.stack.currentWidget(), 220, 0)
        self.dots.set(i)
        last = i == len(CARDS) - 1
        self.back.setVisible(i > 0)
        self.next.setVisible(not last)
        self.skip.setVisible(not last)
        for b in (self.sample, self.make, self.start):
            b.setVisible(last)
        (self.start if last else self.next).setDefault(True)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Right, Qt.Key.Key_PageDown):
            self.go(self.stack.currentIndex() + 1)
        elif e.key() in (Qt.Key.Key_Left, Qt.Key.Key_PageUp):
            self.go(self.stack.currentIndex() - 1)
        else:
            super().keyPressEvent(e)

    def _sample(self):
        self.accept()
        self.open_sample.emit()

    def _make(self):
        self.accept()
        self.new_lesson.emit()

    def done(self, r):
        for s in self.scenes:
            s.stop()
        super().done(r)
