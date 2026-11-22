"""Lesson engine: turns a lesson script (JSON, usually written by an LLM from prompt.md) into a
narrated animation in the visual-explainer style: shapes draw themselves, maths writes itself,
equations morph term by term, balls move with real physics, and the camera can zoom.

The renderer has the same interface as replay.ReplayRenderer (frame(t), total, audio_track(),
transcript() ...), so the replay player, MP4/GIF export and HTML sharing work unchanged.

Coordinates: like Manim. The screen is 14.2 x 8 units, origin in the middle, y up.
"""
from __future__ import annotations

import json
import math
import re
from bisect import bisect_right
from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPainterPathStroker, QPen, QTransform

from ..osutil import ui_font
from . import expr as X
from . import geometry as G
from .physics import Body, Contact, World

FRAME_H = 8.0
FRAME_W = 8.0 * 16 / 9

KINDS = {"Circle", "Dot", "Line", "DashedLine", "Arrow", "Vector", "Rectangle", "Square", "Polygon", "Ellipse",
         "Angle", "Text", "MathTex", "Tex", "Axes", "Graph", "NumberPlane", "Brace"}


class LessonError(Exception):
    pass


# ====================================================================== scene state
class Obj:
    __slots__ = ("id", "spec", "alive", "opacity", "draw", "write", "offset", "scale", "glow")

    def __init__(self, oid: str, spec: dict):
        self.id = oid
        self.spec = spec
        self.alive = False
        self.opacity = 1.0
        self.draw = 1.0           # 0..1 'draws itself' progress
        self.write = False        # draw like handwriting (outline, then fill)
        self.offset = np.zeros(2)
        self.scale = 1.0
        self.glow = 0.0           # Indicate: 0..1

    def copy(self) -> "Obj":
        o = Obj.__new__(Obj)
        o.id, o.spec, o.alive, o.opacity, o.draw = self.id, self.spec, self.alive, self.opacity, self.draw
        o.write, o.offset, o.scale, o.glow = self.write, self.offset.copy(), self.scale, self.glow
        return o

    @property
    def kind(self) -> str:
        k = self.spec.get("type", "")
        return {"Vector": "Arrow", "Tex": "MathTex", "Square": "Rectangle"}.get(k, k)


class State:
    def __init__(self):
        self.objs: dict[str, Obj] = {}
        self.order: list[str] = []            # draw order (first shown = bottom)
        self.trackers: dict[str, float] = {}
        self.bodies: dict[str, Body] = {}
        self.trails: dict[str, list[np.ndarray]] = {}
        self.contact: Contact | None = None
        self.camera = (0.0, 0.0, 1.0)
        self.time = 0.0

    def copy(self) -> "State":
        s = State.__new__(State)
        s.objs = {k: o.copy() for k, o in self.objs.items()}
        s.order = list(self.order)
        s.trackers = dict(self.trackers)
        s.bodies = {k: b.copy() for k, b in self.bodies.items()}
        s.trails = {k: list(v) for k, v in self.trails.items()}
        s.contact = self.contact
        s.camera = self.camera
        s.time = self.time
        return s

    def show(self, oid: str):
        o = self.objs[oid]
        o.alive = True
        if oid in self.order:
            self.order.remove(oid)
        self.order.append(oid)


# ====================================================================== per-frame context
class _ObjNS:
    """What an expression sees for an object id: A.pos, A.v, B.top, ax.c2p(x, y) ..."""

    def __init__(self, ctx: "Frame", oid: str):
        self._ctx, self._id = ctx, oid

    def __getattr__(self, name):
        return self._ctx.attr(self._id, name)


class Frame:
    """Builds geometry for one state, with caching, and evaluates expressions against it."""

    def __init__(self, engine: "Lesson", state: State):
        self.e = engine
        self.s = state
        self._shapes: dict = {}
        self._depth = 0
        self.warnings: list[str] = []
        self.ns = {k: v for k, v in state.trackers.items()}
        self.ns["time"] = state.time
        for oid in state.objs:
            if oid not in self.ns:
                self.ns[oid] = _ObjNS(self, oid)
        c = state.contact
        if c is not None:
            self.ns["contact"] = X.ns(point=c.point.copy(), n=c.normal.copy(), t=c.tangent.copy(), time=c.time)

    # ---------------- values
    def ev(self, v, default=None):
        if v is None:
            return default
        return X.evaluate(v, self.ns)

    def num(self, v, default=0.0) -> float:
        r = self.ev(v, default)
        return float(r)

    def point(self, v, default=(0.0, 0.0)) -> np.ndarray:
        if v is None:
            return np.array(default, dtype=float)
        if isinstance(v, str) and v in self.s.objs:
            return self.center(v)
        if isinstance(v, str) and v.upper() in X.CONSTS and isinstance(X.CONSTS[v.upper()], np.ndarray):
            return X.CONSTS[v.upper()].copy()
        r = self.ev(v)
        arr = np.asarray(r, dtype=float).reshape(-1)
        if arr.size != 2:
            raise X.ExprError(f"expected a point [x, y], got {v!r}")
        return arr

    def attr(self, oid: str, name: str):
        o = self.s.objs[oid]
        if name in ("pos", "x", "y", "v", "vx", "vy", "speed", "m", "mass", "r", "radius", "velocity"):
            b = self.body_view(oid)
            pos, vel, m, r = b
            return {"pos": pos, "x": pos[0], "y": pos[1], "v": vel, "velocity": vel, "vx": vel[0], "vy": vel[1],
                    "speed": float(np.hypot(*vel)), "m": m, "mass": m, "r": r, "radius": r}[name]
        if o.kind == "Axes" and name in ("c2p", "p2c"):
            ax = self.axes(oid)
            return ax[name]
        if name == "value" and oid in self.s.trackers:
            return self.s.trackers[oid]
        if name in ("center", "top", "bottom", "left", "right", "width", "height", "ul", "ur", "dl", "dr"):
            r = self.scene_rect(oid)
            cx, cy = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
            return {"center": np.array([cx, cy]), "top": np.array([cx, r[3]]), "bottom": np.array([cx, r[1]]),
                    "left": np.array([r[0], cy]), "right": np.array([r[2], cy]), "width": r[2] - r[0],
                    "height": r[3] - r[1], "ul": np.array([r[0], r[3]]), "ur": np.array([r[2], r[3]]),
                    "dl": np.array([r[0], r[1]]), "dr": np.array([r[2], r[1]])}[name]
        raise X.ExprError(f"{oid} has no property '{name}'")

    def body_view(self, oid: str):
        """(pos, vel, mass, radius) of a circle/dot, from physics if it has moved, else from its spec."""
        b = self.s.bodies.get(oid)
        o = self.s.objs[oid]
        if b is not None:
            return b.pos.copy(), b.vel.copy(), b.mass, b.radius
        sp = o.spec
        pos = self.point(sp.get("at"))
        vel = self.point(sp.get("v"), (0.0, 0.0)) if sp.get("v") is not None else np.zeros(2)
        r = self.num(sp.get("radius"), 0.08 if o.kind == "Dot" else 0.5)
        return pos + o.offset, vel, self.num(sp.get("mass"), 1.0), r

    def center(self, oid: str) -> np.ndarray:
        o = self.s.objs[oid]
        if o.kind in ("Circle", "Dot"):
            return self.body_view(oid)[0]
        r = self.scene_rect(oid)
        return np.array([(r[0] + r[2]) / 2, (r[1] + r[3]) / 2])

    def scene_rect(self, oid: str):
        sh = self.shapes(oid)
        b = G.bounds(sh)
        o = self.s.objs[oid]
        x0, y1 = self.e.to_scene(b.left(), b.top())
        x1, y0 = self.e.to_scene(b.right(), b.bottom())
        dx, dy = o.offset
        return (x0 + dx, y0 + dy, x1 + dx, y1 + dy)

    def axes(self, oid: str) -> dict:
        sp = self.s.objs[oid].spec
        c = self.point(sp.get("at"))
        xr = [self.num(v) for v in (sp.get("x_range") or [-5, 5, 1])]
        yr = [self.num(v) for v in (sp.get("y_range") or [-3, 3, 1])]
        w, h = self.num(sp.get("width"), 8.0), self.num(sp.get("height"), 5.0)
        sx = w / ((xr[1] - xr[0]) or 1)
        sy = h / ((yr[1] - yr[0]) or 1)
        ox, oy = c[0] - w / 2 - xr[0] * sx, c[1] - h / 2 - yr[0] * sy

        def c2p(x, y):
            return np.array([ox + float(x) * sx, oy + float(y) * sy])

        def p2c(p):
            return np.array([(p[0] - ox) / sx, (p[1] - oy) / sy])

        return {"c2p": c2p, "p2c": p2c, "xr": xr, "yr": yr, "c": c, "w": w, "h": h}

    # ---------------- geometry
    def shapes(self, oid: str, grow: float = 1.0) -> list[G.Shape]:
        key = (oid, round(grow, 4))
        if key in self._shapes:
            return self._shapes[key]
        self._depth += 1
        if self._depth > 12:
            self._depth -= 1
            raise X.ExprError(f"'{oid}' refers to itself")
        try:
            sh = self.e.build(self, self.s.objs[oid], grow)
        finally:
            self._depth -= 1
        self._shapes[key] = sh
        return sh


