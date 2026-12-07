import json
import os
import re

from PyQt6.QtCore import QSignalBlocker, Qt, QTimer, pyqtSlot
from PyQt6.QtGui import QIntValidator
from PyQt6.QtWidgets import (
    QBoxLayout,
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
    FluentIcon as FIF,
    StrongBodyLabel,
    IconWidget,
)
from qfluentwidgets import LineEdit as FluentLineEdit
from qfluentwidgets import PushButton as QPushButton

from services.preset_service import DEFAULT_PRESET_NAME
from ui.main_page.pages.env_page import reveal_api_content
from ui.main_page.pages.settings_page import SETTINGS_MUTED_COLORS
from ui.widgets.hover_hint import set_hover_hint
from ui.widgets.toggle_switch import ToggleSwitch
from ui.widgets.wheel_filter import NoWheelComboBox as QComboBox
from ui.widgets.widget_cleanup import clear_layout
from utils.font_list import FontComboBox, set_system_fonts_enabled


class IntRangeValidator(QIntValidator):
    """QIntValidator with automatic clamping and default fallback on fixup."""

    def __init__(self, bottom: int, top: int, parent: QWidget | None = None, default_val: int = 0):
        super().__init__(bottom, top, parent)
        self.default_val = default_val

    def fixup(self, text: str) -> str:
        if not text or not text.strip():
            return str(self.default_val)
        try:
            val = int(text)
            if val < self.bottom():
                return str(self.bottom())
            if val > self.top():
                return str(self.top())
            return str(val)
        except ValueError:
            return str(self.default_val)


class QLineEdit(FluentLineEdit):
    """Fluent LineEdit with the PyQt constructor forms used by existing settings code."""

    def __init__(self, text: str | QWidget | None = "", parent: QWidget | None = None):
        if isinstance(text, QWidget) and parent is None:
            parent = text
            text = ""
        super().__init__(parent)
        if text:
            self.setText(str(text))

    def focusOutEvent(self, event):
        val = self.validator()
        if val is not None and not self.hasAcceptableInput():
            fixed = val.fixup(self.text())
            if fixed is not None and fixed != self.text():
                self.setText(fixed)
                self.setModified(True)
        super().focusOutEvent(event)


API_GROUP_SPECS = {
    "translator_openai": ("OPENAI_API_KEY", "OPENAI_MODEL", "OPENAI_API_BASE"),
    "translator_gemini": ("GEMINI_API_KEY", "GEMINI_MODEL", "GEMINI_API_BASE"),
    "ocr_openai": ("OCR_OPENAI_API_KEY", "OCR_OPENAI_MODEL", "OCR_OPENAI_API_BASE"),
    "ocr_gemini": ("OCR_GEMINI_API_KEY", "OCR_GEMINI_MODEL", "OCR_GEMINI_API_BASE"),
    "color_openai": ("COLOR_OPENAI_API_KEY", "COLOR_OPENAI_MODEL", "COLOR_OPENAI_API_BASE"),
    "color_gemini": ("COLOR_GEMINI_API_KEY", "COLOR_GEMINI_MODEL", "COLOR_GEMINI_API_BASE"),
    "render_openai": ("RENDER_OPENAI_API_KEY", "RENDER_OPENAI_MODEL", "RENDER_OPENAI_API_BASE"),
    "render_gemini": ("RENDER_GEMINI_API_KEY", "RENDER_GEMINI_MODEL", "RENDER_GEMINI_API_BASE"),
}

SIMPLE_API_GROUP_SPECS = {
    "translator_sakura": ("SAKURA_API_BASE", "SAKURA_DICT_PATH"),
}

def _normalize_selected_value(value) -> str:
    raw = getattr(value, "value", value)
    return str(raw or "").strip()


def _selected_api_group_keys(config) -> dict[str, list[str]]:
    translator_value = _normalize_selected_value(getattr(config.translator, "translator", ""))
    ocr_value = _normalize_selected_value(getattr(config.ocr, "ocr", ""))
    secondary_ocr_value = _normalize_selected_value(getattr(config.ocr, "secondary_ocr", ""))
    colorizer_value = _normalize_selected_value(getattr(config.colorizer, "colorizer", ""))
    renderer_value = _normalize_selected_value(getattr(config.render, "renderer", ""))

    result = {
        "translation": [],
        "ocr": [],
        "color": [],
        "render": [],
    }

    if translator_value in {"openai", "openai_hq"}:
        result["translation"].append("translator_openai")
    elif translator_value in {"gemini", "gemini_hq"}:
        result["translation"].append("translator_gemini")
    elif translator_value == "sakura":
        result["translation"].append("translator_sakura")

    selected_ocr_values = [ocr_value]
    if bool(getattr(config.ocr, "use_hybrid_ocr", False)):
        selected_ocr_values.append(secondary_ocr_value)
    if "openai_ocr" in selected_ocr_values:
        result["ocr"].append("ocr_openai")
    if "gemini_ocr" in selected_ocr_values:
        result["ocr"].append("ocr_gemini")

    if colorizer_value == "openai_colorizer":
        result["color"].append("color_openai")
    elif colorizer_value == "gemini_colorizer":
        result["color"].append("color_gemini")

    if renderer_value == "openai_renderer":
        result["render"].append("render_openai")
    elif renderer_value == "gemini_renderer":
        result["render"].append("render_gemini")

    return result


def _add_empty_api_hint(self, layout, section_key: str, translation_key: str):
    notice = QFrame(objectName="apiPanel")
    notice_layout = QHBoxLayout(notice)
    notice_layout.setContentsMargins(16, 16, 16, 16)
    notice_layout.setSpacing(14)
    icon_frame = QFrame(objectName="apiNoticeIcon")
    icon_frame.setFixedSize(48, 48)
    icon_layout = QHBoxLayout(icon_frame)
    icons = {"translation": FIF.DOCUMENT, "ocr": FIF.VIEW, "color": FIF.PALETTE, "render": FIF.FONT}
    icon = IconWidget(icons[section_key], icon_frame)
    icon.setFixedSize(22, 22)
    icon_layout.addWidget(icon, alignment=Qt.AlignmentFlag.AlignCenter)
    notice_layout.addWidget(icon_frame, alignment=Qt.AlignmentFlag.AlignTop)
    copy = QVBoxLayout()
    copy.setSpacing(4)
    heading = "Local text recognition" if section_key == "ocr" else "No API key required"
    copy.addWidget(StrongBodyLabel(self._t(heading)))
    text = BodyLabel(self._t(translation_key))
    text.setWordWrap(True)
    copy.addWidget(text)
    notice_layout.addLayout(copy, 1)
    layout.addWidget(notice)


