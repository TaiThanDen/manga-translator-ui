"""
Theme runtime helpers.

This module owns:
- current theme tracking
- qfluentwidgets theme application helpers
"""

from __future__ import annotations

import logging

from PyQt6.QtCore import QEvent, QObject, Qt
from PyQt6.QtGui import QColor, QFont, QFontDatabase
from PyQt6.QtWidgets import QApplication, QPushButton, QToolButton, QWidget
from qfluentwidgets import PushButton, ToolButton, themeColor
from qfluentwidgets.common.style_sheet import CustomStyleSheet, StyleSheetBase, addStyleSheet

from theme_registry import AVAILABLE_THEMES, DEFAULT_THEME, save_companion_theme


logger = logging.getLogger(__name__)

_VALID_THEMES = set(AVAILABLE_THEMES)
_DARK_THEMES = frozenset({"dark", "gray", "forest", "sunset", "rose"})
_THEME_ACCENT_COLORS = {
    "light": "#3F9BF5",
    "dark": "#4A8EE0",
    "gray": "#87A3C4",
    "ocean": "#4A8EE0",
    "forest": "#59B86D",
    "sunset": "#EE974C",
    "rose": "#D86E8C",
}
_CURRENT_THEME = DEFAULT_THEME
ACTION_BUTTON_HEIGHT = 40
_ICON_BUTTON_SIZE = 36


class _ActionButtonStyle(StyleSheetBase):
    def __init__(self, *, rule_editor: bool = False):
        self.rule_editor = rule_editor

    def content(self, theme=None):
        dark = is_dark_theme()
        base = QColor("#292a2d" if dark else "#ffffff")
        accent = rule_editor_accent() if self.rule_editor else QColor(resolve_theme_color())
        surface = QColor("#6f6b72" if dark else "#57545b") if self.rule_editor else accent

        def tint(amount):
            return QColor.fromRgbF(*(
                neutral + (active - neutral) * amount
                for neutral, active in zip(base.getRgbF()[:3], surface.getRgbF()[:3])
            )).name()

        ink = "#f5f5f6" if dark else "#172236"
        normal, hover, pressed, border = (tint(a) for a in ((.13, .20, .24, .29) if dark else (.075, .13, .19, .27)))
        style = f"""
            QPushButton, QToolButton {{ border-radius: 8px; }}
            QPushButton[mangatStandardButton="true"]:enabled, QToolButton[mangatStandardButton="true"]:enabled {{
                background: {normal}; color: {ink}; border: 1px solid {border};
            }}
            QPushButton[mangatStandardButton="true"]:hover:enabled, QToolButton[mangatStandardButton="true"]:hover:enabled {{
                background: {hover};
            }}
            QPushButton[mangatStandardButton="true"]:pressed:enabled, QToolButton[mangatStandardButton="true"]:pressed:enabled {{
                background: {pressed};
            }}
            QPushButton[mangatStandardButton="true"]:focus, QToolButton[mangatStandardButton="true"]:focus {{
                border-color: {accent.name()};
            }}
        """
        if self.rule_editor:
            hue, saturation, _, _ = accent.getHslF()
            fill = QColor.fromHslF(hue, min(saturation, .53), .33)
            style += f"""
                PrimaryPushButton:enabled {{
                    background-color: {fill.name()}; color: white;
                    border: 1px solid {fill.lighter(122).name()};
                }}
                PrimaryPushButton:hover:enabled {{ background-color: {fill.lighter(112).name()}; }}
                PrimaryPushButton:pressed:enabled {{ background-color: {fill.darker(112).name()}; }}
                PrimaryPushButton:focus:enabled {{ border-color: {accent.name()}; }}
            """
        return style


_ACTION_BUTTON_STYLE = _ActionButtonStyle()
_RULE_ACTION_BUTTON_STYLE = _ActionButtonStyle(rule_editor=True)


class _ButtonMetrics(QObject):
    """Apply standard action sizes to widgets created after the main window."""

    def eventFilter(self, widget, event):
        if event.type() == QEvent.Type.Polish:
            fluent = isinstance(widget, (PushButton, ToolButton))
            if fluent or type(widget) in (QPushButton, QToolButton):
                self._apply(widget, fluent)
        return False

    def _apply(self, button, fluent):
        if button.property("mangatButtonMetrics") or button.property("mangatCompactAction"):
            return
        button.setProperty("mangatButtonMetrics", True)
        # Indicators and inline toolbar controls declare their own dimensions.
        labeled = bool(button.text()) and (
            not isinstance(button, QToolButton) or button.toolButtonStyle() != Qt.ToolButtonStyle.ToolButtonIconOnly
        )
        height = ACTION_BUTTON_HEIGHT if labeled else _ICON_BUTTON_SIZE
        if labeled:
            font = button.font()
            font.setWeight(max(font.weight(), QFont.Weight.DemiBold))
            button.setFont(font)
        if button.maximumHeight() < height and not labeled:
            return
        if button.minimumHeight() < height <= button.maximumHeight():
            button.setMinimumHeight(height)
        if not labeled and button.minimumWidth() < _ICON_BUTTON_SIZE <= button.maximumWidth():
            button.setMinimumWidth(_ICON_BUTTON_SIZE)
        custom = CustomStyleSheet(button)
        has_custom_appearance = custom.lightStyleSheet() or custom.darkStyleSheet()
        standard = type(button) in (PushButton, ToolButton, QPushButton, QToolButton) and not has_custom_appearance
        if not fluent:
            standard = standard and not (button.objectName() or button.styleSheet())
        if standard:
            button.setProperty("mangatStandardButton", True)
        if fluent or standard:
            scope = button.parentWidget()
            while scope is not None and not scope.property("mangatRuleEditor"):
                scope = scope.parentWidget()
            addStyleSheet(button, _RULE_ACTION_BUTTON_STYLE if scope is not None else _ACTION_BUTTON_STYLE)


