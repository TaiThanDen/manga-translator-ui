"""Painted transitions for MangaT's existing search, catalog and Reader widgets."""

from PyQt6.QtCore import QEvent, QPoint, QRectF, Qt, QVariantAnimation
from PyQt6.QtGui import QColor, QLinearGradient, QPainter, QPixmap
from PyQt6.QtWidgets import QGraphicsEffect, QLineEdit, QWidget
from qfluentwidgets import LineEdit

from ui.widgets.motion_curves import bezier_curve, motion_enabled, spring_curve


class _GlyphBounce(QGraphicsEffect):
    def __init__(self, field):
        super().__init__(field)
        self.visible_glyph = QRectF()
        self.frame = QRectF(0, 0, 1, 1)

    def draw(self, painter):
        # Move only a clipped raster of the last glyph, leaving Qt's caret,
        # selection, clear button and input method surface in their places.
        source, offset = self.sourcePixmap(Qt.CoordinateSystem.LogicalCoordinates, QGraphicsEffect.PixmapPadMode.NoPad)
        offset = offset or QPoint()
        painter.drawPixmap(offset, source)
        glyph = self.visible_glyph
        if glyph.isEmpty():
            return
        dpr = source.devicePixelRatio()
        source_rect = glyph.translated(-offset.x(), -offset.y())
        source_rect = QRectF(source_rect.x() * dpr, source_rect.y() * dpr,
                             source_rect.width() * dpr, source_rect.height() * dpr)
        painter.save()
        clean = QRectF(source_rect.left(), source_rect.top() - 1, source_rect.width(), 1)
        painter.drawPixmap(glyph, source, clean)
        center = glyph.center()
        painter.translate(center.x(), center.y() + self.frame.x())
        painter.rotate(self.frame.y())
        painter.scale(self.frame.width(), self.frame.width())
        painter.setOpacity(self.frame.height())
        painter.drawPixmap(glyph.translated(-center), source, source_rect)
        painter.restore()


class _SpringInput:
    def __init__(self, parent=None):
        super().__init__(parent)
        self._glyph = _GlyphBounce(self)
        self.setGraphicsEffect(self._glyph)
        self._glyph.setEnabled(False)
        self._letter = QVariantAnimation(self, duration=500)
        # Springy Input's public "drop" keyframes. QRectF carries, in order,
        # vertical offset, rotation, scale and opacity of the glyph.
        self._letter.setEasingCurve(bezier_curve(.2, .8, .2, 1))
        self._letter.setStartValue(QRectF(14, -16, .5, 0))
        self._letter.setKeyValueAt(.55, QRectF(-3, 4, 1.1, 1))
        self._letter.setKeyValueAt(.8, QRectF(1, -1, .98, 1))
        self._letter.setEndValue(QRectF(0, 0, 1, 1))
        self._letter.valueChanged.connect(self._letter_frame)
        self._letter.finished.connect(lambda: self._glyph.setEnabled(False))

    def _letter_frame(self, frame):
        self._glyph.frame = frame
        self._glyph.update()

    def keyPressEvent(self, event):
        before = self.text()
        self._letter.stop()
        self._glyph.setEnabled(False)
        super().keyPressEvent(event)
        after = self.text()
        # Paste, composition, editing in the middle and RTL runs keep the
        # complete Qt rendering instead of splitting shaped text into glyphs.
        if (len(after) != len(before) + 1 or not after.startswith(before)
                or not after[-1].isascii() or after[-1].isspace()
                or self.layoutDirection() == Qt.LayoutDirection.RightToLeft
                or self.hasSelectedText() or not motion_enabled(self)):
            return
        cursor = QRectF(self.cursorRect())
        width = self.fontMetrics().horizontalAdvance(after[-1]) + 1
        glyph = QRectF(cursor.x() - width - 1, cursor.y() + 1, width, cursor.height() - 2)
        if glyph.x() < 6 or glyph.y() < 5:
            return
        self._glyph.visible_glyph = glyph
        self._glyph.setEnabled(True)
        self._letter.start()


class SpringSearch(_SpringInput, QLineEdit):
    pass


class SpringLink(_SpringInput, LineEdit):
    pass


class SurfaceTransition(QWidget):
    """A mouse-transparent snapshot animated over a live page or cover."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.animation = QVariantAnimation(self)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.valueChanged.connect(lambda _: self.update())
        self.animation.finished.connect(self.hide)
        parent.installEventFilter(self)
        self.hide()

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Hide) and self.isVisible():
            self.hide()
        return False

    def run(self, pixmap, start, end, *, turn=0):
        if pixmap.isNull() or start.isEmpty() or end.isEmpty() or not motion_enabled(self):
            return
        self.animation.stop()
        self.pixmap = pixmap
        self.start, self.end, self.turn = QRectF(start), QRectF(end), turn
        self.setGeometry(self.parentWidget().rect())
        self.animation.setDuration(600 if turn else 420)
        self.animation.setEasingCurve(
            bezier_curve(.32, .72, 0, 1) if turn else spring_curve(240, 21, 420)
        )
        self.show()
        self.raise_()
        self.animation.start()

    def hideEvent(self, event):
        self.animation.stop()
        self.pixmap = QPixmap()
        super().hideEvent(event)

    def paintEvent(self, event):
        if self.pixmap.isNull():
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        progress = max(0, min(1, self.animation.currentValue() or 0))
        if self.turn:
            # Kokonut UI's Page Flip timing, painted as a folding outgoing
            # page over the live incoming page in the desktop Reader.
            edge = self.start.left() if self.turn > 0 else self.start.right()
            width = self.start.width() * (1 - progress)
            left = edge if self.turn > 0 else edge - width
            lift = self.start.height() * .04 * progress
            rect = QRectF(left, self.start.top() + lift, width, self.start.height() - lift * 2)
            p.drawPixmap(rect, self.pixmap, QRectF(self.pixmap.rect()))
            shade = QLinearGradient(rect.left(), 0, rect.right(), 0)
            alpha = round(110 * progress)
            shade.setColorAt(0 if self.turn > 0 else 1, QColor(0, 0, 0, alpha))
            shade.setColorAt(1 if self.turn > 0 else 0, QColor(0, 0, 0, 0))
            p.fillRect(rect, shade)
        else:
            interpolate = lambda a, b: a + (b - a) * progress
            rect = QRectF(interpolate(self.start.x(), self.end.x()),
                          interpolate(self.start.y(), self.end.y()),
                          interpolate(self.start.width(), self.end.width()),
                          interpolate(self.start.height(), self.end.height()))
            p.setOpacity(min(1, (1 - progress) * 5))
            p.drawPixmap(rect, self.pixmap, QRectF(self.pixmap.rect()))