# ====================================================================== easing
def smooth(t: float) -> float:
    t = min(max(t, 0.0), 1.0)
    return t * t * t * (t * (t * 6 - 15) + 10)


RATES = {
    "smooth": smooth, "linear": lambda t: t, "ease_in": lambda t: t * t, "ease_out": lambda t: 1 - (1 - t) ** 2,
    "there_and_back": lambda t: smooth(1 - abs(2 * t - 1)), "rush_into": lambda t: 2 * smooth(t / 2),
    "rush_from": lambda t: 2 * smooth(t / 2 + 0.5) - 1,
}


# ====================================================================== actions
class Action:
    name = ""
    default_time = 1.0
    rate = "smooth"

    def __init__(self, lesson: "Lesson", arg, opts: dict):
        self.L = lesson
        self.arg = arg
        self.opts = opts
        self.duration = float(opts.get("run_time", self.default_time))
        self.rate_fn = RATES.get(opts.get("rate", self.rate), smooth)

    def ids(self, state: State) -> list[str]:
        a = self.arg
        if a == "all":
            return [i for i in state.order if state.objs[i].alive]
        items = a if isinstance(a, list) else [a]
        for i in items:
            if not isinstance(i, str) or i not in state.objs:
                raise LessonError(f"{self.name}: unknown object {i!r}")
        return items

    def prepare(self, state: State):
        """Called once at build time with the state at the start of the action."""

    def apply(self, state: State, a: float, fx: list):
        """Change `state` to how it looks `a` (0..1, before easing) of the way through."""


def _lagged(a: float, k: int, n: int, lag: float = 0.3) -> float:
    if n <= 1:
        return a
    span = 1 / (1 + lag * (n - 1))
    return min(max((a - k * lag * span) / span, 0.0), 1.0)


class Create(Action):
    name = "Create"
    write = False

    def apply(self, s, a, fx):
        ids = self.ids(s)
        for k, i in enumerate(ids):
            o = s.objs[i]
            if not o.alive:
                s.show(i)
            o.draw = self.rate_fn(_lagged(a, k, len(ids)))
            o.write = self.write or o.kind in ("Text", "MathTex")
            o.opacity = 1.0


class Write(Create):
    name = "Write"
    default_time = 1.4
    write = True


class FadeIn(Action):
    name = "FadeIn"
    default_time = 0.8

    def apply(self, s, a, fx):
        shift = np.asarray(X.evaluate(self.opts.get("shift", [0, 0]), {}), dtype=float) if "shift" in self.opts \
            else np.zeros(2)
        ids = self.ids(s)
        for k, i in enumerate(ids):
            o = s.objs[i]
            if not o.alive:
                s.show(i)
            e = self.rate_fn(_lagged(a, k, len(ids), 0.15))
            o.opacity = e
            o.draw = 1.0
            o.offset = o.offset - shift * (1 - e)
            if self.opts.get("scale"):
                o.scale = o.scale * (float(self.opts["scale"]) + (1 - float(self.opts["scale"])) * e)


class FadeOut(Action):
    name = "FadeOut"
    default_time = 0.6

    def apply(self, s, a, fx):
        e = self.rate_fn(a)
        for i in self.ids(s):
            o = s.objs[i]
            if a >= 1:
                o.alive = False
                o.opacity = 1.0
            else:
                o.opacity = o.opacity * (1 - e)


class GrowFromCenter(Action):
    name = "GrowFromCenter"
    default_time = 0.8

    def apply(self, s, a, fx):
        e = self.rate_fn(a)
        for i in self.ids(s):
            o = s.objs[i]
            if not o.alive:
                s.show(i)
            o.scale = o.scale * max(e, 0.001)
            o.opacity = min(1.0, e * 2)
            o.draw = 1.0


class Add(Action):
    name = "Add"
    default_time = 0.0

    def apply(self, s, a, fx):
        for i in self.ids(s):
            s.show(i)
            s.objs[i].draw = 1.0
            s.objs[i].opacity = 1.0


class Remove(Action):
    name = "Remove"
    default_time = 0.0

    def apply(self, s, a, fx):
        for i in self.ids(s):
            s.objs[i].alive = False


class Wait(Action):
    name = "Wait"

    def __init__(self, lesson, arg, opts):
        super().__init__(lesson, arg, opts)
        if isinstance(arg, (int, float)):
            self.duration = float(arg)


class Transform(Action):
    """Morph object `a` into object `b` (b must be defined but not shown). Afterwards b is shown."""
    name = "Transform"
    default_time = 1.2

    def _pair(self, s):
        a = self.arg
        if isinstance(a, list) and len(a) == 2:
            src, dst = a
        else:
            src, dst = a, self.opts.get("into") or self.opts.get("to")
        for i in (src, dst):
            if i not in s.objs:
                raise LessonError(f"{self.name}: unknown object {i!r}")
        return src, dst

    def apply(self, s, a, fx):
        src, dst = self._pair(s)
        e = self.rate_fn(a)
        if a >= 1:
            s.objs[src].alive = False
            s.show(dst)
            s.objs[dst].draw = 1.0
            s.objs[dst].opacity = 1.0
            return
        s.objs[src].alive = False
        fx.append(("morph", src, dst, e, self.name == "TransformMatchingTex"))


class TransformMatchingTex(Transform):
    name = "TransformMatchingTex"
    default_time = 1.4


class MoveTo(Action):
    name = "MoveTo"

    def apply(self, s, a, fx):
        e = self.rate_fn(a)
        fr = Frame(self.L, s)
        target = self.opts.get("to", self.opts.get("at"))
        for i in self.ids(s):
            c0 = fr.center(i)
            to = fr.point(target) if "by" not in self.opts else c0 + fr.point(self.opts["by"])
            d = (to - c0) * e
            if i in s.bodies:
                s.bodies[i].pos = s.bodies[i].pos + d
            else:
                s.objs[i].offset = s.objs[i].offset + d


class Shift(MoveTo):
    name = "Shift"

    def __init__(self, lesson, arg, opts):
        if "by" not in opts and "to" not in opts:
            opts = {**opts, "by": opts.get("shift", [0, 0])}
        super().__init__(lesson, arg, opts)


class Scale(Action):
    name = "Scale"

    def apply(self, s, a, fx):
        f = float(self.opts.get("by", self.opts.get("factor", 1.5)))
        e = self.rate_fn(a)
        for i in self.ids(s):
            s.objs[i].scale *= 1 + (f - 1) * e


class Indicate(Action):
    name = "Indicate"
    default_time = 1.0

    def apply(self, s, a, fx):
        g = math.sin(math.pi * min(max(a, 0.0), 1.0))
        for i in self.ids(s):
            s.objs[i].glow = max(s.objs[i].glow, g)


class Circumscribe(Action):
    name = "Circumscribe"
    default_time = 1.3

    def apply(self, s, a, fx):
        if 0 < a < 1:
            for i in self.ids(s):
                fx.append(("circumscribe", i, a, self.opts.get("color", "YELLOW")))


class Flash(Action):
    name = "Flash"
    default_time = 0.7

    def apply(self, s, a, fx):
        if 0 < a < 1:
            fx.append(("flash", self.arg, a, self.opts.get("color", "YELLOW")))