def _add_api_section_panel(
    self,
    container_layout,
    section_key: str,
    group_keys: list[str],
    current_env_values: dict,
    empty_hint_key: str,
):
    self.env_layout = QGridLayout()
    self.env_layout.setColumnStretch(1, 1)
    self.env_layout.setColumnStretch(2, 0)
    self.env_layout.setHorizontalSpacing(12)
    self.env_layout.setVerticalSpacing(10)
    self.env_layout.setContentsMargins(0, 0, 0, 0)

    self._create_api_feature_selector_row(section_key)
    container_layout.addLayout(self.env_layout)

    if group_keys:
        self.env_layout = QGridLayout()
        self.env_layout.setContentsMargins(0, 0, 0, 0)
        self.env_layout.setColumnStretch(1, 1)
        self.env_layout.setHorizontalSpacing(12)
        self.env_layout.setVerticalSpacing(12)
        for group_key in group_keys:
            if group_key in API_GROUP_SPECS:
                api_key_env, model_env, api_base_env = API_GROUP_SPECS[group_key]
                self._create_api_rotation_widgets(
                    api_key_env=api_key_env,
                    model_env=model_env,
                    api_base_env=api_base_env,
                    current_values=current_env_values,
                )
            elif group_key in SIMPLE_API_GROUP_SPECS:
                self._create_env_widgets(
                    list(SIMPLE_API_GROUP_SPECS[group_key]),
                    current_env_values,
                )
        container_layout.addLayout(self.env_layout)
    else:
        _add_empty_api_hint(self, container_layout, section_key, empty_hint_key)


_CACHED_SETTINGS_WIDGET_ATTRS = (
    "translator_combo",
    "upscale_ratio_combo",
)

_FIXED_PROMPT_KEYS = frozenset({
    "ocr.ai_ocr_prompt_path",
    "colorizer.ai_colorizer_prompt_path",
    "render.ai_renderer_prompt_path",
})

_SKIPPED_SETTING_KEYS = frozenset({
    "cli.load_text",
    "cli.translate_json_only",
    "cli.template",
    "cli.generate_and_export",
    "cli.colorize_only",
    "cli.upscale_only",
    "cli.inpaint_only",
    "cli.replace_translation",
    "cli.replace_translation_mode",
    "upscale.realcugan_model",
    "render.gimp_font",
    "translator.high_quality_prompt_path",
    "app.last_open_dir",
    "app.last_output_path",
    "app.favorite_folders",
    "app.folder_dialog_sort",
    "app.current_preset",
})

_OPTIONAL_INPUT_KEYS = frozenset({
    "tile_size",
    "line_spacing",
    "letter_spacing",
    "font_size",
    "ocr_vl_custom_prompt",
    "ai_ocr_custom_prompt",
})

_LEGACY_SETTING_SECTIONS = (
    "translator",
    "cli",
    "detector",
    "inpainter",
    "render",
    "upscale",
    "colorizer",
    "ocr",
    "app",
)


def _drop_cached_settings_widget_refs(view):
    """丢弃随设置页重建而销毁的控件缓存引用，避免重建窗口期悬空访问。"""
    for attr in _CACHED_SETTINGS_WIDGET_ATTRS:
        if hasattr(view, attr):
            delattr(view, attr)
    if hasattr(view, "settings_page"):
        view.settings_page.clear_setting_selection()


def _clear_layout_widgets(layout, *, restore_stretch: bool = False):
    """递归隐藏并延迟删除布局内容；可补回设置页末尾 stretch。"""
    clear_layout(layout, restore_stretch=restore_stretch)


def _env_group_structure_signature(active_api_groups: dict, current_env_values: dict) -> str:
    from manga_translator.api_key_rotation import get_rotation_slot_count

    from ui.main_page.env_management import API_ROTATION_UI_MAX_SLOTS

    slot_counts = {}
    for group_keys in active_api_groups.values():
        for group_key in group_keys:
            slot_keys = API_GROUP_SPECS.get(group_key)
            if slot_keys:
                slot_counts[group_key] = get_rotation_slot_count(
                    current_env_values,
                    slot_keys,
                    default=1,
                    maximum=API_ROTATION_UI_MAX_SLOTS,
                )
    return json.dumps(
        {"groups": active_api_groups, "slot_counts": slot_counts},
        sort_keys=True,
        ensure_ascii=False,
        default=str,
    )


def _sync_env_widget_values(self, current_env_values: dict) -> None:
    from ui.main_page.env_management import _set_env_widget_value

    for key, (_label, widget) in list(self.env_widgets.items()):
        blocker = QSignalBlocker(widget)
        try:
            _set_env_widget_value(widget, current_env_values.get(key, ""), key=key)
            if isinstance(widget, FluentLineEdit):
                widget.setPlaceholderText(self._get_env_default_placeholder(key))
        finally:
            del blocker
    for update in self._api_slot_summaries:
        update()


def _refresh_env_api_groups(self, *, force: bool = False):
    if not all(
        hasattr(self, attr)
        for attr in (
            "env_group_container_layout",
            "ocr_container_layout",
            "color_container_layout",
            "render_container_layout",
        )
    ):
        return

    active_api_groups = _selected_api_group_keys(self.controller.config_service.get_config())
    current_env_values = self.controller.config_service.load_env_vars()
    self.api_connections_page.refresh(current_env_values)
    structure_signature = _env_group_structure_signature(active_api_groups, current_env_values)
    value_signature = json.dumps(
        {
            "env": current_env_values,
            "preset": self.controller.config_service.get_current_preset(),
        },
        sort_keys=True,
        ensure_ascii=False,
        default=str,
    )
    if not force and getattr(self, "_env_api_groups_structure_signature", None) == structure_signature:
        self._refresh_api_feature_selectors()
        if getattr(self, "_env_api_groups_signature", None) == value_signature:
            return
        _sync_env_widget_values(self, current_env_values)
        self._env_api_groups_signature = value_signature
        return

    self._env_api_groups_structure_signature = structure_signature
    self._env_api_groups_signature = value_signature
    self.env_widgets.clear()
    self._api_slot_summaries = []
    self._api_slot_openers = {}
    for layout in [
        self.env_group_container_layout,
        self.ocr_container_layout,
        self.color_container_layout,
        self.render_container_layout,
    ]:
        _clear_layout_widgets(layout)

    _add_api_section_panel(
        self,
        self.env_group_container_layout,
        "translation",
        active_api_groups["translation"],
        current_env_values,
        "No translation API required",
    )
    self.env_group_container_layout.addStretch()

    _add_api_section_panel(
        self,
        self.ocr_container_layout,
        "ocr",
        active_api_groups["ocr"],
        current_env_values,
        "No OCR API required",
    )
    self.ocr_container_layout.addStretch()

    _add_api_section_panel(
        self,
        self.color_container_layout,
        "color",
        active_api_groups["color"],
        current_env_values,
        "No colorization API required",
    )
    self.color_container_layout.addStretch()

    _add_api_section_panel(
        self,
        self.render_container_layout,
        "render",
        active_api_groups["render"],
        current_env_values,
        "No render API required",
    )
    self.render_container_layout.addStretch()
    reveal_api_content(self.env_stack.currentWidget().widget())


def _get_setting_description(view, full_key: str) -> str:
    """通过 i18n 获取设置项描述，key 格式为 desc_{full_key} (. 替换为 _)"""
    desc_key = "desc_" + full_key.replace(".", "_")
    if hasattr(view, '_t'):
        result = view._t(desc_key)
        # 如果翻译结果等于 key 本身，说明没有对应翻译
        if result != desc_key:
            return result
    return ""


def _append_settings_row(parent_layout, row: QWidget):
    insert_at = parent_layout.count()
    if insert_at:
        last_item = parent_layout.itemAt(insert_at - 1)
        if last_item and last_item.spacerItem():
            insert_at -= 1
    parent_layout.insertWidget(insert_at, row)


