"""
滚轮事件过滤器

统一约定：滑块 / 数值框 / 下拉框在未获得键盘焦点时不响应滚轮，
事件直通父级滚动区域；获得键盘焦点（点击 / Tab）后保持控件默认滚轮行为。
"""

from PyQt6.QtCore import QEvent, QObject, QPoint, Qt
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QAbstractItemView, QAbstractSpinBox, QApplication, QComboBox, QListWidget, QSlider, QWidget,
)
from qfluentwidgets import ComboBox
from qfluentwidgets.components.widgets.combo_box import ComboBoxMenu

from .spring_popup import SpringPopupMotion

# 需要接管滚轮语义的控件类型（注意：不含 QScrollBar，滚动条必须始终响应滚轮）
_WHEEL_TARGET_TYPES = (QAbstractSpinBox, QComboBox, QSlider, ComboBox)


class _SpringComboBoxMenu(ComboBoxMenu):
    """Anchor the Fluent list and bring its current row into view before opening."""

    _building_with_icons: bool | None = False

    def append_option(self, action):
        # Fluent normally resizes the whole list after every insertion. The
        # combo sizes this popup once after adding its options.
        self._building_with_icons = self._building_with_icons or not action.icon().isNull()
        QListWidget.addItem(self.view, self._createActionItem(action))

    def _hasItemIcon(self):
        if self._building_with_icons is None:
            return super()._hasItemIcon()
        return self._building_with_icons

    def open_at(self, anchor, selected_row):
        self._building_with_icons = None
        screen = QApplication.screenAt(anchor.mapToGlobal(anchor.rect().center())) or anchor.screen()
        available = screen.availableGeometry()
        top = anchor.mapToGlobal(QPoint())
        margins = self.layout().contentsMargins()
        gap = 4
        down_y = top.y() + anchor.height() + gap - margins.top()
        up_bottom = top.y() - gap + margins.bottom()
        below = available.bottom() + 1 - down_y
        above = up_bottom - available.top()
        upward = self.height() > below and above > below
        vertical_margins = margins.top() + margins.bottom()
        horizontal_margins = margins.left() + margins.right()
        self.view.setFixedSize(
            max(1, min(self.view.width(), available.width() - horizontal_margins)),
            max(1, min(self.view.height(), (above if upward else below) - vertical_margins)),
        )
        self.adjustSize()
        x = top.x() + (anchor.width() - self.view.width()) // 2 - margins.left()
        x = min(max(x, available.left()), available.right() - self.width() + 1)
        y = up_bottom - self.height() if upward else down_y
        y = min(max(y, available.top()), available.bottom() - self.height() + 1)
        self.move(x, y)

        self.motion = SpringPopupMotion(self, self.view)
        self.view.installEventFilter(self)
        self.layout().activate()
        self.view.doItemsLayout()
        current = self.view.item(selected_row)
        if current is not None:
            self.view.setCurrentItem(current)
            self.view.scrollToItem(current, QAbstractItemView.ScrollHint.PositionAtCenter)
        self.motion.enter(upward)
        self.show()
        self.view.setFocus(Qt.FocusReason.PopupFocusReason)

    def _onItemClicked(self, item):
        if not self.motion.closing:
            super()._onItemClicked(item)

    def _hideMenu(self, isHideBySystem=False):
        if isHideBySystem:
            super()._hideMenu(isHideBySystem)
        else:
            self.motion.dismiss()

    def eventFilter(self, watched, event):
        if watched is self.view and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self.motion.dismiss()
                return True
            if event.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return):
                current = self.view.currentItem()
                if current is not None:
                    self._onItemClicked(current)
                return True
        return super().eventFilter(watched, event)


