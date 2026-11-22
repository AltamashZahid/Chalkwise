"""A small, exact 2D physics engine for lesson animations.

Balls (circles) have a position, a velocity vector and a mass. They move in straight lines, or in
parabolas under gravity, and bounce off each other and off optional walls. Instead of stepping
frame by frame, the engine solves for the exact time of the next contact, so a lesson can freeze
at the precise moment two balls touch.

Units are scene units (1 unit = 1 metre by convention) and seconds.
"""
from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass, field

import numpy as np

EPS = 1e-9


@dataclass
class Body:
    name: str
    pos: np.ndarray
    vel: np.ndarray
    mass: float = 1.0
    radius: float = 0.5
    fixed: bool = False

    def copy(self) -> "Body":
        return Body(self.name, self.pos.copy(), self.vel.copy(), self.mass, self.radius, self.fixed)


@dataclass
class Contact:
    a: str
    b: str | None          # None for a wall
    time: float
    point: np.ndarray
    normal: np.ndarray     # unit vector from a towards b (or out of the wall)

    @property
    def tangent(self) -> np.ndarray:
        return np.array([-self.normal[1], self.normal[0]])


@dataclass
class Trajectory:
    """Piecewise-exact motion: keyframes at every collision, gravity integrated analytically."""
    gravity: np.ndarray
    times: list[float] = field(default_factory=list)
    frames: list[list[Body]] = field(default_factory=list)
    contacts: list[Contact] = field(default_factory=list)
    duration: float = 0.0

    def at(self, t: float) -> list[Body]:
        t = min(max(t, 0.0), self.duration)
        i = max(0, bisect_right(self.times, t) - 1)
        dt = t - self.times[i]
        out = []
        for b in self.frames[i]:
            b = b.copy()
            if not b.fixed:
                b.pos = b.pos + b.vel * dt + 0.5 * self.gravity * dt * dt
                b.vel = b.vel + self.gravity * dt
            out.append(b)
        return out

    def path(self, name: str, t0: float, t1: float, step: float = 1 / 30) -> list[np.ndarray]:
        pts = []
        t = t0
        while t < t1:
            pts.append(next(b.pos for b in self.at(t) if b.name == name))
            t += step
        pts.append(next(b.pos for b in self.at(t1) if b.name == name))
        return pts


def _solve(a: float, b: float, c: float) -> list[float]:
    """Real roots of a*t^2 + b*t + c = 0, ascending."""
    if abs(a) < 1e-12:
        return [-c / b] if abs(b) > 1e-12 else []
    d = b * b - 4 * a * c
    if d < 0:
        return []
    s = math.sqrt(d)
    r = sorted(((-b - s) / (2 * a), (-b + s) / (2 * a)))
    return r


