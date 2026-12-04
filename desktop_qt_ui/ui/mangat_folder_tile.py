"""Composite and animate generated folder layers in the context explorer."""

from functools import cache
from pathlib import Path

from PyQt6.QtCore import QEasingCurve, QRectF, Qt, QVariantAnimation
from PyQt6.QtGui import QColor, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QToolButton
from qfluentwidgets import FluentIcon, isDarkTheme, themeColor

from ui.widgets.motion_curves import motion_enabled


ASSET_DIR = Path(__file__).with_name("assets") / "mangat-folders"
# Pixel bounds include the antialiased edges and omit the transparent export margins.
LAYER_BOUNDS = {
    "back": (205, 192, 987, 749),
    "papers": (174, 271, 1151, 671),
    "front": (140, 205, 1117, 720),
}


@cache
def folder_layers():
    layers = {}
    for name, bounds in LAYER_BOUNDS.items():
        source = QPixmap(str(ASSET_DIR / f"{name}.png"))
        # Keep roughly 3x display resolution in memory during hover paints.
        layers[name] = source if source.isNull() else source.copy(*bounds).scaledToWidth(
            384, Qt.TransformationMode.SmoothTransformation
        )
    return layers


@cache
def tinted_layer(name, color, strength):
    layer = QPixmap(folder_layers()[name])
    if not layer.isNull():
        painter = QPainter(layer)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
        tint = QColor(color)
        tint.setAlpha(strength)
        painter.fillRect(layer.rect(), tint)
        painter.end()
    return layer


class FolderTile(QToolButton):
    def __init__(self, title, count, *, preview_papers=False, tint=0):
        super().__init__(text=f"{title}\n{count}")
        self.title, self.count = title, count
        self.preview_papers = preview_papers
        self.tint = tint
        self.setAccessibleName(f"{title}, {count}")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(174, 169)
        self.motion = QVariantAnimation(self)
        self.motion.setStartValue(0.0)
        self.motion.setEndValue(1.0)
        self.motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.motion.valueChanged.connect(lambda _: self.update())
        self.pressed.connect(lambda: self.animate_to(-0.22, 95))
        self.released.connect(lambda: self.animate_to(1.0 if self.underMouse() else 0.0, 160))

    def animate_to(self, value, duration):
        if not motion_enabled(self):
            return
        current = float(self.motion.currentValue())
        self.motion.stop()
        self.motion.setDuration(duration)
        self.motion.setStartValue(current)
        self.motion.setEndValue(value)
        self.motion.start()

    def enterEvent(self, event):
        super().enterEvent(event)
        if not self.isDown():
            self.animate_to(1.0, 170)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        if not self.isDown():
            self.animate_to(0.0, 165)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        dark = isDarkTheme()
        accent = themeColor()
        progress = float(self.motion.currentValue())
        lift = max(0.0, progress)
        painter.setPen(Qt.PenStyle.NoPen)
        tile_color = QColor("#dce2e9" if dark else "#343940")
        tile_color.setAlpha(round(10 + 18 * lift))
        painter.setBrush(tile_color)
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 12, 12)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(accent if dark else accent.darker(145), 1.25))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5), 12, 12)

        painter.save()
        painter.translate(self.width() / 2, 64 - 5 * progress)
        scale = 1 + 0.028 * progress
        painter.scale(scale, scale)
        painter.translate(-62, -50)
        self.paint_folder(painter, lift)
        painter.restore()

        font = self.font()
        font.setPixelSize(13)
        font.setWeight(font.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor("#efeff2" if dark else "#1d232c"))
        title = painter.fontMetrics().elidedText(self.title, Qt.TextElideMode.ElideRight, self.width() - 16)
        painter.drawText(QRectF(7, self.height() - 42, self.width() - 14, 19), Qt.AlignmentFlag.AlignCenter, title)
        font.setWeight(font.Weight.Normal)
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(QColor("#bcc4cf" if dark else "#59626f"))
        painter.drawText(QRectF(7, self.height() - 23, self.width() - 14, 18), Qt.AlignmentFlag.AlignCenter, self.count)

    def paint_folder(self, painter, lift):
        layers = folder_layers()
        if self.tint:
            accent = themeColor().name()
            back = tinted_layer("back", accent, self.tint)
            front = tinted_layer("front", accent, self.tint)
        else:
            back, front = layers["back"], layers["front"]
        if back.isNull() or front.isNull():
            FluentIcon.FOLDER.render(painter, QRectF(22, 11, 80, 80))
            return

        painter.drawPixmap(QRectF(2, 0, 120, 95), back, QRectF(back.rect()))
        papers = layers["papers"]
        if not papers.isNull() and (self.preview_papers or lift):
            rest = 2 if self.preview_papers else 23
            painter.save()
            painter.setOpacity(1.0 if self.preview_papers else min(1.0, lift * 1.25))
            painter.drawPixmap(QRectF(10, rest - 7 * lift, 105, 60), papers, QRectF(papers.rect()))
            painter.restore()
        painter.drawPixmap(QRectF(0, 14 + 2 * lift, 124, 86), front, QRectF(front.rect()))