def normalize_theme(theme: str | None) -> str:
    return theme if theme in _VALID_THEMES else DEFAULT_THEME


def monospace_font(size: int = 11) -> QFont:
    preferred_families = ("Cascadia Mono", "Consolas", "Courier New")
    try:
        available_families = set(QFontDatabase.families())
    except Exception:
        available_families = set()

    family = next((name for name in preferred_families if name in available_families), "Consolas")
    font = QFont(family, size)
    font.setStyleHint(QFont.StyleHint.Monospace)
    return font


def resolve_qfluent_theme(theme: str | None = None):
    from qfluentwidgets import Theme

    return Theme.DARK if normalize_theme(theme or _CURRENT_THEME) in _DARK_THEMES else Theme.LIGHT


def resolve_theme_color(theme: str | None = None) -> str:
    return _THEME_ACCENT_COLORS.get(normalize_theme(theme or _CURRENT_THEME), _THEME_ACCENT_COLORS[DEFAULT_THEME])


def rule_editor_accent() -> QColor:
    accent = themeColor()
    hue, saturation, lightness, _ = accent.getHslF()
    if .54 <= hue <= .66:
        return QColor.fromHslF(min(hue + .018, .66), min(saturation, .67), min(lightness, .64))
    return accent


def set_current_theme(theme: str) -> None:
    global _CURRENT_THEME
    _CURRENT_THEME = normalize_theme(theme)


def get_current_theme() -> str:
    return _CURRENT_THEME


def is_dark_theme(theme: str | None = None) -> bool:
    return normalize_theme(theme or _CURRENT_THEME) in _DARK_THEMES


def apply_native_title_bar_theme(widget: QWidget, theme: str | None = None, logger=None) -> None:
    """Apply the qfluentwidgets theme mode to a native Windows title bar for a widget."""
    import sys

    if sys.platform != "win32":
        return

    # 注意：这里只同步 DWMWA_USE_IMMERSIVE_DARK_MODE。
    # 无边框窗口（qframelesswindow）NC 区已被抹平、标题栏由 Qt 自绘，
    # 再设置 DWMWA_CAPTION_COLOR/DWMWA_TEXT_COLOR 并强制 SWP_FRAMECHANGED
    # 会引入 DWM 与 Qt 双绘制者（标题栏重影的头号候选机制），已移除。
    try:
        import ctypes
        from ctypes import wintypes

        resolved_theme = normalize_theme(theme or _CURRENT_THEME)
        hwnd = int(widget.winId())
        if not hwnd:
            return

        dark_caption = is_dark_theme(resolved_theme)
        dwmapi = ctypes.windll.dwmapi

        DWMWA_USE_IMMERSIVE_DARK_MODE = 20
        DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1 = 19

        def _set_dwm_attr(attribute: int, data):
            return dwmapi.DwmSetWindowAttribute(
                wintypes.HWND(hwnd),
                ctypes.c_uint(attribute),
                ctypes.byref(data),
                ctypes.sizeof(data),
            )

        dark_mode = ctypes.c_int(1 if dark_caption else 0)
        result = _set_dwm_attr(DWMWA_USE_IMMERSIVE_DARK_MODE, dark_mode)
        if result != 0:
            fallback_result = _set_dwm_attr(DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1, dark_mode)
            if logger is not None:
                logger.debug(
                    "DwmSetWindowAttribute return codes: immersive_dark_mode=%s, before_20h1=%s",
                    result,
                    fallback_result,
                )
    except Exception as exc:
        if logger is not None:
            logger.debug(f"Failed to apply native title bar theme: {exc}")


def apply_application_theme(theme: str, app: QApplication | None = None) -> None:
    app = app or QApplication.instance()
    if app is None:
        return

    resolved_theme = normalize_theme(theme)
    qfluent_theme = resolve_qfluent_theme(resolved_theme)

    set_current_theme(resolved_theme)

    if not hasattr(app, "_mangat_button_metrics"):
        app._mangat_button_metrics = _ButtonMetrics(app)
        app.installEventFilter(app._mangat_button_metrics)

    from qfluentwidgets import Theme, setTheme, setThemeColor

    setTheme(qfluent_theme)
    accent = resolve_theme_color(resolved_theme)
    setThemeColor(accent)
    try:
        save_companion_theme("dark" if qfluent_theme == Theme.DARK else "light", accent)
    except OSError:
        logger.debug("Could not share the applied theme with the browser companion", exc_info=True)


def apply_charcoal_workspace(page: QWidget) -> None:
    """Use the catalog's charcoal beneath Fluent's translucent surfaces."""
    from qfluentwidgets import CardWidget, isDarkTheme

    from ui.mangat_reader_controls import DARK_READER_BACKGROUND

    dark = isDarkTheme()
    page.setProperty("mangatCharcoalWorkspace", True)
    page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
    page.setStyleSheet(f"""
        QWidget[mangatCharcoalWorkspace="true"], QWidget#qt_scrollarea_viewport {{
            background-color: {DARK_READER_BACKGROUND};
        }}
        CardWidget {{ background-color: {DARK_READER_BACKGROUND}; border-radius: 5px; }}
    """ if dark else "")
    for card in page.findChildren(CardWidget):
        card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, dark)