def _insert_settings_row(parent_layout, index: int, row: QWidget):
    parent_layout.insertWidget(index, row)



def _open_filter_list(self):
    """打开过滤列表编辑器"""
    from manga_translator.utils.text_filter import ensure_filter_list_exists

    filter_path = ensure_filter_list_exists()
    from ui.secondary_pages.filter_list_editor import FilterListEditorDialog

    dialog = FilterListEditorDialog(filter_path, t_func=self._t, parent=self._dialog_parent())
    dialog.exec()


def _open_ai_ocr_prompt_editor(self):
    _open_fixed_prompt_editor(self, "ocr.ai_ocr_prompt_path")


def _open_ai_colorizer_prompt_editor(self):
    _open_fixed_prompt_editor(self, "colorizer.ai_colorizer_prompt_path")


def _open_ai_renderer_prompt_editor(self):
    _open_fixed_prompt_editor(self, "render.ai_renderer_prompt_path")


def _get_fixed_prompt_editor_spec(self, full_key: str):
    if full_key == "ocr.ai_ocr_prompt_path":
        from manga_translator.ocr.prompt_loader import (
            DEFAULT_AI_OCR_PROMPT,
            DEFAULT_AI_OCR_PROMPT_PATH,
            ensure_ai_ocr_prompt_file,
            load_ai_ocr_prompt_file,
            save_ai_ocr_prompt_file,
        )

        return {
            "label": self._t("label_ai_ocr_prompt_path"),
            "description": self._t("desc_ocr_ai_ocr_prompt_path"),
            "section": self._t("label_ai_ocr_prompt_path"),
            "hint": DEFAULT_AI_OCR_PROMPT_PATH,
            "default_prompt": DEFAULT_AI_OCR_PROMPT,
            "ensure_func": ensure_ai_ocr_prompt_file,
            "load_func": load_ai_ocr_prompt_file,
            "save_func": save_ai_ocr_prompt_file,
        }

    if full_key == "colorizer.ai_colorizer_prompt_path":
        from manga_translator.colorization.prompt_loader import (
            DEFAULT_AI_COLORIZER_PROMPT,
            DEFAULT_AI_COLORIZER_PROMPT_PATH,
            ensure_ai_colorizer_prompt_file,
            load_ai_colorizer_prompt_file,
            save_ai_colorizer_prompt_file,
        )

        return {
            "label": self._t("label_ai_colorizer_prompt_path"),
            "description": self._t("desc_colorizer_ai_colorizer_prompt_path"),
            "section": self._t("label_ai_colorizer_prompt_path"),
            "hint": DEFAULT_AI_COLORIZER_PROMPT_PATH,
            "default_prompt": DEFAULT_AI_COLORIZER_PROMPT,
            "ensure_func": ensure_ai_colorizer_prompt_file,
            "load_func": load_ai_colorizer_prompt_file,
            "save_func": save_ai_colorizer_prompt_file,
        }

    if full_key == "render.ai_renderer_prompt_path":
        from manga_translator.rendering.prompt_loader import (
            DEFAULT_AI_RENDERER_PROMPT,
            DEFAULT_AI_RENDERER_PROMPT_PATH,
            ensure_ai_renderer_prompt_file,
            load_ai_renderer_prompt_file,
            save_ai_renderer_prompt_file,
        )

        return {
            "label": self._t("label_ai_renderer_prompt_path"),
            "description": self._t("desc_render_ai_renderer_prompt_path"),
            "section": self._t("label_ai_renderer_prompt_path"),
            "hint": DEFAULT_AI_RENDERER_PROMPT_PATH,
            "default_prompt": DEFAULT_AI_RENDERER_PROMPT,
            "ensure_func": ensure_ai_renderer_prompt_file,
            "load_func": load_ai_renderer_prompt_file,
            "save_func": save_ai_renderer_prompt_file,
        }

    return None


def _open_fixed_prompt_editor(self, full_key: str):
    spec = _get_fixed_prompt_editor_spec(self, full_key)
    if not spec:
        return

    abs_path = spec["ensure_func"](spec["hint"])
    if full_key == "colorizer.ai_colorizer_prompt_path":
        from ui.secondary_pages.ai_colorizer_prompt_editor import (
            AIColorizerPromptEditorDialog,
        )

        dialog = AIColorizerPromptEditorDialog(abs_path, t_func=self._t, parent=self._dialog_parent())
        dialog.exec()
        return

    from ui.secondary_pages.simple_prompt_editor_dialog import SimplePromptEditorDialog
    dialog = SimplePromptEditorDialog(
        abs_path,
        title_text=spec["label"],
        description_text=spec["description"],
        section_text=spec["section"],
        hint_text=spec["hint"],
        default_prompt_text=spec["default_prompt"],
        ensure_prompt_func=spec["ensure_func"],
        load_prompt_func=spec["load_func"],
        save_prompt_func=spec["save_func"],
        t_func=self._t,
        parent=self._dialog_parent(),
    )
    dialog.exec()


def _create_fixed_prompt_editor_row(self, parent_layout, full_key: str):
    spec = _get_fixed_prompt_editor_spec(self, full_key)
    if not spec:
        return False

    label_text = spec["label"]

    edit_button = QPushButton(self._t("Edit"))
    edit_button.setFixedWidth(120)
    if full_key == "ocr.ai_ocr_prompt_path":
        edit_button.clicked.connect(self._open_ai_ocr_prompt_editor)
    elif full_key == "colorizer.ai_colorizer_prompt_path":
        edit_button.clicked.connect(self._open_ai_colorizer_prompt_editor)
    elif full_key == "render.ai_renderer_prompt_path":
        edit_button.clicked.connect(self._open_ai_renderer_prompt_editor)

    row = _ClickableRow(self, full_key, label_text, [edit_button])
    _append_settings_row(parent_layout, row)
    return True


def _iter_rendered_setting_values(self, config: dict):
    if getattr(self, "_settings_tabs_use_reclassify", False):
        seen = set()
        for tab in getattr(self, "settings_tab_layout", []) or []:
            for item in tab.get("items", []):
                if isinstance(item, dict):
                    continue
                full_key = str(item or "").strip()
                if not full_key or full_key in seen:
                    continue
                seen.add(full_key)
                exists, value = _resolve_config_value(config, full_key)
                if exists:
                    yield full_key, full_key.rsplit(".", 1)[-1], value
        return

    for section in _LEGACY_SETTING_SECTIONS:
        values = config.get(section)
        if not isinstance(values, dict):
            continue
        for key, value in values.items():
            yield f"{section}.{key}", str(key), value
    for key, value in config.items():
        if key not in _LEGACY_SETTING_SECTIONS:
            yield str(key), str(key), value


def _setting_control_kind(full_key: str, key: str, value, options, display_map) -> str | None:
    if full_key in _SKIPPED_SETTING_KEYS:
        return None
    if full_key in _FIXED_PROMPT_KEYS:
        return "prompt-button"
    if full_key == "upscale.upscale_ratio":
        return "combo"
    if full_key == "filter_text_enabled":
        return "toggle-action"
    if full_key == "render.font_family":
        return "font-action"
    if isinstance(value, bool):
        return "toggle-action" if full_key == "use_custom_api_params" else "toggle"
    if isinstance(value, float):
        return "float-input"
    if isinstance(value, int):
        return "int-input"
    if value is None and key in _OPTIONAL_INPUT_KEYS:
        return "optional-input"
    if (isinstance(value, str) or value is None) and (options or display_map):
        return "combo"
    if isinstance(value, str):
        return "text-input"
    return None


