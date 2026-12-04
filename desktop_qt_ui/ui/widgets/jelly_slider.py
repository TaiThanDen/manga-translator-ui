"""Qt rendering of DesignBookmark's public Jelly Slider motion."""

from math import ceil

from PyQt6 import sip
from PyQt6.QtCore import QElapsedTimer, QEvent, QObject, QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QWidget
from qfluentwidgets import isDarkTheme, themeColor

from .motion_curves import motion_enabled

# https://designbookmark.com/motion/jelly-slider
_FOLLOW, _BUBBLE, _RELEASE, _GLIDE = (900, 50), (420, 22), (300, 14), (420, 34)


def _clamp(value, lower, upper):
    return min(upper, max(lower, value))


def rubber_position(pointer, start, end, resistance=6):
    """DesignBookmark's rubber resistance, scaled to Qt's tighter margins."""
    edge = _clamp(pointer, start, end)
    overshoot = pointer - edge
    return edge + overshoot * .55 / (1 + abs(overshoot) * .55 / resistance)


def _ink(color):
    # White on dark accent colors, charcoal on light ones.
    def linear(x):
        return x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4
    luminance = sum(weight * linear(channel) for weight, channel in zip(
        (.2126, .7152, .0722), (color.redF(), color.greenF(), color.blueF()),
    ))
    return QColor("#101318" if luminance >= .179 else "#ffffff")


def rail_color():
    return QColor("#525963" if isDarkTheme() else "#c6ced9")


class _Spring:
    def __init__(self, value):
        self.reset(value)

    def reset(self, value):
        self.x = self.target = value
        self.velocity = 0.0

    def step(self, dt, spring):
        stiffness, damping = spring
        # The same semi-implicit integration order as the public export.
        self.velocity += (-stiffness * (self.x - self.target) - damping * self.velocity) * dt
        self.x += self.velocity * dt
        if abs(self.x - self.target) < .03 and abs(self.velocity) < .5:
            self.reset(self.target)


class _ValueDrop(QWidget):
    def __init__(self, window):
        super().__init__(window)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()

    def present(self, anchor, accent, text, lift, offset, radius):
        host = self.parentWidget()
        metrics = self.fontMetrics()
        width = max(30, metrics.horizontalAdvance(text) + 14)
        height = max(25, metrics.height() + 6)
        full_width = ceil(width + 26 + abs(offset) * 2)
        full_height = ceil(height + 42 + radius)
        x = round(_clamp(anchor.x() - full_width / 2, 0, max(0, host.width() - full_width)))
        space_above = anchor.y() >= height + radius + 11
        y = round(max(0, anchor.y() - full_height + radius + 2) if space_above else anchor.y() - radius)
        self.setGeometry(x, y, full_width, full_height)
        self.anchor = anchor - QPointF(x, y)
        self.accent, self.text, self.lift, self.radius = accent, text, lift, radius
        sign = -1 if space_above else 1
        progress = _clamp(lift, 0.0, 1.0)
        self.drop_center = QPointF(
            _clamp(self.anchor.x() + offset * progress, width / 2 + 1, full_width - width / 2 - 1),
            _clamp(self.anchor.y() + sign * (radius + height / 2 + 8) * progress,
                   height / 2 + 1, full_height - height / 2 - 1),
        )
        self.drop_size = width * (.48 + .52 * progress), height * (.48 + .52 * progress)
        self.tilt = _clamp(offset * .9, -28, 28) * progress
        if not self.isVisible():
            self.show()
            self.raise_()
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.accent)
        p.setOpacity(_clamp(self.lift * 2.4, 0, 1))
        w, h = self.drop_size
        dx, dy = self.drop_center.x(), self.drop_center.y()
        ax, ay = self.anchor.x(), self.anchor.y()
        # A quadratic neck connects the shapes before the drop peels away.
        if .04 < self.lift < .88:
            neck = min(self.radius * .65, w * .25) * (1 - self.lift * .7)
            mid = (ay + dy) / 2
            path = QPainterPath(QPointF(ax - neck, ay))
            path.quadTo(ax, mid, dx - neck, dy)
            path.lineTo(dx + neck, dy)
            path.quadTo(ax, mid, ax + neck, ay)
            path.closeSubpath()
            p.drawPath(path)
        bounds = QRectF(dx - w / 2, dy - h / 2, w, h)
        p.translate(dx, dy)
        p.rotate(self.tilt)
        p.translate(-dx, -dy)
        p.drawRoundedRect(bounds, h / 2, h / 2)
        p.setOpacity(_clamp((self.lift - .48) / .45, 0, 1))
        p.setPen(_ink(self.accent))
        font = p.font()
        font.setBold(True)
        p.setFont(font)
        p.drawText(bounds, Qt.AlignmentFlag.AlignCenter, self.text)