class World:
    def __init__(self, bodies: list[Body], gravity=(0.0, 0.0), walls=None, restitution: float = 1.0):
        self.bodies = [b.copy() for b in bodies]
        self.g = np.array(gravity, dtype=float)
        self.walls = walls  # (xmin, xmax, ymin, ymax) or None
        self.e = restitution

    # ---------------------------------------------------------------- events
    def _pair_time(self, a: Body, b: Body) -> float | None:
        if a.fixed and b.fixed:
            return None
        p = b.pos - a.pos
        v = b.vel - a.vel           # equal gravity cancels out in relative motion,
        ga = np.zeros(2) if a.fixed else self.g
        gb = np.zeros(2) if b.fixed else self.g
        dg = gb - ga                # unless one of them is fixed
        r = a.radius + b.radius
        if np.dot(dg, dg) > 1e-12:
            # quartic in general; sample + bisect (rare case: ball hitting a fixed ball under gravity)
            return self._numeric_pair(a, b, dg, r)
        roots = _solve(float(np.dot(v, v)), 2 * float(np.dot(p, v)), float(np.dot(p, p)) - r * r)
        for t in roots:
            if t > EPS and float(np.dot(p + v * t, v)) < 0:  # touching and approaching
                return t
        return None

    def _numeric_pair(self, a, b, dg, r, horizon=30.0):
        p0, v = b.pos - a.pos, b.vel - a.vel

        def gap(t):
            p = p0 + v * t + 0.5 * dg * t * t
            return float(np.hypot(*p)) - r

        t, step = 0.0, 1 / 240
        prev = gap(EPS)
        while t < horizon:
            t2 = t + step
            g2 = gap(t2)
            if prev > 0 >= g2:
                lo, hi = t, t2
                for _ in range(50):
                    mid = (lo + hi) / 2
                    lo, hi = (mid, hi) if gap(mid) > 0 else (lo, mid)
                return hi
            t, prev = t2, g2
        return None

    def _wall_time(self, b: Body) -> tuple[float, np.ndarray] | None:
        if b.fixed or not self.walls:
            return None
        xmin, xmax, ymin, ymax = self.walls
        best = None
        for axis, lo, hi in ((0, xmin, xmax), (1, ymin, ymax)):
            for limit, sign in ((lo + b.radius, -1), (hi - b.radius, 1)):
                # pos + vel t + g t^2 / 2 = limit, while moving towards the wall
                for t in _solve(0.5 * self.g[axis], b.vel[axis], b.pos[axis] - limit):
                    if t > EPS:
                        vel = b.vel[axis] + self.g[axis] * t
                        if vel * sign > 0 and (best is None or t < best[0]):
                            n = np.zeros(2)
                            n[axis] = sign
                            best = (t, n)
                        break
        return best

    def _advance(self, dt: float):
        for b in self.bodies:
            if not b.fixed:
                b.pos = b.pos + b.vel * dt + 0.5 * self.g * dt * dt
                b.vel = b.vel + self.g * dt

    def _resolve(self, a: Body, b: Body):
        n = b.pos - a.pos
        d = float(np.hypot(*n))
        if d < 1e-12:
            return
        n = n / d
        vn = float(np.dot(b.vel - a.vel, n))
        if vn >= 0:
            return
        ia = 0.0 if a.fixed else 1 / a.mass
        ib = 0.0 if b.fixed else 1 / b.mass
        if ia + ib == 0:
            return
        j = -(1 + self.e) * vn / (ia + ib)
        a.vel = a.vel - j * ia * n
        b.vel = b.vel + j * ib * n

    def _resolve_touching(self):
        """Bounce pairs that start out touching and approaching (e.g. after 'until contact')."""
        for i, a in enumerate(self.bodies):
            for b in self.bodies[i + 1:]:
                d = float(np.hypot(*(b.pos - a.pos)))
                if d <= a.radius + b.radius + 1e-6:
                    self._resolve(a, b)

    # ---------------------------------------------------------------- run
    def run(self, until="contact", max_time: float = 20.0) -> Trajectory:
        """Simulate. `until` is "contact" (stop the moment two balls touch, before they bounce),
        "wall" (stop at the first wall bounce), or a number of seconds."""
        self._resolve_touching()
        traj = Trajectory(self.g.copy())
        t = 0.0
        stop_at = float(until) if isinstance(until, (int, float)) else max_time
        traj.times.append(0.0)
        traj.frames.append([b.copy() for b in self.bodies])
        for _ in range(10000):
            best, kind, who = None, None, None
            for i, a in enumerate(self.bodies):
                for b in self.bodies[i + 1:]:
                    tt = self._pair_time(a, b)
                    if tt is not None and (best is None or tt < best):
                        best, kind, who = tt, "pair", (a, b)
                w = self._wall_time(a)
                if w is not None and (best is None or w[0] < best):
                    best, kind, who = w[0], "wall", (a, w[1])
            if best is None or t + best >= stop_at:
                self._advance(stop_at - t)
                t = stop_at
                break
            self._advance(best)
            t += best
            if kind == "pair":
                a, b = who
                n = (b.pos - a.pos) / float(np.hypot(*(b.pos - a.pos)))
                c = Contact(a.name, b.name, t, a.pos + n * a.radius, n)
                traj.contacts.append(c)
                if until == "contact":
                    break
                self._resolve(a, b)
            else:
                a, n = who
                traj.contacts.append(Contact(a.name, None, t, a.pos + n * a.radius, -n))
                if until == "wall":
                    break
                axis = 0 if n[0] else 1
                a.vel[axis] = -self.e * a.vel[axis]
            traj.times.append(t)
            traj.frames.append([b.copy() for b in self.bodies])
        traj.duration = t
        # final keyframe so .at(duration) is exact
        traj.times.append(t)
        traj.frames.append([b.copy() for b in self.bodies])
        return traj
