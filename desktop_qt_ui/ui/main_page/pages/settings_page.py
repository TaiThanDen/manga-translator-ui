import json
import logging

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QBoxLayout, QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QSizePolicy, QStackedWidget, QToolButton,
    QVBoxLayout, QWidget,
)
from qfluentwidgets import (
    BodyLabel, CaptionLabel, FluentIcon as FIF, PushButton, ScrollArea,
    StrongBodyLabel, SubtitleLabel, ThemeColor, TitleLabel, isDarkTheme, qconfig, themeColor,
)

from desktop_qt_ui.ui.mangat_library_settings import LibraryLocationCard
from desktop_qt_ui.ui.mangat_reader_controls import DARK_READER_BACKGROUND, DARK_READER_INK
from ui.widgets.motion_widgets import VerticalTabPill
from utils.resource_helper import resource_path


_SETTINGS_TAB_LAYOUT_FILE = resource_path("desktop_qt_ui/ui/main_page/settings_tab_layout.json")
_SECTION_ICONS = {
    "General": FIF.SETTING,
    "Library": FIF.LIBRARY,
    "Resource Protection": FIF.FILTER,
    "Detection": FIF.VIEW,
    "OCR": FIF.DOCUMENT,
    "Translation": FIF.LANGUAGE,
    "Inpainting": FIF.BROOM,
    "Typesetting": FIF.FONT,
    "Mode Specific": FIF.TILES,
}
_SYSTEM_SECTIONS = {"General", "Library", "Resource Protection", "Application Settings"}
SETTINGS_MUTED_COLORS = ("#4f5e70", "#b8bdc6")


def _load_reclassify_settings_layout():
    try:
        with open(_SETTINGS_TAB_LAYOUT_FILE, encoding="utf-8") as file:
            return json.load(file).get("tabs", [])
    except (OSError, ValueError) as exc:
        logging.getLogger(__name__).warning("Could not load settings layout: %s", exc)
        return []


def _plain_label(label_type, name=""):
    label = label_type()
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    if name in {"settingsMuted", "settingsNavGroup"}:
        label.setTextColor(*SETTINGS_MUTED_COLORS)
    return label


def _scroll_area(parent):
    scroll = ScrollArea(parent)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.enableTransparentBackground()
    scroll.viewport().setObjectName("settingsScrollViewport")
    return scroll


def _create_settings_tab_page():
    scroll = _scroll_area(None)
    rows = QWidget(scroll, objectName="settingsForm")
    layout = QVBoxLayout(rows)
    layout.setContentsMargins(2, 0, 12, 6)
    layout.setSpacing(1)
    layout.addStretch()
    scroll.setWidget(rows)
    return scroll, rows


