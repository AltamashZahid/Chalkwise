"""Drawing primitives for lessons: colours, shapes as Qt paths, LaTeX-style maths as outlines
(matplotlib mathtext, Computer Modern, no LaTeX install needed), and the polyline helpers used for
'draw itself' and morph animations."""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPolygonF, QTransform

# Our own palette (dark background, soft saturated colours).
PALETTE = {
    "BLUE": "#5AB4E5", "LIGHT_BLUE": "#9FD6F2", "TEAL": "#4FD1C5", "GREEN": "#7BD88F", "YELLOW": "#F7D154",
    "GOLD": "#E8B04A", "ORANGE": "#F59E5B", "RED": "#EF6461", "PINK": "#F27BB4", "PURPLE": "#A88BEB",
    "WHITE": "#ECEFF4", "GREY": "#8A93A6", "GRAY": "#8A93A6", "LIGHT_GREY": "#C3C9D5",
    "DARK_GREY": "#3A404D", "BLACK": "#101218",
}
BACKGROUND = "#101218"
TEXT = "#ECEFF4"


def color(c, default=TEXT) -> QColor:
    if c is None:
        c = default
    if isinstance(c, QColor):
        return QColor(c)
    if isinstance(c, str):
        q = QColor(PALETTE.get(c.strip().upper(), c.strip()))
        if q.isValid():
            return q
    return QColor(PALETTE.get(str(default).upper(), default))


def mix(a: QColor, b: QColor, t: float) -> QColor:
    return QColor.fromRgbF(a.redF() + (b.redF() - a.redF()) * t, a.greenF() + (b.greenF() - a.greenF()) * t,
                           a.blueF() + (b.blueF() - a.blueF()) * t, a.alphaF() + (b.alphaF() - a.alphaF()) * t)


@dataclass
class Shape:
    """One drawable piece of an object, in pixel coordinates."""
    path: QPainterPath
    stroke: QColor | None = None
    width: float = 0.0          # pixels
    fill: QColor | None = None
    dashed: bool = False
    part: int = 0               # which part of a MathTex it belongs to
    glyph: bool = False         # text outline: 'Write' draws the outline, then fills it

    def mapped(self, t: QTransform) -> "Shape":
        return replace(self, path=t.map(self.path))


def bounds(shapes: list[Shape]) -> QRectF:
    r = QRectF()
    for s in shapes:
        b = s.path.boundingRect()
        if s.width:
            b = b.adjusted(-s.width / 2, -s.width / 2, s.width / 2, s.width / 2)
        r = r.united(b) if not r.isNull() else b
    return r


# ------------------------------------------------------------------ maths & text outlines
class TexError(ValueError):
    pass


_FONTS: list | None = None


def _text_fonts() -> list:
    """Installed UI fonts in preference order (Segoe UI on Windows, Noto/Ubuntu/DejaVu on Linux)."""
    global _FONTS
    if _FONTS is None:
        from matplotlib import font_manager
        from ..osutil import UI_FONTS
        have = {f.name for f in font_manager.fontManager.ttflist}
        _FONTS = [f for f in UI_FONTS if f in have] or ["DejaVu Sans"]
    return _FONTS


@lru_cache(maxsize=1024)
def _tex_path(tex: str, math_mode: bool) -> tuple[QPainterPath, float]:
    """Outline of one piece of TeX (or plain text) at size 1, y pointing down, baseline at 0.
    Returns (path, advance width)."""
    import matplotlib
    matplotlib.rcParams["mathtext.fontset"] = "cm"
    from matplotlib.font_manager import FontProperties
    from matplotlib.path import Path as MPath
    from matplotlib.textpath import TextPath

    spaces = {"\\quad": 1.0, "\\qquad": 2.0, "\\,": 0.17, "\\;": 0.28, "\\:": 0.22, "~": 0.33, "\\ ": 0.33}
    if math_mode and tex.strip() in spaces:
        return QPainterPath(), spaces[tex.strip()]
    if math_mode:   # LaTeX commands mathtext doesn't know -> closest it does
        for a, b in ((r"\tfrac", r"\frac"), (r"\boxed", r"\mathbf"), (r"\displaystyle", ""),
                     (r"\textbf", r"\mathbf"), (r"\mathbb", r"\mathbf")):
            tex = tex.replace(a, b)
    try:
        if math_mode:
            src = tex if tex.strip().startswith("$") else f"${tex}$"
            tp = TextPath((0, 0), src, size=1, prop=FontProperties(family="serif"))
        else:
            tp = TextPath((0, 0), tex, size=1, prop=FontProperties(family=_text_fonts()), usetex=False)
    except AttributeError:      # matplotlib can't build an empty path
        return QPainterPath(), 0.3
    except ValueError as e:     # TeX it can't parse
        raise TexError(f"can't typeset {tex!r}: {str(e).splitlines()[0]}") from None
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.WindingFill)
    for verts, code in tp.iter_segments(curves=True, simplify=False):
        if code == MPath.MOVETO:
            path.moveTo(verts[0], -verts[1])
        elif code == MPath.LINETO:
            path.lineTo(verts[0], -verts[1])
        elif code == MPath.CURVE3:
            path.quadTo(verts[0], -verts[1], verts[2], -verts[3])
        elif code == MPath.CURVE4:
            path.cubicTo(verts[0], -verts[1], verts[2], -verts[3], verts[4], -verts[5])
        elif code == MPath.CLOSEPOLY:
            path.closeSubpath()
    ext = tp.get_extents()
    return path, float(ext.x1) if ext.width > 0 else 0.0


