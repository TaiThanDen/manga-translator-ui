"""
替换规则管理页面 - 可视化编辑 text_replacements.yaml
基于 BaseYamlRuleEditorPanel 抽象基类实现，支持通用/横排/竖排三分组与表格/源码双模式。
"""

from __future__ import annotations

import re
import sys
from typing import Callable, List, Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    CaptionLabel,
    PlainTextEdit,
    PushButton as QPushButton,
    SimpleCardWidget,
    TableWidget as QTableWidget,
)

from ui.secondary_pages.base_rule_editor import (
    BaseYamlRuleEditorPanel,
    YamlHighlighter,
    _fixed_width_font,
)


# Existing installations can still have the original bundled notes.
_LEGACY_DEFAULT_COMMENTS = {
    "统一中点符号": "Normalize middle dots",
    "三个英文句号转换为一个省略号": "Replace three periods with an ellipsis",
    "竖排多余空白压缩为单个": "Collapse repeated whitespace in vertical text",
    "方块括号竖排形字形覆盖差，归一回全角走旋转": "Use full-width square brackets for rotation when vertical glyph coverage is poor",
    "六点变三点省略号": "Replace six dots with a three-dot ellipsis",
}

def _get_replacements_path() -> str:
    """获取 text_replacements.yaml 的路径"""
    from manga_translator.rendering.text_replacements import ensure_text_replacements_exists

    return ensure_text_replacements_exists()


