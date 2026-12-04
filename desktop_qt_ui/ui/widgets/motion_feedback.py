"""Motion feedback for existing Qt actions and readouts."""

from PyQt6.QtCore import QAbstractAnimation, QEvent, QObject, QPointF, QRectF, QTimer, Qt, QVariantAnimation
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QGraphicsOpacityEffect, QLabel, QWidget
from qfluentwidgets import FluentIcon, themeColor

from .motion_curves import motion_enabled, spring_curve


def copy_confirmation(button):
    feedback = getattr(button, "_copy_confirmation", None)
    if feedback is None:
        feedback = button._copy_confirmation = _CopyConfirmation(button)
    feedback.show()


class _CopyConfirmation(QObject):
    def __init__(self, button):
        super().__init__(button)
        self.button = button
        self.icon = button.icon()
        self.timer = QTimer(self, singleShot=True, interval=1200)
        self.timer.timeout.connect(lambda: button.setIcon(self.icon))
        self.opacity = QGraphicsOpacityEffect(button)
        button.setGraphicsEffect(self.opacity)
        self.opacity.setEnabled(False)
        self.animation = QVariantAnimation(self, duration=290)
        self.animation.setEasingCurve(spring_curve(420, 18, 290))
        self.animation.valueChanged.connect(lambda value: self.opacity.setOpacity(min(1, value)))
        self.animation.finished.connect(lambda: self.opacity.setEnabled(False))

    def show(self):
        self.button.setIcon(FluentIcon.ACCEPT.icon())
        self.timer.start()
        if motion_enabled(self.button):
            self.animation.stop()
            self.opacity.setEnabled(True)
            self.animation.setStartValue(.45)
            self.animation.setEndValue(1.0)
            self.animation.start()


class RollingStat(QLabel):
    """Roll changed digits while QLabel continues to expose the real count."""

    def __init__(self):
        super().__init__()
        self._previous = ""
        self._roll = QVariantAnimation(self, duration=420)
        self._roll.setEasingCurve(spring_curve(320, 24, 420))
        self._roll.valueChanged.connect(lambda _: self.update())

    def setText(self, value):
        previous = self.text()
        if previous == value:
            return
        self._roll.stop()
        super().setText(value)
        if previous.isdecimal() and value.isdecimal() and self.isVisible() and motion_enabled(self):
            self._previous = previous
            self._roll.setStartValue(0.0)
            self._roll.setEndValue(1.0)
            self._roll.start()

    def paintEvent(self, event):
        if self._roll.state() == QAbstractAnimation.State.Stopped:
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setPen(self.palette().windowText().color())
        rect = QRectF(self.contentsRect())
        painter.setClipRect(rect)
        font = painter.fontMetrics()
        value = self.text()
        previous = self._previous.rjust(len(value))[-len(value):]
        offset = int((1 - min(1.0, self._roll.currentValue())) * font.height())
        if int(value) < int(self._previous):
            offset = -offset
        x = rect.left()
        baseline = (rect.height() - font.height()) / 2 + font.ascent() + rect.top()
        for old, new in zip(previous, value):
            if old != new:
                direction = 1 if offset >= 0 else -1
                painter.drawText(QPointF(x, baseline + offset - direction * font.height()), old)
                painter.drawText(QPointF(x, baseline + offset), new)
            else:
                painter.drawText(QPointF(x, baseline), new)
            x += font.horizontalAdvance(new)


class ToolbarPlate(QWidget):
    """A floating plate that follows the current tool without handling input."""

    def __init__(self, parent, buttons):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._target = None
        self._slide = QVariantAnimation(self, duration=250)
        self._slide.setEasingCurve(spring_curve(380, 39, 250))
        self._slide.valueChanged.connect(lambda rect: self.setGeometry(rect.toRect()))
        self.hide()
        for button in buttons:
            button.installEventFilter(self)

    def eventFilter(self, button, event):
        if event.type() in (QEvent.Type.Enter, QEvent.Type.FocusIn) and button.isEnabled():
            start = QRectF(self.geometry())
            end = QRectF(button.geometry()).adjusted(2, 2, -2, -2)
            animate = self.isVisible() and motion_enabled(self)
            self._target = button
            self._slide.stop()
            self.setGeometry((start if animate else end).toRect())
            self.show()
            self.raise_()
            if animate:
                self._slide.setStartValue(start)
                self._slide.setEndValue(end)
                self._slide.start()
        elif event.type() in (QEvent.Type.Leave, QEvent.Type.FocusOut):
            QTimer.singleShot(0, self._hide_if_inactive)
        return False

    def _hide_if_inactive(self):
        if self._target is not None and not (self._target.underMouse() or self._target.hasFocus()):
            self.hide()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        tone = themeColor()
        tone.setAlpha(45)
        painter.setBrush(tone)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(QRectF(self.rect()), 7, 7)


