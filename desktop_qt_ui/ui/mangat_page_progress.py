"""Clickable chapter progress with one painted segment per page."""

from PyQt6.QtCore import QPointF, QRectF, Qt, QVariantAnimation
from PyQt6.QtGui import QColor, QPainter, QPainterPath
from PyQt6.QtWidgets import QSlider
from qfluentwidgets import isDarkTheme, themeColor

from desktop_qt_ui.ui.mangat_reader_controls import DARK_READER_INK, DARK_READER_PANEL
from desktop_qt_ui.ui.widgets.jelly_slider import JellyMotion, rail_color
from ui.widgets.motion_curves import motion_enabled, spring_curve


class PageProgress(QSlider):
    COMPACT_SPACE = 6
    SIDE_SPACE = 32

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setAccessibleName("Chọn trang trong chương")
        self.setFixedHeight(39)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hover_page = None
        self.cinema = False
        self.lightbar = False
        self._dragging = False
        self._motion = JellyMotion(self)
        self._previous_segment = None
        self._page_edges = [QVariantAnimation(self), QVariantAnimation(self)]
        for edge in self._page_edges:
            edge.valueChanged.connect(lambda _: self.update())
        self.valueChanged.connect(lambda _: self.update())

    def page_at(self, x):
        count = self.maximum() + 1
        track_width = max(1, self.width() - 2 * self.SIDE_SPACE)
        return max(0, min(count - 1, int((x - self.SIDE_SPACE) * count / track_width)))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self.hover_page = self.page_at(event.position().x())
            self.setValue(self.hover_page)
            self.update()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        self.hover_page = self.page_at(event.position().x())
        if event.buttons() & Qt.MouseButton.LeftButton:
            self.setValue(self.hover_page)
        self.update()

    def mouseReleaseEvent(self, event):
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self.hover_page = self.page_at(event.position().x())
            self.setValue(self.hover_page)
            self._dragging = False
            self.update()
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def hideEvent(self, event):
        self.hover_page = None
        self._dragging = False
        super().hideEvent(event)

    def enterEvent(self, event):
        self.hover_page = self.page_at(event.position().x())
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.hover_page = None
        self.update()
        super().leaveEvent(event)

    def active_span(self, count):
        target = self.value()
        previous = self._previous_segment
        self._previous_segment = (count, target)
        if previous != self._previous_segment:
            animate = previous is not None and previous[0] == count and motion_enabled(self)
            old = previous[1] if animate else target
            springs = ((140, 18), (520, 34))
            if target < old:
                springs = springs[::-1]
            for index, (effect, spring) in enumerate(zip(self._page_edges, springs)):
                origin = effect.currentValue()
                effect.stop()
                effect.setDuration(380 if animate else 0)
                if animate:
                    effect.setEasingCurve(spring_curve(*spring, 380))
                effect.setStartValue(float(origin if animate and origin is not None else old + index))
                effect.setEndValue(float(target + index))
                effect.start()
        return tuple(edge.currentValue() for edge in self._page_edges)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        count = self.maximum() + 1
        track_width = max(1, self.width() - 2 * self.SIDE_SPACE)
        width = track_width / count
        expanded = self.hover_page is not None or self.hasFocus()
        height, bottom = (14, 7) if expanded else (3, 1)
        track = QRectF(self.SIDE_SPACE, self.height() - bottom - height, track_width, height)
        dark = self.cinema or isDarkTheme()
        ink = QColor(DARK_READER_INK if dark else "#1f2937")
        background = QColor("#101010" if self.cinema else (DARK_READER_PANEL if dark else "#f3f6fa"))
        base = QColor("#505050") if self.cinema else rail_color()
        accent = themeColor()
        if expanded:
            band = QRectF(0, track.top() - 3, self.width(), self.height() - track.top() + 3)
            painter.fillRect(band, background)
        painter.save()
        clip = QPainterPath()
        clip.addRoundedRect(track, height / 2, height / 2)
        painter.setClipPath(clip)
        gap = min(2.0 if expanded else 1.5, width * 0.30)
        hover = min(count - 1, self.hover_page) if self.hover_page is not None else None
        for page in range(count):
            color = QColor(accent if page <= self.value() else base)
            if self.lightbar and page != self.value():
                color = QColor(base)
                color.setAlpha(110 if expanded or page < self.value() else 38)
            if page < self.value():
                color = color.darker(125) if dark else color.lighter(117)
            if page == hover:
                color = color.lighter(132) if dark else color.darker(128)
            left = track.left() + page * width
            segment = QRectF(left + gap / 2, track.top(), width - gap, height)
            painter.setBrush(color)
            corner = min(3, segment.width() / 2)
            painter.drawRoundedRect(segment, corner, corner)
        first, last = self.active_span(count)
        if first is not None and last is not None:
            # Only tint the actual page segments. The split edges carry the
            # Pagination Dots motion without joining their click targets.
            highlight = QColor(accent)
            highlight.setAlpha(74 if expanded else 50)
            for page in range(max(0, int(first)), min(count, int(last) + 1)):
                begin = max(page + gap / (2 * width), first)
                finish = min(page + 1 - gap / (2 * width), last)
                if finish > begin:
                    painter.fillRect(QRectF(track.left() + begin * width, track.top(),
                                           (finish - begin) * width, height), highlight)
        painter.restore()
        if expanded:
            painter.setPen(ink)
            for left, text in ((0, str(self.value() + 1)), (track.right(), str(count))):
                painter.drawText(QRectF(left, track.top(), self.SIDE_SPACE, height),
                                 Qt.AlignmentFlag.AlignCenter, text)
            page = self.value() if hover is None else hover
            selected = track.left() + (self.value() + .5) * width
            preview = track.left() + (page + .5) * width
            x = self._motion.position(track, selected, True, self._dragging, preview)
            self._motion.draw(painter, QPointF(x, track.center().y()), str(page + 1), radius=7, accent=accent)
        else:
            self._motion.hide_value()
