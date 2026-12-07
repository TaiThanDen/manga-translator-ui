"""Animated acquisition status surface."""

import sqlite3

from PyQt6.QtCore import QAbstractAnimation, QTimer, QVariantAnimation
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import (
    QDialog, QLabel, QListWidget, QListWidgetItem, QStyledItemDelegate, QStyleOptionViewItem,
    QVBoxLayout,
)
from qfluentwidgets import isDarkTheme, themeColor

from ui.widgets.motion_curves import motion_enabled, spring_curve

class _SlidingRows(QStyledItemDelegate):
    def __init__(self, view):
        super().__init__(view)
        self.animation = QVariantAnimation(self, duration=250)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.setEasingCurve(spring_curve(300, 26, 250))
        self.animation.valueChanged.connect(lambda _: view.viewport().update())
        self.animation.finished.connect(view.viewport().update)

    def play(self):
        if motion_enabled(self.parent()):
            self.animation.stop()
            self.animation.start()

    def paint(self, painter, option, index):
        if self.animation.state() == QAbstractAnimation.State.Stopped:
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        t = min(1, max(0, self.animation.currentValue() - min(index.row(), 4) * .035))
        opt.rect.translate(0, round(7 * (1 - t)))
        painter.save()
        painter.setOpacity(.15 + .85 * t)
        super().paint(painter, opt, index)
        painter.restore()


def _list_theme(dialog):
    dark = isDarkTheme()
    bg, ink, border = ("#25282d", "#f1f3f7", "#41464e") if dark else ("#fafbfc", "#172434", "#c9d2de")
    palette = dialog.palette()
    palette.setColor(QPalette.ColorRole.Window, QColor(bg))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(ink))
    dialog.setPalette(palette)
    dialog.setAutoFillBackground(True)
    dialog.setStyleSheet(f"""
        QListWidget {{ background:{bg}; color:{ink}; border:1px solid {border}; border-radius:8px; }}
        QListWidget::item {{ padding:8px 9px; border-radius:5px; }}
        QListWidget::item:selected {{ background:{themeColor().name()}; color:#111820; }}
        QLabel {{ color:{ink}; }}
    """)


class InboxDialog(QDialog):
    """Live, theme-aware task rows using the local acquisition ledger."""

    def __init__(self, parent, read_rows):
        super().__init__(parent)
        self.setWindowTitle("Hàng đợi MangaT")
        self.resize(580, 370)
        _list_theme(self)
        layout = QVBoxLayout(self)
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.setAccessibleName("Tác vụ nhập truyện")
        self.rows = _SlidingRows(self.list)
        self.list.setItemDelegate(self.rows)
        layout.addWidget(self.list)
        self.read_rows = read_rows
        self.previous = None
        self.refresh_timer = QTimer(self, interval=900)
        self.refresh_timer.timeout.connect(self.refresh)

    def refresh(self):
        try:
            rows = tuple(self.read_rows())
        except (OSError, ValueError, sqlite3.Error):
            rows = ()
            empty = "Không đọc được hàng đợi."
        else:
            empty = "Hàng đợi trống."
        state = (rows, empty)
        if state == self.previous:
            return
        old = self.previous
        selected = self.list.currentRow()
        scroll = self.list.verticalScrollBar().value()
        self.previous = state
        self.list.clear()
        for status, kind, name, progress, error in rows:
            line = " · ".join(text for text in (status, kind, name, progress) if text)
            self.list.addItem(f"{line}\n{error}" if error else line)
        if not rows:
            self.list.addItem(empty)
        if selected >= 0:
            self.list.setCurrentRow(min(selected, self.list.count() - 1))
        self.list.verticalScrollBar().setValue(scroll)
        if old is None or [row[:3] for row in old[0]] != [row[:3] for row in rows]:
            self.rows.play()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self.refresh_timer.start()

    def hideEvent(self, event):
        self.refresh_timer.stop()
        super().hideEvent(event)