class FileDropCue(QWidget):
    """Preview-inspired local drop cue. The file view remains the drop target."""

    def __init__(self, view):
        super().__init__(view.viewport())
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._received = False
        self._reveal = QVariantAnimation(self, duration=320)
        self._reveal.setEasingCurve(spring_curve(260, 24, 320))
        self._reveal.valueChanged.connect(lambda _: self.update())
        self._confirm = QVariantAnimation(self, duration=220)
        self._confirm.valueChanged.connect(lambda _: self.update())
        self._hide_timer = QTimer(self, singleShot=True, interval=520)
        self._hide_timer.timeout.connect(self.hide)
        self.hide()
        self.parentWidget().installEventFilter(self)

    def eventFilter(self, viewport, event):
        kind = event.type()
        if kind == QEvent.Type.DragEnter:
            if any(url.isLocalFile() for url in event.mimeData().urls()):
                self._present(False)
        elif kind in (QEvent.Type.DragLeave, QEvent.Type.Hide):
            self._hide_timer.stop()
            self.hide()
        elif kind == QEvent.Type.Drop and self.isVisible():
            if any(url.isLocalFile() for url in event.mimeData().urls()):
                self._present(True)
                self._hide_timer.start()
            else:
                self.hide()
        elif kind == QEvent.Type.Resize:
            self.setGeometry(viewport.rect())
        return False

    def _present(self, received):
        self._received = received
        self._hide_timer.stop()
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self._confirm.stop()
        if received and motion_enabled(self):
            self._confirm.setStartValue(0.0)
            self._confirm.setEndValue(1.0)
            self._confirm.start()
        elif not received and motion_enabled(self):
            self._reveal.stop()
            self._reveal.setStartValue(0.0)
            self._reveal.setEndValue(1.0)
            self._reveal.start()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        progress = 1.0 if self._reveal.state() == QAbstractAnimation.State.Stopped else self._reveal.currentValue()
        painter.setOpacity(max(0, min(1, progress)))
        tone = themeColor()
        fill = QColor(tone)
        fill.setAlpha(26)
        frame = QRectF(self.rect()).adjusted(4, 4, -4, -4)
        painter.setPen(QPen(tone, 1.5, Qt.PenStyle.DashLine))
        painter.setBrush(fill)
        painter.drawRoundedRect(frame, 12, 12)
        center = frame.center()
        tone.setAlpha(225)
        if self._confirm.state() == QAbstractAnimation.State.Running:
            # Acknowledge the drop gesture without showing a fabricated
            # percentage for background file scanning.
            painter.setPen(QPen(tone, 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            ring = QRectF(center.x() - 19, center.y() - 19, 38, 38)
            painter.drawArc(ring, 90 * 16, -round(self._confirm.currentValue() * 360 * 16))
            return
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(tone)
        radius = 20 * (.82 + .18 * progress)
        painter.drawEllipse(center, radius, radius)
        path = QPainterPath()
        x, y = center.x(), center.y()
        if self._received:
            path.moveTo(x - 7, y)
            path.lineTo(x - 2, y + 5)
            path.lineTo(x + 7, y - 5)
        else:
            path.moveTo(x - 6, y - 1)
            path.lineTo(x, y - 7)
            path.lineTo(x + 6, y - 1)
            path.moveTo(x, y - 7)
            path.lineTo(x, y + 7)
        painter.setPen(QPen(QColor("white"), 2, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawPath(path)