class JellyMotion(QObject):
    def __init__(self, owner):
        super().__init__(owner)
        self._owner = owner
        self.thumb = _Spring(0.0)
        self._drop = _Spring(0.0)
        self._lift = _Spring(0.0)
        self._scale = _Spring(1.0)
        self._feedback = None
        self._dragging = False
        self._release = False
        self._last_rect = None
        self._clock = QElapsedTimer()
        self._timer = QTimer(self, interval=16)
        self._timer.timeout.connect(self._advance)
        owner.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Hide:
            self._timer.stop()
            self._last_rect = None
            self._lift.reset(0)
            self._scale.reset(1)
            self.hide_value()
        return False

    def position(self, track, target, lifted, dragging=False, preview=None, hovered=False):
        selected = target if preview is None else preview
        animated = motion_enabled(self._owner)
        reset = self._last_rect != track or not animated
        self._last_rect = QRectF(track)
        if reset:
            self.thumb.reset(target)
            self._drop.reset(selected)
        if not animated:
            self._lift.reset(float(lifted))
        self._release = not dragging and (self._dragging or self._release)
        self._dragging = dragging
        self.thumb.target, self._drop.target = target, selected
        self._lift.target = float(lifted)
        self._scale.target = 1.16 if dragging else 1.08 if hovered else 1.0
        if animated and not self._timer.isActive():
            if any(s.x != s.target or s.velocity for s in (self.thumb, self._drop, self._lift, self._scale)):
                self._clock.start()
                self._timer.start()
        return _clamp(self.thumb.x, min(track.left(), target), max(track.right(), target))

    def _advance(self):
        dt = min(self._clock.restart() / 1000, 1 / 30) / 4
        for _ in range(4):
            self.thumb.step(dt, _FOLLOW if self._dragging else _RELEASE if self._release else _GLIDE)
            self._drop.step(dt, (260, 18))
            self._lift.step(dt, _BUBBLE)
            self._scale.step(dt, (520, 16))
        if all(s.x == s.target and not s.velocity for s in (self.thumb, self._drop, self._lift, self._scale)):
            self._timer.stop()
            self._release = False
        self._owner.update()

    def draw(self, painter, center, text, radius=10, accent=None, vertical=False):
        accent = QColor(themeColor() if accent is None else accent)
        stretch = 1 + min(abs(self.thumb.velocity) / 2400, .4)
        scale = self._scale.x
        rx, ry = radius * stretch * scale, radius * scale / stretch
        if vertical:
            rx, ry = ry, rx
        painter.setPen(QPen(_ink(accent), 1) if not self._owner.isEnabled() else Qt.PenStyle.NoPen)
        if not self._owner.isEnabled():
            accent.setAlpha(120)
        painter.setBrush(accent)
        painter.drawEllipse(center, rx, ry)
        if self._lift.x <= .015:
            self.hide_value()
            return
        owner = self._owner
        window = owner.window()
        existing = self._feedback is not None and not sip.isdeleted(self._feedback)
        if not existing or self._feedback.parentWidget() is not window:
            if existing:
                self._feedback.deleteLater()
            self._feedback = _ValueDrop(window)
            owner.destroyed.connect(self._feedback.deleteLater)
        axis = center.y() if vertical else center.x()
        anchor = QPointF(owner.mapTo(window, center.toPoint()))
        # A preview bubble tracks the prospective page while the thumb still marks the selection.
        offset = self._drop.x - axis
        if abs(offset) > 25:
            anchor += QPointF(0, offset) if vertical else QPointF(offset, 0)
            offset = 0
        self._feedback.present(anchor, accent, text, self._lift.x, offset if not vertical else 0, radius)

    def hide_value(self):
        if self._feedback is not None and not sip.isdeleted(self._feedback):
            self._feedback.hide()
