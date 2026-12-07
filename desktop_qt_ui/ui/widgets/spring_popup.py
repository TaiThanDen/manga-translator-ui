"""Shared spring motion for Fluent dropdown surfaces."""

from PyQt6 import sip
from PyQt6.QtCore import QEasingCurve, QEvent, QVariantAnimation
from PyQt6.QtWidgets import QGraphicsOpacityEffect, QHBoxLayout, QStyle, QWidget


class SpringPopupMotion(QVariantAnimation):
    """Animate the contents inside a stationary popup window."""

    def __init__(self, popup, content):
        super().__init__(popup)
        self.popup = popup
        # Keep the opacity effect on a wrapper so the Fluent list can keep its shadow.
        self.content = QWidget(popup)
        replaced = popup.layout().replaceWidget(content, self.content)
        del replaced
        layout = QHBoxLayout(self.content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(content)
        self.margins = popup.layout().contentsMargins()
        self.direction = 1
        self.closing = False
        self.spring = QEasingCurve(QEasingCurve.Type.OutBack)
        self.spring.setOvershoot(2.7)
        self.fade = QEasingCurve(QEasingCurve.Type.OutCubic)
        self.shadow = popup.view.graphicsEffect()
        self.opacity = QGraphicsOpacityEffect(self.content)
        self.content.setGraphicsEffect(self.opacity)
        self.opacity.setEnabled(False)
        self.valueChanged.connect(self._apply_frame)
        self.finished.connect(self._finish)
        popup.installEventFilter(self)

    def enabled(self):
        return self.popup.style().styleHint(QStyle.StyleHint.SH_Widget_Animation_Duration) > 0

    def _play(self, start, end, duration):
        self.stop()
        # Qt cannot reliably paint nested graphics effects during the fade.
        if self.shadow is not None:
            self.shadow.setEnabled(False)
        self.opacity.setEnabled(True)
        self.setDuration(duration)
        self.setStartValue(start)
        self.setEndValue(end)
        self.setCurrentTime(0)
        self._apply_frame(start)
        self.start()

    def enter(self, upward):
        self.popup.layout().activate()
        self.direction = 1 if upward else -1
        self.closing = False
        if self.enabled():
            self._play(0.0, 1.0, 250)

    def dismiss(self):
        if self.closing:
            return
        self.closing = True
        if not self.enabled():
            self.popup.close()
            return
        progress = self.currentValue()
        if progress is None or not self.opacity.isEnabled():
            progress = 1.0
        self._play(progress, 0.0, 100)

    def _apply_frame(self, progress):
        easing = self.spring.valueForProgress(progress)
        offset = round((1.0 - easing) * 6 * self.direction)
        self._set_offset(offset)
        self.opacity.setOpacity(self.fade.valueForProgress(progress))

    def _finish(self):
        if self.closing:
            self.popup.close()
        else:
            self.settle()

    def settle(self):
        self.stop()
        self.closing = False
        self.opacity.setEnabled(False)
        if self.shadow is not None:
            self.shadow.setEnabled(True)
        self._set_offset(0)

    def _set_offset(self, offset):
        margins = self.margins
        layout = self.popup.layout()
        layout.setContentsMargins(
            margins.left(), margins.top() + offset, margins.right(), margins.bottom() - offset,
        )
        layout.activate()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Hide and not sip.isdeleted(self.popup):
            self.settle()
        return False
