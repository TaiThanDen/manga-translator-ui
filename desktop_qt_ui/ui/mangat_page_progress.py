"""Clickable chapter progress with one painted segment per page."""

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QSlider
from qfluentwidgets import isDarkTheme, themeColor


class PageProgress(QSlider):
    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setAccessibleName("Chọn trang trong chương")
        self.setFixedHeight(24)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hover_page = None
        self.cinema = False
        self.valueChanged.connect(lambda _: self.update())

    def page_at(self, x):
        count = self.maximum() + 1
        return max(0, min(count - 1, int(x * count / max(1, self.width()))))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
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

    def enterEvent(self, event):
        self.hover_page = self.page_at(event.position().x())
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.hover_page = None
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        count = self.maximum() + 1
        width = self.width() / count
        expanded = self.hover_page is not None or self.hasFocus()
        height = 10 if expanded else 3
        dark = self.cinema or isDarkTheme()
        if self.cinema:
            painter.fillRect(self.rect(), QColor("#101216"))
        track = QColor("#555c68" if dark else "#c9d1dc")
        accent = themeColor()
        for page in range(count):
            color = QColor(accent if page <= self.value() else track)
            if page == self.hover_page or page == self.value():
                color = color.lighter(126) if dark else color.darker(118)
            painter.setBrush(color)
            gap = min(1.5, width * 0.22)
            painter.drawRoundedRect(
                QRectF(page * width + gap / 2, self.height() - height, width - gap, height), 1.4, 1.4,
            )
        if expanded:
            page = self.value() if self.hover_page is None else self.hover_page
            text = f"{page + 1} / {count}"
            text_width = painter.fontMetrics().horizontalAdvance(text) + 4
            left = min(max(0, (page + 0.5) * width - text_width / 2), max(0, self.width() - text_width))
            painter.setPen(QColor("#f2f3f5" if dark else "#1f2937"))
            painter.drawText(QRectF(left, 0, text_width, self.height() - height),
                             Qt.AlignmentFlag.AlignCenter, text)
