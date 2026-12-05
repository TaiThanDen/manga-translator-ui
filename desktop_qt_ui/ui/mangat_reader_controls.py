"""Visual controls shared by the MangaT reading panel."""

from enum import Enum
from functools import lru_cache
from pathlib import Path

from PyQt6 import sip
from PyQt6.QtCore import QByteArray, QEasingCurve, QEvent, QPoint, QPropertyAnimation, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QPalette
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import (
    QGraphicsOpacityEffect, QHBoxLayout, QLabel, QStyle, QStyleOptionButton, QStylePainter, QVBoxLayout, QWidget,
    QWIDGETSIZE_MAX,
)
from qfluentwidgets import (
    FluentIconBase, PrimaryPushButton, PushButton, ScrollArea, Theme, isDarkTheme, setCustomStyleSheet,
)

from ui.widgets.motion_curves import motion_enabled, spring_curve
from ui.widgets.wheel_filter import TopLevelComboBox
from desktop_qt_ui.ui.secondary_pages.fluent_dialog import FluentSecondaryDialog


DARK_READER_BACKGROUND = "#1f2021"
DARK_READER_PANEL = "#202020"
DARK_CARD_BACKGROUND = "#2b2b2b"
DARK_READER_INK = "#f5f5f5"
DARK_READER_MUTED = "#cccccc"
DARK_READER_BORDER = "#373737"


class ReaderIcon(FluentIconBase, Enum):
    BACK = "arrow-left"
    BOOK = "book-open"
    PAGE = "file"
    PREVIOUS = "chevron-left"
    NEXT = "chevron-right"
    DOWN = "chevron-down"
    CLOSE = "x"
    PIN = "pin"
    UNPIN = "pin-off"
    MENU = "panel-right"
    SETTINGS = "settings"
    LEFT_TO_RIGHT = "arrow-right-circle"
    RIGHT_TO_LEFT = "arrow-left-circle"
    FIT = "maximize"
    FULLSCREEN = "maximize-2"
    WIDTH = "move-horizontal"
    HEIGHT = "move-vertical"
    VERTICAL = "gallery-vertical-end"
    HORIZONTAL = "gallery-horizontal-end"
    SPREAD = "columns-2"
    HEADER_HIDDEN = "square"
    HEADER_SHOWN = "panel-top-open"
    PROGRESS = "rows-2"
    LIGHTBAR = "sliders-horizontal"
    PROGRESS_HIDDEN = "minus"
    ZOOM_IN = "zoom-in"
    ZOOM_OUT = "zoom-out"
    CONTEXT = "notebook-pen"

    def path(self, theme=Theme.AUTO):
        return str(Path(__file__).with_name("assets") / "reader-icons" / f"{self.value}.svg")

    def render(self, painter, rect, theme=Theme.AUTO, indexes=None, **attributes):
        dark = isDarkTheme() if theme == Theme.AUTO else theme == Theme.DARK
        reader_svg(self, dark).render(painter, QRectF(rect))


@lru_cache(maxsize=len(ReaderIcon) * 2)
def reader_svg(icon, dark):
    color = DARK_READER_INK if dark else "#213044"
    return QSvgRenderer(QByteArray(Path(icon.path()).read_bytes().replace(b"currentColor", color.encode("ascii"))))


def style_reader_button(widget, *, quiet=False, selector=False):
    """Keep sidebar controls consistent across Qt and Fluent themes."""
    def style(base, hover, pressed, border, ink, focus, disabled):
        normal = "transparent" if quiet else base
        outline = "transparent" if quiet else border
        padding = "5px 10px" if selector else "2px"
        return f"""
        QPushButton, QToolButton {{
            background-color: {normal}; border: 1px solid {outline}; border-radius: 6px;
            color: {ink}; padding: {padding};
        }}
        QPushButton:hover, QToolButton:hover {{ background-color: {hover}; border-color: {border}; }}
        QPushButton:pressed, QToolButton:pressed, QToolButton:checked {{ background-color: {pressed}; }}
        QPushButton:focus, QToolButton:focus {{ border-color: {focus}; }}
        QPushButton:disabled, QToolButton:disabled {{ color: {disabled}; }}
        """
    setCustomStyleSheet(widget,
        style("#edf2f8", "#e1eaf5", "#d6e4f4", "#dde6f0", "#213044", "#346fb6", "#657387"),
        style("#2c2c2c" if selector else "#4f4f4f", "#393939" if selector else "#686868",
              "#343434", DARK_READER_BORDER, DARK_READER_INK, "#bdbdbd", "#aeaeae"))


