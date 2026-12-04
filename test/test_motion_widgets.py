import _bootstrap  # noqa: F401

import pytest
from PyQt6.QtCore import QEvent, QMimeData, QPoint, QPointF, Qt, QUrl
from PyQt6.QtGui import QColor, QDragEnterEvent, QDropEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QListView, QPushButton, QVBoxLayout, QWidget

from ui.widgets.hover_hint import set_hover_hint
from ui.widgets.color_picker import _BrightnessSlider
from ui.widgets.motion_feedback import FileDropCue, RollingStat, ToolbarPlate, copy_confirmation
from ui.widgets.motion_widgets import CheckBox, DoubleSpinBox, Pivot, SegmentedWidget, Slider, SpinBox, SwitchButton
from ui.widgets.toast_notification import ToastManager


@pytest.fixture(scope="session")
def application():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def panel(application):
    widget = QWidget()
    QVBoxLayout(widget)
    widget.show()
    application.processEvents()
    yield widget
    widget.close()
    application.processEvents()


@pytest.mark.parametrize("widget_type", [Pivot, SegmentedWidget])
def test_selection_moves_while_native_route_changes_immediately(panel, widget_type):
    tabs = widget_type()
    panel.layout().addWidget(tabs)
    tabs.addItem("first", "One")
    second = tabs.addItem("second", "A longer second choice")
    tabs.setCurrentItem("first")
    tabs.show()
    QApplication.processEvents()
    start = tabs._selection_rect()
    events = []
    tabs.currentItemChanged.connect(events.append)
    QTest.mouseClick(second, Qt.MouseButton.LeftButton)
    assert tabs.currentRouteKey() == "second"
    assert events == ["second"]
    for edge in tabs._edges:
        edge.setCurrentTime(edge.duration() // 3)
    intermediate = tabs._selection_rect()
    assert intermediate.left() > start.left()
    for edge in tabs._edges:
        edge.setCurrentTime(edge.duration())
    assert tabs._selection_rect() == tabs._target_rect(second)


def test_value_controls_keep_native_values(panel):
    toggle = SwitchButton()
    checkbox = CheckBox("Keep mask")
    slider = Slider(Qt.Orientation.Horizontal)
    controls = (toggle, checkbox, SpinBox(), DoubleSpinBox(), slider)
    for control in controls:
        panel.layout().addWidget(control)
        control.show()
    QApplication.processEvents()

    toggle.setChecked(True)
    toggle.indicator.slideAni.setCurrentTime(toggle.indicator.slideAni.duration())
    assert toggle.isChecked() and toggle.indicator.sliderX == 25

    checkbox.setCheckState(Qt.CheckState.Checked)
    checkbox._check_draw.setCurrentTime(160)
    assert checkbox.grab().width() > 0
    checkbox.setTristate(True)
    checkbox.setCheckState(Qt.CheckState.PartiallyChecked)
    assert checkbox.checkState() == Qt.CheckState.PartiallyChecked

    for spin in controls[2:4]:
        spin.setRange(0, 99)
        spin.setSingleStep(2)
        QTest.keyClick(spin, Qt.Key.Key_Up)
        assert spin.value() == 2
        assert spin._step_roll.duration() == 320

    slider.setRange(0, 100)
    target = QPoint(12 + round((slider.width() - 24) * .42), slider.height() // 2)
    QTest.mousePress(slider, Qt.MouseButton.LeftButton, pos=target)
    slider.grab()
    assert slider._motion._lift.target == 1
    assert slider.value() == 42
    QTest.mouseRelease(slider, Qt.MouseButton.LeftButton, pos=target)
    slider.grab()
    assert slider._motion._lift.target == 0
    assert slider.value() == 42


def test_brightness_keeps_hsv_gradient_and_reaches_both_endpoints(panel):
    slider = _BrightnessSlider()
    slider.setFixedWidth(210)
    panel.layout().addWidget(slider)
    slider.show()
    slider.set_color(QColor("#b00000"))
    image = slider.grab().toImage()
    left, right = (image.pixelColor(x, slider.height() // 2) for x in (27, 180))
    assert right.red() > left.red() + 90
    assert right.green() < 10
    y = slider.height() // 2
    QTest.mouseClick(slider, Qt.MouseButton.LeftButton, pos=QPoint(2, y))
    assert slider._value == 0
    QTest.mouseClick(slider, Qt.MouseButton.LeftButton, pos=QPoint(slider.width() - 2, y))
    assert slider._value == 1


def test_toolbar_tooltip_and_copy_feedback(panel):
    first, second = QPushButton("Copy"), QPushButton("Fit")
    panel.layout().addWidget(first)
    panel.layout().addWidget(second)
    for button in (first, second):
        button.show()
    QApplication.processEvents()
    plate = ToolbarPlate(panel, (first, second))
    QApplication.sendEvent(first, QEvent(QEvent.Type.Enter))
    QApplication.sendEvent(second, QEvent(QEvent.Type.Enter))
    assert plate._target is second
    assert plate.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    hint = set_hover_hint(first, "Copy (Ctrl+C)")
    tooltip_filter = hint._filter
    tooltip_filter.eventFilter(first, QEvent(QEvent.Type.Enter))
    tooltip_filter.showToolTip()
    tip = tooltip_filter._tooltip
    assert tip.isVisible() and tip.text() == "Copy (Ctrl+C)"
    tip._reveal.setCurrentTime(100)
    assert 0 < tip._surface.progress <= 1
    tooltip_filter.hideToolTip()
    assert not tip.isVisible()
    next_hint = set_hover_hint(second, "Fit image")._filter
    next_hint.eventFilter(second, QEvent(QEvent.Type.Enter))
    next_hint.showToolTip()
    next_tip = next_hint._tooltip
    assert next_tip._from != next_tip._to and next_tip._from is not None
    next_tip._reveal.setCurrentTime(next_tip._reveal.duration())
    assert next_tip.pos() == next_tip._to
    next_hint.hideToolTip()

    old_icon = first.icon().cacheKey()
    copy_confirmation(first)
    assert first.icon().cacheKey() != old_icon
    first._copy_confirmation.timer.timeout.emit()
    assert first.icon().cacheKey() == old_icon


def test_drop_cue_does_not_consume_native_event(panel):
    view = QListView()
    panel.layout().addWidget(view)
    view.show()
    cue = FileDropCue(view)
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile("/tmp/fixture.cbz")])
    action = Qt.DropAction.CopyAction
    button, modifiers = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    enter = QDragEnterEvent(QPoint(8, 8), action, mime, button, modifiers)
    drop = QDropEvent(QPointF(8, 8), action, mime, button, modifiers)
    assert not cue.eventFilter(view.viewport(), enter)
    assert cue.isVisible() and not cue._received
    assert not cue.eventFilter(view.viewport(), drop)
    assert cue._received and cue._hide_timer.isActive()
    cue.eventFilter(view.viewport(), QEvent(QEvent.Type.DragLeave))
    assert not cue.isVisible()


def test_stat_uses_real_value_and_toasts_stack(panel):
    counter = RollingStat()
    panel.layout().addWidget(counter)
    counter.show()
    counter.setText("29")
    counter.setText("30")
    counter._roll.setCurrentTime(170)
    assert counter.text() == "30"
    assert counter._roll.currentValue() > 0
    assert counter.grab().width() > 0

    manager = ToastManager(panel)
    first = manager.show_info("First", duration=0)
    second = manager.show_success("Second", duration=0)
    for toast in (first, second):
        effect = toast._bar.graphicsEffect()
        entrance = toast._bar.property("slideAni")
        entrance.setCurrentTime(entrance.duration())
        assert effect.opacity() == 1
    assert second.y() < first.y()
    manager.close_all()
    assert not manager.active_toasts