class SetProps(Action):
    """Change properties instantly: {"Set": "A", "color": "RED"}."""
    name = "Set"
    default_time = 0.0

    def apply(self, s, a, fx):
        props = {k: v for k, v in self.opts.items() if k not in ("run_time", "rate")}
        for i in self.ids(s):
            o = s.objs[i]
            o.spec = {**o.spec, **props}
            if i in s.bodies and ("at" in props or "v" in props or "mass" in props):
                del s.bodies[i]   # re-read from the spec next time physics runs


class Animate(Action):
    """Smoothly change numbers, points and colours: {"Animate": "A", "to": {"radius": 1, "color": "RED"}}."""
    name = "Animate"

    def prepare(self, state):
        self.start = {}
        fr = Frame(self.L, state)
        for i in self.ids(state):
            sp = state.objs[i].spec
            vals = {}
            for k, target in (self.opts.get("to") or {}).items():
                if k in ("color", "fill_color", "stroke_color"):
                    vals[k] = ("color", G.color(sp.get(k, sp.get("color"))), G.color(target))
                else:
                    try:
                        vals[k] = ("num", fr.ev(sp.get(k)) if sp.get(k) is not None else None, target)
                    except X.ExprError:
                        vals[k] = ("num", None, target)
            self.start[i] = vals

    def apply(self, s, a, fx):
        e = self.rate_fn(a)
        fr = Frame(self.L, s) if a < 1 else None
        for i in self.ids(s):
            o = s.objs[i]
            new = dict(o.spec)
            for k, (kind, v0, target) in self.start.get(i, {}).items():
                if a >= 1:
                    new[k] = target
                elif kind == "color":
                    new[k] = G.mix(v0, target, e).name(QColor.NameFormat.HexArgb)
                else:
                    v1 = fr.ev(target)
                    if v0 is None:
                        new[k] = target
                    else:
                        val = np.asarray(v0, dtype=float) + (np.asarray(v1, dtype=float) - np.asarray(v0, dtype=float)) * e
                        new[k] = val.tolist() if np.ndim(val) else float(val)
            o.spec = new
            if i in s.bodies and ("at" in new or "v" in new) and a >= 1:
                pass


class SetValue(Action):
    """Animate a tracker (a named number that expressions use): {"SetValue": "m1", "to": 3}."""
    name = "SetValue"
    default_time = 1.5

    def prepare(self, state):
        if self.arg not in state.trackers:
            raise LessonError(f"SetValue: unknown tracker {self.arg!r} (declare it under \"trackers\")")
        self.v0 = state.trackers[self.arg]
        self.v1 = float(X.evaluate(self.opts.get("to", self.v0), dict(state.trackers)))

    def apply(self, s, a, fx):
        s.trackers[self.arg] = self.v0 + (self.v1 - self.v0) * self.rate_fn(a)


class Camera(Action):
    name = "Camera"
    default_time = 1.5

    def prepare(self, state):
        o = self.arg if isinstance(self.arg, dict) else self.opts
        self.c0 = state.camera
        fr = Frame(self.L, state)
        c = fr.point(o.get("center"), self.c0[:2]) if o.get("center") is not None else np.array(self.c0[:2])
        self.c1 = (float(c[0]), float(c[1]), float(o.get("zoom", self.c0[2])))

    def apply(self, s, a, fx):
        e = self.rate_fn(a)
        s.camera = tuple(x + (y - x) * e for x, y in zip(self.c0, self.c1))


class Simulate(Action):
    """Run the physics: {"Simulate": ["A", "B"], "until": "contact"} or {"Simulate": "all", "until": 3}."""
    name = "Simulate"
    rate = "linear"

    def prepare(self, state):
        fr = Frame(self.L, state)
        if self.arg in (None, "all"):
            ids = [i for i in state.order if state.objs[i].alive and state.objs[i].kind in ("Circle", "Dot")]
        else:
            ids = self.ids(state)
        bodies = []
        for i in ids:
            if state.objs[i].kind not in ("Circle", "Dot"):
                raise LessonError(f"Simulate: {i!r} is a {state.objs[i].kind}; only Circle and Dot can move")
            pos, vel, m, r = fr.body_view(i)
            bodies.append(Body(i, pos, vel, m, r, bool(state.objs[i].spec.get("fixed"))))
        cfg = self.L.physics
        until = self.opts.get("until", 3)
        if isinstance(until, str) and until not in ("contact", "wall"):
            until = float(until)
        world = World(bodies, cfg.get("gravity", [0, 0]), cfg.get("walls"),
                      float(self.opts.get("e", cfg.get("restitution", 1.0))))
        self.traj = world.run(until)
        self.ids_ = ids
        slow = float(self.opts.get("speed", 1.0)) or 1.0
        self.duration = float(self.opts.get("run_time", self.traj.duration / slow))
        self.trail_ids = [i for i in ids if state.objs[i].spec.get("trail")]
        self.offscreen = []
        steps = max(2, int(self.traj.duration * 20))
        for k in range(steps + 1):
            for b in self.traj.at(self.traj.duration * k / steps):
                if (abs(b.pos[0]) + b.radius > FRAME_W / 2 or abs(b.pos[1]) + b.radius > FRAME_H / 2) \
                        and b.name not in self.offscreen:
                    self.offscreen.append(b.name)

    def apply(self, s, a, fx):
        t = self.traj.duration * self.rate_fn(a)
        for b in self.traj.at(t):
            old = s.bodies.get(b.name)
            s.bodies[b.name] = b
            # offsets were folded into the body position
            s.objs[b.name].offset = np.zeros(2)
            del old
        for i in self.trail_ids:
            s.trails[i] = s.trails.get(i, []) + self.traj.path(i, 0.0, t)
        for c in self.traj.contacts:
            if c.time <= t + 1e-9 and c.b is not None:
                s.contact = c


ACTIONS = {c.name: c for c in (Create, Write, FadeIn, FadeOut, GrowFromCenter, Add, Remove, Wait, Transform,
                               TransformMatchingTex, MoveTo, Shift, Scale, Indicate, Circumscribe, Flash, SetProps,
                               Animate, SetValue, Camera, Simulate)}
ALIASES = {"ReplacementTransform": "Transform", "GrowArrow": "Create", "DrawBorderThenFill": "Create",
           "ShowCreation": "Create", "AddText": "Write", "TransformEquation": "TransformMatchingTex",
           "Focus": "Indicate", "Pause": "Wait", "Freeze": "Wait"}


# ====================================================================== timeline
@dataclass
class Segment:
    t0: float
    duration: float
    start: State
    actions: list[Action]
    step: int


@dataclass
class Step:
    title: str
    say: str
    t0: float = 0.0
    t1: float = 0.0
    speech: float = 0.0
    wav: bytes | None = None


