"""A tiny, safe expression language for lesson scripts.

Lesson files can come from an LLM, so expressions are parsed with `ast` and only maths is
allowed: numbers, names, + - * / **, comparisons, `a if c else b`, [x, y] vectors, attribute
access (no underscores) and calls to the functions listed in FUNCS. Vectors are numpy arrays,
so "A.pos + 2*UP" or "proj(A.v, contact.n)" just work.
"""
from __future__ import annotations

import ast
import math
from functools import lru_cache
from types import SimpleNamespace

import numpy as np


class ExprError(Exception):
    pass


def vec(x, y=None) -> np.ndarray:
    if y is None:
        x, y = x
    return np.array([float(x), float(y)])


def _norm(v):
    return float(np.hypot(*v))


def _unit(v):
    n = _norm(v)
    return np.array(v, dtype=float) / n if n > 1e-12 else np.zeros(2)


def _rot(v, deg):
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return np.array([c * v[0] - s * v[1], s * v[0] + c * v[1]])


def _angle(v):
    """Direction of a vector in degrees (0 = right, 90 = up)."""
    return math.degrees(math.atan2(v[1], v[0]))


def _angle_between(a, b):
    na, nb = _norm(a), _norm(b)
    if na < 1e-12 or nb < 1e-12:
        return 0.0
    return math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(a, b)) / (na * nb)))))


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


def _lerp(a, b, t):
    return a + (b - a) * t


FUNCS = {
    "vec": vec, "dot": lambda a, b: float(np.dot(a, b)), "norm": _norm, "length": _norm, "unit": _unit,
    "proj": lambda v, d: float(np.dot(v, _unit(d))) * _unit(d),          # component of v along d
    "perp": lambda v: np.array([-v[1], v[0]]),                            # v turned 90° left
    "rot": _rot, "dir": lambda deg: _rot(np.array([1.0, 0.0]), deg),     # unit vector at an angle
    "angle": _angle, "angle_between": _angle_between,
    "sin": math.sin, "cos": math.cos, "tan": math.tan, "asin": math.asin, "acos": math.acos,
    "atan": math.atan, "atan2": math.atan2, "sqrt": math.sqrt, "exp": math.exp, "log": math.log,
    "abs": abs, "min": min, "max": max, "round": round, "floor": math.floor, "ceil": math.ceil,
    "sind": lambda d: math.sin(math.radians(d)), "cosd": lambda d: math.cos(math.radians(d)),
    "tand": lambda d: math.tan(math.radians(d)),
    "rad": math.radians, "deg": math.degrees, "clamp": _clamp, "lerp": _lerp,
}

CONSTS = {
    "pi": math.pi, "PI": math.pi, "TAU": math.tau, "e": math.e,
    "ORIGIN": vec(0, 0), "UP": vec(0, 1), "DOWN": vec(0, -1), "LEFT": vec(-1, 0), "RIGHT": vec(1, 0),
    "UL": vec(-1, 1), "UR": vec(1, 1), "DL": vec(-1, -1), "DR": vec(1, -1),
    "True": True, "False": False,
}

_ALLOWED = (
    ast.Expression, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp, ast.Call, ast.Name,
    ast.Load, ast.Attribute, ast.Constant, ast.List, ast.Tuple, ast.Subscript, ast.Slice,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow, ast.USub, ast.UAdd, ast.Not,
    ast.And, ast.Or, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE,
)

METHODS = {"c2p", "p2c", "at"}   # methods objects in the namespace may expose


@lru_cache(maxsize=4096)
def _compile(src: str):
    try:
        tree = ast.parse(src.strip(), mode="eval")
    except SyntaxError as e:
        raise ExprError(f"can't read expression {src!r}: {e.msg}") from None
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED):
            raise ExprError(f"{type(node).__name__} is not allowed in {src!r}")
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise ExprError(f"private names are not allowed in {src!r}")
        if isinstance(node, ast.Name) and node.id.startswith("_"):
            raise ExprError(f"private names are not allowed in {src!r}")
        if isinstance(node, ast.Call):
            f = node.func
            ok = (isinstance(f, ast.Name) and f.id in FUNCS) or (isinstance(f, ast.Attribute) and f.attr in METHODS)
            if not ok or node.keywords:
                raise ExprError(f"unknown function in {src!r}")
        if isinstance(node, ast.Constant) and isinstance(node.value, (bytes, str)) and len(node.value) > 64:
            raise ExprError(f"string too long in {src!r}")
    # [a, b] literals become numpy vectors so vector maths works
    tree = _ListToVec().visit(tree)
    ast.fix_missing_locations(tree)
    return compile(tree, "<lesson>", "eval")


class _ListToVec(ast.NodeTransformer):
    def visit_List(self, node):
        self.generic_visit(node)
        return ast.Call(func=ast.Name(id="__vec", ctx=ast.Load()), args=[ast.List(elts=node.elts, ctx=ast.Load())],
                        keywords=[])


def _asvec(items):
    try:
        return np.array([float(x) for x in items])
    except (TypeError, ValueError):
        return list(items)


def evaluate(src, ns: dict):
    """Evaluate an expression string (or pass through a number / list of numbers-or-expressions)."""
    if isinstance(src, bool):
        return src
    if isinstance(src, (int, float)):
        return float(src)
    if isinstance(src, (list, tuple)):
        return _asvec([evaluate(x, ns) for x in src])
    if not isinstance(src, str):
        raise ExprError(f"expected a number or expression, got {src!r}")
    code = _compile(src)
    env = {"__builtins__": {}, "__vec": _asvec}
    env.update(CONSTS)
    env.update(FUNCS)
    env.update(ns)
    try:
        return eval(code, env)  # noqa: S307 - the AST was whitelisted above
    except ExprError:
        raise
    except NameError as e:
        raise ExprError(f"{e} in {src!r}") from None
    except Exception as e:
        raise ExprError(f"{type(e).__name__}: {e} in {src!r}") from None


def check(src: str) -> None:
    """Raise ExprError if the expression is not allowed (used to validate scripts up front)."""
    _compile(src)


def ns(**kw) -> SimpleNamespace:
    return SimpleNamespace(**kw)