def _settings_structure_signature(self, config: dict) -> str | None:
    try:
        rows = []
        for full_key, key, value in _iter_rendered_setting_values(self, config):
            options = self.controller.get_options_for_key(key) or []
            display_map = self.controller.get_display_mapping(key) or {}
            kind = _setting_control_kind(full_key, key, value, options, display_map)
            if kind is not None:
                rows.append((full_key, kind, list(options), dict(display_map)))
        rows.sort(key=lambda row: row[0])
        return json.dumps(
            {
                "rows": rows,
                "language": config.get("app", {}).get("ui_language"),
                "tab_layout": getattr(self, "settings_tab_layout", None),
                "reclassify": bool(getattr(self, "_settings_tabs_use_reclassify", False)),
            },
            sort_keys=True,
            ensure_ascii=False,
            default=str,
        )
    except Exception:
        return None


def _sync_setting_widget_values(self, config: dict) -> bool:
    bindings = getattr(self, "_settings_value_bindings", {})
    try:
        for full_key, (widget, display_map) in list(bindings.items()):
            exists, value = _resolve_config_value(config, full_key)
            if not exists:
                return False

            blocker = QSignalBlocker(widget)
            try:
                if isinstance(widget, ToggleSwitch):
                    widget.setChecked(bool(value))
                elif isinstance(widget, FontComboBox):
                    widget.setCurrentFamily(str(value or ""))
                elif isinstance(widget, QComboBox):
                    if full_key == "upscale.upscale_ratio":
                        continue
                    target = display_map.get(value, value) if display_map else value
                    if full_key == "translator.high_quality_prompt_path":
                        target = os.path.basename(value) if value else ""
                    if target is None and widget.count():
                        widget.setCurrentIndex(0)
                    else:
                        widget.setCurrentText(str(target or ""))
                elif hasattr(widget, "setText"):
                    widget.setText("" if value is None else str(value))
            finally:
                del blocker

        upscale_binding = bindings.get("upscale.upscale_ratio")
        exists, upscaler = _resolve_config_value(config, "upscale.upscaler")
        if upscale_binding is not None and exists:
            widget = upscale_binding[0]
            blocker = QSignalBlocker(widget)
            try:
                _repopulate_upscale_ratio_options(self, widget, upscaler)
            finally:
                del blocker
        return True
    except (AttributeError, RuntimeError):
        return False


@pyqtSlot(dict)
def set_parameters(self, config: dict):
    """
    Receives a config dictionary and starts the incremental creation of setting widgets.
    """
    render_config = config.get("render", {}) if isinstance(config, dict) else {}
    set_system_fonts_enabled(not bool(render_config.get("disable_system_fonts", False)))
    try:
        config_signature = json.dumps(config, sort_keys=True, ensure_ascii=False, default=str)
    except Exception:
        config_signature = None

    structure_signature = _settings_structure_signature(self, config)

    if (
        config_signature is not None
        and getattr(self, "_settings_ui_ready", False)
        and getattr(self, "_settings_rendered_signature", None) == config_signature
    ):
        return

    if (
        structure_signature is not None
        and getattr(self, "_settings_ui_ready", False)
        and getattr(self, "_settings_rendered_structure_signature", None) == structure_signature
        and _sync_setting_widget_values(self, config)
    ):
        self._settings_pending_signature = config_signature
        self._settings_rendered_signature = config_signature
        _refresh_env_api_groups(self)
        self._refresh_api_feature_selectors()
        self._refresh_prompt_manager()
        return

    self._settings_ui_ready = False
    self._settings_pending_signature = config_signature
    self._settings_pending_structure_signature = structure_signature
    self._settings_value_bindings = {}

    # 构建代号：每次重建自增，链中每步校验，过期构建链自行终止，
    # 避免二次 config_loaded 并发开出第二条构建链导致控件重复。
    self._settings_build_seq = getattr(self, "_settings_build_seq", 0) + 1
    build_seq = self._settings_build_seq

    _drop_cached_settings_widget_refs(self)
    # Clear existing widgets immediately（补回底部 stretch，保持 spacer 约定）
    for panel in self.tab_frames.values():
        _clear_layout_widgets(panel.layout(), restore_stretch=True)

    if getattr(self, "_settings_tabs_use_reclassify", False):
        _populate_settings_by_reclassify_layout(self, config)
        self._finalize_settings_ui(build_seq)
        return

    # Store config and sections to process
    self._config_to_process = config
    self._sections_to_process = [
        "translator", "cli", "detector", "inpainter",
        "render", "upscale", "colorizer", "ocr", "app", "global"
    ]

    # Schedule the first chunk of work
    QTimer.singleShot(0, lambda: self._process_next_setting_chunk(build_seq))


def _resolve_config_value(config: dict, full_key: str):
    parts = str(full_key or "").split(".")
    current = config
    for part in parts:
        if not isinstance(current, dict) or part not in current:
            return False, None
        current = current[part]
    return True, current


def _add_settings_divider(self, parent_layout, title_key: str):
    row = QWidget()
    row_layout = QHBoxLayout(row)
    top = 0 if parent_layout.count() == 1 else 15
    row_layout.setContentsMargins(2, top, 2, 6)
    title_label = StrongBodyLabel(self._t(title_key))
    title_label.setObjectName("settingsGroupTitle")
    title_label.setProperty("settingsTitleKey", title_key)
    row_layout.addWidget(title_label, 1)
    _append_settings_row(parent_layout, row)


def _create_widget_from_full_key(self, config: dict, full_key: str, parent_layout):
    if full_key in _FIXED_PROMPT_KEYS:
        return _create_fixed_prompt_editor_row(self, parent_layout, full_key)

    exists, value = _resolve_config_value(config, full_key)
    if not exists:
        return False

    if "." in full_key:
        section, key = full_key.split(".", 1)
        return bool(self._create_param_widgets({key: value}, parent_layout, section))
    return bool(self._create_param_widgets({full_key: value}, parent_layout, ""))


def _populate_settings_by_reclassify_layout(self, config: dict):
    rendered_rows = 0
    for tab in getattr(self, "settings_tab_layout", []) or []:
        tab_id = str(tab.get("id", "")).strip()
        panel = self.tab_frames.get(tab_id)
        if not panel:
            continue

        panel_layout = panel.layout()
        if panel_layout is None:
            continue

        for item in tab.get("items", []):
            if isinstance(item, dict) and str(item.get("kind", "")).lower() == "divider":
                title_key = str(item.get("title", "")).strip() or "Group"
                _add_settings_divider(self, panel_layout, title_key)
                continue

            full_key = str(item or "").strip()
            if not full_key:
                continue
            if _create_widget_from_full_key(self, config, full_key, panel_layout):
                rendered_rows += 1
    return rendered_rows