class Lesson:
    """A compiled lesson. Build with Lesson(script_dict_or_json) then call frame(t)."""

    def __init__(self, script, width: int = 1280, height: int = 720, voice: bool = True, tts_voice=None):
        if isinstance(script, (str, bytes)):
            script = parse_json(script)
        if not isinstance(script, dict):
            raise LessonError("A lesson must be a JSON object")
        self.script = script
        self.title = str(script.get("title", "Lesson"))
        self.width, self.height = width, height
        self.S = height / FRAME_H
        self.physics = script.get("physics") or {}
        self.captions = True
        self.warnings: list[str] = []
        self._track = None

        defs = dict(script.get("objects") or {})
        if isinstance(script.get("objects"), list):  # tolerate [{"id": ..}] lists
            defs = {d["id"]: d for d in script["objects"]}
        steps = script.get("steps") or []
        if not steps:
            raise LessonError("The lesson has no steps")
        self.lesson_steps: list[Step] = [Step(str(st.get("title", "")), str(st.get("say", ""))) for st in steps]

        # narration first: its length decides how long each step lasts
        self.narrated = False
        if voice:
            from . import tts
            wavs = tts.synthesize([s.say for s in self.lesson_steps], tts_voice or script.get("voice"))
            for st, w in zip(self.lesson_steps, wavs):
                if w:
                    st.wav = w
                    st.speech = tts.wav_seconds(w)
                    self.narrated = True
        for st in self.lesson_steps:
            if not st.speech and st.say:
                st.speech = len(st.say.split()) / 2.6   # reading time, if there is no voice

        state = State()
        state.trackers = {k: float(v) for k, v in (script.get("trackers") or {}).items()}
        for k, d in defs.items():
            self._define(state, k, d)
        self.segments: list[Segment] = []
        t = 0.4
        for si, (st, raw) in enumerate(zip(self.lesson_steps, steps)):
            for k, d in (raw.get("objects") or {}).items():
                self._define(state, k, d)
            st.t0 = t
            for entry in raw.get("do") or []:
                acts = self._parse(entry, si)
                if not acts:
                    continue
                for act in acts:
                    try:
                        act.prepare(state)
                    except (X.ExprError, KeyError, TypeError, ValueError) as e:
                        raise LessonError(f"Step {si + 1}, {act.name}: {e}") from None
                    for b in getattr(act, "offscreen", []):
                        self.warnings.append(f"Step {si + 1}: '{b}' leaves the screen during Simulate "
                                             f"(shorten 'until' or slow it down)")
                dur = max(a.duration for a in acts)
                self.segments.append(Segment(t, dur, state.copy(), acts, si))
                end = state.copy()
                for act in acts:
                    try:
                        act.apply(end, 1.0, [])
                    except LessonError as e:
                        raise LessonError(f"Step {si + 1}: {e}") from None
                    except (X.ExprError, KeyError, TypeError, ValueError) as e:
                        raise LessonError(f"Step {si + 1}, {act.name}: {e}") from None
                state = end
                t += dur
            # hold until the narration for this step has finished
            spoken = st.t0 + st.speech + 0.35
            if spoken > t:
                pad = Wait(self, spoken - t, {})
                self.segments.append(Segment(t, pad.duration, state.copy(), [pad], si))
                t = spoken
            st.t1 = t
            t += 0.25
        self.end_state = state
        self.total = t + 0.6
        self._starts = [s.t0 for s in self.segments]
        self._check()

    # ---------------------------------------------------------------- parsing
    def _define(self, state: State, oid: str, d: dict):
        if not isinstance(d, dict) or d.get("type") not in KINDS:
            raise LessonError(f"Object {oid!r}: unknown type {d.get('type') if isinstance(d, dict) else d!r}. "
                              f"Use one of: {', '.join(sorted(KINDS))}")
        if oid in state.objs and state.objs[oid].alive:
            state.objs[oid].spec = d
        else:
            state.objs[oid] = Obj(oid, d)

    def _parse(self, entry, si: int) -> list[Action]:
        if isinstance(entry, list):
            out = []
            for e in entry:
                out += self._parse(e, si)
            return out
        if isinstance(entry, str):
            entry = {entry: None}
        if not isinstance(entry, dict):
            raise LessonError(f"Step {si + 1}: can't understand action {entry!r}")
        name = next((k for k in entry if k in ACTIONS or k in ALIASES), None)
        if name is None:
            raise LessonError(f"Step {si + 1}: unknown action in {json.dumps(entry)[:120]}. "
                              f"Use one of: {', '.join(sorted(ACTIONS))}")
        opts = {k: v for k, v in entry.items() if k != name}
        cls = ACTIONS[ALIASES.get(name, name)]
        return [cls(self, entry[name], opts)]

    def _check(self):
        """Render the end of every segment once to catch broken expressions early."""
        seen = set()
        self._overlaps = set()
        for seg in self.segments:
            st = seg.start.copy()
            fx = []
            for a in seg.actions:
                a.apply(st, 1.0, fx)
            fr = Frame(self, st)

            def warn(msg):
                if msg not in seen:
                    seen.add(msg)
                    self.warnings.append(msg)

            alive = []
            for oid in st.order:
                if st.objs[oid].alive:
                    try:
                        sh = fr.shapes(oid)
                        alive.append((oid, sh))
                    except (X.ExprError, LessonError, KeyError, TypeError, ValueError) as e:
                        warn(f"Step {seg.step + 1}: '{oid}': {e}")
            cam = self._cam(st)

            def view(oid):
                o = st.objs[oid]
                t = QTransform().translate(o.offset[0] * self.S, -o.offset[1] * self.S)
                return t if o.spec.get("fixed_in_frame") else t * cam

            def box(oid, sh):
                return view(oid).mapRect(G.bounds(sh))

            screen = QRectF(0, 0, self.width, self.height).adjusted(-2, -2, 2, 2)
            for oid, sh in alive:
                o = st.objs[oid]
                sh = [x for x in sh if x.part >= 0]   # trails may leave the screen
                if o.kind in ("NumberPlane", "Line", "DashedLine", "Graph") or not sh:
                    continue
                if not screen.contains(box(oid, sh)):
                    warn(f"Step {seg.step + 1}: '{oid}' goes off the screen")
            for oid, sh in alive:
                o = st.objs[oid]
                if o.kind not in ("Text", "MathTex"):
                    sh = [x for x in sh if x.glyph]   # labels on arrows, circles, lines...
                if not sh:
                    continue
                tb = box(oid, sh).adjusted(3, 3, -3, -3)
                for other, osh in alive:
                    oo = st.objs[other]
                    if other == oid or oo.kind == "NumberPlane" or (other, oid) in self._overlaps:
                        continue
                    if o.kind not in ("Text", "MathTex") and oo.kind not in ("Text", "MathTex"):
                        osh = [x for x in osh if x.glyph]   # label vs label only
                    hit = False
                    for shp in osh:
                        path = shp.path
                        if shp.stroke is not None and shp.width and shp.fill is None and not shp.glyph:
                            stroker = QPainterPathStroker()
                            stroker.setWidth(max(shp.width, 2))
                            path = stroker.createStroke(path)
                        path = view(other).map(path)
                        if shp.fill is not None and not shp.glyph and path.contains(tb):
                            continue   # text sitting inside a box/panel is intended
                        if path.intersects(tb):
                            hit = True
                            break
                    if hit:
                        self._overlaps.add((oid, other))
                        what = "" if o.kind in ("Text", "MathTex") else "the label of "
                        warn(f"Step {seg.step + 1}: {what}'{oid}' overlaps '{other}'")

    # ---------------------------------------------------------------- coordinates
    def to_px(self, x: float, y: float) -> QPointF:
        return QPointF(self.width / 2 + x * self.S, self.height / 2 - y * self.S)

    def pt(self, p) -> QPointF:
        return self.to_px(float(p[0]), float(p[1]))

    def to_scene(self, px: float, py: float):
        return (px - self.width / 2) / self.S, (self.height / 2 - py) / self.S

    # ---------------------------------------------------------------- geometry of one object
    def build(self, fr: Frame, o: Obj, grow: float = 1.0) -> list[G.Shape]:
        sp = o.spec
        k = o.kind
        col = G.color(sp.get("color"), "WHITE")
        sw = float(sp.get("stroke_width", 4)) * self.S / 90
        fill_op = float(sp.get("fill_opacity", 0.0))
        fill = G.color(sp.get("fill_color"), col.name()) if fill_op > 0 else None
        if fill is not None:
            fill.setAlphaF(fill.alphaF() * fill_op)
        out: list[G.Shape] = []

        def P(p):
            return self.pt(p)

        if k in ("Circle", "Dot"):
            pos, vel, m, r = fr.body_view(o.id)
            pos = pos - o.offset   # offset is applied as a transform later
            if sp.get("trail") and o.id in fr.s.trails and len(fr.s.trails[o.id]) > 1:
                # comet tail: only the recent path, fading out with age
                pts = fr.s.trails[o.id][-int(30 * float(sp.get("trail_time", 1.5))):]
                chunks = 10
                n = len(pts)
                for c_ in range(chunks):
                    a_, b_ = c_ * (n - 1) // chunks, (c_ + 1) * (n - 1) // chunks
                    if b_ <= a_:
                        continue
                    tc = QColor(col)
                    tc.setAlphaF(0.5 * ((c_ + 1) / chunks) ** 1.5)
                    path = QPainterPath(P(pts[a_]))
                    for q in pts[a_ + 1:b_ + 1]:
                        path.lineTo(P(q))
                    out.append(G.Shape(path, tc, (1.5 + 2.5 * (c_ + 1) / chunks) * self.S / 90, part=-1))
            path = QPainterPath()
            c = P(pos)
            path.addEllipse(c, r * self.S, r * self.S)
            if k == "Dot":
                out.append(G.Shape(path, None, 0, col if fill is None else fill))
            else:
                out.append(G.Shape(path, col, sw, fill))
            if sp.get("label"):
                out += self._tex_shapes(fr, [str(sp["label"])], pos, float(sp.get("label_size", r * 0.9)),
                                        G.color(sp.get("label_color"), "WHITE"), {})
        elif k in ("Line", "DashedLine", "Arrow"):
            a, b = self._ends(fr, sp)
            if k == "Arrow" and grow < 1:
                b = a + (b - a) * grow
            elif grow < 1:
                pass
            pa, pb = P(a), P(b)
            dashed = k == "DashedLine" or sp.get("dashed")
            if k == "Arrow":
                length_px = math.hypot(pb.x() - pa.x(), pb.y() - pa.y())
                tip = min(float(sp.get("tip_size", 0.25)) * self.S, length_px * 0.45)
                d = ((pb.x() - pa.x()), (pb.y() - pa.y()))
                n = math.hypot(*d) or 1
                base = QPointF(pb.x() - d[0] / n * tip * 0.8, pb.y() - d[1] / n * tip * 0.8)
                shaft = [pa, base]
                path = G.dashed(shaft, 10, 7) if dashed else QPainterPath(pa)
                if not dashed:
                    path.lineTo(base)
                out.append(G.Shape(path, col, sw))
                if length_px > 1:
                    out.append(G.Shape(G.arrow_head(pb, d, tip), None, 0, col))
            else:
                if dashed:
                    out.append(G.Shape(G.dashed([pa, pb], 0.18 * self.S, 0.12 * self.S), col, sw))
                else:
                    path = QPainterPath(pa)
                    path.lineTo(pb)
                    out.append(G.Shape(path, col, sw))
            if sp.get("label") and grow >= 1:
                d = b - a
                n = np.hypot(*d) or 1.0
                where = float(sp.get("label_pos", 1.0 if k == "Arrow" else 0.5))
                normal = np.array([-d[1], d[0]]) / n
                side = float(sp.get("label_side", 1))
                anchor = a + d * where + (d / n * 0.3 if where >= 0.99 else normal * 0.35 * side)
                out += self._tex_shapes(fr, [str(sp["label"])], anchor, float(sp.get("label_size", 0.5)),
                                        G.color(sp.get("label_color"), col.name()), {})
        elif k == "Rectangle":
            c = fr.point(sp.get("at"))
            w = fr.num(sp.get("width", sp.get("side", 2)))
            h = fr.num(sp.get("height", sp.get("side", w if o.spec.get("type") == "Square" else 1)))
            path = QPainterPath()
            rr = QRectF(P(c - [w / 2, -h / 2]), P(c + [w / 2, -h / 2]))
            cr = float(sp.get("corner_radius", 0)) * self.S
            if cr:
                path.addRoundedRect(rr, cr, cr)
            else:
                path.addRect(rr)
            out.append(G.Shape(path, col, sw, fill))
            if sp.get("label"):
                out += self._tex_shapes(fr, [str(sp["label"])], c, float(sp.get("label_size", 0.5)),
                                        G.color(sp.get("label_color"), "WHITE"), {})
        elif k == "Ellipse":
            c = fr.point(sp.get("at"))
            w, h = fr.num(sp.get("width", 3)), fr.num(sp.get("height", 2))
            path = QPainterPath()
            path.addEllipse(P(c), w / 2 * self.S, h / 2 * self.S)
            out.append(G.Shape(path, col, sw, fill))
        elif k == "Polygon":
            pts = [P(fr.point(p)) for p in sp.get("points") or []]
            if pts:
                path = QPainterPath(pts[0])
                for q in pts[1:]:
                    path.lineTo(q)
                path.closeSubpath()
                out.append(G.Shape(path, col, sw, fill))
        elif k == "Angle":
            c = fr.point(sp.get("at"))
            v1, v2 = fr.point(sp.get("from")), fr.point(sp.get("to"))
            a1 = math.degrees(math.atan2(v1[1], v1[0]))
            a2 = math.degrees(math.atan2(v2[1], v2[0]))
            sweep = (a2 - a1 + 540) % 360 - 180
            r = fr.num(sp.get("radius", 0.6))
            rect = QRectF(P(c).x() - r * self.S, P(c).y() - r * self.S, 2 * r * self.S, 2 * r * self.S)
            path = QPainterPath()
            path.arcMoveTo(rect, a1)
            path.arcTo(rect, a1, sweep)
            out.append(G.Shape(path, col, sw * 0.8))
            if sp.get("label"):
                mid = math.radians(a1 + sweep / 2)
                lr = r + float(sp.get("label_buff", 0.32))
                out += self._tex_shapes(fr, [str(sp["label"])], c + lr * np.array([math.cos(mid), math.sin(mid)]),
                                        float(sp.get("label_size", 0.45)), G.color(sp.get("label_color"), col.name()), {})
        elif k in ("Text", "MathTex"):
            size = float(sp.get("size", 0.5 if k == "Text" else 0.62))
            parts = sp.get("tex") if k == "MathTex" else sp.get("text", "")
            if isinstance(parts, str):
                parts = [parts]
            parts = [self._interp(fr, p) for p in parts]
            lines_ = [parts] if k == "MathTex" else [[ln] for ln in "".join(parts).split("\n")]
            colors = {kk: G.color(v) for kk, v in (sp.get("colors") or {}).items()}
            anchor = fr.point(sp.get("at"))
            shapes = []
            for li, line in enumerate(lines_):
                shapes += self._tex_shapes(fr, line, np.array([0.0, -li * size * 1.4]), size, col, colors,
                                           k == "MathTex", part_base=0 if k == "MathTex" else li)
            shapes = self._place(fr, shapes, sp, anchor)
            out += shapes
        elif k == "Axes":
            ax = fr.axes(o.id)
            xr, yr, c2p = ax["xr"], ax["yr"], ax["c2p"]
            acol = G.color(sp.get("color"), "GREY")
            aw = 2.5 * self.S / 90
            for (p0, p1) in ((c2p(xr[0], 0 if yr[0] <= 0 <= yr[1] else yr[0]), c2p(xr[1], 0 if yr[0] <= 0 <= yr[1] else yr[0])),
                             (c2p(0 if xr[0] <= 0 <= xr[1] else xr[0], yr[0]), c2p(0 if xr[0] <= 0 <= xr[1] else xr[0], yr[1]))):
                path = QPainterPath(P(p0))
                path.lineTo(P(p1))
                out.append(G.Shape(path, acol, aw))
                d = (P(p1).x() - P(p0).x(), P(p1).y() - P(p0).y())
                out.append(G.Shape(G.arrow_head(P(p1), d, 0.2 * self.S), None, 0, acol))
            y0 = 0 if yr[0] <= 0 <= yr[1] else yr[0]
            x0 = 0 if xr[0] <= 0 <= xr[1] else xr[0]
            tick = 0.08
            path = QPainterPath()
            if len(xr) > 2 and xr[2] > 0:
                x = math.ceil(xr[0] / xr[2]) * xr[2]
                while x < xr[1] - 1e-9:
                    if abs(x - x0) > 1e-9:
                        p = c2p(x, y0)
                        path.moveTo(P(p + [0, tick]))
                        path.lineTo(P(p - [0, tick]))
                        if sp.get("numbers"):
                            out += self._tex_shapes(fr, [f"{x:g}"], p - [0, 0.32], 0.34, acol, {})
                    x += xr[2]
            if len(yr) > 2 and yr[2] > 0:
                y = math.ceil(yr[0] / yr[2]) * yr[2]
                while y < yr[1] - 1e-9:
                    if abs(y - y0) > 1e-9:
                        p = c2p(x0, y)
                        path.moveTo(P(p + [tick, 0]))
                        path.lineTo(P(p - [tick, 0]))
                        if sp.get("numbers"):
                            out += self._tex_shapes(fr, [f"{y:g}"], p - [0.35, 0], 0.34, acol, {})
                    y += yr[2]
            out.append(G.Shape(path, acol, aw))
            if sp.get("x_label"):
                out += self._tex_shapes(fr, [str(sp["x_label"])], c2p(xr[1], y0) + [0.15, -0.4], 0.5, G.color("WHITE"), {})
            if sp.get("y_label"):
                out += self._tex_shapes(fr, [str(sp["y_label"])], c2p(x0, yr[1]) + [0.45, 0.1], 0.5, G.color("WHITE"), {})
        elif k == "Graph":
            axid = sp.get("axes")
            if axid not in fr.s.objs:
                raise X.ExprError(f"Graph needs \"axes\": the id of an Axes object")
            ax = fr.axes(axid)
            xr = sp.get("x_range") or ax["xr"][:2]
            x0, x1 = fr.num(xr[0]), fr.num(xr[1])
            fn = str(sp.get("fn", "x"))
            X.check(fn)
            polys, cur = [], []
            n = int(sp.get("samples", 240))
            for i in range(n + 1):
                x = x0 + (x1 - x0) * i / n
                try:
                    y = float(X.evaluate(fn, {**fr.ns, "x": x}))
                    ok = math.isfinite(y) and ax["yr"][0] - 1 <= y <= ax["yr"][1] + 1
                except X.ExprError:
                    ok = False
                if ok:
                    cur.append(P(ax["c2p"](x, y)))
                elif cur:
                    polys.append(cur)
                    cur = []
            if cur:
                polys.append(cur)
            path = QPainterPath()
            for pl in polys:
                path.moveTo(pl[0])
                for q in pl[1:]:
                    path.lineTo(q)
            out.append(G.Shape(path, G.color(sp.get("color"), "YELLOW"), sw))
        elif k == "NumberPlane":
            gcol = G.color(sp.get("color"), "BLUE")
            gcol.setAlphaF(float(sp.get("opacity", 0.22)))
            faint = QColor(gcol)
            faint.setAlphaF(gcol.alphaF() * 0.45)
            path, sub = QPainterPath(), QPainterPath()
            step = float(sp.get("step", 1))
            xs = np.arange(math.floor(-FRAME_W / 2 - 1), FRAME_W / 2 + 1.01, step / 2)
            ys = np.arange(math.floor(-FRAME_H / 2 - 1), FRAME_H / 2 + 1.01, step / 2)
            for i, x in enumerate(xs):
                tgt = path if i % 2 == 0 else sub
                tgt.moveTo(self.to_px(x, -FRAME_H))
                tgt.lineTo(self.to_px(x, FRAME_H))
            for i, y in enumerate(ys):
                tgt = path if i % 2 == 0 else sub
                tgt.moveTo(self.to_px(-FRAME_W, y))
                tgt.lineTo(self.to_px(FRAME_W, y))
            out.append(G.Shape(sub, faint, 1.0 * self.S / 90))
            out.append(G.Shape(path, gcol, 1.6 * self.S / 90))
        elif k == "Brace":
            target = sp.get("of")
            direction = str(sp.get("direction", "DOWN")).upper()
            r = fr.scene_rect(target) if target in fr.s.objs else None
            if r is None:
                raise X.ExprError("Brace needs \"of\": an object id")
            out += self._brace(r, direction, col, sw, fr, sp)
        return out

    def _ends(self, fr: Frame, sp: dict):
        if sp.get("through") is not None:
            p = fr.point(sp["through"])
            d = X._unit(fr.point(sp.get("direction", [1, 0])))
            L = fr.num(sp.get("length", 4))
            return p - d * L / 2, p + d * L / 2
        src = sp.get("from", sp.get("start"))
        if sp.get("vec") is not None:
            a = fr.point(src)
            v = fr.point(sp["vec"]) * fr.num(sp.get("scale", 1.0))
            if isinstance(src, str) and src in fr.s.objs and fr.s.objs[src].kind in ("Circle", "Dot"):
                # start at the ball's edge so the arrow doesn't cover it
                a = a + X._unit(v) * fr.body_view(src)[3] * float(sp.get("buff", 1.0))
            return a, a + v
        a, b = fr.point(src), fr.point(sp.get("end", sp.get("to")), (1.0, 0.0))
        for end, ref in ((0, src), (1, sp.get("end", sp.get("to")))):
            if isinstance(ref, str) and ref in fr.s.objs and fr.s.objs[ref].kind in ("Circle", "Dot"):
                d = X._unit(b - a) * fr.body_view(ref)[3] * float(sp.get("buff", 1.0))
                if end == 0:
                    a = a + d
                else:
                    b = b - d
        return a, b

    def _interp(self, fr: Frame, s: str) -> str:
        """Fill in [[expression]] or [[expression:.2f]] inside text/maths."""
        def rep(m):
            body = m.group(1)
            spec = ""
            if ":" in body and not body.rstrip().endswith(")"):
                body, spec = body.rsplit(":", 1)
            v = fr.ev(body)
            try:
                return format(float(v), spec or ".3g")
            except (TypeError, ValueError):
                return str(v)
        return re.sub(r"\[\[(.+?)\]\]", rep, s)

    def _tex_shapes(self, fr, parts, center, size, col, colors, math_mode=True, line_offset=0.0, part_base=0):
        size_px = size * self.S
        laid = G.tex_parts(parts, size_px, math_mode)
        shapes = []
        for idx, ((path, x), raw) in enumerate(zip(laid, [p for p in parts if (p.strip() if math_mode else p)])):
            c = col
            if raw.strip() in colors:
                c = colors[raw.strip()]
            else:
                for key, cc in colors.items():
                    if key and key in raw:
                        c = cc
                        break
            shapes.append(G.Shape(path.translated(x, line_offset * self.S), None, 0, QColor(c), part=part_base + idx,
                                  glyph=True))
        if not shapes:
            return []
        b = G.bounds(shapes)
        target = self.pt(center)
        t = QTransform().translate(target.x() - b.center().x(), target.y() - b.center().y())
        return [s.mapped(t) for s in shapes]

    def _place(self, fr, shapes, sp, anchor):
        if not shapes:
            return shapes
        b = G.bounds(shapes)
        target = None
        buff = float(sp.get("buff", 0.45)) * self.S
        if sp.get("edge"):
            e = str(sp["edge"]).upper()
            dx = {"L": -1, "R": 1}
            hx = -1 if "L" in e.replace("UL", "L").replace("DL", "L") and e not in ("UP", "DOWN") else (
                1 if e in ("RIGHT", "UR", "DR") else 0)
            if e == "LEFT":
                hx = -1
            vy = 1 if e in ("UP", "UL", "UR") else (-1 if e in ("DOWN", "DL", "DR") else 0)
            cx = b.center().x() if hx == 0 else (buff + b.width() / 2 if hx < 0 else self.width - buff - b.width() / 2)
            cy = (self.pt(anchor).y() if vy == 0 and sp.get("at") is not None else
                  (self.height / 2 if vy == 0 else (buff + b.height() / 2 if vy > 0 else self.height - buff - b.height() / 2)))
            if hx == 0 and sp.get("at") is None:
                cx = self.width / 2
            elif hx == 0:
                cx = self.pt(anchor).x()
            target = QPointF(cx, cy)
            del dx
        elif sp.get("next_to"):
            nt = sp["next_to"]
            ref, direction = nt[0], (nt[1] if len(nt) > 1 else "RIGHT")
            gap = float(nt[2]) if len(nt) > 2 else 0.25
            r = fr.scene_rect(ref)
            d = fr.point(direction)
            w, h = b.width() / self.S, b.height() / self.S
            cx = (r[0] + r[2]) / 2 + d[0] * ((r[2] - r[0]) / 2 + gap + w / 2)
            cy = (r[1] + r[3]) / 2 + d[1] * ((r[3] - r[1]) / 2 + gap + h / 2)
            target = self.to_px(cx, cy)
        else:
            target = self.pt(anchor)
        t = QTransform().translate(target.x() - b.center().x(), target.y() - b.center().y())
        return [s.mapped(t) for s in shapes]

    def _brace(self, r, direction, col, sw, fr, sp):
        x0, y0, x1, y1 = r
        buff, depth = 0.15, 0.22
        if direction in ("DOWN", "UP"):
            y = y0 - buff if direction == "DOWN" else y1 + buff
            s = -1 if direction == "DOWN" else 1
            a, b = np.array([x0, y]), np.array([x1, y])
            perp = np.array([0, s * depth])
        else:
            x = x1 + buff if direction == "RIGHT" else x0 - buff
            s = 1 if direction == "RIGHT" else -1
            a, b = np.array([x, y0]), np.array([x, y1])
            perp = np.array([s * depth, 0])
        m = (a + b) / 2
        path = QPainterPath(self.pt(a))
        path.cubicTo(self.pt(a + perp * 0.9), self.pt(a + perp * 0.5 + (m - a) * 0.1), self.pt(a + perp * 0.5 + (m - a) * 0.5))
        path.cubicTo(self.pt(m + perp * 0.5 - (m - a) * 0.3), self.pt(m + perp * 0.6), self.pt(m + perp * 1.3))
        path.cubicTo(self.pt(m + perp * 0.6), self.pt(m + perp * 0.5 + (b - m) * 0.3), self.pt(b + perp * 0.5 - (b - m) * 0.5))
        path.cubicTo(self.pt(b + perp * 0.5 - (b - m) * 0.1), self.pt(b + perp * 0.9), self.pt(b))
        out = [G.Shape(path, col, sw * 0.8)]
        if sp.get("label"):
            out += self._tex_shapes(fr, [str(sp["label"])], m + perp * 1.3 + X._unit(perp) * 0.4,
                                    float(sp.get("label_size", 0.5)), G.color(sp.get("label_color"), col.name()), {})
        return out

    # ---------------------------------------------------------------- rendering
    def _segment_at(self, t: float) -> Segment:
        i = max(0, bisect_right(self._starts, t) - 1)
        while i > 0 and self.segments[i].duration == 0 and self.segments[i].t0 >= t:
            i -= 1
        return self.segments[i]

    def state_at(self, t: float) -> tuple[State, list]:
        if t >= self.total - 0.6 or not self.segments:
            st = self.end_state.copy()
            st.time = t
            return st, []
        if t < self.segments[0].t0:
            st = self.segments[0].start.copy()
            st.time = t
            return st, []
        seg = self._segment_at(t)
        st = seg.start.copy()
        st.time = t
        fx: list = []
        for a in seg.actions:
            local = 1.0 if a.duration <= 0 else min(max((t - seg.t0) / a.duration, 0.0), 1.0)
            try:
                a.apply(st, local, fx)
            except (X.ExprError, LessonError, KeyError, TypeError, ValueError):
                pass
        return st, fx

    def frame(self, t: float) -> QImage:
        img = QImage(self.width, self.height, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(QColor(self.script.get("background", G.BACKGROUND)))
        st, fx = self.state_at(t)
        fr = Frame(self, st)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cam = self._cam(st)
        p.setTransform(cam)
        morph_dst = {f[2] for f in fx if f[0] == "morph"}
        for oid in st.order:
            o = st.objs[oid]
            if not o.alive or oid in morph_dst or o.opacity <= 0:
                continue
            p.setTransform(QTransform() if o.spec.get("fixed_in_frame") else cam)
            try:
                self._paint_obj(p, fr, o)
            except (X.ExprError, LessonError, KeyError, TypeError, ValueError):
                pass
        for f in fx:
            ref = f[1] if isinstance(f[1], str) and f[1] in st.objs else None
            p.setTransform(QTransform() if ref and st.objs[ref].spec.get("fixed_in_frame") else cam)
            try:
                self._paint_fx(p, fr, f)
            except (X.ExprError, LessonError, KeyError, TypeError, ValueError):
                pass
        p.resetTransform()
        if self.captions:
            self._draw_caption(p, t)
        p.end()
        return img

    def _cam(self, st: State) -> QTransform:
        cx, cy, zoom = st.camera
        cam = QTransform()
        cam.translate(self.width / 2, self.height / 2)
        cam.scale(zoom, zoom)
        cam.translate(-self.width / 2 - cx * self.S, -self.height / 2 + cy * self.S)
        return cam

    def _obj_transform(self, fr: Frame, o: Obj, shapes) -> QTransform:
        t = QTransform()
        dx, dy = o.offset[0] * self.S, -o.offset[1] * self.S
        sc = o.scale * (1 + 0.18 * o.glow)
        if abs(sc - 1) > 1e-6:
            c = G.bounds(shapes).center()
            t.translate(c.x() + dx, c.y() + dy)
            t.scale(sc, sc)
            t.translate(-c.x(), -c.y())
        else:
            t.translate(dx, dy)
        return t

    def _paint_obj(self, p: QPainter, fr: Frame, o: Obj):
        grow = o.draw if (o.kind == "Arrow" and o.draw < 1) else 1.0
        shapes = fr.shapes(o.id, grow)
        if o.kind in ("Circle", "Dot"):
            # bodies: their centre already includes the offset
            pass
        tr = self._obj_transform(fr, o, shapes)
        shapes = [s.mapped(tr) for s in shapes]
        if o.glow > 0:
            y = G.color("YELLOW")
            shapes = [G.Shape(s.path, G.mix(s.stroke, y, o.glow) if s.stroke else None, s.width,
                              G.mix(s.fill, QColor(y.red(), y.green(), y.blue(), s.fill.alpha()), o.glow) if s.fill else None,
                              s.dashed, s.part, s.glyph) for s in shapes]
        p.setOpacity(o.opacity)
        draw = 1.0 if o.kind == "Arrow" else o.draw
        paint_shapes(p, shapes, draw, o.write)
        p.setOpacity(1.0)

    def _paint_fx(self, p: QPainter, fr: Frame, f):
        kind = f[0]
        if kind == "morph":
            _, src, dst, e, matching = f
            a_obj, b_obj = fr.s.objs[src], fr.s.objs[dst]
            a_sh = [s.mapped(self._obj_transform(fr, a_obj, fr.shapes(src))) for s in fr.shapes(src)]
            b_sh = [s.mapped(self._obj_transform(fr, b_obj, fr.shapes(dst))) for s in fr.shapes(dst)]
            if matching:
                self._paint_matching(p, fr, src, dst, a_sh, b_sh, e)
            else:
                paint_shapes(p, morph(a_sh, b_sh, e), 1.0, False)
        elif kind == "circumscribe":
            _, oid, a, c = f
            r = G.bounds(fr.shapes(oid)).adjusted(-12, -12, 12, 12)
            path = QPainterPath()
            path.addRoundedRect(r, 8, 8)
            pts = G.polylines(path)[0]
            col = G.color(c)
            if a < 0.5:
                seg = G.partial(pts, a * 2)
            else:
                seg = pts
                col.setAlphaF(1 - (a - 0.5) * 2)
            pen = QPen(col, 4 * self.S / 90, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolyline(seg)
        elif kind == "flash":
            _, where, a, c = f
            center = fr.point(where) if not (isinstance(where, str) and where in fr.s.objs) else fr.center(where)
            cp = self.pt(center)
            col = G.color(c)
            col.setAlphaF(1 - a)
            p.setPen(QPen(col, 3.5 * self.S / 90, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            r0, r1 = 0.35 * self.S + a * 0.5 * self.S, 0.55 * self.S + a * 0.65 * self.S
            for k in range(10):
                ang = k * math.tau / 10
                c_, s_ = math.cos(ang), math.sin(ang)
                p.drawLine(QPointF(cp.x() + c_ * r0, cp.y() + s_ * r0), QPointF(cp.x() + c_ * r1, cp.y() + s_ * r1))

    def _paint_matching(self, p, fr, src, dst, a_sh, b_sh, e):
        """TransformMatchingTex: pieces with the same TeX slide to their new place; the rest fade."""
        sa = fr.s.objs[src].spec.get("tex")
        sb = fr.s.objs[dst].spec.get("tex")
        pa = [sa] if isinstance(sa, str) else list(sa or [])
        pb = [sb] if isinstance(sb, str) else list(sb or [])
        pa = [x for x in pa if x.strip()]
        pb = [x for x in pb if x.strip()]
        used_b = set()
        pairs = []
        for i, t in enumerate(pa):
            j = next((j for j, u in enumerate(pb) if j not in used_b and u.strip() == t.strip()), None)
            if j is not None:
                used_b.add(j)
                pairs.append((i, j))
        matched_a = {i for i, _ in pairs}

        def part(shapes, idx):
            return [s for s in shapes if s.part == idx]

        for i, j in pairs:
            A, B = part(a_sh, i), part(b_sh, j)
            if not A or not B:
                continue
            ra, rb = G.bounds(A), G.bounds(B)
            sx = rb.width() / ra.width() if ra.width() > 0 else 1
            sy = rb.height() / ra.height() if ra.height() > 0 else 1
            t = QTransform()
            cx = ra.center().x() + (rb.center().x() - ra.center().x()) * e
            cy = ra.center().y() + (rb.center().y() - ra.center().y()) * e
            t.translate(cx, cy)
            t.scale(1 + (sx - 1) * e, 1 + (sy - 1) * e)
            t.translate(-ra.center().x(), -ra.center().y())
            moved = []
            for s, sb_ in zip(A, B + B[-1:] * max(0, len(A) - len(B))):
                moved.append(G.Shape(t.map(s.path), None, 0, G.mix(s.fill, sb_.fill, e) if s.fill and sb_.fill else s.fill,
                                     glyph=True))
            paint_shapes(p, moved, 1.0, False)
        p.setOpacity(max(0.0, 1 - e * 1.6))
        paint_shapes(p, [s for s in a_sh if s.part not in matched_a], 1.0, False)
        p.setOpacity(max(0.0, (e - 0.35) / 0.65))
        paint_shapes(p, [s for s in b_sh if s.part not in used_b], 1.0, False)
        p.setOpacity(1.0)

    # ---------------------------------------------------------------- narration & captions
    def _caption_lines(self) -> list[tuple[float, float, str]]:
        out = []
        for st in self.lesson_steps:
            if not st.say.strip():
                continue
            sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", st.say.strip()) if s.strip()]
            words = [max(1, len(s.split())) for s in sentences]
            total = sum(words)
            t = st.t0
            for s, w in zip(sentences, words):
                d = st.speech * w / total
                out.append((t, t + d, s))
                t += d
        return out

    @property
    def has_transcript(self) -> bool:
        return any(st.say.strip() for st in self.lesson_steps)

    def transcript(self) -> list[tuple[float, float, str]]:
        return self._caption_lines()

    def caption_at(self, t: float):
        for a, b, text in self._caption_lines():
            if a - 0.1 <= t <= b + 0.25:
                return text, min(1.0, max(0.0, min((t - a + 0.1) / 0.15, (b + 0.25 - t) / 0.2)))
        return None

    def vtt(self, speed: float = 1.0) -> str:
        def ts(x):
            x = max(0.0, x / speed)
            return f"{int(x // 3600):02d}:{int(x % 3600 // 60):02d}:{x % 60:06.3f}"
        cues = [f"{ts(a)} --> {ts(b + 0.2)}\n{text}" for a, b, text in self.transcript()]
        return "WEBVTT\n\n" + "\n\n".join(cues) + "\n"

    def steps(self):
        """(time, label, page) of each step, for the player and the shared web page."""
        return [(st.t0, st.title or st.say[:40], 0) for st in self.lesson_steps]

    def step_at(self, t: float) -> int:
        return sum(1 for st in self.lesson_steps if st.t0 <= t)

    def audio_track(self) -> bytes | None:
        if not self.narrated:
            return None
        if self._track is None:
            from .. import audio
            self._track = audio.build_track([(st.t0, st.wav) for st in self.lesson_steps if st.wav], self.total)
        return self._track

    def _draw_caption(self, p: QPainter, t: float):
        cap = self.caption_at(t)
        if not cap:
            return
        text, alpha = cap
        f = ui_font()
        f.setPixelSize(max(14, self.width // 44))
        p.setFont(f)
        maxw = self.width * 0.8
        flags = int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap)
        br = p.fontMetrics().boundingRect(QRectF(0, 0, maxw, 400).toRect(), flags, text)
        box = QRectF((self.width - br.width()) / 2 - 14, self.height - 26 - br.height() - 10,
                     br.width() + 28, br.height() + 12)
        p.save()
        p.setOpacity(alpha)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 150))
        p.drawRoundedRect(box, 8, 8)
        p.setPen(QColor(G.TEXT))
        p.drawText(box, flags, text)
        p.restore()


# ====================================================================== painting helpers
def paint_shapes(p: QPainter, shapes: list[G.Shape], draw: float = 1.0, write: bool = False):
    if draw >= 1:
        for s in shapes:
            if s.fill is not None:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(s.fill)
                p.drawPath(s.path)
            if s.stroke is not None and s.width > 0:
                p.setPen(QPen(s.stroke, s.width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(s.path)
        return
    if draw <= 0:
        return
    p.setBrush(Qt.BrushStyle.NoBrush)
    if write:
        # handwriting: each glyph outline is traced in turn, then the letters fill in
        subs = []
        for s in shapes:
            for poly in G.polylines(s.path):
                subs.append((s, poly))
        n = len(subs)
        fill_a = min(max((draw - 0.45) / 0.55, 0.0), 1.0)
        for k, (s, poly) in enumerate(subs):
            local = _lagged(min(draw / 0.8, 1.0), k, n, 0.12)
            if local <= 0:
                continue
            c = s.fill or s.stroke
            if c is None:
                continue
            outline = QColor(c)
            outline.setAlphaF(c.alphaF() * (1 - fill_a * 0.7))
            p.setPen(QPen(outline, max(1.2, (s.width or 1.6)), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                          Qt.PenJoinStyle.RoundJoin))
            p.drawPolyline(G.partial(poly, local))
        if fill_a > 0:
            for s in shapes:
                c = s.fill or s.stroke
                if c is None:
                    continue
                f = QColor(c)
                f.setAlphaF(c.alphaF() * fill_a)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(f)
                p.drawPath(s.path)
        return
    # 'draws itself': trace every stroke along its length, then fade the fills in
    pieces = []
    for s in shapes:
        if s.stroke is not None and s.width > 0:
            for poly in G.polylines(s.path):
                pieces.append((s, poly, G.poly_length(poly)))
    total = sum(x[2] for x in pieces) or 1.0
    target = total * min(draw / 0.85, 1.0)
    acc = 0.0
    for s, poly, length in pieces:
        if acc >= target:
            break
        frac = min(1.0, (target - acc) / length) if length else 1.0
        p.setPen(QPen(s.stroke, s.width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPolyline(G.partial(poly, frac))
        acc += length
    fill_a = min(max((draw - 0.6) / 0.4, 0.0), 1.0)
    if fill_a > 0:
        for s in shapes:
            if s.fill is not None:
                f = QColor(s.fill)
                f.setAlphaF(s.fill.alphaF() * fill_a)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(f)
                p.drawPath(s.path)
    if not pieces:  # fill-only shapes (dots, text): fade in
        for s in shapes:
            if s.fill is not None:
                f = QColor(s.fill)
                f.setAlphaF(s.fill.alphaF() * draw)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(f)
                p.drawPath(s.path)


def morph(a: list[G.Shape], b: list[G.Shape], e: float) -> list[G.Shape]:
    """Shapes part way between a and b: outlines are resampled to the same number of points and
    blended, colours and widths too."""
    pa = [(s, poly) for s in a for poly in G.polylines(s.path)]
    pb = [(s, poly) for s in b for poly in G.polylines(s.path)]
    if not pa or not pb:
        return (a if e < 0.5 else b)
    n = max(len(pa), len(pb))

    def pad(lst):
        out = list(lst)
        while len(out) < n:
            s, poly = lst[len(out) % len(lst)]
            c = G.bounds([s]).center()
            out.append((s, [c] * 2))
        return out

    pa, pb = pad(pa), pad(pb)
    out = []
    for (sa, A), (sb, B) in zip(pa, pb):
        m = max(24, min(160, max(len(A), len(B)) * 2))
        ra, rb = G.resample(A, m), G.resample(B, m)
        pts = [QPointF(x.x() + (y.x() - x.x()) * e, x.y() + (y.y() - x.y()) * e) for x, y in zip(ra, rb)]
        closed = G.is_closed(A) and G.is_closed(B)
        path = G.poly_path([pts], [closed])

        def blend(c1, c2):
            if c1 is None and c2 is None:
                return None
            c1 = c1 if c1 is not None else QColor(c2.red(), c2.green(), c2.blue(), 0)
            c2 = c2 if c2 is not None else QColor(c1.red(), c1.green(), c1.blue(), 0)
            return G.mix(c1, c2, e)

        out.append(G.Shape(path, blend(sa.stroke, sb.stroke), sa.width + (sb.width - sa.width) * e,
                           blend(sa.fill, sb.fill), glyph=sa.glyph and sb.glyph))
    return out


def parse_json(text) -> dict:
    """Read a lesson from text, tolerating ```json fences and chatter around the JSON."""
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if m:
        text = m.group(1)
    else:
        a, b = text.find("{"), text.rfind("}")
        if a >= 0 and b > a:
            text = text[a:b + 1]
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise LessonError(f"The lesson isn't valid JSON (line {e.lineno}, column {e.colno}): {e.msg}") from None

