import _bootstrap  # noqa: F401

import pytest
from PyQt6 import sip
from PyQt6.QtCore import QAbstractAnimation, QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget

from desktop_qt_ui.ui.mangat_reader_controls import ReaderLocationCombo
from ui.widgets.wheel_filter import NoWheelComboBox, TopLevelComboBox


@pytest.fixture(scope="session")
def application():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(application):
    widget = QWidget()
    widget.setGeometry(application.primaryScreen().availableGeometry().adjusted(8, 12, -8, -12))
    widget.show()
    application.processEvents()
    yield widget
    widget.close()
    application.processEvents()


@pytest.mark.parametrize("heading, near_bottom", [("Trang", False), ("Chương", True)])
def test_reader_popup_caps_rows_and_opens_at_current_item(window, heading, near_bottom):
    combo = ReaderLocationCombo(heading)
    combo.setParent(window)
    combo.setGeometry(40, window.height() - 60 if near_bottom else 20, 180, 52)
    combo.addItems([f"{heading} {number}" for number in range(1, 121)])
    combo.setCurrentIndex(90)
    combo.show()
    combo.setFocus()

    QTest.keyClick(combo, Qt.Key.Key_Space)
    menu = combo.dropMenu
    assert menu.view.maxVisibleItems() == 9
    assert menu.view.height() < 10 * menu.view.sizeHintForRow(0)
    assert menu.view.currentRow() == 90
    current_rect = menu.view.visualItemRect(menu.view.currentItem())
    assert menu.view.viewport().rect().contains(current_rect)
    assert menu.view.verticalScrollBar().value() > 0
    assert window.screen().availableGeometry().contains(menu.geometry())
    menu.motion.setCurrentTime(menu.motion.duration())
    view_top = menu.view.mapToGlobal(QPoint()).y()
    anchor_top = combo.mapToGlobal(QPoint()).y()
    if near_bottom:
        assert view_top + menu.view.height() < anchor_top
    else:
        assert view_top > anchor_top + combo.height()

    QTest.keyClick(menu.view, Qt.Key.Key_Down)
    QTest.keyClick(menu.view, Qt.Key.Key_Return)
    assert combo.currentIndex() == 91
    assert menu.motion.closing
    menu.motion.setCurrentTime(menu.motion.duration())
    assert sip.isdeleted(menu) or not menu.isVisible()
    assert combo.dropMenu is None


@pytest.mark.parametrize("combo_type", [TopLevelComboBox, NoWheelComboBox])
def test_shared_spring_frames_and_immediate_reopen(window, combo_type):
    combo = combo_type(window)
    combo.move(60, 40)
    combo.addItems(["First", "Second"])
    combo.show()

    QTest.mouseClick(combo, Qt.MouseButton.LeftButton)
    menu = combo.dropMenu
    motion = menu.motion
    assert motion.state() == QAbstractAnimation.State.Running
    assert motion.opacity.opacity() == 0.0
    assert menu.layout().contentsMargins().top() == motion.margins.top() - 6
    motion.pause()
    motion.setCurrentTime(motion.duration() // 4)
    assert 0.0 < motion.opacity.opacity() < 1.0
    assert motion.margins.top() - 6 < menu.layout().contentsMargins().top()
    motion.setCurrentTime(motion.duration() * 2 // 3)
    assert menu.layout().contentsMargins().top() > motion.margins.top()
    motion.resume()
    motion.setCurrentTime(motion.duration())
    assert not motion.opacity.isEnabled()
    assert menu.layout().contentsMargins() == motion.margins

    QTest.keyClick(menu.view, Qt.Key.Key_Escape)
    assert motion.closing
    motion.pause()
    motion.setCurrentTime(75)
    assert 0.0 < motion.opacity.opacity() < 1.0
    combo._closeComboMenu()
    assert combo.dropMenu is None
    QApplication.processEvents()

    QTest.mouseClick(combo, Qt.MouseButton.LeftButton)
    assert combo.dropMenu.isVisible()
    assert combo.dropMenu is not menu
    reopened = combo.dropMenu
    combo.hide()
    assert combo.dropMenu is None
    assert sip.isdeleted(reopened) or not reopened.isVisible()