class TopLevelComboBox(ComboBox):
    """Fluent combo box whose popup is owned by the real top-level window.

    Most controls live below a ``QStackedWidget``.  Using the control itself as
    a ``QMenu`` parent makes Qt try to activate the stacked page's
    ``QWidgetWindow`` on Windows, producing a warning and occasionally a
    misplaced popup.
    """

    def _popup_parent(self) -> QWidget:
        window = self.window()
        return window if window is not None and window.isWindow() else self

    def _createComboMenu(self):
        return _SpringComboBoxMenu(self._popup_parent())

    def _showComboMenu(self):
        if not self.items:
            return
        menu = self._createComboMenu()
        for index, item in enumerate(self.items):
            action = QAction(item.icon, item.text, menu)
            action.triggered.connect(lambda checked, index=index: self._onItemClicked(index))
            action.setEnabled(item.isEnabled)
            menu.append_option(action)

        menu.view.setMinimumWidth(self.width())
        menu.setMaxVisibleItems(self.maxVisibleItems())
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.closedSignal.connect(self._onDropMenuClosed)
        self.dropMenu = menu
        menu.open_at(self, self.currentIndex())

    def _onDropMenuClosed(self):
        # Windows may hold on to the popup until the mouse release over the
        # trigger. A selection or Escape has already consumed its input.
        if self.dropMenu is not None and self.dropMenu.motion.closing:
            self.dropMenu = None
        else:
            super()._onDropMenuClosed()

    def hideEvent(self, event):
        self._closeComboMenu()
        super().hideEvent(event)

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_F4) or (
            key == Qt.Key.Key_Down and event.modifiers() & Qt.KeyboardModifier.AltModifier
        ):
            if not event.isAutoRepeat():
                self._toggleComboMenu()
            event.accept()
            return
        super().keyPressEvent(event)


class NoWheelComboBox(TopLevelComboBox):
    """禁用滚轮事件的下拉框"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._editable = False

    def addItem(self, text: str, userData=None):
        super().addItem(text, userData=userData)

    def insertItem(self, index: int, text: str, userData=None):
        super().insertItem(index, text, userData=userData)

    def setEditable(self, editable: bool):
        self._editable = bool(editable)

    def isEditable(self) -> bool:
        return self._editable

    def mouseReleaseEvent(self, event):
        super(ComboBox, self).mouseReleaseEvent(event)
        self.showPopup()

    def showPopup(self):
        self._toggleComboMenu()

    def hidePopup(self):
        self._closeComboMenu()

    def wheelEvent(self, event):
        """完全忽略滚轮事件"""
        event.ignore()


class WheelEventFilter(QObject):
    """
    滚轮事件过滤器

    无焦点时拦下控件自身的滚轮处理并保持事件未接受状态——Qt 的滚轮
    传播机制会把未接受的事件继续交给父级（滚动区域）；有焦点时不干预。
    """

    def eventFilter(self, obj, event):
        if (
            event.type() == QEvent.Type.Wheel
            and isinstance(obj, QWidget)
            and not obj.hasFocus()
        ):
            event.ignore()
            return True
        return super().eventFilter(obj, event)


def _demote_wheel_focus(widget: QWidget):
    """WheelFocus → StrongFocus：滚轮不再夺取焦点，点击 / Tab 仍可聚焦。"""
    if widget.focusPolicy() == Qt.FocusPolicy.WheelFocus:
        widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)


def install_wheel_filter(widget: QWidget) -> WheelEventFilter:
    """
    为指定控件及其所有滑块 / 数值框 / 下拉框子控件安装滚轮事件过滤器

    Args:
        widget: 需要安装过滤器的顶层控件

    Returns:
        安装好的过滤器实例（父对象为 widget，随其销毁）
    """
    wheel_filter = WheelEventFilter(widget)

    targets = {
        child
        for target_type in _WHEEL_TARGET_TYPES
        for child in widget.findChildren(target_type)
    }
    if isinstance(widget, _WHEEL_TARGET_TYPES):
        targets.add(widget)

    for target in targets:
        target.installEventFilter(wheel_filter)
        _demote_wheel_focus(target)

    return wheel_filter