class SettingsPage(QWidget):
    def __init__(self, view):
        super().__init__()
        self.view = view
        self.sections = {}
        self.section_buttons = QButtonGroup(self)
        self.option_pills = {}
        self.selected_setting = None
        self.description = None
        self.compact = None
        self.setObjectName("settingsWorkspace")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 14)
        layout.setSpacing(20)

        self.header = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.header.setSpacing(12)
        heading = QVBoxLayout()
        heading.setSpacing(3)
        self.title = TitleLabel()
        self.subtitle = _plain_label(BodyLabel, "settingsMuted")
        heading.addWidget(self.title)
        heading.addWidget(self.subtitle)
        self.header.addLayout(heading, 1)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.export_button = PushButton(FIF.SHARE, "", self)
        self.import_button = PushButton(FIF.DOWNLOAD, "", self)
        self.export_button.clicked.connect(view.controller.export_config)
        self.import_button.clicked.connect(view.controller.import_config)
        actions.addWidget(self.export_button)
        actions.addWidget(self.import_button)
        actions.addStretch()
        self.header.addLayout(actions)
        layout.addLayout(self.header)

        workspace = QHBoxLayout()
        workspace.setSpacing(20)
        layout.addLayout(workspace, 1)

        navigation = QFrame(objectName="settingsNavigation")
        navigation.setFixedWidth(204)
        nav_layout = QVBoxLayout(navigation)
        nav_layout.setContentsMargins(8, 10, 8, 10)
        nav_scroll = _scroll_area(navigation)
        nav_layout.addWidget(nav_scroll)
        nav_content = QWidget(objectName="settingsNavigationContent")
        nav_sections = QVBoxLayout(nav_content)
        nav_sections.setContentsMargins(3, 0, 5, 0)
        nav_sections.setSpacing(10)
        nav_scroll.setWidget(nav_content)
        workspace.addWidget(navigation)
        self.navigation_pill = VerticalTabPill(nav_content)

        self.nav_groups = {}
        for name in ("Application", "Translation pipeline"):
            label = _plain_label(StrongBodyLabel, "settingsNavGroup")
            group = QVBoxLayout()
            group.setSpacing(4)
            group.addWidget(label)
            nav_sections.addLayout(group)
            self.nav_groups[name] = (label, group)
        nav_sections.addStretch()

        main = QVBoxLayout()
        main.setSpacing(14)
        workspace.addLayout(main, 1)
        section_header = QHBoxLayout()
        section_header.setSpacing(10)
        section_copy = QVBoxLayout()
        section_copy.setSpacing(3)
        self.section_title = _plain_label(SubtitleLabel)
        self.section_hint = _plain_label(BodyLabel, "settingsMuted")
        section_copy.addWidget(self.section_title)
        section_copy.addWidget(self.section_hint)
        section_header.addLayout(section_copy, 1)
        self.details_button = PushButton(FIF.INFO, "", self)
        self.details_button.setCheckable(True)
        self.details_button.setChecked(True)
        self.details_button.toggled.connect(self._toggle_details)
        section_header.addWidget(self.details_button, alignment=Qt.AlignmentFlag.AlignTop)
        main.addLayout(section_header)

        self.body = QGridLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setHorizontalSpacing(16)
        self.body.setVerticalSpacing(12)
        self.body.setColumnStretch(0, 1)
        self.body.setRowStretch(1, 1)
        main.addLayout(self.body, 1)
        self.stack = QStackedWidget(self)
        self.stack.currentChanged.connect(self._section_changed)
        self.body.addWidget(self.stack, 1, 0)

        self.details = _scroll_area(self)
        details_body = QWidget(objectName="settingsForm")
        details_body_layout = QVBoxLayout(details_body)
        details_body_layout.setContentsMargins(0, 0, 1, 0)
        details_body_layout.setSpacing(0)
        details_content = QFrame(objectName="settingsDetailsCard")
        details_layout = QVBoxLayout(details_content)
        details_layout.setContentsMargins(14, 13, 14, 13)
        details_layout.setSpacing(8)
        self.details_heading = _plain_label(StrongBodyLabel)
        self.details_name = _plain_label(StrongBodyLabel, "settingsDetailsName")
        self.details_copy = _plain_label(BodyLabel, "settingsMuted")
        self.details_key = _plain_label(CaptionLabel, "settingsMuted")
        self.details_key.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        for label in (self.details_heading, self.details_name, self.details_copy, self.details_key):
            details_layout.addWidget(label)
        details_body_layout.addWidget(details_content)
        details_body_layout.addStretch()
        self.details.setWidget(details_body)

        self._apply_theme()
        qconfig.themeChanged.connect(self._apply_theme)
        qconfig.themeColorChanged.connect(self._apply_theme)
        self._layout_details(False)

    def add_section(self, title, widget):
        button = QToolButton()
        button.setObjectName("settingsSectionButton")
        button.setCheckable(True)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        button.setMinimumHeight(38)
        button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        icon = _SECTION_ICONS.get(title, FIF.TILES)
        button.setIcon(icon.icon())
        index = self.stack.count()
        self.sections[index] = (title, button, icon)
        self.section_buttons.addButton(button, index)
        group = "Application" if title in _SYSTEM_SECTIONS else "Translation pipeline"
        self.nav_groups[group][1].addWidget(button)
        if title != "Library":
            rows = widget.widget()
            self.option_pills[rows] = VerticalTabPill(rows)
        self.stack.addWidget(widget)
        button.clicked.connect(lambda: self.stack.setCurrentIndex(index))

    def _section_changed(self, index):
        if index not in self.sections:
            return
        button = self.sections[index][1]
        button.setChecked(True)
        self.navigation_pill.select(button)
        current_rows = self.stack.currentWidget().widget()
        if self.selected_setting is None or self.selected_setting.parentWidget() is not current_rows:
            self.clear_setting_selection()
        self._refresh_section_text()
        self._toggle_details(self.details_button.isChecked())

    def select_setting(self, row, key, name, description):
        rows = row.parentWidget()
        if rows is self.stack.currentWidget().widget():
            if self.selected_setting is not None and self.selected_setting.parentWidget() is not rows:
                self.clear_setting_selection()
            self.selected_setting = row
            self.option_pills[rows].select(row)
            self.show_description(key, name, description)

    def clear_setting_selection(self):
        if self.selected_setting is not None:
            self.option_pills[self.selected_setting.parentWidget()].select(None)
            self.selected_setting = None
        self.show_description()

    def _refresh_section_text(self):
        section = self.sections.get(self.stack.currentIndex())
        if section is None:
            return
        title = section[0]
        self.section_title.setText(self.view._t(title))
        key = f"Settings intro: {title}"
        hint = self.view._t(key)
        self.section_hint.setText(hint if hint != key else "")
        self.section_hint.setVisible(hint != key)

    def refresh_texts(self):
        t = self.view._t
        self.title.setText(t("Settings Page Title"))
        self.subtitle.setText(t("Settings Page Subtitle"))
        self.export_button.setText(t("Export Config"))
        self.import_button.setText(t("Import Config"))
        self.details_button.setText(t("Settings Details"))
        self.details_heading.setText(t("Settings Desc Header"))
        for name, (label, _) in self.nav_groups.items():
            label.setText(t(name))
        for title, button, _ in self.sections.values():
            button.setText(t(title))
            button.setAccessibleName(t(title))
            button.setToolTip(t(title))
        self._refresh_section_text()
        self.view.library_location.refresh_texts()
        if self.description is None:
            self.show_description()

    def show_description(self, key="", name="", description=""):
        self.description = key or None
        t = self.view._t
        self.details_name.setText(name)
        self.details_name.setVisible(bool(name))
        self.details_key.setText(t("Settings Desc Key", config_key=key) if key else "")
        self.details_key.setVisible(bool(key))
        self.details_copy.setText(
            (description or t("Settings Desc No Description")) if key else t("Settings Desc Placeholder")
        )
        self.details.verticalScrollBar().setValue(0)

    def _toggle_details(self, checked):
        section = self.sections.get(self.stack.currentIndex())
        available = section is not None and section[0] != "Library"
        self.details_button.setVisible(available)
        self.details.setVisible(available and checked)

    def _layout_details(self, compact):
        if compact == self.compact:
            return
        self.compact = compact
        self.body.removeWidget(self.details)
        self.details.setMinimumWidth(0 if compact else 242)
        self.details.setMaximumWidth(16777215 if compact else 262)
        self.details.setMaximumHeight(172 if compact else 16777215)
        if compact:
            self.body.addWidget(self.details, 0, 0)
        else:
            self.body.addWidget(self.details, 1, 1)
        self.details_button.setChecked(not compact)
        self._toggle_details(not compact)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.header.setDirection(
            QBoxLayout.Direction.TopToBottom if event.size().width() < 700 else QBoxLayout.Direction.LeftToRight
        )
        self._layout_details(event.size().width() < 1080)

    def _apply_theme(self, *_):
        dark = isDarkTheme()
        canvas, ink, panel, hover, line = (
            (DARK_READER_BACKGROUND, DARK_READER_INK, "#252628", "#303236", "#383b40")
            if dark else ("#f5f7fa", "#192333", "#ffffff", "#eef2f7", "#dce2eb")
        )
        muted = SETTINGS_MUTED_COLORS[int(dark)]
        self.details_name.setTextColor(ThemeColor.DARK_2.name(), themeColor().name())
        self.setStyleSheet(f"""
            QWidget#settingsWorkspace, QWidget#settingsScrollViewport, QWidget#settingsForm {{ background: {canvas}; }}
            QWidget#settingsNavigationContent {{ background: {panel}; }}
            QFrame#settingsNavigation, QFrame#settingsDetailsCard {{
                background: {panel}; border: 1px solid {line}; border-radius: 12px;
            }}
            QLabel#settingsNavGroup {{ padding: 5px 7px 2px; }}
            QToolButton#settingsSectionButton {{
                border: 1px solid transparent; border-radius: 7px; padding: 5px 7px;
                text-align: left; background: transparent; color: {muted}; font-size: 13px; font-weight: 500;
            }}
            QToolButton#settingsSectionButton:hover {{ background: {hover}; color: {ink}; }}
            QToolButton#settingsSectionButton:checked {{
                color: {ink}; font-weight: 600;
            }}
            QToolButton#settingsSectionButton:focus {{ background: {hover}; }}
            QFrame#settingsOptionRow {{ background: {panel}; border-bottom: 1px solid {line}; border-radius: 6px; }}
            QFrame#settingsOptionRow:hover {{ background: {hover}; }}
            QLabel#settingsGroupTitle {{ color: {ink}; }}
        """)
        for _, button, icon in self.sections.values():
            button.setIcon(icon.icon())


def create_settings_page(self) -> SettingsPage:
    page = SettingsPage(self)
    self.tab_frames = {}
    self.settings_tab_layout = _load_reclassify_settings_layout()
    self._settings_tabs_use_reclassify = bool(self.settings_tab_layout)
    tabs = self.settings_tab_layout or [
        {"id": title, "title": title}
        for title in ("Application Settings", "Basic Settings", "Advanced Settings", "Options")
    ]
    for index, tab in enumerate(tabs):
        scroll, self.tab_frames[tab["id"]] = _create_settings_tab_page()
        page.add_section(tab["title"], scroll)
        if index == 0:
            library_scroll, library_rows = _create_settings_tab_page()
            self.library_location = LibraryLocationCard(library_rows, self._t)
            library_rows.layout().insertWidget(0, self.library_location)
            page.add_section("Library", library_scroll)
    page.refresh_texts()
    return page
