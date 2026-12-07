"""Paint and dissolve the loading state of a single catalog card in Qt."""

from math import sin

from PyQt6.QtCore import QElapsedTimer, QEvent, QRect, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter, QPainterPath
from PyQt6.QtWidgets import QLabel, QWidget

from ui.widgets.motion_curves import motion_enabled


REVEAL_MS = 420
TILE = 12


def mosaic_tiles(width, height, seconds, reveal):
    """Yield the cell positions and tones shared by the catalog and Reader reveal."""
    for y in range(1, height, TILE):
        for x in range(1, width, TILE):
            col, row = x // TILE, y // TILE
            seed = ((col * 73) ^ (row * 193) ^ (col * row * 13)) % 101 / 101
            if reveal and reveal >= 0.72 * seed + 0.28 * x / max(1, width):
                continue
            wave = 0.5 + 0.27 * sin(col * 0.42 + row * 0.29 - seconds * 3.4)
            flicker = 0.15 * sin(seed * 7 + seconds * 2.6)
            yield QRect(x, y, TILE, TILE), round(11 * (wave + flicker))


class ImportMosaic(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.notice = QLabel(self)
        self.notice.setObjectName("catalogImportNotice")
        self.elapsed = QElapsedTimer()
        self.revealing = False
        self.timer = QTimer(self, interval=34)
        self.timer.timeout.connect(self.advance)
        self.elapsed.start()
        self.hide()
        self.move_to(parent)

    def move_to(self, parent):
        self.parentWidget().removeEventFilter(self)
        if self.parentWidget() is not parent:
            self.setParent(parent)
        parent.installEventFilter(self)
        self.setGeometry(parent.rect())

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize and watched is self.parentWidget():
            self.setGeometry(watched.rect())
        return super().eventFilter(watched, event)

    def set_colors(self, surface, muted, accent):
        self.surface = QColor(surface)
        self.levels = []
        for step in range(12):
            amount = 0.035 + step * 0.018
            target = QColor(accent if step >= 9 else muted)
            self.levels.append(QColor.fromRgbF(*(
                base + (tone - base) * amount
                for base, tone in zip(self.surface.getRgbF()[:3], target.getRgbF()[:3])
            )))
        self.update()

    def start(self, text):
        self.notice.setText(text)
        self.notice.adjustSize()
        self.notice.show()
        if self.revealing or self.isHidden():
            self.revealing = False
            self.elapsed.restart()
        self.show()
        self.raise_()

    def reveal(self):
        if not motion_enabled(self):
            self.hide()
            return
        self.revealing = True
        self.elapsed.restart()
        self.notice.hide()
        self.update()

    def showEvent(self, event):
        if motion_enabled(self):
            self.timer.start()
        super().showEvent(event)

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def resizeEvent(self, event):
        self.notice.move(145, max(0, self.height() - 37))
        super().resizeEvent(event)

    def advance(self):
        if self.revealing and self.elapsed.elapsed() >= REVEAL_MS:
            self.hide()
        else:
            self.update()

    def paintEvent(self, event):
        if not hasattr(self, "surface"):
            return
        bounds = self.rect().adjusted(1, 1, -1, -1)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        outline = QPainterPath()
        outline.addRoundedRect(QRectF(bounds), 7, 7)
        painter.setClipPath(outline)
        seconds = self.elapsed.elapsed() / 1000
        reveal = min(1, seconds * 1000 / REVEAL_MS) if self.revealing else 0
        cover = QRect(10, 10, 122, 174)
        width = max(0, self.width() - 159)
        lines = [QRect(145, y, round(width * portion), height) for y, portion, height in (
            (18, 0.72, 18), (48, 0.42, 12), (70, 0.56, 12),
            (99, 0.9, 10), (116, 0.77, 10), (133, 0.55, 10),
        )]
        for cell, level in mosaic_tiles(self.width(), self.height(), seconds, reveal):
            point = cell.center()
            visible = cover.contains(point) or any(line.contains(point) for line in lines)
            painter.fillRect(cell, self.levels[level] if visible else self.surface)