class ReplacementsEditorPanel(BaseYamlRuleEditorPanel):
    """文本替换规则编辑面板"""

    COL_REPLACE = 2

    def _init_table_footer(self, layout: QVBoxLayout) -> None:
        self.test_toggle = QPushButton(self._t("Test Rule"))
        layout.addWidget(self.test_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        self.test_card = SimpleCardWidget()
        form = QVBoxLayout(self.test_card)
        fields = QHBoxLayout()
        self.test_input = PlainTextEdit()
        self.test_output = PlainTextEdit()
        self.test_output.setReadOnly(True)
        self.test_labels = {}
        for editor, key in ((self.test_input, "Before"), (self.test_output, "After")):
            column = QVBoxLayout()
            label = CaptionLabel(self._t(key))
            self.test_labels[key] = label
            column.addWidget(label)
            editor.setPlaceholderText(self._t(key))
            editor.setFixedHeight(80)
            column.addWidget(editor)
            fields.addLayout(column, 1)
        form.addLayout(fields)
        self.test_status = CaptionLabel()
        self.test_status.setWordWrap(True)
        self.test_run = QPushButton(self._t("Run Test"))
        footer = QHBoxLayout()
        footer.addWidget(self.test_status, 1)
        footer.addWidget(self.test_run)
        form.addLayout(footer)
        layout.addWidget(self.test_card)
        self.test_card.hide()
        self._refresh_test_labels()
        self.test_toggle.clicked.connect(self._toggle_test)
        self.test_run.clicked.connect(self._run_test)
        self.test_input.textChanged.connect(self._clear_test_result)
        self.data_changed.connect(self._clear_test_result)

    def _toggle_test(self) -> None:
        self.test_card.setVisible(self.test_card.isHidden())
        self._refresh_test_labels()
        if not self.test_card.isHidden():
            self.test_input.setFocus()

    def _refresh_test_labels(self) -> None:
        self.test_toggle.setText(self._t("Test Rule" if self.test_card.isHidden() else "Hide Test"))
        self.test_run.setText(self._t("Run Test"))
        for editor, key in ((self.test_input, "Before"), (self.test_output, "After")):
            self.test_labels[key].setText(self._t(key))
            editor.setAccessibleName(self._t(key))
            editor.setPlaceholderText(self._t(key))

    def _clear_test_result(self) -> None:
        self.test_output.clear()
        self.test_status.clear()

    def _on_selection_changed_extra(self, selected_rows: List[int]) -> None:
        self._clear_test_result()
        self.test_run.setEnabled(len(selected_rows) == 1)
        if len(selected_rows) != 1:
            self.test_status.setText(self._t("Select one rule to test"))

    def _refresh_ui_texts_extra(self) -> None:
        self._refresh_test_labels()
        self._on_selection_changed_extra(self._get_selected_rows())

    def _run_test(self) -> None:
        from manga_translator.rendering.text_replacements import _compile_rule, apply_replacements

        rows = self._get_selected_rows()
        if len(rows) != 1:
            return
        rule = self._extract_row_data(self._current_table(), rows[0])
        self._clear_test_result()
        if not rule or not rule["pattern"]:
            self.test_status.setText(self._t("Enter a search pattern"))
            return
        try:
            compiled = _compile_rule({**rule, "enabled": True})
        except OverflowError:
            compiled = None
        if not compiled:
            self.test_status.setText(self._t("Invalid regular expression"))
            return
        original = self.test_input.toPlainText()
        try:
            result = apply_replacements(original, 0, {"common": [compiled]})
        except (re.error, IndexError) as exc:
            self.test_status.setText(str(exc))
            return
        self.test_output.setPlainText(result)
        self.test_status.setText(self._t("No changes" if original == result else "Replacement preview"))

    def _get_file_path(self) -> str:
        return _get_replacements_path()

    def _get_header_labels(self) -> List[str]:
        return [
            self._t("Enabled"),
            self._t("Pattern"),
            self._t("Replace"),
            self._t("Rule Regex Column"),
            self._t("Comment"),
        ]

    def _get_filter_placeholder(self) -> str:
        return self._t("Type to filter by pattern / replace / comment...")

    def _get_restore_confirm_message(self) -> str:
        return self._t(
            "Restore replacement rules to the built-in defaults? Current custom rules will be overwritten."
        )

    def _do_restore_default(self) -> None:
        from manga_translator.rendering.text_replacements import (
            reset_text_replacements_to_default,
        )

        reset_text_replacements_to_default(self._file_path)

    def _invalidate_cache(self) -> None:
        module = sys.modules.get("manga_translator.rendering.text_replacements")
        if module and hasattr(module, "invalidate_replacements_cache"):
            try:
                module.invalidate_replacements_cache(self._file_path)
            except Exception:
                pass

    def _create_rule_template(self) -> dict:
        return {
            "enabled": True,
            "pattern": "",
            "replace": "",
            "regex": False,
            "comment": "",
        }

    def _init_extra_filter_widgets(self, filter_layout: QHBoxLayout) -> None:
        self._preset_slot = QWidget(filter_layout.parentWidget())
        self._preset_slot_layout = QHBoxLayout(self._preset_slot)
        self._preset_slot_layout.setContentsMargins(0, 0, 0, 0)
        self._preset_slot_layout.setSpacing(6)
        filter_layout.addWidget(self._preset_slot)

    def _populate_row(self, table: QTableWidget, row: int, rule: dict) -> None:
        pattern = str(rule.get("pattern", ""))
        replace = str(rule.get("replace", ""))
        is_regex = bool(rule.get("regex", False))
        is_enabled = bool(rule.get("enabled", True))
        comment = str(rule.get("comment", ""))

        enabled_item = QTableWidgetItem(self._YES if is_enabled else self._NO)
        enabled_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        enabled_item.setFlags(enabled_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        table.setItem(row, self.COL_ENABLED, enabled_item)

        table.setItem(row, self.COL_PATTERN, QTableWidgetItem(pattern))
        table.setItem(row, self.COL_REPLACE, QTableWidgetItem(replace))

        regex_item = QTableWidgetItem(self._YES if is_regex else self._NO)
        regex_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        regex_item.setFlags(regex_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        table.setItem(row, self.COL_REGEX, regex_item)

        table.setItem(row, self.COL_COMMENT, QTableWidgetItem(_LEGACY_DEFAULT_COMMENTS.get(comment, comment)))
        if not is_enabled:
            self._set_row_dimmed(table, row, True)

    def _extract_row_data(self, table: QTableWidget, row: int) -> Optional[dict]:
        pattern_item = table.item(row, self.COL_PATTERN)
        replace_item = table.item(row, self.COL_REPLACE)
        regex_item = table.item(row, self.COL_REGEX)
        enabled_item = table.item(row, self.COL_ENABLED)
        comment_item = table.item(row, self.COL_COMMENT)

        pattern = pattern_item.text() if pattern_item else ""
        replace = replace_item.text() if replace_item else ""
        is_regex = (regex_item.text() == self._YES) if regex_item else False
        is_enabled = (enabled_item.text() == self._YES) if enabled_item else True
        comment = comment_item.text() if comment_item else ""

        rule: dict = {"pattern": pattern, "replace": replace}
        if is_regex:
            rule["regex"] = True
        if not is_enabled:
            rule["enabled"] = False
        if comment:
            rule["comment"] = comment
        return rule

    def _get_row_filter_haystack(self, table: QTableWidget, row: int) -> str:
        pattern = table.item(row, self.COL_PATTERN)
        replace = table.item(row, self.COL_REPLACE)
        comment = table.item(row, self.COL_COMMENT)
        return " ".join([
            pattern.text() if pattern else "",
            replace.text() if replace else "",
            comment.text() if comment else "",
        ]).lower()

    def _set_row_dimmed(self, table: QTableWidget, row: int, dimmed: bool) -> None:
        del dimmed
        for col in range(table.columnCount()):
            item = table.item(row, col)
            if item:
                item.setForeground(QTableWidgetItem().foreground())

    # ─── 预设按钮扩展接口 ───

    def register_preset_button(self, label: str, callback: Callable) -> QPushButton:
        """预设按钮接口（将来加'中文'、'全开'、'全关'等一键预设时使用）"""
        btn = QPushButton(label)
        btn.clicked.connect(callback)
        self._preset_slot_layout.addWidget(btn)
        return btn

    def clear_preset_buttons(self) -> None:
        """清空所有预设按钮"""
        while self._preset_slot_layout.count():
            item = self._preset_slot_layout.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()
