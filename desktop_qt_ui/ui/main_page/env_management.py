import logging
import os
import re
import textwrap
from functools import partial

from manga_translator.api_connections import CONNECTIONS_ENV, ConnectionStore, desktop_translation_candidates
from manga_translator.api_key_rotation import (
    MAX_ROTATION_SLOTS,
    ROTATION_STRATEGIES,
    APIEndpoint,
    clear_api_status,
    get_api_status,
    get_indexed_env_key,
    get_rotation_slot_count,
    get_strategy_env_key,
    is_endpoint_unavailable,
    iter_api_candidates,
    make_endpoint_status_key,
    normalize_rotation_strategy,
    record_api_failure,
    record_api_success,
)
from manga_translator.image_formats import IMAGE_FILE_DIALOG_PATTERNS
from manga_translator.utils.openai_compat import resolve_openai_compatible_api_key
from PyQt6.QtCore import QByteArray, QEasingCurve, QMimeData, QPoint, QPropertyAnimation, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QDrag, QIcon, QPainter, QPen
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    PushButton,
    SimpleCardWidget,
    StrongBodyLabel,
    ToolButton,
)
from qfluentwidgets import FluentIcon as FIF, RoundMenu
from qfluentwidgets import LineEdit as FluentLineEdit

from ui.fluent_icon import themed_fluent_svg_icon
from services.preset_service import DEFAULT_PRESET_NAME
from ui.main_page.pages.env_page import ApiActionButton, api_motion_enabled, reveal_api_content
from ui.widgets.wheel_filter import NoWheelComboBox as QComboBox

API_ROTATION_UI_MAX_SLOTS = min(10, MAX_ROTATION_SLOTS)

logger = logging.getLogger(__name__)

_API_SLOT_MIME_TYPE = "application/x-manga-translator-api-slot"


class _ApiSlotDragHandle(ToolButton):
    drag_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setIcon(FIF.MOVE)
        self.setFixedSize(28, 28)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self._drag_start: QPoint | None = None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start = event.position().toPoint()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (
            self._drag_start is not None
            and event.buttons() & Qt.MouseButton.LeftButton
            and (event.position().toPoint() - self._drag_start).manhattanLength()
            >= QApplication.startDragDistance()
        ):
            self._drag_start = None
            self.drag_requested.emit()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_start = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        super().mouseReleaseEvent(event)


def _resolve_api_slot_drop_target(
    source_index: int,
    hovered_index: int,
    *,
    drop_after: bool,
    slot_count: int,
) -> int:
    """Convert a before/after card drop into the moved slot's final 1-based index."""
    slot_count = max(1, int(slot_count))
    source_row = max(0, min(int(source_index) - 1, slot_count - 1))
    hovered_row = max(0, min(int(hovered_index) - 1, slot_count - 1))
    insertion_row = hovered_row + (1 if drop_after else 0)
    target_row = insertion_row - 1 if source_row < insertion_row else insertion_row
    return max(0, min(target_row, slot_count - 1)) + 1


