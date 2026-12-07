from __future__ import annotations

from time import monotonic
from weakref import WeakKeyDictionary

from PyQt6 import sip
from PyQt6.QtCore import QObject, QVariantAnimation
from PyQt6.QtWidgets import QGraphicsEffect, QWidget
from qfluentwidgets import ToolTip, ToolTipFilter, ToolTipPosition

from .motion_curves import motion_enabled, spring_curve


_recent_hints = WeakKeyDictionary()


class _HintSurface(QGraphicsEffect):
    progress = 1.0
    start_width = .62

    def draw(self, painter):
        pixmap, offset = self.sourcePixmap()
        rect = self.sourceBoundingRect()
        painter.save()
        painter.translate(rect.center().x(), rect.bottom())
        painter.scale(self.start_width + (1 - self.start_width) * self.progress, .75 + .25 * self.progress)
        painter.translate(-rect.center().x(), -rect.bottom())
        painter.setOpacity(min(1.0, .45 + .55 * self.progress))
        painter.drawPixmap(offset, pixmap)
        painter.restore()


class _MorphHint(ToolTip):
    def __init__(self, text, window):
        super().__init__(text, window)
        self._surface = _HintSurface(self.container)
        self.container.setGraphicsEffect(self._surface)
        self.previous_hint = None
        self._from = self._to = None
        self._reveal = QVariantAnimation(self, duration=210)
        self._reveal.setEasingCurve(spring_curve(380, 29, 210))
        self._reveal.valueChanged.connect(self._scale_hint)
        self._reveal.finished.connect(lambda: self._surface.setEnabled(False))

    def _scale_hint(self, progress):
        self._surface.progress = max(0, min(1, progress))
        self._surface.update()
        if self._from is not None:
            self.move(self._from + (self._to - self._from) * self._surface.progress)

    def showEvent(self, event):
        QWidget.showEvent(self, event)
        self.timer.stop()
        if self.duration() > 0:
            self.timer.start(self.duration() + self._reveal.duration())
        if motion_enabled(self):
            self._reveal.stop()
            self._from = None
            self._to = self.pos()
            self._surface.start_width = .62
            previous = self.previous_hint
            if previous is not None and (previous.center() - self.geometry().center()).manhattanLength() <= 175:
                self._from = previous.center() - (self.geometry().center() - self._to)
                self._surface.start_width = max(.62, min(1.35, previous.width() / max(1, self.width())))
            self.previous_hint = None
            self._surface.setEnabled(True)
            self._reveal.setStartValue(0.0)
            self._reveal.setEndValue(1.0)
            self._scale_hint(0.0)
            self._reveal.start()

    def hideEvent(self, event):
        self._reveal.stop()
        self._surface.setEnabled(False)
        super().hideEvent(event)


class _HoverHintFilter(ToolTipFilter):
    def _createToolTip(self):
        widget = self.parent()
        return _MorphHint(widget.toolTip(), widget.window())

    def showToolTip(self):
        if self.isEnter and self._tooltip is not None:
            timestamp, rect = _recent_hints.get(self.parent().window(), (0, None))
            self._tooltip.previous_hint = rect if monotonic() - timestamp < .85 else None
        super().showToolTip()

    def hideToolTip(self):
        tip = self._tooltip
        widget = self.parent()
        if (
            tip is not None and not sip.isdeleted(tip) and tip.isVisible()
            and widget is not None and not sip.isdeleted(widget)
        ):
            _recent_hints[widget.window()] = (monotonic(), tip.geometry())
        super().hideToolTip()


class _HoverHintController(QObject):
    def __init__(self, widget: QWidget, text: str, delay_ms: int = 450):
        super().__init__(widget)
        self._widget = widget
        self._filter = _HoverHintFilter(
            widget,
            showDelay=delay_ms,
            position=ToolTipPosition.BOTTOM,
        )
        widget.setToolTip(str(text or ""))
        widget.installEventFilter(self._filter)
        widget.destroyed.connect(self._cleanup)

    def _cleanup(self, *_args):
        self._hide_hint()
        self._widget = None

    def _hide_hint(self):
        if self._filter is not None:
            self._filter.hideToolTip()

    def set_text(self, text: str, delay_ms: int | None = None):
        if delay_ms is not None and delay_ms > 0:
            self._filter.setToolTipDelay(delay_ms)

        if self._widget is not None:
            self._widget.setToolTip(str(text or ""))

        self._hide_hint()


def set_hover_hint(widget: QWidget, text: str, delay_ms: int = 450):
    controller = getattr(widget, "_hover_hint_controller", None)
    if isinstance(controller, _HoverHintController):
        controller.set_text(text, delay_ms=delay_ms)
        return controller

    controller = _HoverHintController(widget, text, delay_ms=delay_ms)
    setattr(widget, "_hover_hint_controller", controller)
    return controller


def install_hover_hint(widget: QWidget, text: str, delay_ms: int = 450):
    return set_hover_hint(widget, text, delay_ms=delay_ms)
