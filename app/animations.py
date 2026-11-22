"""Small animation helpers built on Qt's animation framework.

Everything goes through `Anim.enabled`, so View → Animations can switch all
motion off at once (the end state is then applied immediately).
"""
from __future__ import annotations

from PySide6.QtCore import (
    QAbstractAnimation, QEasingCurve, QParallelAnimationGroup, QPoint, QPropertyAnimation,
    QVariantAnimation,
)
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

Ease = QEasingCurve.Type


class Anim:
    enabled = True


def tween(parent, start, end, ms: int, on_value, easing=Ease.OutCubic, on_done=None):
    """Fire-and-forget animation of a number/point from start to end."""
    if not Anim.enabled or ms <= 0:
        on_value(end)
        if on_done:
            on_done()
        return None
    a = QVariantAnimation(parent)
    a.setStartValue(start)
    a.setEndValue(end)
    a.setDuration(ms)
    a.setEasingCurve(easing)
    a.valueChanged.connect(on_value)
    if on_done:
        a.finished.connect(on_done)
    a.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)
    return a


def _stop_running(widget: QWidget) -> None:
    old = getattr(widget, "_anim_group", None)
    widget._anim_group = None
    if old is not None:
        try:
            old.stop()
        except RuntimeError:  # already finished and deleted by Qt
            pass


def _opacity_effect(widget: QWidget) -> QGraphicsOpacityEffect:
    eff = widget.graphicsEffect()
    if not isinstance(eff, QGraphicsOpacityEffect):
        eff = QGraphicsOpacityEffect(widget)
        widget.setGraphicsEffect(eff)
    return eff


def fade_in(widget: QWidget, ms: int = 180, dy: int = 10) -> None:
    """Show a child widget: fade in while sliding `dy` px up into its current position."""
    _stop_running(widget)
    eff = _opacity_effect(widget)
    widget.show()
    widget.raise_()
    if not Anim.enabled:
        eff.setOpacity(1.0)
        return
    end = widget.pos()
    group = QParallelAnimationGroup(widget)
    fade = QPropertyAnimation(eff, b"opacity")
    fade.setStartValue(0.0)
    fade.setEndValue(1.0)
    fade.setDuration(ms)
    slide = QPropertyAnimation(widget, b"pos")
    slide.setStartValue(end + QPoint(0, dy))
    slide.setEndValue(end)
    slide.setDuration(ms + 60)
    slide.setEasingCurve(Ease.OutBack)
    group.addAnimation(fade)
    group.addAnimation(slide)
    widget._anim_group = group
    group.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)


def fade_out(widget: QWidget, ms: int = 140) -> None:
    """Fade a child widget out, then hide it."""
    if not widget.isVisible():
        return
    _stop_running(widget)
    if not Anim.enabled:
        widget.hide()
        return
    eff = _opacity_effect(widget)
    a = QPropertyAnimation(eff, b"opacity", widget)
    a.setStartValue(eff.opacity())
    a.setEndValue(0.0)
    a.setDuration(ms)
    a.finished.connect(widget.hide)
    widget._anim_group = a
    a.start(QAbstractAnimation.DeletionPolicy.DeleteWhenStopped)