class _ApiRotationSlotCard(SimpleCardWidget):
    reorder_requested = pyqtSignal(int, int)

    def __init__(self, group_key: str, slot_index: int, slot_count: int, parent=None):
        super().__init__(parent)
        self._group_key = str(group_key)
        self._slot_index = int(slot_index)
        self._slot_count = int(slot_count)
        self._drop_after: bool | None = None
        self.setAcceptDrops(True)

    def start_drag(self) -> None:
        mime_data = QMimeData()
        payload = f"{self._group_key}\0{self._slot_index}".encode("utf-8")
        mime_data.setData(_API_SLOT_MIME_TYPE, QByteArray(payload))

        drag = QDrag(self)
        drag.setMimeData(mime_data)
        drag.exec(Qt.DropAction.MoveAction)

    def _drag_source_index(self, mime_data) -> int | None:
        if not mime_data.hasFormat(_API_SLOT_MIME_TYPE):
            return None
        try:
            payload = bytes(mime_data.data(_API_SLOT_MIME_TYPE)).decode("utf-8")
            group_key, index_text = payload.split("\0", 1)
            if group_key != self._group_key:
                return None
            source_index = int(index_text)
        except (UnicodeDecodeError, ValueError):
            return None
        if not 1 <= source_index <= self._slot_count:
            return None
        return source_index

    def _set_drop_position(self, drop_after: bool | None) -> None:
        if self._drop_after == drop_after:
            return
        self._drop_after = drop_after
        self.update()

    def dragEnterEvent(self, event):
        if self._drag_source_index(event.mimeData()) is None:
            event.ignore()
            return
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()

    def dragMoveEvent(self, event):
        if self._drag_source_index(event.mimeData()) is None:
            self._set_drop_position(None)
            event.ignore()
            return
        self._set_drop_position(event.position().y() >= self.height() / 2)
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()

    def dragLeaveEvent(self, event):
        self._set_drop_position(None)
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        source_index = self._drag_source_index(event.mimeData())
        if source_index is None:
            self._set_drop_position(None)
            event.ignore()
            return

        target_index = _resolve_api_slot_drop_target(
            source_index,
            self._slot_index,
            drop_after=bool(self._drop_after),
            slot_count=self._slot_count,
        )
        self._set_drop_position(None)
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()
        if target_index != source_index:
            self.reorder_requested.emit(source_index, target_index)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._drop_after is None:
            return
        painter = QPainter(self)
        pen = QPen(self.palette().highlight().color(), 3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        y = self.height() - 2 if self._drop_after else 2
        painter.drawLine(12, y, max(12, self.width() - 12), y)


def _build_api_rotation_reorder_updates(
    current_values: dict,
    slot_keys: tuple[str, ...],
    source_index: int,
    target_index: int,
    slot_count: int,
) -> dict[str, str]:
    """Build one atomic env update that moves a complete Key/Model/Base slot."""
    slot_count = max(1, int(slot_count))
    source_index = max(1, min(int(source_index), slot_count))
    target_index = max(1, min(int(target_index), slot_count))
    if source_index == target_index:
        return {}

    ordered_values = [
        tuple(
            str(current_values.get(get_indexed_env_key(base_key, index), "") or "")
            for base_key in slot_keys
        )
        for index in range(1, slot_count + 1)
    ]
    moved_values = ordered_values.pop(source_index - 1)
    ordered_values.insert(target_index - 1, moved_values)

    updates: dict[str, str] = {}
    for index, values in enumerate(ordered_values, start=1):
        for base_key, value in zip(slot_keys, values):
            env_key = get_indexed_env_key(base_key, index)
            if env_key:
                updates[env_key] = value
    return updates


# ---------------------------------------------------------------------------
# AsyncService Future lifecycle management
# ---------------------------------------------------------------------------

def _is_managed_thread_running(self, kind: str) -> bool:
    """Compatibility name: return whether an API Future of this kind is active."""
    entry = getattr(self, "_active_api_tasks", {}).get(kind)
    return entry is not None


def _start_managed_api_task(self, kind: str, coro, progress, on_finished) -> bool:
    from services import get_async_service

    async_service = get_async_service()
    if async_service is None:
        coro.close()
        progress.close()
        on_finished(None, RuntimeError("AsyncService is unavailable"))
        return False

    future = async_service.submit_task(coro)
    if future is None:
        progress.close()
        on_finished(None, RuntimeError("AsyncService rejected the task"))
        return False

    tasks = getattr(self, "_active_api_tasks", None)
    if tasks is None:
        tasks = {}
        self._active_api_tasks = tasks
    tasks[kind] = (future, progress, on_finished)
    progress.rejected.connect(future.cancel)

    def notify_gui(done_future, task_kind=kind):
        try:
            self.api_task_finished.emit(task_kind, done_future)
        except RuntimeError:
            pass

    future.add_done_callback(notify_gui)
    return True


def on_api_task_future_finished(self, kind: str, future) -> None:
    tasks = getattr(self, "_active_api_tasks", {})
    entry = tasks.get(kind)
    if entry is None or entry[0] is not future:
        return
    tasks.pop(kind, None)
    _, progress, on_finished = entry
    progress.close()
    if future.cancelled() or progress.wasCanceled():
        return
    try:
        result, error = future.result(), None
    except Exception as exc:
        result, error = None, exc
    try:
        on_finished(result, error)
    except Exception:
        logger.exception("Failed to handle background API task result: %s", kind)


def shutdown_background_threads(self, timeout_ms: int = 3000) -> None:
    """Cancel only this page's API Futures; AsyncService owns the worker thread."""
    _ = timeout_ms  # Retained for closeEvent compatibility.
    tasks = getattr(self, "_active_api_tasks", {})
    entries = list(tasks.values())
    tasks.clear()
    for future, progress, _on_finished in entries:
        future.cancel()
        progress.close()


class QLineEdit(FluentLineEdit):
    """Fluent LineEdit with the PyQt constructor forms used by env editors."""

    def __init__(self, text: str | QWidget | None = "", parent: QWidget | None = None):
        if isinstance(text, QWidget) and parent is None:
            parent = text
            text = ""
        super().__init__(parent)
        if text:
            self.setText(str(text))

    def addAction(self, action, position=FluentLineEdit.ActionPosition.TrailingPosition):
        if isinstance(action, QIcon):
            action = QAction(action, "", self)
        super().addAction(action, position)
        return action

    def hideEvent(self, event):
        if hasattr(self, "mask_secret"):
            self.mask_secret()
        super().hideEvent(event)


def _get_env_widget_value(widget) -> str:
    if hasattr(widget, "currentData"):
        value = widget.currentData()
        if value is not None:
            return str(value)
        if hasattr(widget, "currentText"):
            return str(widget.currentText())
    if hasattr(widget, "text"):
        return str(widget.text())
    return ""


def _set_env_widget_value(widget, value: str, *, key: str = "") -> None:
    value = "" if value is None else str(value)
    if key.endswith("_API_ROTATION_STRATEGY"):
        value = normalize_rotation_strategy(value)
    if hasattr(widget, "findData") and hasattr(widget, "setCurrentIndex"):
        index = widget.findData(value)
        if index < 0 and hasattr(widget, "findText"):
            index = widget.findText(value)
        if index >= 0:
            widget.setCurrentIndex(index)
        return
    if hasattr(widget, "setText"):
        widget.setText(value)


def _display_env_label(self, key: str, index: int | None = None, *, include_index: bool = True) -> str:
    labels_map = self.controller.get_display_mapping("labels") or {}
    display_key = key
    label_text = labels_map.get(key)
    if not label_text:
        for prefix in ["OCR_", "COLOR_", "RENDER_"]:
            if key.startswith(prefix):
                display_key = key[len(prefix):]
                break
        label_text = labels_map.get(display_key, display_key)
    if include_index and index and index > 1:
        return f"{label_text} #{index}"
    return label_text


def _is_secret_env_key(key: str) -> bool:
    normalized_key = str(key or "").upper()
    return "API_KEY" in normalized_key or "AUTH_KEY" in normalized_key or "TOKEN" in normalized_key


def _make_secret_visibility_icon(hidden: bool):
    filename = "eye_off.svg" if hidden else "eye.svg"
    return themed_fluent_svg_icon(filename)


def _create_env_line_edit(self, key: str, value: str):
    widget = QLineEdit(str(value) if value else "")
    widget.setPlaceholderText(self._get_env_default_placeholder(key))
    if not _is_secret_env_key(key):
        return widget, widget

    widget.setEchoMode(QLineEdit.EchoMode.Password)
    show_icon = _make_secret_visibility_icon(hidden=True)
    hide_icon = _make_secret_visibility_icon(hidden=False)
    toggle_action = widget.addAction(show_icon, QLineEdit.ActionPosition.TrailingPosition)
    toggle_action.setText(self._t("Show Secret"))
    toggle_action.setToolTip(self._t("Show Secret"))

    def mask_secret():
        widget.setEchoMode(QLineEdit.EchoMode.Password)
        toggle_action.setIcon(show_icon)
        toggle_action.setText(self._t("Show Secret"))
        toggle_action.setToolTip(self._t("Show Secret"))

    def toggle_secret_visibility():
        if widget.echoMode() == QLineEdit.EchoMode.Normal:
            mask_secret()
        else:
            widget.setEchoMode(QLineEdit.EchoMode.Normal)
            toggle_action.setIcon(hide_icon)
            toggle_action.setText(self._t("Hide Secret"))
            toggle_action.setToolTip(self._t("Hide Secret"))

    widget.mask_secret = mask_secret
    toggle_action.triggered.connect(toggle_secret_visibility)
    return widget, widget


def _add_env_action_button(self, layout, row: int, env_key: str, action_key: str) -> None:
    if _is_secret_env_key(action_key):
        test_button = PushButton(self._t("Test"))
        test_button.clicked.connect(partial(self._on_test_api_clicked, env_key))
        layout.addWidget(test_button, row, 2)
    elif "MODEL" in action_key:
        get_models_button = PushButton(self._t("Get Models"))
        get_models_button.clicked.connect(partial(self._on_get_models_clicked, env_key))
        layout.addWidget(get_models_button, row, 2)


def create_env_widgets(self, keys: list, current_values: dict):
    """为给定的键创建标签和输入框。"""
    from PyQt6.QtWidgets import QGridLayout

    is_grid_layout = isinstance(self.env_layout, QGridLayout)
    row = self.env_layout.rowCount() if is_grid_layout else 0
    for key in keys:
        value = current_values.get(key, "")

        label_text = _display_env_label(self, key)
        label = BodyLabel(f"{label_text}:")
        widget, display_widget = _create_env_line_edit(self, key, value)
        label.setBuddy(widget)
        widget.setAccessibleName(label_text)
        widget.textChanged.connect(partial(self._debounced_save_env_var, key))
        widget.editingFinished.connect(partial(self._flush_env_var_immediately, key))

        if is_grid_layout:
            self.env_layout.addWidget(label, row, 0, Qt.AlignmentFlag.AlignLeft)
            self.env_layout.addWidget(display_widget, row, 1)
            _add_env_action_button(self, self.env_layout, row, key, key)
            row += 1
        else:
            self.env_layout.addRow(label, display_widget)
        self.env_widgets[key] = (label, widget)


def _api_slot_columns(layout):
    layout.setContentsMargins(10, 6, 10, 6)
    layout.setHorizontalSpacing(8)
    for column, width in enumerate((55, 74, 68, 56, 94, 68)):
        layout.setColumnMinimumWidth(column, width)
    layout.setColumnStretch(2, 2)
    layout.setColumnStretch(3, 1)


class _ApiSummaryLabel(BodyLabel):
    def __init__(self):
        super().__init__()
        self.summary = ""
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def set_summary(self, text):
        self.summary = text
        self.setAccessibleName(text)
        self.setText(self.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, self.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setText(self.fontMetrics().elidedText(self.summary, Qt.TextElideMode.ElideRight, event.size().width()))


def _api_slot_editor_toggle(details, button, first_field):
    animation = QPropertyAnimation(details, b"maximumHeight", details)
    animation.setDuration(170)
    animation.setEasingCurve(QEasingCurve.Type.OutCubic)
    details.hide()
    details.setMaximumHeight(0)

    def finish():
        if button.isChecked():
            details.setMaximumHeight(16777215)
        else:
            details.hide()

    def toggle(expanded):
        animation.stop()
        start = details.height() if details.isVisible() else 0
        if expanded:
            details.show()
        else:
            first_field.mask_secret()
            focus = QApplication.focusWidget()
            if focus is not None and details.isAncestorOf(focus):
                button.setFocus()
        end = details.sizeHint().height() if expanded else 0
        if not api_motion_enabled(details) or not button.isVisible():
            finish()
            return
        animation.setStartValue(start)
        animation.setEndValue(end)
        animation.start()

    animation.finished.connect(finish)
    button.toggled.connect(toggle)


def create_api_rotation_widgets(
    self,
    *,
    api_key_env: str,
    model_env: str,
    api_base_env: str,
    current_values: dict,
):
    """Show masked slot summaries with their existing editors on demand."""
    layout = self.env_layout
    slot_keys = (api_key_env, model_env, api_base_env)
    slot_count = get_rotation_slot_count(current_values, slot_keys, default=1, maximum=API_ROTATION_UI_MAX_SLOTS)
    strategy_key = get_strategy_env_key(api_key_env)
    panel = QFrame(objectName="apiPanel")
    panel_layout = QVBoxLayout(panel)
    panel_layout.setContentsMargins(12, 12, 12, 12)
    panel_layout.setSpacing(5)
    layout.addWidget(panel, layout.rowCount(), 0, 1, 3)

    provider = "Gemini" if "GEMINI" in api_key_env else "OpenAI"
    toolbar = QHBoxLayout()
    toolbar.setSpacing(8)
    toolbar.addWidget(StrongBodyLabel(f'{self._t("API connection")} · {provider}'), 1)
    if strategy_key:
        strategy_name = self._t("API rotation strategy:")
        strategy_combo = QComboBox()
        strategy_combo.setAccessibleName(strategy_name)
        strategy_combo.setToolTip(strategy_name)
        for value in ROTATION_STRATEGIES:
            strategy_combo.addItem(self._t(f"api_rotation_strategy_{value}"), value)
        strategy_combo.setCurrentIndex(strategy_combo.findData(normalize_rotation_strategy(current_values.get(strategy_key))))
        strategy_combo.currentIndexChanged.connect(
            lambda _index: self.env_var_changed.emit(strategy_key, _get_env_widget_value(strategy_combo))
        )
        self.env_widgets[strategy_key] = (None, strategy_combo)
        toolbar.addWidget(strategy_combo)

    add_button = PushButton(self._t("+ Add API slot"))
    toolbar.addWidget(add_button)
    panel_layout.addLayout(toolbar)

    table_header = QFrame(objectName="apiTableHeader")
    header_grid = QGridLayout(table_header)
    _api_slot_columns(header_grid)
    for column, name in enumerate(("Order", "API Key", "Model", "API URL", "Status")):
        label = CaptionLabel(self._t(name))
        label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        header_grid.addWidget(label, 0, column)
    panel_layout.addWidget(table_header)

    def add_slot(index):
        slot_card = _ApiRotationSlotCard(api_key_env, index, slot_count)
        slot_card_layout = QVBoxLayout(slot_card)
        slot_card_layout.setContentsMargins(0, 0, 0, 0)
        slot_card_layout.setSpacing(4)
        summary = QGridLayout()
        _api_slot_columns(summary)
        slot_card_layout.addLayout(summary)

        order = QHBoxLayout()
        order.setSpacing(3)
        drag_handle = _ApiSlotDragHandle(slot_card)
        drag_handle.setToolTip(self._t("Drag to reorder API slots"))
        drag_handle.setEnabled(slot_count > 1)
        drag_handle.drag_requested.connect(slot_card.start_drag)
        order.addWidget(drag_handle)
        order.addWidget(CaptionLabel(str(index)), 1)
        summary.addLayout(order, 0, 0)
        slot_card.reorder_requested.connect(partial(_reorder_api_rotation_slot, self, slot_keys))

        key_summary, model_summary, base_summary = (_ApiSummaryLabel() for _ in range(3))
        for column, label in enumerate((key_summary, model_summary, base_summary), start=1):
            summary.addWidget(label, 0, column)
        status = CaptionLabel()
        status.setObjectName("apiStatus")
        summary.addWidget(status, 0, 4, Qt.AlignmentFlag.AlignLeft)

        actions = QHBoxLayout()
        actions.setSpacing(4)
        edit_button = ToolButton(FIF.EDIT)
        edit_button.setFixedSize(32, 32)
        edit_button.setCheckable(True)
        edit_button.setToolTip(self._t("Edit API slot"))
        edit_button.setAccessibleName(f'{self._t("Edit API slot")} {index}')
        actions.addWidget(edit_button)
        menu_button = ToolButton(FIF.MORE)
        menu_button.setFixedSize(32, 32)
        menu_button.setToolTip(self._t("API slot actions"))
        menu_button.setAccessibleName(self._t("API slot actions"))
        actions.addWidget(menu_button)
        summary.addLayout(actions, 0, 5)

        details = QWidget()
        slot_card_layout.addWidget(details)
        editor = QGridLayout(details)
        editor.setContentsMargins(12, 2, 12, 10)
        editor.setColumnStretch(1, 1)
        editor.setHorizontalSpacing(10)
        editor.setVerticalSpacing(8)
        fields = []
        for row, base_key in enumerate(slot_keys):
            key = get_indexed_env_key(base_key, index)
            label_text = self._t(("API Key", "Model", "API URL")[row])
            label = BodyLabel(label_text)
            widget, display_widget = _create_env_line_edit(self, base_key, current_values.get(key, ""))
            label.setBuddy(widget)
            widget.setAccessibleName(label_text)
            widget.textChanged.connect(partial(self._debounced_save_env_var, key))
            widget.editingFinished.connect(partial(self._flush_env_var_immediately, key))
            editor.addWidget(label, row, 0)
            editor.addWidget(display_widget, row, 1)
            _add_env_action_button(self, editor, row, key, base_key)
            self.env_widgets[key] = (label, widget)
            fields.append(widget)
        key_field, model_field, base_field = fields
        _api_slot_editor_toggle(details, edit_button, key_field)

        def update_summary():
            endpoint = _build_slot_status_endpoint(self, api_key_env, index)
            has_key = bool(key_field.text().strip())
            scope, _, _ = _split_env_key(api_key_env)
            uses_shared_key = endpoint is not None and not has_key and bool(scope)
            key_summary.set_summary(self._t("Shared API key") if uses_shared_key else ("••••••" if has_key else "—"))
            key_summary.setToolTip(self._t("Shared API key") if uses_shared_key else "")
            model = (endpoint.model_name if endpoint else model_field.text().strip()) or self._t("API default value")
            base = self._t("Custom API URL") if base_field.text().strip() else self._t("API default value")
            model_summary.set_summary(model)
            base_summary.set_summary(base)
            model_summary.setToolTip(model)
            state = ((get_api_status(endpoint) or {}).get("state") or "unchecked") if endpoint else "empty"
            if state == "cooldown" and not is_endpoint_unavailable(endpoint):
                state = "unchecked"
            status_text = self._t({
                "available": "API status connected",
                "cooldown": "API slot cooldown marker",
                "unavailable": "API slot unavailable marker",
                "empty": "API status no key",
            }.get(state, "API status unchecked"))
            status.setText(status_text)
            status.setToolTip(status_text)
            if status.property("state") != state:
                status.setProperty("state", state)
                status.style().unpolish(status)
                status.style().polish(status)

        for field in fields:
            field.textChanged.connect(update_summary)
        self._api_slot_summaries.append(update_summary)
        update_summary()

        def show_menu():
            menu = RoundMenu(parent=menu_button)

            def action(label, callback):
                item = QAction(self._t(label), menu)
                item.triggered.connect(callback)
                menu.addAction(item)

            if index > 1:
                action("Move API slot up", lambda: _reorder_api_rotation_slot(self, slot_keys, index, index - 1))
            if index < slot_count:
                action("Move API slot down", lambda: _reorder_api_rotation_slot(self, slot_keys, index, index + 1))
            endpoint = _build_slot_status_endpoint(self, api_key_env, index)
            if endpoint is not None and is_endpoint_unavailable(endpoint):
                action("Restore API channel", lambda: _restore_api_slot_status(self, endpoint))
            action("Delete", lambda: _confirm_delete_api_slot(self, slot_keys, index))
            menu.exec(menu_button.mapToGlobal(QPoint(0, menu_button.height())))

        menu_button.clicked.connect(show_menu)
        panel_layout.addWidget(slot_card)

        def open_editor():
            edit_button.setChecked(True)
            key_field.setFocus(Qt.FocusReason.OtherFocusReason)
            scroll = self.env_stack.currentWidget()
            if scroll.isAncestorOf(key_field):
                timer = QTimer(key_field)
                timer.setSingleShot(True)
                timer.timeout.connect(lambda: scroll.ensureWidgetVisible(key_field))
                timer.timeout.connect(timer.deleteLater)
                timer.start(180 if api_motion_enabled(key_field) else 0)

        self._api_slot_openers[get_indexed_env_key(api_key_env, index)] = open_editor
        return key_field

    key_fields = [add_slot(index) for index in range(1, slot_count + 1)]

    def add_next_slot():
        first_empty = next((index for index, field in enumerate(key_fields, 1) if not field.text().strip()), None)
        if first_empty is not None:
            self._api_slot_openers[get_indexed_env_key(api_key_env, first_empty)]()
            return
        next_index = slot_count + 1
        if next_index > API_ROTATION_UI_MAX_SLOTS:
            return
        flush_all_pending_env_vars(self)
        updates = {get_indexed_env_key(base_key, next_index): "" for base_key in slot_keys}
        if self.controller.config_service.save_env_vars(updates):
            self._refresh_env_api_groups(force=True)
            opener = self._api_slot_openers.get(get_indexed_env_key(api_key_env, next_index))
            if opener:
                opener()

    add_button.clicked.connect(add_next_slot)

    def update_add_button():
        add_button.setEnabled(slot_count < API_ROTATION_UI_MAX_SLOTS or any(not field.text().strip() for field in key_fields))

    for field in key_fields:
        field.textChanged.connect(update_add_button)
    self._api_slot_summaries.append(update_add_button)
    update_add_button()


def _confirm_delete_api_slot(self, slot_keys, index):
    from qfluentwidgets import MessageBox

    title = self._t("Delete API slot")
    dialog = MessageBox(title, f"{title} {index}?", self._dialog_parent())
    dialog.yesButton.setText(self._t("Delete"))
    dialog.cancelButton.setText(self._t("Cancel"))
    if dialog.exec():
        _delete_api_rotation_slot(self, slot_keys, index)


def _reorder_api_rotation_slot(
    self,
    slot_keys: tuple[str, str, str],
    source_index: int,
    target_index: int,
):
    """Persist a dragged card order by reindexing complete API slot values."""
    flush_all_pending_env_vars(self)

    config_service = self.controller.config_service
    current_values = config_service.load_env_vars()
    slot_count = get_rotation_slot_count(
        current_values,
        slot_keys,
        default=1,
        maximum=API_ROTATION_UI_MAX_SLOTS,
    )
    updates = _build_api_rotation_reorder_updates(
        current_values,
        slot_keys,
        source_index,
        target_index,
        slot_count,
    )
    if not updates:
        return
    if current_values.get(CONNECTIONS_ENV):
        order = list(range(1, slot_count + 1))
        order.insert(target_index - 1, order.pop(source_index - 1))
        store = ConnectionStore.read(current_values)
        store.remap_legacy_slots({
            get_indexed_env_key(slot_keys[0], old): get_indexed_env_key(slot_keys[0], new)
            for new, old in enumerate(order, 1)
        })
        updates[CONNECTIONS_ENV] = store.serialize()
    if not config_service.save_env_vars(updates):
        logger.error(
            "Failed to reorder API slots from %s to %s",
            source_index,
            target_index,
        )
        return

    self._env_api_groups_signature = None
    self._refresh_env_api_groups(force=True)
    self._refresh_api_feature_selectors()


def _delete_api_rotation_slot(self, slot_keys: tuple[str, str, str], slot_index: int):
    """Delete an API slot and compact later slots so cards stay consecutive."""
    flush_all_pending_env_vars(self)

    config_service = self.controller.config_service
    current_values = config_service.load_env_vars()
    slot_count = get_rotation_slot_count(
        current_values,
        slot_keys,
        default=1,
        maximum=API_ROTATION_UI_MAX_SLOTS,
    )
    slot_index = max(1, min(int(slot_index), slot_count))
    if current_values.get(CONNECTIONS_ENV):
        store = ConnectionStore.read(current_values)
        mapping = {get_indexed_env_key(slot_keys[0], slot_index): None}
        mapping.update({
            get_indexed_env_key(slot_keys[0], old): get_indexed_env_key(slot_keys[0], old - 1)
            for old in range(slot_index + 1, slot_count + 1)
        })
        store.remap_legacy_slots(mapping)
        config_service.save_env_var(CONNECTIONS_ENV, store.serialize())

    for index in range(slot_index, slot_count):
        for base_key in slot_keys:
            target_key = get_indexed_env_key(base_key, index)
            source_key = get_indexed_env_key(base_key, index + 1)
            if not target_key or not source_key:
                continue
            source_value = str(current_values.get(source_key, "") or "")
            if source_value:
                config_service.save_env_var(target_key, source_value)
            else:
                config_service.delete_env_vars([target_key])

    delete_keys = [
        key
        for base_key in slot_keys
        for key in [get_indexed_env_key(base_key, slot_count)]
        if key
    ]
    if delete_keys:
        config_service.delete_env_vars(delete_keys)

    self._env_api_groups_signature = None
    self._refresh_env_api_groups(force=True)
    self._refresh_api_feature_selectors()


def _build_slot_status_endpoint(self, api_key_env: str, slot_index: int) -> APIEndpoint | None:
    env_key = get_indexed_env_key(api_key_env, slot_index)
    if not env_key:
        return None
    translator_key = _get_current_translator_key(self)
    test_target, api_key, api_base, model = _resolve_api_context(self, env_key, translator_key)
    if not _is_test_item_configured(test_target, api_key, api_base):
        return None
    return _build_test_status_endpoint(self, env_key, test_target, api_key, api_base, model)


def _restore_api_slot_status(self, endpoint: APIEndpoint) -> None:
    clear_api_status(endpoint)
    _refresh_api_groups_after_dialog(self)


def _refresh_api_groups_after_dialog(self) -> None:
    for update in self._api_slot_summaries:
        update()
    if hasattr(self, "api_connections_page"):
        self.api_connections_page.update_statuses()
    reveal_api_content(self.env_stack.currentWidget().widget())


def get_env_default_placeholder(self, key: str) -> str:
    """返回环境变量输入框应显示的默认占位符。"""
    key_placeholder = self._t("placeholder_paste_key")
    token_placeholder = self._t("placeholder_paste_token")
    normalized_key = key.upper()
    slot_match = re.match(r"^(.+_(?:API_KEY|AUTH_KEY|TOKEN|API_BASE|BASE|MODEL))_\d+$", normalized_key)
    if slot_match:
        normalized_key = slot_match.group(1)

    default_placeholders = {
        "OCR_OPENAI_API_BASE": "https://api.openai.com/v1",
        "OCR_OPENAI_MODEL": "gpt-4o",
        "OCR_GEMINI_API_BASE": "https://generativelanguage.googleapis.com",
        "OCR_GEMINI_MODEL": "gemini-1.5-flash",
        "COLOR_OPENAI_API_BASE": "https://api.openai.com/v1",
        "COLOR_OPENAI_MODEL": "gpt-image-1",
        "COLOR_GEMINI_API_BASE": "https://generativelanguage.googleapis.com",
        "COLOR_GEMINI_MODEL": "gemini-2.0-flash-preview-image-generation",
        "RENDER_OPENAI_API_BASE": "https://api.openai.com/v1",
        "RENDER_OPENAI_MODEL": "gpt-image-1",
        "RENDER_GEMINI_API_BASE": "https://generativelanguage.googleapis.com",
        "RENDER_GEMINI_MODEL": "gemini-2.0-flash-preview-image-generation",
        "OPENAI_API_BASE": "https://api.openai.com/v1",
        "CUSTOM_OPENAI_API_BASE": "https://api.openai.com/v1",
        "GEMINI_API_BASE": "https://generativelanguage.googleapis.com",
        "SAKURA_API_BASE": "http://127.0.0.1:8080/v1",
        "SAKURA_DICT_PATH": "./dict/sakura_dict.txt",
        "OPENAI_MODEL": "gpt-4o",
        "CUSTOM_OPENAI_MODEL": "qwen2.5:7b",
        "GEMINI_MODEL": "gemini-1.5-flash-002",
        "GROQ_MODEL": "mixtral-8x7b-32768",
        "DEEPSEEK_MODEL": "deepseek-chat",
        "OPENAI_API_KEY": key_placeholder,
        "CUSTOM_OPENAI_API_KEY": key_placeholder,
        "GEMINI_API_KEY": key_placeholder,
        "GROQ_API_KEY": key_placeholder,
        "DEEPSEEK_API_KEY": key_placeholder,
        "DEEPL_AUTH_KEY": key_placeholder,
        "CAIYUN_TOKEN": token_placeholder,
    }
    exact_placeholder = default_placeholders.get(normalized_key)
    if exact_placeholder is not None:
        return exact_placeholder

    for prefix in ("OCR_", "COLOR_", "RENDER_"):
        if normalized_key.startswith(prefix):
            normalized_key = normalized_key[len(prefix):]
            break

    return default_placeholders.get(normalized_key, "")


def debounced_save_env_var(self, key: str, text: str):
    """立即更新内存；ConfigService 统一负责 250ms 合并落盘。"""
    self.env_var_changed.emit(key, text)


def flush_env_var_immediately(self, key: str):
    """兼容既有 editingFinished 接线；值已在 textChanged 时提交内存。"""


def flush_all_pending_env_vars(self, wait: bool = True):
    """先提交当前控件值，再按需等待 ConfigService 原子落盘。"""
    config_service = getattr(self.controller, "config_service", None)
    save_many = getattr(config_service, "save_env_vars", None)
    if callable(save_many):
        visible_values = {
            key: _get_env_widget_value(widget)
            for key, (_label, widget) in getattr(self, "env_widgets", {}).items()
        }
        if visible_values:
            save_many(visible_values)
    flush = getattr(config_service, "flush_pending_writes", None)
    if wait and callable(flush):
        flush()


API_FEATURE_SELECTOR_SPECS = [
    ("env_translation_feature_label", "env_translation_feature_combo", "label_translator", "translator.translator", "translator"),
    ("env_ocr_feature_label", "env_ocr_feature_combo", "label_ocr", "ocr.ocr", "ocr"),
    ("env_color_feature_label", "env_color_feature_combo", "label_colorizer", "colorizer.colorizer", "colorizer"),
    ("env_render_feature_label", "env_render_feature_combo", "label_renderer", "render.renderer", "renderer"),
]
API_FEATURE_SELECTOR_BY_SECTION = {
    "translation": API_FEATURE_SELECTOR_SPECS[0],
    "ocr": API_FEATURE_SELECTOR_SPECS[1],
    "color": API_FEATURE_SELECTOR_SPECS[2],
    "render": API_FEATURE_SELECTOR_SPECS[3],
}


def _normalize_config_value(value) -> str:
    return str(getattr(value, "value", value) or "").strip()


def _resolve_config_value(config, full_key: str):
    current = config
    for part in str(full_key or "").split("."):
        current = getattr(current, part, None)
        if current is None:
            return ""
    return _normalize_config_value(current)


def _populate_api_feature_selector(self, label, combo, label_key: str, setting_key: str, options_key: str):
    config = self.controller.config_service.get_config()
    label.setText(self._t(label_key))
    combo.setAccessibleName(label.text())
    current_value = _resolve_config_value(config, setting_key)
    options = self.controller.get_options_for_key(options_key) or []
    display_map = self.controller.get_display_mapping(options_key) or {}

    combo.blockSignals(True)
    try:
        combo.clear()
        for option in options:
            text = display_map.get(option, option)
            if setting_key == "render.renderer" and option == "default":
                text = self._t("Local Qt renderer")
            combo.addItem(text, option)
        index = combo.findData(current_value)
        if index >= 0:
            combo.setCurrentIndex(index)
    finally:
        combo.blockSignals(False)


def create_api_feature_selector_row(self, section_key: str):
    """Create the feature selector row inside an API Management tab form."""
    spec = API_FEATURE_SELECTOR_BY_SECTION.get(section_key)
    if not spec or not hasattr(self, "env_layout"):
        return
    label_attr, combo_attr, label_key, setting_key, options_key = spec
    row = self.env_layout.rowCount()

    label = StrongBodyLabel(self._t(label_key))
    combo = QComboBox()
    combo.setMinimumWidth(140)
    combo.setAccessibleName(label.text())
    label.setBuddy(combo)
    combo._api_feature_setting_key = setting_key
    combo._api_feature_options_key = options_key
    combo.currentIndexChanged.connect(lambda _idx, widget=combo: self._on_api_feature_combo_changed(widget))

    test_button = ApiActionButton(self._t("Test Current Tab"))
    test_button.clicked.connect(lambda _checked=False, key=section_key: self._on_test_current_api_section_clicked(key))

    setattr(self, label_attr, label)
    setattr(self, combo_attr, combo)
    self.env_layout.addWidget(label, row, 0, Qt.AlignmentFlag.AlignLeft)
    self.env_layout.addWidget(combo, row, 1)
    self.env_layout.addWidget(test_button, row, 2)
    _populate_api_feature_selector(self, label, combo, label_key, setting_key, options_key)


def refresh_api_feature_selectors(self):
    """Refresh API Management page feature selectors from the current config."""
    for label_attr, combo_attr, label_key, setting_key, options_key in API_FEATURE_SELECTOR_SPECS:
        label = getattr(self, label_attr, None)
        combo = getattr(self, combo_attr, None)
        if label is None or combo is None:
            continue
        _populate_api_feature_selector(self, label, combo, label_key, setting_key, options_key)


def on_api_feature_combo_changed(self, combo):
    """Handle feature selector changes inside API Management tabs."""
    if combo is None:
        return
    setting_key = getattr(combo, "_api_feature_setting_key", None)
    value = combo.currentData()
    if not setting_key or value is None:
        return
    self.setting_changed.emit(str(setting_key), str(value))
    _schedule_api_feature_refresh(self)


def _schedule_api_feature_refresh(self) -> None:
    """合并 API 分组 + 功能选择器刷新为一个可重启的去抖定时器。"""
    timer = getattr(self, "_api_feature_refresh_timer", None)
    if timer is None:
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(120)

        def _do_refresh():
            self._refresh_env_api_groups()
            refresh_api_feature_selectors(self)

        timer.timeout.connect(_do_refresh)
        self._api_feature_refresh_timer = timer
    timer.start()


def _detect_test_target(env_key: str, translator_key: str) -> str:
    scope, provider, _ = _split_env_key(env_key)

    scoped_targets = {
        ("OCR_", "OPENAI"): "openai_ocr",
        ("OCR_", "GEMINI"): "gemini_ocr",
        ("COLOR_", "OPENAI"): "openai_colorizer",
        ("COLOR_", "GEMINI"): "gemini_colorizer",
        ("RENDER_", "OPENAI"): "openai_renderer",
        ("RENDER_", "GEMINI"): "gemini_renderer",
    }
    target = scoped_targets.get((scope, provider))
    if target:
        return target

    provider_targets = {
        "OPENAI": "openai",
        "CUSTOM_OPENAI": "custom_openai",
        "DEEPSEEK": "deepseek",
        "GROQ": "groq",
        "GEMINI": "gemini",
        "SAKURA": "sakura",
    }
    target = provider_targets.get(provider)
    if target:
        return target

    normalized_translator_key = (translator_key or "").strip().lower()
    return normalized_translator_key or "openai"


def _get_api_address_example(api_type: str) -> str:
    normalized = (api_type or "").lower()
    if "gemini" in normalized:
        return "https://generativelanguage.googleapis.com"
    if "deepseek" in normalized:
        return "https://api.deepseek.com"
    if "groq" in normalized:
        return "https://api.groq.com/openai/v1"
    if "sakura" in normalized:
        return "http://127.0.0.1:8080/v1"
    return "https://api.openai.com/v1"


def _wrap_error_text(message: str, width: int = 60) -> str:
    wrapped_lines: list[str] = []
    for line in str(message or "").splitlines():
        if not line:
            wrapped_lines.append("")
            continue
        wrapped_lines.extend(
            textwrap.wrap(
                line,
                width=width,
                break_long_words=True,
                break_on_hyphens=False,
            )
            or [""]
        )
    return "\n".join(wrapped_lines)


def _format_test_connection_error(self, api_type: str, message: str) -> str:
    raw_message = str(message or "").strip()
    analysis_message = raw_message
    for prefix in ("api connection failed:", "connection failed:"):
        if analysis_message.lower().startswith(prefix):
            analysis_message = analysis_message[len(prefix):].strip()
            break
    error_lower = analysis_message.lower()

    network_keywords = (
        "connection",
        "connect",
        "failed to connect",
        "could not connect to server",
        "cannot connect to host",
        "connection refused",
        "connection reset",
        "connection timed out",
        "network",
        "timeout",
        "timed out",
        "timed out after",
        "curl: (7)",
        "curl: (28)",
        "dns",
        "host",
        "hostname",
        "getaddrinfo",
        "name or service not known",
        "no address associated with hostname",
        "nodename nor servname provided",
        "failed to resolve",
        "temporary failure in name resolution",
    )

    service_keywords = (
        "502",
        "503",
        "504",
        "service unavailable",
        "server error",
        "bad gateway",
        "gateway timeout",
        "upstream",
        "overloaded",
        "distributor",
        "channel",
        "unavailable",
        "not available",
    )

    is_network_error = any(keyword in error_lower for keyword in network_keywords)
    is_service_error = any(keyword in error_lower for keyword in service_keywords)

    if is_network_error:
        friendly_message = self._t("api_test_error_network")
    elif is_service_error:
        friendly_message = self._t("api_test_error_service")
    else:
        friendly_message = self._t("api_test_error_config")

    friendly_message += "\n\n" + self._t(
        "api_test_error_address_example",
        address=_get_api_address_example(api_type),
    )
    if raw_message:
        friendly_message += "\n\n" + self._t(
            "api_test_error_raw",
            error=_wrap_error_text(raw_message),
        )

    return friendly_message


def _show_api_error_dialog(parent, title: str, heading: str, details: str) -> None:
    from PyQt6.QtWidgets import QMessageBox

    from ui.secondary_pages.themed_message_box import show_error_dialog

    show_error_dialog(parent, title, heading, details, icon=QMessageBox.Icon.Critical)


def _show_api_success_dialog(parent, title: str, heading: str, details: str) -> None:
    from PyQt6.QtWidgets import QMessageBox

    from ui.secondary_pages.themed_message_box import show_error_dialog

    show_error_dialog(parent, title, heading, details, icon=QMessageBox.Icon.Information)


def _split_env_key(env_key: str) -> tuple[str, str, str]:
    normalized_key = (env_key or "").upper()
    scope = ""
    for prefix in ("OCR_", "COLOR_", "RENDER_"):
        if normalized_key.startswith(prefix):
            scope = prefix
            normalized_key = normalized_key[len(prefix):]
            break

    for provider in ("CUSTOM_OPENAI", "OPENAI", "GEMINI", "DEEPSEEK", "GROQ", "SAKURA"):
        provider_prefix = f"{provider}_"
        if normalized_key.startswith(provider_prefix):
            field = normalized_key[len(provider_prefix):]
            return scope, provider, field

    return scope, "", normalized_key


def _build_related_env_key(scope: str, provider: str, field: str) -> str | None:
    if not provider:
        return None
    return f"{scope}{provider}_{field}"


def _split_slot_field(field: str) -> tuple[str, int]:
    match = re.match(r"^(API_KEY|AUTH_KEY|TOKEN|API_BASE|BASE|MODEL)_(\d+)$", field or "")
    if not match:
        return field, 1
    try:
        return match.group(1), int(match.group(2))
    except ValueError:
        return match.group(1), 1


def _build_related_slot_env_key(scope: str, provider: str, field: str, slot_index: int) -> str | None:
    base_key = _build_related_env_key(scope, provider, field)
    return get_indexed_env_key(base_key, slot_index)


def _read_env_widget_value(self, env_key: str | None) -> str | None:
    if not env_key:
        return None
    pair = self.env_widgets.get(env_key)
    if pair:
        return _get_env_widget_value(pair[1]).strip() or None
    try:
        return str(self.controller.config_service.load_env_vars().get(env_key, "") or "").strip() or None
    except Exception:
        return None


def _read_env_candidates(self, *env_keys: str | None) -> str | None:
    for env_key in env_keys:
        value = _read_env_widget_value(self, env_key)
        if value:
            return value
    return None


def _resolve_api_context(self, env_key: str, translator_key: str) -> tuple[str, str | None, str | None, str | None]:
    test_target = _detect_test_target(env_key, translator_key)
    scope, provider, field = _split_env_key(env_key)
    base_field, slot_index = _split_slot_field(field)

    api_key = None
    if base_field in ("API_KEY", "AUTH_KEY", "TOKEN"):
        api_key = _read_env_candidates(
            self,
            env_key,
            _build_related_slot_env_key("", provider, "API_KEY", slot_index) if scope else None,
            _build_related_slot_env_key("", provider, "AUTH_KEY", slot_index) if scope else None,
            _build_related_slot_env_key("", provider, "TOKEN", slot_index) if scope else None,
        )
    else:
        api_key = _read_env_candidates(
            self,
            *[
                _build_related_slot_env_key(scope, provider, candidate_field, slot_index)
                for candidate_field in ("API_KEY", "AUTH_KEY", "TOKEN")
            ],
            *(
                [
                    _build_related_slot_env_key("", provider, candidate_field, slot_index)
                    for candidate_field in ("API_KEY", "AUTH_KEY", "TOKEN")
                ]
                if scope
                else []
            ),
        )

    api_base = _read_env_candidates(
        self,
        *[
            _build_related_slot_env_key(scope, provider, candidate_field, slot_index)
            for candidate_field in ("API_BASE", "BASE")
        ],
        *(
            [
                _build_related_slot_env_key("", provider, candidate_field, slot_index)
                for candidate_field in ("API_BASE", "BASE")
            ]
            if scope
            else []
        ),
    )

    model = _read_env_candidates(
        self,
        _build_related_slot_env_key(scope, provider, "MODEL", slot_index),
        _build_related_slot_env_key("", provider, "MODEL", slot_index) if scope else None,
    )
    return test_target, api_key, api_base, model


def _test_target_status_identity(test_target: str) -> tuple[str, str] | None:
    normalized = (test_target or "").strip().lower()
    target_map = {
        "openai": ("translator", "openai"),
        "openai_hq": ("translator", "openai"),
        "gemini": ("translator", "gemini"),
        "gemini_hq": ("translator", "gemini"),
        "openai_ocr": ("ocr", "openai"),
        "gemini_ocr": ("ocr", "gemini"),
        "openai_colorizer": ("colorizer", "openai"),
        "gemini_colorizer": ("colorizer", "gemini"),
        "openai_renderer": ("renderer", "openai"),
        "gemini_renderer": ("renderer", "gemini"),
    }
    return target_map.get(normalized)


def _build_test_status_endpoint(
    self,
    env_key: str,
    test_target: str,
    api_key: str | None,
    api_base: str | None,
    model: str | None,
) -> APIEndpoint | None:
    identity = _test_target_status_identity(test_target)
    if not identity:
        return None

    feature, provider = identity
    _scope, _provider, field = _split_env_key(env_key)
    _base_field, slot_index = _split_slot_field(field)
    base_url = (api_base or _get_api_address_example(test_target)).rstrip("/")
    model_name = (model or "").strip()
    status_api_key = api_key
    if "openai" in (test_target or "").strip().lower():
        status_api_key = resolve_openai_compatible_api_key(api_key, base_url)
    status_key = make_endpoint_status_key(
        feature,
        provider,
        slot_index,
        base_url,
        model_name,
        api_key=status_api_key,
    )
    return APIEndpoint(
        feature=feature,
        provider=provider,
        slot=slot_index,
        api_key=status_api_key,
        base_url=base_url,
        model_name=model_name,
        status_key=status_key,
        label=f"{provider} #{slot_index}",
    )


def _is_test_item_configured(test_target: str, api_key: str | None, api_base: str | None) -> bool:
    if str(api_key or "").strip():
        return True
    normalized = (test_target or "").strip().lower()
    if "sakura" in normalized:
        return bool(str(api_base or "").strip())
    return "openai" in normalized and bool(resolve_openai_compatible_api_key("", api_base or ""))


def _get_current_translator_key(self) -> str:
    combo = getattr(self, "env_translation_feature_combo", None) or getattr(self, "translator_combo", None)
    if combo is not None:
        data = combo.currentData() if hasattr(combo, "currentData") else None
        if data:
            return str(data)
        display_map = self.controller.get_display_mapping("translator") or {}
        reverse_map = {v: k for k, v in display_map.items()}
        current_text = combo.currentText() if hasattr(combo, "currentText") else ""
        return reverse_map.get(current_text, str(current_text or "").lower())
    return _resolve_config_value(self.controller.config_service.get_config(), "translator.translator")


def _translation_pool_test_items(endpoints):
    return [
        {"label": endpoint.label, "test_target": "openai", "api_key": endpoint.api_key,
         "api_base": endpoint.base_url, "model": endpoint.model_name, "endpoint": endpoint}
        for endpoint in endpoints
    ]


def _collect_api_test_items(self, section_key: str, *, include_pool=True) -> list[dict]:
    section_scopes = {
        "translation": "",
        "ocr": "OCR_",
        "color": "COLOR_",
        "render": "RENDER_",
    }
    expected_scope = section_scopes.get(section_key)
    translator_key = _get_current_translator_key(self)
    if include_pool and section_key == "translation" and translator_key in {"openai", "openai_hq", "gemini", "gemini_hq"}:
        pool = desktop_translation_candidates(self.controller.config_service.get_config())
        if pool:
            return _translation_pool_test_items(pool)
    items: list[dict] = []
    seen: set[str] = set()

    if section_key == "translation" and (translator_key or "").strip().lower() == "sakura":
        api_base = _read_env_widget_value(self, "SAKURA_API_BASE")
        if _is_test_item_configured("sakura", None, api_base):
            items.append(
                {
                    "label": _display_env_label(self, "SAKURA_API_BASE"),
                    "test_target": "sakura",
                    "api_key": None,
                    "api_base": api_base,
                    "model": None,
                    "endpoint": None,
                }
            )

    for key in list(self.env_widgets.keys()):
        scope, provider, field = _split_env_key(key)
        base_field, slot_index = _split_slot_field(field)
        if base_field not in ("API_KEY", "AUTH_KEY", "TOKEN"):
            continue
        if scope != expected_scope:
            continue

        test_target, api_key, api_base, model = _resolve_api_context(self, key, translator_key)
        if not _is_test_item_configured(test_target, api_key, api_base):
            continue
        status_endpoint = _build_test_status_endpoint(self, key, test_target, api_key, api_base, model)
        if status_endpoint is None:
            continue
        unique_key = f"{status_endpoint.feature}:{status_endpoint.provider}:{status_endpoint.slot}"
        if unique_key in seen:
            continue
        seen.add(unique_key)
        label_key = _build_related_env_key(scope, provider, base_field) or key
        items.append(
            {
                "label": _display_env_label(self, label_key, slot_index),
                "test_target": test_target,
                "api_key": api_key,
                "api_base": api_base,
                "model": model,
                "endpoint": status_endpoint,
            }
        )
    return items


def _collect_required_api_candidate_groups(self, section_key: str) -> dict[tuple[str, str], str]:
    section_scopes = {
        "translation": "",
        "ocr": "OCR_",
        "color": "COLOR_",
        "render": "RENDER_",
    }
    expected_scope = section_scopes.get(section_key)
    translator_key = _get_current_translator_key(self)
    groups: dict[tuple[str, str], str] = {}
    for key in list(self.env_widgets.keys()):
        scope, provider, field = _split_env_key(key)
        base_field, slot_index = _split_slot_field(field)
        if scope != expected_scope or base_field not in ("API_KEY", "AUTH_KEY", "TOKEN"):
            continue
        identity = _test_target_status_identity(_detect_test_target(key, translator_key))
        if identity is None:
            continue
        label_key = _build_related_env_key(scope, provider, base_field) or key
        groups[identity] = _display_env_label(self, label_key, include_index=False)
    return groups


def validate_api_candidate_availability(self, config=None) -> bool:
    from PyQt6.QtWidgets import QMessageBox

    flush_all_pending_env_vars(self)
    if hasattr(self, "_refresh_env_api_groups"):
        self._refresh_env_api_groups(force=True)

    blocked: list[str] = []
    blocked_groups: list[tuple[str, str]] = []
    config = config if config is not None else self.controller.config_service.get_config()
    translator_key = _resolve_config_value(config, "translator.translator")
    for section_key in ("translation", "ocr", "color", "render"):
        if section_key == "translation" and translator_key in {"openai", "openai_hq", "gemini", "gemini_hq"}:
            pool = desktop_translation_candidates(config)
            if pool:
                if not iter_api_candidates(pool, "failover"):
                    blocked.append(self._t("All API keys"))
                    blocked_groups.append(("translator", "pool"))
                continue
        required_groups = _collect_required_api_candidate_groups(self, section_key)
        if not required_groups:
            continue

        grouped_endpoints: dict[tuple[str, str], list[APIEndpoint]] = {}
        for item in _collect_api_test_items(self, section_key, include_pool=False):
            endpoint = item.get("endpoint")
            if endpoint is None:
                continue
            grouped_endpoints.setdefault((endpoint.feature, endpoint.provider), []).append(endpoint)

        for group_key, label in required_groups.items():
            endpoints = tuple(grouped_endpoints.get(group_key, []))
            if not endpoints or not iter_api_candidates(endpoints, "failover"):
                blocked.append(label)
                blocked_groups.append(group_key)

    if not blocked:
        return True

    details = "\n".join(f"- {label}" for label in dict.fromkeys(blocked))
    log_message = "; ".join(
        f"feature={feature}, provider={provider}"
        for feature, provider in dict.fromkeys(blocked_groups)
    )
    if hasattr(self.controller, "_ui_log"):
        self.controller._ui_log(f"No available API candidates; translation was not started: {log_message}", "WARNING")
    QMessageBox.warning(
        self._dialog_parent(),
        self._t("API candidate availability failed"),
        self._t("API candidate availability failed details", details=details),
    )
    return False


def _format_api_batch_result_text(self, results: list[dict]) -> str:
    lines = []
    for item in results:
        if item.get("success"):
            continue
        state_text = self._t("API test unavailable")
        lines.append(f"[{state_text}] {item.get('label') or item.get('test_target')}")
        message = str(item.get("message") or "").strip()
        if message:
            lines.append(_wrap_error_text(message, width=100))
        lines.append("")
    return "\n".join(lines).rstrip() or self._t("No unavailable API")


def _show_api_batch_test_results(self, results: list[dict]) -> None:
    from PyQt6.QtWidgets import QMessageBox

    from ui.secondary_pages.themed_message_box import show_error_dialog

    available = sum(1 for item in results if item.get("success"))
    unavailable = len(results) - available
    heading = self._t(
        "API batch test summary",
        total=len(results),
        available=available,
        unavailable=unavailable,
    )
    show_error_dialog(
        self._dialog_parent(),
        self._t("API Batch Test Results"),
        heading,
        _format_api_batch_result_text(self, results),
        icon=QMessageBox.Icon.Information if unavailable == 0 else QMessageBox.Icon.Warning,
    )


def _run_api_batch_test(self, items: list[dict]):
    import asyncio

    from ui.secondary_pages.themed_message_box import themed_information
    from ui.secondary_pages.themed_progress_dialog import create_progress_dialog

    if not items:
        themed_information(self._dialog_parent(), self._t("API Batch Test"), self._t("No API channels to test"))
        return

    if _is_managed_thread_running(self, "api_batch_test"):
        return

    concurrency = 3
    progress = create_progress_dialog(
        self._dialog_parent(),
        self._t("API Batch Test"),
        self._t("Testing API channels", count=len(items), concurrency=concurrency),
        self._t("Cancel"),
    )
    progress.show()

    async def run_all_tests():
        semaphore = asyncio.Semaphore(concurrency)

        async def run_one(item: dict) -> dict:
            async with semaphore:
                embedding = item.get("embedding_connection")
                if embedding is not None:
                    try:
                        await asyncio.to_thread(embedding.embed, ["MangaT embedding connection test."])
                        success, message = True, ""
                    except (OSError, ValueError, KeyError, TypeError, IndexError, OverflowError):
                        success, message = False, self._t("Embedding connection did not return valid vectors")
                else:
                    try:
                        success, message = await self.controller.test_api_connection_async(
                            item["test_target"],
                            item.get("api_key"),
                            item.get("api_base"),
                            item.get("model"),
                        )
                    except Exception as exc:
                        success, message = False, str(exc)

                endpoint = item.get("endpoint")
                if endpoint is not None:
                    if success:
                        record_api_success(endpoint)
                    else:
                        record_api_failure(endpoint, Exception(str(message or "")))

                result = dict(item)
                result["success"] = success
                result["message"] = message
                return result

        return await asyncio.gather(*(run_one(item) for item in items))

    def on_finished(results, error):
        if error is not None:
            results = []
            for item in items:
                result = dict(item)
                result["success"] = False
                result["message"] = str(error)
                results.append(result)
        _show_api_batch_test_results(self, results)
        _refresh_api_groups_after_dialog(self)

    _start_managed_api_task(
        self,
        "api_batch_test",
        run_all_tests(),
        progress,
        on_finished,
    )


def on_test_current_api_section_clicked(self, section_key: str):
    flush_all_pending_env_vars(self)
    _run_api_batch_test(self, _collect_api_test_items(self, section_key))


def on_open_custom_api_params_file(self):
    """打开自定义 API 参数编辑器。"""
    from manga_translator.custom_api_params import (
        ensure_custom_api_params_file,
        get_custom_api_params_path,
    )

    try:
        config_path = ensure_custom_api_params_file(get_custom_api_params_path())
    except Exception as e:
        from PyQt6.QtWidgets import QMessageBox

        QMessageBox.warning(self._dialog_parent(), self._t("Error"), f"创建配置文件失败: {e}")
        return

    try:
        from ui.secondary_pages.custom_api_params_editor import (
            CustomApiParamsEditorDialog,
        )

        dialog = CustomApiParamsEditorDialog(config_path, t_func=self._t, parent=self._dialog_parent())
        dialog.exec()
    except Exception as e:
        from PyQt6.QtWidgets import QMessageBox

        QMessageBox.warning(self._dialog_parent(), self._t("Error"), f"打开编辑器失败: {e}")


def on_test_api_clicked(self, key: str):
    """测试API连接。"""
    flush_all_pending_env_vars(self)

    from ui.secondary_pages.themed_progress_dialog import create_progress_dialog

    if key not in self.env_widgets:
        return

    if _is_managed_thread_running(self, "api_test"):
        return

    translator_key = _get_current_translator_key(self)
    test_target, api_key, api_base, model = _resolve_api_context(self, key, translator_key)
    status_endpoint = _build_test_status_endpoint(self, key, test_target, api_key, api_base, model)

    progress = create_progress_dialog(
        self._dialog_parent(),
        self._t("Testing"),
        self._t("Testing API connection, please wait..."),
        self._t("Cancel"),
    )
    progress.show()

    def on_test_finished(result, error):
        if error is not None:
            success, message = False, str(error)
        else:
            success, message = result
        if status_endpoint is not None:
            if success:
                record_api_success(status_endpoint)
            else:
                record_api_failure(status_endpoint, Exception(str(message or "")))
        if success:
            success_details = _wrap_error_text(message) if message else self._t("API connection test successful!")
            _show_api_success_dialog(
                self._dialog_parent(),
                self._t("Success"),
                self._t("API connection test successful!"),
                success_details,
            )
        else:
            friendly_message = _format_test_connection_error(self, test_target, message)
            _show_api_error_dialog(
                self._dialog_parent(),
                self._t("Error"),
                self._t("API connection test failed"),
                friendly_message,
            )
        if status_endpoint is not None:
            _refresh_api_groups_after_dialog(self)

    _start_managed_api_task(
        self,
        "api_test",
        self.controller.test_api_connection_async(test_target, api_key, api_base, model),
        progress,
        on_test_finished,
    )


def on_get_models_clicked(self, key: str):
    """获取可用模型列表。"""
    flush_all_pending_env_vars(self)
    from PyQt6.QtWidgets import QMessageBox

    from ui.secondary_pages.model_selector_dialog import ModelSelectorDialog
    from ui.secondary_pages.themed_progress_dialog import create_progress_dialog

    if _is_managed_thread_running(self, "get_models"):
        return

    translator_key = _get_current_translator_key(self)
    model_api_type, api_key, api_base, _ = _resolve_api_context(self, key, translator_key)

    progress = create_progress_dialog(
        self._dialog_parent(),
        self._t("Get Models"),
        self._t("Fetching models, please wait..."),
        self._t("Cancel"),
    )
    progress.show()

    def on_get_models_finished(result, error):
        if error is not None:
            success, models, message = False, [], str(error)
        else:
            success, models, message = result
        if success:
            if models:
                selected_model, ok = ModelSelectorDialog.get_model(
                    models,
                    self._t("Select Model"),
                    self._t("Available models:"),
                    parent=self._dialog_parent(),
                    t_func=self._t,
                )
                if ok and selected_model and key in self.env_widgets:
                    _, widget = self.env_widgets[key]
                    widget.setText(selected_model)
                    self.env_var_changed.emit(key, selected_model)
            else:
                QMessageBox.warning(self._dialog_parent(), self._t("Warning"), self._t("No models available"))
        else:
            friendly_message = _format_test_connection_error(self, model_api_type, message)
            _show_api_error_dialog(
                self._dialog_parent(),
                self._t("Error"),
                self._t("Failed to get models"),
                friendly_message,
            )

    _start_managed_api_task(
        self,
        "get_models",
        self.controller.get_available_models_async(model_api_type, api_key, api_base),
        progress,
        on_get_models_finished,
    )


def refresh_preset_list(self):
    """刷新预设列表。"""
    if not hasattr(self, "preset_combo"):
        return

    current_name = self.preset_combo.currentData()
    current_index = self.preset_combo.currentIndex()

    pending_preset_change = None
    self.preset_combo.blockSignals(True)
    try:
        self.preset_combo.clear()

        presets = self.controller.get_presets_list()
        if not presets:
            self.controller.save_preset(DEFAULT_PRESET_NAME, copy_current=False)
            presets = self.controller.get_presets_list()

        if presets:
            for name in presets:
                label = self._t("API default value") if name == DEFAULT_PRESET_NAME else name
                self.preset_combo.addItem(label, name)

            if current_name in presets:
                self.preset_combo.setCurrentIndex(self.preset_combo.findData(current_name))
            else:
                new_index = max(0, min(current_index, len(presets) - 1))
                self.preset_combo.setCurrentIndex(new_index)
                if current_name is not None:
                    pending_preset_change = self.preset_combo.currentData()
    finally:
        self.preset_combo.blockSignals(False)
    if hasattr(self, "delete_preset_button"):
        self.delete_preset_button.setEnabled(
            self.preset_combo.currentData() not in (None, DEFAULT_PRESET_NAME)
        )


    if pending_preset_change is not None:
        self._on_preset_changed(pending_preset_change)


def on_add_preset_clicked(self):
    """添加新预设。"""
    from PyQt6.QtWidgets import QMessageBox

    from ui.secondary_pages.themed_text_input_dialog import themed_get_text

    preset_name, ok = themed_get_text(
        self._dialog_parent(),
        title=self._t("Add Preset"),
        label=self._t("Enter preset name:"),
        ok_text=self._t("OK"),
        cancel_text=self._t("Cancel"),
    )

    if ok and preset_name:
        preset_name = preset_name.strip()
        if not preset_name:
            QMessageBox.warning(self._dialog_parent(), self._t("Warning"), self._t("Preset name cannot be empty"))
            return

        existing_presets = self.controller.get_presets_list()
        if preset_name in existing_presets:
            reply = QMessageBox.question(
                self._dialog_parent(),
                self._t("Confirm"),
                self._t("Preset '{name}' already exists. Overwrite?", name=preset_name),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return

        success = self.controller.save_preset(preset_name, copy_current=False)
        if success:
            self._refresh_preset_list()
            self.preset_combo.setCurrentIndex(self.preset_combo.findData(preset_name))
        else:
            QMessageBox.critical(self._dialog_parent(), self._t("Error"), self._t("Failed to create preset"))


def on_delete_preset_clicked(self):
    """删除选中的预设。"""
    from PyQt6.QtWidgets import QMessageBox

    preset_name = self.preset_combo.currentData()
    if not preset_name:
        QMessageBox.warning(self._dialog_parent(), self._t("Warning"), self._t("Please select a preset to delete"))
        return
    if preset_name == DEFAULT_PRESET_NAME:
        return


    reply = QMessageBox.question(
        self._dialog_parent(),
        self._t("Confirm"),
        self._t("Are you sure you want to delete preset '{name}'?", name=preset_name),
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
    )

    if reply == QMessageBox.StandardButton.Yes:
        success = self.controller.delete_preset(preset_name)
        if success:
            self._refresh_preset_list()
            QMessageBox.information(self._dialog_parent(), self._t("Success"), self._t("Preset deleted successfully"))
        else:
            QMessageBox.critical(self._dialog_parent(), self._t("Error"), self._t("Failed to delete preset"))


def on_preset_changed(self, new_preset_name: str):
    """切换预设时加载新预设。"""
    flush_all_pending_env_vars(self)
    if not new_preset_name:
        return

    old_preset_name = getattr(self, "_current_preset_name", "")
    if old_preset_name == new_preset_name:
        return

    if old_preset_name:
        existing_presets = self.controller.get_presets_list()
        if old_preset_name in existing_presets:
            self.controller.save_preset(old_preset_name, copy_current=True)

    success = self.controller.load_preset(new_preset_name)
    if not success:
        if old_preset_name:
            self.preset_combo.blockSignals(True)
            try:
                self.preset_combo.setCurrentIndex(self.preset_combo.findData(old_preset_name))
            finally:
                self.preset_combo.blockSignals(False)
        return
    self._current_preset_name = new_preset_name
    self.controller.config_service.set_current_preset(new_preset_name)

    current_env_values = self.config_service.load_env_vars()
    for key, (label, widget) in self.env_widgets.items():
        new_value = current_env_values.get(key, "")
        widget.blockSignals(True)
        try:
            if hasattr(widget, "mask_secret"):
                widget.mask_secret()
            _set_env_widget_value(widget, new_value, key=key)
            if isinstance(widget, FluentLineEdit):
                widget.setPlaceholderText(self._get_env_default_placeholder(key))
        finally:
            widget.blockSignals(False)
    self._refresh_env_api_groups()
    self._refresh_api_feature_selectors()
    reveal_api_content(self.env_stack.currentWidget().widget())


def update_output_path_display(self, path: str):
    """更新输出目录输入框显示。"""
    self.output_folder_input.setText(path)


def trigger_add_files(self):
    """触发添加文件对话框。"""
    last_dir = self.controller.get_last_open_dir()
    archive_patterns = "*.pdf *.epub *.cbz *.cbr *.zip"
    file_paths, _ = QFileDialog.getOpenFileNames(
        self._dialog_parent(),
        self._t("Add Files"),
        last_dir,
        f"{self._t('All supported files')} ({IMAGE_FILE_DIALOG_PATTERNS} {archive_patterns});;"
        f"{self._t('Images')} ({IMAGE_FILE_DIALOG_PATTERNS});;"
        f"{self._t('PDF files')} (*.pdf);;"
        f"{self._t('EPUB files')} (*.epub);;"
        f"{self._t('Comic archives')} (*.cbz *.cbr *.zip)",
    )
    if file_paths:
        self.controller.add_files(file_paths)
        new_dir = os.path.dirname(file_paths[0])
        self.controller.set_last_open_dir(new_dir)