class ReaderTranslationDialog(FluentSecondaryDialog):
    """Choose how to handle a target language that already has saved pages."""

    REDO = 2

    def __init__(self, parent, *, language, saved, total, continuous=False):
        super().__init__(parent)
        self.setObjectName("readerTranslationChoice")
        self.setWindowTitle("Bản dịch đã lưu")
        self.resize(480, 174)
        dark = isDarkTheme()
        background = DARK_READER_PANEL if dark else "#ffffff"
        border = DARK_READER_BORDER if dark else "#dde6f0"
        ink = DARK_READER_INK if dark else "#213044"
        muted = DARK_READER_MUTED if dark else "#475b74"
        self.setStyleSheet(
            f"QDialog#readerTranslationChoice {{ background-color: {background}; border: 1px solid {border}; }}"
            f"QLabel#readerTranslationTitle {{ color: {ink}; font-size: 18px; font-weight: 600; }}"
            f"QLabel#readerTranslationDetail {{ color: {muted}; font-size: 14px; }}"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(9)
        title = QLabel("Bản dịch đã lưu")
        title.setObjectName("readerTranslationTitle")
        layout.addWidget(title)
        remaining = total - saved
        detail = QLabel(f"{language} · Đã lưu {saved}/{total} trang")
        detail.setObjectName("readerTranslationDetail")
        detail.setWordWrap(True)
        layout.addWidget(detail)
        layout.addStretch()

        actions = QHBoxLayout()
        self.cancel_button = PushButton("Hủy")
        self.cancel_button.clicked.connect(self.reject)
        self.redo_button = PushButton("Dịch lại toàn bộ")
        self.redo_button.clicked.connect(lambda: self.done(self.REDO))
        continue_text = "Dịch từ chương kế tiếp" if continuous else "Mở bản dịch"
        self.continue_button = PrimaryPushButton(f"Dịch tiếp {remaining} trang" if remaining else continue_text)
        self.continue_button.clicked.connect(self.accept)
        self.continue_button.setDefault(True)
        actions.addStretch()
        for control in (self.cancel_button, self.redo_button, self.continue_button):
            control.setMinimumHeight(38)
            actions.addWidget(control)
        for control in (self.cancel_button, self.redo_button):
            control.setAutoDefault(False)
            style_reader_button(control)
        layout.addLayout(actions)
        self.continue_button.setFocus()


class ReaderSidebarScrollArea(ScrollArea):
    """Repaint the sidebar when moving its scroll contents or relaying out controls."""

    def setWidget(self, widget):
        super().setWidget(widget)
        widget.installEventFilter(self)

    def eventFilter(self, watched, event):
        if watched is self.widget() and event.type() == QEvent.Type.LayoutRequest:
            self.viewport().update()
        return super().eventFilter(watched, event)

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        self.viewport().update()


class ReaderSectionBody(QWidget):
    """Animate a section's height inside the Reader's existing scroll area."""

    def __init__(self, spacing):
        super().__init__()
        self.expanded = True
        # Resize the viewport during motion and keep its contents at their natural height.
        self.content = QWidget(self)
        self.contents = QVBoxLayout(self.content)
        self.contents.setContentsMargins(0, 0, 0, 0)
        self.contents.setSpacing(spacing)
        self.content.installEventFilter(self)
        self.motion = QPropertyAnimation(self, b"maximumHeight", self)
        self.motion.setDuration(200)
        self.motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.motion.finished.connect(self.finish_motion)

    def sizeHint(self):
        hint = self.content.sizeHint()
        if self.width() and self.contents.hasHeightForWidth():
            hint.setHeight(self.contents.heightForWidth(self.width()))
        return hint

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.oldSize().width() != self.width():
            self.updateGeometry()
        self.content.resize(self.width(), self.sizeHint().height())

    def eventFilter(self, watched, event):
        if watched is self.content and event.type() == QEvent.Type.LayoutRequest:
            self.updateGeometry()
            self.content.resize(self.width(), self.sizeHint().height())
        return super().eventFilter(watched, event)

    def set_expanded(self, expanded, *, animate=False):
        self.expanded = expanded
        self.motion.stop()
        if not animate or not self.parentWidget().isVisible() or not motion_enabled(self):
            self.finish_motion()
            return
        start = 0 if self.isHidden() else self.height()
        self.setMaximumHeight(start)
        self.show()
        end = self.sizeHint().height() if expanded else 0
        if start == end:
            self.finish_motion()
            return
        self.motion.setStartValue(start)
        self.motion.setEndValue(end)
        self.motion.start()

    def finish_motion(self):
        self.setVisible(self.expanded)
        self.setMaximumHeight(QWIDGETSIZE_MAX)


class SlidingReaderPanel(QWidget):
    """Clip the moving sidebar so a pinned panel resizes the artwork only at the endpoints."""

    WIDTH = 304
    DURATION = 360

    def __init__(self, contents, parent):
        super().__init__(parent)
        self.setFixedWidth(self.WIDTH)
        self.contents = contents
        self.contents.setParent(self)
        self.is_open = False
        self.motion = QPropertyAnimation(contents, b"pos", self)
        self.motion.setEasingCurve(spring_curve(260, 24, self.DURATION))
        self._label_motion = []
        self.motion.finished.connect(self.finish_motion)
        self.finish_motion()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.contents.resize(self.width(), self.height())

    def finish_motion(self):
        self.motion.stop()
        self._clear_label_motion()
        self.contents.move(0 if self.is_open else self.width(), 0)
        self.contents.setVisible(self.is_open)
        self.setVisible(self.is_open)

    def set_open(self, opened, *, animate=False):
        self.is_open = opened
        self.motion.stop()
        self._clear_label_motion()
        destination = QPoint(0 if opened else self.width(), 0)
        current = self.contents.pos()
        if not animate or current == destination or not self.parentWidget().isVisible() or not motion_enabled(self):
            self.finish_motion()
            return
        self.contents.show()
        self.show()
        self.motion.setStartValue(current)
        self.motion.setEndValue(destination)
        duration = self.DURATION * abs(current.x() - destination.x()) // self.width()
        self.motion.setDuration(max(1, duration))
        self.motion.start()
        if opened and current.x() >= self.width() * .8:
            self._cascade_labels(duration)

    def _cascade_labels(self, duration):
        # Sidebar Collapse's 60 ms lead and 40 ms stagger, bounded by the
        # sidebar's own movement. Leave existing effects and images alone.
        labels = [label for label in self.contents.findChildren(QLabel)
                  if label.text() and label.isVisible() and label.graphicsEffect() is None]
        labels.sort(key=lambda label: label.mapTo(self.contents, QPoint()).y())
        for index, label in enumerate(labels[:6]):
            opacity = QGraphicsOpacityEffect(label)
            label.setGraphicsEffect(opacity)
            effect = QPropertyAnimation(opacity, b"opacity", self)
            effect.setDuration(duration)
            effect.setStartValue(0.0)
            effect.setKeyValueAt(min(.72, (60 + index * 40) / max(1, duration)), 0.0)
            effect.setEndValue(1.0)
            self._label_motion.append((label, effect))
            effect.start()

    def _clear_label_motion(self):
        for label, effect in self._label_motion:
            effect.stop()
            if not sip.isdeleted(label):
                label.setGraphicsEffect(None)
            effect.deleteLater()
        self._label_motion.clear()


class ReaderLocationCombo(TopLevelComboBox):
    """Stack the field label and selected location above a bounded list."""

    def __init__(self, heading):
        super().__init__()
        self.heading = heading
        self.setMaxVisibleItems(9)
        self.setFixedHeight(52)
        style_reader_button(self, selector=True)

    def addItem(self, text, data=None):
        super().addItem(text, userData=data)

    def paintEvent(self, event):
        painter = QStylePainter(self)
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = ""
        painter.drawControl(QStyle.ControlElement.CE_PushButton, option)
        dark = isDarkTheme()
        caption = QFont(self.font())
        caption.setPixelSize(12)
        painter.setFont(caption)
        painter.setPen(QColor(DARK_READER_MUTED if dark else "#475b74"))
        painter.drawText(QRectF(12, 5, self.width() - 44, 18), Qt.AlignmentFlag.AlignVCenter, self.heading)
        selected_font = QFont(self.font())
        selected_font.setPixelSize(15)
        painter.setFont(selected_font)
        painter.setPen(QColor(DARK_READER_INK if dark else "#213044") if self.isEnabled()
                       else self.palette().color(QPalette.ColorRole.PlaceholderText))
        selected = self.text().removeprefix(f"{self.heading} ")
        value = painter.fontMetrics().elidedText(selected, Qt.TextElideMode.ElideRight, self.width() - 44)
        painter.drawText(QRectF(12, 22, self.width() - 44, 25), Qt.AlignmentFlag.AlignVCenter, value)
        ReaderIcon.DOWN.render(painter, QRectF(self.width() - 30, (self.height() - 18) / 2, 18, 18))
