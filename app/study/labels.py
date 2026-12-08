"""Case highlighter: highlight colours with a legal meaning.

The label is stored in the highlight's /Subj entry (a standard PDF field, so other readers keep it),
and the colour is a pastel that stays readable under text. Highlights made without a label are
matched to the nearest label colour, so older markup still sorts sensibly in the notes export.
"""
from __future__ import annotations

# name, hex colour, one-line hint shown in menus
LABELS = [
    ("Facts", "#8ec9ff", "What happened, who the parties are"),
    ("Issue", "#ffb870", "The legal question the court must answer"),
    ("Rule", "#c7a6ff", "The law applied: statute, precedent, test"),
    ("Holding", "#86e08f", "The court's answer to the issue (the ratio)"),
    ("Reasoning", "#ffe066", "Why the court decided that way"),
    ("Dissent / obiter", "#ff9fb0", "Dissenting views and remarks in passing"),
    ("Key quote", "#7fe0d8", "Lines worth quoting in an essay or exam"),
]
NAMES = [n for n, _, _ in LABELS]


def rgb(hexcol: str) -> tuple[float, float, float]:
    h = hexcol.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def color_of(name: str) -> tuple[float, float, float]:
    for n, h, _ in LABELS:
        if n == name:
            return rgb(h)
    raise KeyError(name)


def label_for(subject: str | None, color) -> str | None:
    """The label of a highlight: its stored subject, else the closest label colour (if close)."""
    if subject and subject in NAMES:
        return subject
    if not color:
        return None
    c = tuple(color[:3])
    best, dist = None, 1e9
    for n, h, _ in LABELS:
        d = sum((a - b) ** 2 for a, b in zip(c, rgb(h)))
        if d < dist:
            best, dist = n, d
    return best if dist < 0.012 else None    # only colours that really are a label's