def _process_next_setting_chunk(self, build_seq: int):
    """
    Processes one section of the settings UI and schedules the next one.
    build_seq 与当前构建代号不一致时说明本链已过期，直接终止。
    """
    if build_seq != getattr(self, "_settings_build_seq", None):
        return
    if not self._sections_to_process:
        self._finalize_settings_ui(build_seq)
        return

    section = self._sections_to_process.pop(0)
    config = self._config_to_process

    # 使用固定的英文键名
    panel_map = {
        "translator": self.tab_frames.get("Basic Settings"),
        "cli": self.tab_frames.get("Basic Settings"),
        "detector": self.tab_frames.get("Advanced Settings"),
        "inpainter": self.tab_frames.get("Advanced Settings"),
        "render": self.tab_frames.get("Advanced Settings"),
        "upscale": self.tab_frames.get("Advanced Settings"),
        "colorizer": self.tab_frames.get("Advanced Settings"),
        "ocr": self.tab_frames.get("Options"),
        "app": self.tab_frames.get("Application Settings"),
        "global": self.tab_frames.get("Options"),
    }

    panel = panel_map.get(section)
    if section == "global":
        # 处理顶层的全局参数
        global_params = {k: v for k, v in config.items() if k not in ["translator", "cli", "detector", "inpainter", "render", "upscale", "colorizer", "ocr", "app"]}
        if global_params and panel:
            self._create_param_widgets(global_params, panel.layout(), "")
    elif panel and section in config:
        self._create_param_widgets(config[section], panel.layout(), section)

    # Schedule the next chunk
    QTimer.singleShot(0, lambda: self._process_next_setting_chunk(build_seq))

def _finalize_settings_ui(self, build_seq: int | None = None):
    """
    Called after all incremental updates are done. Sets up dependent UI like .env section.
    """
    if build_seq is not None and build_seq != getattr(self, "_settings_build_seq", None):
        return
    # 在 CLI 配置区域最上面添加"翻译完成后卸载模型"复选框
    cli_panel = self.tab_frames.get("Basic Settings")
    if cli_panel and not getattr(self, "_settings_tabs_use_reclassify", False):
        cli_layout = cli_panel.layout()
        if cli_layout is not None:
            # 创建滑块开关
            unload_models_checkbox = ToggleSwitch()
            
            # 从配置中读取初始状态
            config = self.config_service.get_config()
            unload_models_checkbox.setCheckedSilently(config.app.unload_models_after_translation)
            
            # 连接信号
            unload_models_checkbox.checkedChanged.connect(
                lambda checked: self.controller.update_single_config(
                    'app.unload_models_after_translation', 
                    bool(checked)
                )
            )
            
            # 创建标签
            label_text = self._t("label_unload_models_after_translation")
            if not label_text or label_text == "label_unload_models_after_translation":
                label_text = "Unload Models After Translation"
            row = _ClickableRow(
                self,
                "app.unload_models_after_translation",
                label_text,
                unload_models_checkbox,
            )
            
            # 插入到最上面（索引0）
            _insert_settings_row(cli_layout, 0, row)
    
    # Clear containers
    for layout in [self.env_preset_layout, self.env_group_container_layout, self.ocr_container_layout, self.color_container_layout, self.render_container_layout]:
        _clear_layout_widgets(layout)
                
    # --- 全局 API Preset Toolbar ---
    preset_label = BodyLabel(self._t("API profile label"))
    self.preset_combo = QComboBox()
    self.preset_combo.setMinimumWidth(145)
    self.preset_combo.setAccessibleName(preset_label.text())
    preset_label.setBuddy(self.preset_combo)
    self.preset_combo.setEditable(False)
    self._refresh_preset_list()

    saved_preset = self.controller.config_service.get_current_preset()
    index = self.preset_combo.findData(saved_preset)
    if index >= 0:
        self.preset_combo.setCurrentIndex(index)

    self.add_preset_button = QPushButton("+")
    self.add_preset_button.setFixedWidth(36)
    self.add_preset_button.setAccessibleName(self._t("Add new preset"))
    set_hover_hint(self.add_preset_button, self._t("Add new preset"))

    self.delete_preset_button = QPushButton(self._t("Delete"))
    set_hover_hint(self.delete_preset_button, self._t("Delete selected preset"))
    self.delete_preset_button.setEnabled(self.preset_combo.currentData() not in (None, DEFAULT_PRESET_NAME))

    self.env_preset_layout.addWidget(preset_label)
    self.env_preset_layout.addWidget(self.preset_combo)
    self.env_preset_layout.addWidget(self.add_preset_button)
    self.env_preset_layout.addWidget(self.delete_preset_button)

    self._current_preset_name = self.preset_combo.currentData() or ""

    self.add_preset_button.clicked.connect(self._on_add_preset_clicked)
    self.delete_preset_button.clicked.connect(self._on_delete_preset_clicked)
    def switch_preset(_index):
        self._on_preset_changed(self.preset_combo.currentData() or "")
        self.delete_preset_button.setEnabled(self.preset_combo.currentData() not in (None, DEFAULT_PRESET_NAME))

    self.preset_combo.currentIndexChanged.connect(switch_preset)

    
    _refresh_env_api_groups(self, force=True)
    self._refresh_api_feature_selectors()

    self._refresh_prompt_manager()
    self._settings_rendered_signature = getattr(self, "_settings_pending_signature", None)
    self._settings_rendered_structure_signature = getattr(
        self,
        "_settings_pending_structure_signature",
        None,
    )
    self._settings_ui_ready = True

def _create_dynamic_settings(self):
    """读取配置文件并动态创建所有设置控件"""
    try:
        config = self.config_service.get_config().model_dump() # Get default config
        self.set_parameters(config)
    except Exception as e:
        print(f"Error creating dynamic settings: {e}")


def _on_setting_changed(self, value, full_key, display_map=None):
    """A slot to handle when any setting widget is changed by the user."""
    final_value = value
    # Handle reverse mapping for QComboBox
    if display_map:
        reverse_map = {v: k for k, v in display_map.items()}
        final_value = reverse_map.get(value, value) # Fallback to value itself if not in map
    
    # 特殊处理：当 upscaler 变化时，更新 upscale_ratio 动态下拉框
    if full_key == "upscale.upscaler":
        self._update_upscale_ratio_options(final_value)

    if full_key == "render.disable_system_fonts":
        set_system_fonts_enabled(not bool(final_value))
    
    self.setting_changed.emit(full_key, final_value)
    if full_key in {
        "translator.translator",
        "ocr.ocr",
        "ocr.secondary_ocr",
        "ocr.use_hybrid_ocr",
        "colorizer.colorizer",
        "render.renderer",
    }:
        QTimer.singleShot(100, lambda: _refresh_env_api_groups(self))