_BINARY = {"+", "-", "=", "\\cdot", "\\times", "\\Rightarrow", "\\to", "\\approx", "<", ">", "\\le", "\\ge",
           "\\leq", "\\geq", "\\neq", "\\pm", "\\implies", "\\quad", "−"}


def tex_parts(parts: list[str], size_px: float, math_mode: bool = True) -> list[tuple[QPainterPath, float]]:
    """Lay pieces of TeX out left to right on one baseline. Returns [(path at size_px, x offset)]
    with x starting at 0 and baseline at y = 0."""
    out = []
    x = 0.0
    gap = 0.12 if math_mode else 0.0
    for i, raw in enumerate(parts):
        p = raw.strip() if math_mode else raw
        if not p:
            continue
        path, adv = _tex_path(p, math_mode)
        binary = math_mode and p in _BINARY
        if binary and i > 0:
            x += 0.18
        r = path.boundingRect()
        left = r.left() if not r.isNull() else 0.0
        width = max(adv, r.right()) - left if not r.isNull() else adv
        t = QTransform().scale(size_px, size_px)
        out.append((t.map(path.translated(-left, 0)), x * size_px))
        x += width + gap + (0.18 if binary else 0.0)
    return out


# ------------------------------------------------------------------ polylines
def polylines(path: QPainterPath) -> list[list[QPointF]]:
    return [list(poly) for poly in path.toSubpathPolygons() if len(poly) > 0]


def poly_length(pts: list[QPointF]) -> float:
    return sum(math.hypot(b.x() - a.x(), b.y() - a.y()) for a, b in zip(pts, pts[1:]))


def partial(pts: list[QPointF], frac: float) -> list[QPointF]:
    """The first `frac` of a polyline, by length."""
    if frac >= 1 or len(pts) < 2:
        return pts
    if frac <= 0:
        return pts[:1]
    target = poly_length(pts) * frac
    out = [pts[0]]
    acc = 0.0
    for a, b in zip(pts, pts[1:]):
        d = math.hypot(b.x() - a.x(), b.y() - a.y())
        if acc + d >= target:
            k = (target - acc) / d if d else 0
            out.append(QPointF(a.x() + (b.x() - a.x()) * k, a.y() + (b.y() - a.y()) * k))
            return out
        out.append(b)
        acc += d
    return out


def resample(pts: list[QPointF], n: int) -> list[QPointF]:
    """n points spread evenly along a polyline."""
    if not pts:
        return [QPointF()] * n
    if len(pts) == 1:
        return [QPointF(pts[0])] * n
    total = poly_length(pts)
    if total <= 1e-9:
        return [QPointF(pts[0])] * n
    seglens = [math.hypot(b.x() - a.x(), b.y() - a.y()) for a, b in zip(pts, pts[1:])]
    out, i, acc = [], 0, 0.0
    for k in range(n):
        target = total * k / (n - 1)
        while i < len(seglens) - 1 and acc + seglens[i] < target:
            acc += seglens[i]
            i += 1
        d = seglens[i]
        u = (target - acc) / d if d else 0
        u = min(max(u, 0.0), 1.0)
        a, b = pts[i], pts[i + 1]
        out.append(QPointF(a.x() + (b.x() - a.x()) * u, a.y() + (b.y() - a.y()) * u))
    return out


def poly_path(polys: list[list[QPointF]], closed: list[bool] | None = None) -> QPainterPath:
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.WindingFill)
    for i, pts in enumerate(polys):
        if not pts:
            continue
        path.addPolygon(QPolygonF(pts))
        if closed and closed[i]:
            path.closeSubpath()
    return path


def is_closed(pts: list[QPointF]) -> bool:
    return len(pts) > 2 and math.hypot(pts[0].x() - pts[-1].x(), pts[0].y() - pts[-1].y()) < 0.5


# ------------------------------------------------------------------ primitive paths
def arrow_head(tip: QPointF, direction: tuple[float, float], size: float) -> QPainterPath:
    dx, dy = direction
    n = math.hypot(dx, dy) or 1.0
    dx, dy = dx / n, dy / n
    px, py = -dy, dx
    base = QPointF(tip.x() - dx * size, tip.y() - dy * size)
    w = size * 0.42
    path = QPainterPath()
    path.moveTo(tip)
    path.lineTo(base.x() + px * w, base.y() + py * w)
    path.lineTo(base.x() - px * w, base.y() - py * w)
    path.closeSubpath()
    return path


def dashed(pts: list[QPointF], dash: float, gap: float) -> QPainterPath:
    """A polyline cut into dashes (pixel lengths), as separate subpaths so partial drawing works."""
    path = QPainterPath()
    on, left = True, dash
    for a, b in zip(pts, pts[1:]):
        d = math.hypot(b.x() - a.x(), b.y() - a.y())
        pos = 0.0
        while pos < d - 1e-9:
            step = min(left, d - pos)
            p0 = QPointF(a.x() + (b.x() - a.x()) * pos / d, a.y() + (b.y() - a.y()) * pos / d)
            p1 = QPointF(a.x() + (b.x() - a.x()) * (pos + step) / d, a.y() + (b.y() - a.y()) * (pos + step) / d)
            if on:
                path.moveTo(p0)
                path.lineTo(p1)
            pos += step
            left -= step
            if left <= 1e-9:
                on = not on
                left = dash if on else gap
    return path