def _on_upscale_ratio_changed(self, text, full_key):
    """处理 upscale_ratio 动态下拉框的变化"""
    config = self.config_service.get_config()
    
    if config.upscale.upscaler == "realcugan":
        # 当前是 realcugan
        if text == self._t("upscale_ratio_not_use"):
            # 禁用超分
            self.setting_changed.emit("upscale.upscale_ratio", None)
            self.setting_changed.emit("upscale.realcugan_model", None)
        else:
            # text 可能是中文显示名称，需要转换回英文值
            display_map = self.controller.get_display_mapping("realcugan_model")
            model_value = text
            
            # 如果有display_map，进行反向查找
            if display_map:
                reverse_map = {v: k for k, v in display_map.items()}
                model_value = reverse_map.get(text, text)
            
            # 从模型名称中提取倍率
            scale_str = model_value.split('x')[0] if 'x' in model_value else None
            if scale_str and scale_str.isdigit():
                scale = int(scale_str)
                # 同时更新 realcugan_model 和 upscale_ratio
                self.setting_changed.emit("upscale.realcugan_model", model_value)
                self.setting_changed.emit("upscale.upscale_ratio", scale)
            else:
                # 无法解析倍率，只更新模型
                self.setting_changed.emit("upscale.realcugan_model", model_value)
    elif config.upscale.upscaler == "mangajanai":
        # 当前是 mangajanai，直接把选项存到 upscale_ratio
        if text == self._t("upscale_ratio_not_use"):
            # 禁用超分
            self.setting_changed.emit("upscale.upscale_ratio", None)
        else:
            # 直接存储选项字符串 (x2, x4, DAT2 x4)
            self.setting_changed.emit("upscale.upscale_ratio", text)
    else:
        # 当前是其他超分模型，text 是倍率
        if text == self._t("upscale_ratio_not_use"):
            self.setting_changed.emit(full_key, None)
        else:
            try:
                ratio = int(text)
                self.setting_changed.emit(full_key, ratio)
            except ValueError:
                self.setting_changed.emit(full_key, None)

def _on_numeric_input_changed(self, text, full_key, value_type, widget=None):
    """统一处理数值类型输入框的变化（支持 int 和 float）"""
    if not text or not text.strip():
        if full_key == "inpainter.blur_radius":
            # 模糊半径空输入重置为默认值 0（自适应）
            self.setting_changed.emit(full_key, 0)
            target_widget = widget
            if target_widget is None:
                binding = getattr(self, "_settings_value_bindings", {}).get(full_key)
                if binding:
                    target_widget = binding[0]
            if target_widget is not None:
                target_widget.setText("0")
            return
        # 空值 = 使用默认值 (None)
        self.setting_changed.emit(full_key, None)
    else:
        try:
            value = value_type(text)
            if full_key == "inpainter.blur_radius":
                if value < 0 or value > 200:
                    current_val = getattr(
                        getattr(self.config_service.get_config(), "inpainter", None),
                        "blur_radius",
                        0,
                    )
                    target_widget = widget
                    if target_widget is None:
                        binding = getattr(self, "_settings_value_bindings", {}).get(full_key)
                        if binding:
                            target_widget = binding[0]
                    if target_widget is not None:
                        target_widget.setText(str(current_val if current_val is not None else 0))
                    return
            self.setting_changed.emit(full_key, value)
        except ValueError:
            # 无效输入 = 使用默认值
            self.setting_changed.emit(full_key, None)

def _update_upscale_ratio_options(self, upscaler):
    """当 upscaler 变化时，更新 upscale_ratio 下拉框的选项"""
    upscale_ratio_widget = getattr(self, "upscale_ratio_combo", None)
    if not upscale_ratio_widget:
        return
    
    # 阻止信号触发（try/finally 保证异常路径也恢复）
    upscale_ratio_widget.blockSignals(True)
    try:
        _repopulate_upscale_ratio_options(self, upscale_ratio_widget, upscaler)
    finally:
        upscale_ratio_widget.blockSignals(False)


def _repopulate_upscale_ratio_options(self, upscale_ratio_widget, upscaler):
    """清空并按当前 upscaler 重新填充 upscale_ratio 下拉框（调用方负责 blockSignals）。"""
    upscale_ratio_widget.clear()

    if upscaler == "realcugan":
        # 显示 Real-CUGAN 模型列表（使用中文显示）
        realcugan_models = self.controller.get_options_for_key("realcugan_model")
        display_map = self.controller.get_display_mapping("realcugan_model")
        
        if realcugan_models:
            # 如果有display_map，使用中文名称
            if display_map:
                display_options = [display_map.get(model, model) for model in realcugan_models]
                all_options = [self._t("upscale_ratio_not_use")] + display_options
            else:
                all_options = [self._t("upscale_ratio_not_use")] + realcugan_models
            
            upscale_ratio_widget.addItems(all_options)
        
        # 设置默认值
        config = self.config_service.get_config()
        if config.upscale.realcugan_model:
            # 如果有display_map，显示中文名称
            if display_map:
                display_name = display_map.get(config.upscale.realcugan_model, config.upscale.realcugan_model)
                upscale_ratio_widget.setCurrentText(display_name)
            else:
                upscale_ratio_widget.setCurrentText(config.upscale.realcugan_model)
        elif config.upscale.upscale_ratio is None:
            upscale_ratio_widget.setCurrentText(self._t("upscale_ratio_not_use"))
        elif realcugan_models:
            if display_map:
                upscale_ratio_widget.setCurrentText(display_map.get(realcugan_models[0], realcugan_models[0]))
            else:
                upscale_ratio_widget.setCurrentText(realcugan_models[0])
    elif upscaler == "mangajanai":
        # 显示 MangaJaNai 特殊选项
        mangajanai_options = ["x2", "x4", "DAT2 x4"]
        all_options = [self._t("upscale_ratio_not_use")] + mangajanai_options
        upscale_ratio_widget.addItems(all_options)
        
        # 设置默认值 - upscale_ratio 直接存储选项字符串
        config = self.config_service.get_config()
        ratio = config.upscale.upscale_ratio
        if ratio is None:
            upscale_ratio_widget.setCurrentText(self._t("upscale_ratio_not_use"))
        elif isinstance(ratio, str) and ratio in mangajanai_options:
            upscale_ratio_widget.setCurrentText(ratio)
        elif ratio == 2:
            upscale_ratio_widget.setCurrentText("x2")
        else:
            upscale_ratio_widget.setCurrentText("x4")
    else:
        # 显示普通倍率选项
        ratio_options = [self._t("upscale_ratio_not_use"), "2", "3", "4"]
        upscale_ratio_widget.addItems(ratio_options)
        # 设置默认值
        config = self.config_service.get_config()
        if config.upscale.upscale_ratio is None:
            upscale_ratio_widget.setCurrentText(self._t("upscale_ratio_not_use"))
        else:
            upscale_ratio_widget.setCurrentText(str(config.upscale.upscale_ratio))

def _create_param_widgets(self, data, parent_layout, prefix=""):
    if not isinstance(data, dict):
        return 0

    added_rows = 0
    for key, value in data.items():
        full_key = f"{prefix}.{key}" if prefix else key

        # 跳过这些选项，因为已经用下拉框替代或不需要在UI中显示
        # realcugan_model 将通过 upscale_ratio 动态下拉框处理
        # gimp_font 已废弃；字体统一使用 font_family。
        # replace_translation 和 replace_translation_mode 通过工作流模式下拉框控制
        # app 路径、收藏、文件夹排序和当前预设属于内部状态，不显示在 UI 中。
        if full_key in _SKIPPED_SETTING_KEYS:
            continue

        label_text = key
        if full_key == "app.unload_models_after_translation":
            translated = self._t("label_unload_models_after_translation")
            label_text = translated if translated != "label_unload_models_after_translation" else "Unload Models After Translation"
        if self.controller.get_display_mapping('labels') and self.controller.get_display_mapping('labels').get(key):
            label_text = self.controller.get_display_mapping('labels').get(key)
        widget = None

        options = self.controller.get_options_for_key(key)
        display_map = self.controller.get_display_mapping(key)

        if full_key == "filter_text_enabled":
            # 特殊处理：过滤列表开关 + 编辑过滤列表按钮
            checkbox = ToggleSwitch(checked=value)
            checkbox.checkedChanged.connect(lambda checked, k=full_key: self._on_setting_changed(bool(checked), k, None))
            
            open_btn = QPushButton(self._t("btn_open_filter_list"))
            open_btn.clicked.connect(self._open_filter_list)
            widget = [checkbox, open_btn]

        elif full_key == "render.font_family":
            locale_getter = self.i18n.get_current_locale if self.i18n else None
            combo = FontComboBox(locale_getter=locale_getter)
            combo.setMinimumWidth(260)
            if value:
                combo.setCurrentFamily(str(value))
            combo.currentFontChanged.connect(
                lambda _font, k=full_key, c=combo: self._on_setting_changed(c.currentFamily(), k, None)
            )
            button = QPushButton(self._t("Open Directory"))
            button.clicked.connect(self.controller.open_fonts_directory)
            widget = [combo, button]

        elif full_key == "translator.high_quality_prompt_path":
            # 创建自定义ComboBox,在下拉时刷新提示词列表
            class RefreshablePromptComboBox(QComboBox):
                def __init__(self, controller_ref, parent=None):
                    super().__init__(parent)
                    self.controller_ref = controller_ref
                
                def showPopup(self):
                    current_text = self.currentText()
                    self.clear()
                    prompt_files = self.controller_ref.get_hq_prompt_options()
                    if prompt_files:
                        self.addItems(prompt_files)
                    # 恢复之前选择的值
                    if current_text:
                        index = self.findText(current_text)
                        if index >= 0:
                            self.setCurrentIndex(index)
                        else:
                            self.setCurrentText(current_text)
                    super().showPopup()
            
            combo = RefreshablePromptComboBox(self.controller)
            combo.setMinimumWidth(260)
            prompt_files = self.controller.get_hq_prompt_options()
            if prompt_files:
                combo.addItems(prompt_files)
            filename = os.path.basename(value) if value else ""
            combo.setCurrentText(filename)
            combo.currentTextChanged.connect(lambda text, k=full_key: self._on_setting_changed(os.path.join('dict', text).replace('\\', '/') if text else None, k, None))
            button = QPushButton(self._t("Open Directory"))
            button.clicked.connect(self.controller.open_dict_directory)
            widget = [combo, button]

        elif isinstance(value, bool):
            # 特殊处理：use_custom_api_params 需要添加"打开文件"按钮
            if full_key == "use_custom_api_params":
                checkbox = ToggleSwitch(checked=value)
                checkbox.checkedChanged.connect(lambda checked, k=full_key: self._on_setting_changed(bool(checked), k, None))
                
                open_file_button = QPushButton(self._t("Edit"))
                open_file_button.setFixedWidth(100)
                open_file_button.clicked.connect(self._on_open_custom_api_params_file)
                widget = [checkbox, open_file_button]
            else:
                widget = ToggleSwitch(checked=value)
                widget.checkedChanged.connect(lambda checked, k=full_key: self._on_setting_changed(bool(checked), k, None))

        # 特殊处理：upscale_ratio 动态下拉框（必须在 int/float 判断之前）
        elif full_key == "upscale.upscale_ratio":
            widget = QComboBox()
            self.upscale_ratio_combo = widget
            widget.setMinimumWidth(100)  # 设置最小宽度，让选项显示更完整
            
            # 获取当前的 upscaler 值来决定显示什么选项
            config = self.config_service.get_config()
            current_upscaler = config.upscale.upscaler
            
            if current_upscaler == "realcugan":
                # 显示 Real-CUGAN 模型列表（使用中文显示）
                realcugan_models = self.controller.get_options_for_key("realcugan_model")
                display_map = self.controller.get_display_mapping("realcugan_model")
                
                if realcugan_models:
                    # 如果有display_map，使用中文名称
                    if display_map:
                        display_options = [display_map.get(model, model) for model in realcugan_models]
                        all_options = [self._t("upscale_ratio_not_use")] + display_options
                    else:
                        all_options = [self._t("upscale_ratio_not_use")] + realcugan_models
                    widget.addItems(all_options)
                
                # 设置当前值（从 realcugan_model 获取）
                current_model = config.upscale.realcugan_model
                if current_model:
                    # 如果有display_map，显示中文名称
                    if display_map:
                        display_name = display_map.get(current_model, current_model)
                        widget.setCurrentText(display_name)
                    else:
                        widget.setCurrentText(current_model)
                elif value is None:
                    widget.setCurrentText(self._t("upscale_ratio_not_use"))
                elif realcugan_models:
                    widget.setCurrentText(realcugan_models[0])
            elif current_upscaler == "mangajanai":
                # 显示 MangaJaNai 特殊选项
                mangajanai_options = ["x2", "x4", "DAT2 x4"]
                all_options = [self._t("upscale_ratio_not_use")] + mangajanai_options
                widget.addItems(all_options)
                
                # 设置当前值 - upscale_ratio 直接存储选项字符串
                if value is None:
                    widget.setCurrentText(self._t("upscale_ratio_not_use"))
                elif isinstance(value, str) and value in mangajanai_options:
                    widget.setCurrentText(value)
                elif value == 2:
                    widget.setCurrentText("x2")
                else:
                    widget.setCurrentText("x4")
            else:
                # 显示普通倍率选项
                ratio_options = [self._t("upscale_ratio_not_use"), "2", "3", "4"]
                widget.addItems(ratio_options)
                # 设置当前值
                if value is None:
                    widget.setCurrentText(self._t("upscale_ratio_not_use"))
                else:
                    widget.setCurrentText(str(value))
            
            widget.currentTextChanged.connect(lambda text, k=full_key: self._on_upscale_ratio_changed(text, k))
        
        elif isinstance(value, (int, float)):
            widget = QLineEdit(str(value))
            widget.setMaximumWidth(106)
            if full_key == "inpainter.blur_radius":
                widget.setValidator(IntRangeValidator(0, 200, widget, default_val=0))
                widget.setPlaceholderText("0~200")
            elif full_key in {"cli.resource_cpu_percent", "cli.resource_ram_percent", "cli.resource_vram_percent"}:
                widget.setValidator(IntRangeValidator(1, 99, widget, default_val=value))
            widget.editingFinished.connect(lambda k=full_key, w=widget: self._on_numeric_input_changed(w.text(), k, float if isinstance(value, float) else int, w))

        elif value is None and key in _OPTIONAL_INPUT_KEYS:
            # 处理值为 None 的可选参数（数值/字符串）
            widget = QLineEdit("")
            # 根据参数名设置提示文本
            if key == 'tile_size':
                widget.setPlaceholderText(self._t("Default: 400"))
                widget.editingFinished.connect(lambda k=full_key, w=widget: self._on_numeric_input_changed(w.text(), k, int))
            elif key == 'line_spacing':
                widget.setPlaceholderText(self._t("Default: 1.0 (multiplier for base spacing)"))
                widget.editingFinished.connect(lambda k=full_key, w=widget: self._on_numeric_input_changed(w.text(), k, float))
            elif key == 'letter_spacing':
                widget.setPlaceholderText(self._t("Default: 1.0 (multiplier for base spacing)"))
                widget.editingFinished.connect(lambda k=full_key, w=widget: self._on_numeric_input_changed(w.text(), k, float))
            elif key == 'font_size':
                widget.setPlaceholderText(self._t("Auto"))
                widget.editingFinished.connect(lambda k=full_key, w=widget: self._on_numeric_input_changed(w.text(), k, int))
            elif key == 'ocr_vl_custom_prompt':
                widget.setMinimumWidth(320)
                widget.setPlaceholderText(self._t("OCR: Extract all Arabic text."))
                widget.editingFinished.connect(lambda k=full_key, w=widget: self._on_setting_changed(w.text(), k, None))
            elif key == 'ai_ocr_custom_prompt':
                widget.setMinimumWidth(320)
                widget.setPlaceholderText(self._t("Read the text and return only the recognized text."))
                widget.editingFinished.connect(lambda k=full_key, w=widget: self._on_setting_changed(w.text(), k, None))

        elif (isinstance(value, str) or value is None) and (options or display_map):
            widget = QComboBox()
            if key == "translator":
                self.translator_combo = widget
                widget.setMinimumWidth(180)  # 设置翻译器下拉框最小宽度
            elif full_key == "ocr.ocr_vl_language_hint":
                widget.setMinimumWidth(260)  # OCR语言全称较长，避免被截断
            else:
                widget.setMinimumWidth(180)
            
            if display_map:
                widget.addItems(list(display_map.values()))
                current_display_name = display_map.get(value) if value is not None else None
                if current_display_name:
                    widget.setCurrentText(current_display_name)
                widget.currentTextChanged.connect(lambda text, k=full_key, dm=display_map: self._on_setting_changed(text, k, dm))
            else:
                widget.addItems(options)
                if value is not None:
                    widget.setCurrentText(value)
                else:
                    # 对于 None 值，设置第一个选项为默认值（通常是 "不使用"）
                    if options:
                        widget.setCurrentText(options[0])
                widget.currentTextChanged.connect(lambda text, k=full_key: self._on_setting_changed(text, k, None))

        elif isinstance(value, str):
            widget = QLineEdit(value)
            if full_key in {"ocr.ocr_vl_custom_prompt", "ocr.ai_ocr_custom_prompt"}:
                widget.setMinimumWidth(320)
                if full_key == "ocr.ocr_vl_custom_prompt":
                    widget.setPlaceholderText(self._t("OCR: Extract all Arabic text."))
                else:
                    widget.setPlaceholderText(self._t("Read the text and return only the recognized text."))
            widget.editingFinished.connect(lambda k=full_key, w=widget: self._on_setting_changed(w.text(), k, None))
        if widget is not None:
            row = _ClickableRow(self, full_key, label_text, widget)
            value_widget = widget[0] if isinstance(widget, (list, tuple)) else widget
            self._settings_value_bindings[full_key] = (value_widget, dict(display_map or {}))
            _append_settings_row(parent_layout, row)
            added_rows += 1

    return added_rows


def _setting_summary(view, full_key: str) -> str:
    key = "summary_" + full_key.replace(".", "_")
    summary = view._t(key)
    if summary != key:
        return summary
    description = _get_setting_description(view, full_key).strip()
    first_line = description.partition("\n")[0]
    sentence = re.split(r"(?<=[.!?])\s+|(?<=[。！？])", first_line, maxsplit=1)[0]
    if len(sentence) > 145:
        cutoff = sentence.rfind(" ", 0, 141)
        sentence = sentence[:cutoff if cutoff > 100 else 141].rstrip() + "…"
    return sentence


class _ClickableRow(QFrame):
    """One setting with an inline summary and a separate full description."""

    def __init__(self, view, full_key: str, title: str, widget: QWidget | list[QWidget] | tuple[QWidget, ...]):
        super().__init__(objectName="settingsOptionRow")
        self._view = view
        self._full_key = full_key
        self._title = str(title or "").rstrip(":：")
        self._widgets = list(widget) if isinstance(widget, (list, tuple)) else [widget]
        self._event_filter_targets: list[QWidget] = []

        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

        self._row_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self._row_layout.setContentsMargins(13, 9, 13, 9)
        self._row_layout.setSpacing(9)
        copy = QWidget(self)
        copy_layout = QVBoxLayout(copy)
        copy_layout.setContentsMargins(0, 0, 0, 0)
        copy_layout.setSpacing(2)
        self._title_label = StrongBodyLabel()
        self._summary_label = CaptionLabel()
        self._summary_label.setTextColor(*SETTINGS_MUTED_COLORS)
        for label in (self._title_label, self._summary_label):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            copy_layout.addWidget(label)
            self._install_row_event_filter(label)
        self._row_layout.addWidget(copy, 1)

        self._controls = QWidget(self)
        controls_layout = QHBoxLayout(self._controls)
        controls_layout.setContentsMargins(0, 0, 0, 0)
        controls_layout.setSpacing(8)

        for control in self._widgets:
            if isinstance(control, QComboBox):
                control.setMaximumWidth(280)
            elif isinstance(control, (QLineEdit, FontComboBox)) and control.maximumWidth() > 330:
                control.setMaximumWidth(max(330, control.minimumWidth()))
            controls_layout.addWidget(control)
            self._install_child_event_filter(control)
        self._row_layout.addWidget(self._controls, alignment=Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
        self.setText(title)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        needed = self._controls.sizeHint().width() + 230
        direction = QBoxLayout.Direction.LeftToRight if event.size().width() >= needed else QBoxLayout.Direction.TopToBottom
        if self._row_layout.direction() != direction:
            self._row_layout.setDirection(direction)

    def _install_child_event_filter(self, widget):
        self._install_row_event_filter(widget)
        for child in widget.findChildren(QWidget):
            self._install_row_event_filter(child)

    def _install_row_event_filter(self, widget: QWidget):
        widget.installEventFilter(self)
        self._event_filter_targets.append(widget)

    def _cleanup_event_filters(self):
        targets = list(getattr(self, "_event_filter_targets", []))
        self._event_filter_targets = []
        for widget in targets:
            try:
                widget.removeEventFilter(self)
            except RuntimeError:
                pass

    def eventFilter(self, obj, event):
        from PyQt6.QtCore import QEvent
        if event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.FocusIn):
            self._activate()
        return False  # 不消费事件，让子控件正常工作

    def _activate(self):
        self._view.settings_page.select_setting(
            self, self._full_key, self._title, _get_setting_description(self._view, self._full_key)
        )

    def setText(self, text: str):
        self._title = str(text or "").rstrip(":：")
        self._title_label.setText(self._title)
        summary = _setting_summary(self._view, self._full_key)
        self._summary_label.setText(summary)
        self._summary_label.setVisible(bool(summary))
        self._widgets[0].setAccessibleName(self._title)
        self._widgets[0].setAccessibleDescription(summary)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._activate()
        super().mouseReleaseEvent(event)
