"""MangaT library, chapter reader and translation context."""

import asyncio
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from html import escape
import json
import os
from pathlib import Path
import re
import sqlite3
from threading import Event

from PyQt6.QtCore import QEvent, QPoint, QRect, QSettings, QSignalBlocker, QSize, QTimer, QUrl, Qt, pyqtSignal
from PyQt6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QListWidgetItem,
    QMenu, QMessageBox, QStackedWidget, QVBoxLayout, QWidget,
)
from qfluentwidgets import (
    BodyLabel, CaptionLabel, FluentIcon, IconWidget, LineEdit,
    PrimaryPushButton, ProgressBar, PushButton, ScrollArea, SubtitleLabel, TextEdit,
    ToolButton, isDarkTheme, qconfig,
)

from ui.widgets.motion_widgets import Pivot, SwitchButton
from ui.widgets.hover_hint import set_hover_hint
from desktop_qt_ui.mangat_lettering import lettering_metadata_path, load_lettering_samples
from desktop_qt_ui.mangat_missed_dialogue import load_ocr_styles
from desktop_qt_ui.mangat_store import (
    ID, URL, MangaDex, available_pages, canonical_work, companion_gate, database, enqueue,
    has_vietnamese_reference, identifier, library_root, link_work, numbered_chapter, order,
)
from desktop_qt_ui.mangat_work_merge import merge_choices, merge_destination, work_url, work_urls
from desktop_qt_ui.mangat_library_location import check_writable
from desktop_qt_ui.mangat_catalog import read_catalog
from desktop_qt_ui.mangat_browser_capture import comix_series, group_comix_works
from desktop_qt_ui.mangat_memory import SUPPORTED, extract as extract_memory, read_pages, sample_pages
from desktop_qt_ui.mangat_context import configured_source, linked_memory, save_context_note, work_context
from desktop_qt_ui import mangat_continuation as continuation
from desktop_qt_ui.ui import mangat_reader_state as reader_state
from desktop_qt_ui.ui.mangat_catalog_view import CatalogView
from desktop_qt_ui.ui.mangat_context_view import ContextView
from desktop_qt_ui.ui.mangat_i18n import language_name, tr
from desktop_qt_ui.ui.mangat_lettering_view import LETTERING_HISTORY_KEYS, ReaderLettering
from desktop_qt_ui.ui.mangat_page_progress import PageProgress
from desktop_qt_ui.ui.mangat_motion_panels import InboxDialog
from desktop_qt_ui.ui.mangat_surface_motion import SpringLink, SurfaceTransition
from ui.widgets.motion_curves import motion_enabled
from desktop_qt_ui.ui.mangat_reader_controls import (
    DARK_READER_BACKGROUND, DARK_READER_BORDER, DARK_READER_INK, DARK_READER_MUTED, DARK_READER_PANEL,
    ReaderIcon, ReaderLocationCombo, ReaderSectionBody, ReaderSidebarScrollArea, ReaderTranslationDialog,
    SlidingReaderPanel,
    style_reader_button,
)
from desktop_qt_ui.ui.mangat_reader_shortcuts import ReaderShortcuts
from desktop_qt_ui.ui.mangat_reader_strip import ReaderArtwork, ReaderStrip, fit_size, page_size, read_artwork
from desktop_qt_ui.ui.mangat_translation_overlay import ChapterLoading, TranslationOverlay
from desktop_qt_ui.ui.mangat_work_detail import CHAPTER_DATA, MergeWorkDialog, WorkDetail, text as detail_text
from desktop_qt_ui.ui.secondary_pages.fluent_dialog import FluentSecondaryDialog
from ui.widgets.toast_notification import ToastManager
from ui.widgets.wheel_filter import TopLevelComboBox


KINDS = {
    "Ngữ cảnh ngắn hạn": "short", "Ngữ cảnh dài hạn": "long",
    "Xưng hô": "address", "Từ đặc biệt": "term", "Văn phong": "style",
}
USER_ROLE = Qt.ItemDataRole.UserRole
BACK_KEYS = ("Alt+Left", "Back")
PREFERRED_LANGUAGE_CODES = ("VIN", "ENG", "JPN", "KOR", "CHS", "CHT")
MANGA_PLUS_LINK = re.compile(r"https://mangaplus\.shueisha\.co\.jp/((?:viewer|titles)/[1-9][0-9]{0,11})/?(?:[?#][^\s]*)?", re.I)


@dataclass
class ContinuousTranslation:
    source: dict
    language: str
    after: str | None
    chapters: deque[tuple[str, str]]
    catalog_available: bool
    waiting_revision: str = ""
    acquisition: tuple[str, str] | None = None
    catalog_requested: bool = False


def button(text, action, layout, *, primary=False):
    widget = (PrimaryPushButton if primary else PushButton)(text)
    widget.clicked.connect(action)
    layout.addWidget(widget)
    return widget


def label(text, cls=BodyLabel):
    widget = cls(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    return widget


def reader_tool(icon, name, action, *, height=38, quiet=False):
    control = ToolButton(icon)
    control.setFixedSize(36, height)
    control.setIconSize(QSize(22, 22))
    control.setAccessibleName(name)
    set_hover_hint(control, name)
    control.clicked.connect(action)
    style_reader_button(control, quiet=quiet)
    return control


class ReaderCombo(TopLevelComboBox):
    def addItem(self, text, data=None, *, icon=None):
        super().addItem(text, icon=icon.qicon() if icon else None, userData=data)


class ReaderActionButton(PushButton):
    """A reader control with a stable, leading icon and a visible state label."""

    def __init__(self, action):
        super().__init__()
        self.setMinimumHeight(40)
        self.clicked.connect(action)
        style_reader_button(self)
        content = QHBoxLayout(self)
        content.setContentsMargins(12, 4, 12, 4)
        content.setSpacing(12)
        self.state_icon = IconWidget(self)
        self.state_icon.setFixedSize(22, 22)
        self.state_label = BodyLabel(self)
        for widget in (self.state_icon, self.state_label):
            widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        content.addWidget(self.state_icon)
        content.addWidget(self.state_label, 1)

    def set_state(self, name, text, icon):
        self.state_icon.setIcon(icon)
        self.state_label.setText(text)
        self.setAccessibleName(f"{name}: {text}" if name else text)


class LibraryTabs(QWidget):
    currentChanged = pyqtSignal(int)

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.pivot = Pivot(self)
        layout.addWidget(self.pivot, alignment=Qt.AlignmentFlag.AlignLeft)
        self.stack = QStackedWidget(self)
        self.stack.currentChanged.connect(self.currentChanged)
        layout.addWidget(self.stack, 1)

    def addTab(self, widget, title):
        index = self.stack.addWidget(widget)
        tab = self.pivot.addItem(str(index), title, onClick=lambda: self.setCurrentIndex(index))
        if index == 0:
            self.setCurrentIndex(index)
        return tab

    def setCurrentIndex(self, index):
        self.pivot.setCurrentItem(str(index))
        self.stack.setCurrentIndex(index)

    def currentIndex(self):
        return self.stack.currentIndex()

    def currentWidgetIs(self, widget):
        return self.stack.currentWidget() is widget


class Library(QWidget):
    availability_changed = pyqtSignal(str)
    chapter_review_progress = pyqtSignal(object, int, int, int)
    LIBRARY_MARGINS = (20, 14, 20, 12)

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.logic = window.app_logic
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mangat-import")
        self.analysis_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mangat-memory")
        self.job = self.future = self.active_translation = None
        self.chapter_review = None
        self.chapter_review_rendered_count = 0
        self.continuous_run = None
        self.active_memory_provider = ""
        self.translation_wave_page = None
        self.translation_pages_ready = set()
        self.translation_page_progress = {}
        self.pending_version_selection = {}
        self.queued_reader_pages = set()
        self.analysis_future = self.reference_scan = None
        self.continuation_job = None
        self.memory_revision = None
        self.changing_location = False
        self.location_error = ""
        self.chapter_id = self.work_id = self.memory_id = None
        self.index = 0
        self.pages = []
        self.image_path = None
        self.paged_sources = {}
        self.reader_display_paths = []
        self.reader_row = None
        self.reader_zoom = 1.0
        self.reader_click_origin = None
        self.fullscreen_state = None
        self.app_navigation_was_hidden = None
        self.context_from_reader = False
        self.chapter_options = []
        self.reader_jump = None
        self.reader_jumps = {}
        self.chapter_landings = {}
        self.settings = QSettings("MangaT", "Reader")
        self.setObjectName("mangat_library")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*self.LIBRARY_MARGINS)
        layout.setSpacing(9)
        self.library_toolbar = QWidget()
        toolbar = QVBoxLayout(self.library_toolbar)
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.setSpacing(layout.spacing())
        self.status = label("", CaptionLabel)
        bar = QHBoxLayout()
        self.url = SpringLink()
        self.url.setPlaceholderText("Link MangaDex hoặc MANGA Plus")
        self.url.returnPressed.connect(self.import_url)
        bar.addWidget(self.url, 1)
        button("Nhập link", self.import_url, bar, primary=True)
        button("Nhập cặp Anh–Việt", self.import_pair, bar)
        button("Hàng đợi", self.show_inbox, bar)
        toolbar.addLayout(bar)
        toolbar.addWidget(label("MangaDex nhập trực tiếp. MANGA Plus mở trong trình duyệt để nhập bằng tiện ích MangaT.", CaptionLabel))
        self.progress = ProgressBar()
        self.progress.hide()
        self.toolbar_feedback = QVBoxLayout()
        toolbar.addLayout(self.toolbar_feedback)
        self.toolbar_feedback.addWidget(self.status)
        self.toolbar_feedback.addWidget(self.progress)
        layout.addWidget(self.library_toolbar)
        self.tabs = LibraryTabs()
        layout.addWidget(self.tabs, 1)
        self.build_catalog()
        self.build_reader()
        self.build_memory()
        self.target.currentIndexChanged.connect(self.refresh_catalog_cards)
        self.active_tab = self.tabs.currentIndex()
        self.tabs.currentChanged.connect(self.on_tab_changed)
        if hasattr(window, "stackedWidget") and getattr(window, "navigationInterface", None) is not None:
            window.stackedWidget.currentChanged.connect(self.on_workspace_changed)
        self.reload_location()
        self.apply_reader_theme()
        qconfig.themeChangedFinished.connect(self.apply_reader_theme)
        qconfig.themeColorChanged.connect(self.update_reader_title)
        qconfig.themeColorChanged.connect(self.catalog.apply_theme)
        qconfig.themeColorChanged.connect(self.work_page.apply_theme)
        self.logic.file_translated.connect(self.record_output)
        self.logic.file_translation_progress.connect(self.record_page_progress)
        self.chapter_review_progress.connect(self.show_chapter_review_progress, Qt.ConnectionType.QueuedConnection)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(900)

    def build_catalog(self):
        self.catalog_pages = QStackedWidget()
        self.catalog = CatalogView()
        self.catalog.work_opened.connect(self.show_work)
        self.catalog_pages.addWidget(self.catalog)
        self.work_page = WorkDetail()
        self.catalog_pages.addWidget(self.work_page)
        self.catalog_transition = SurfaceTransition(self.catalog_pages)
        self.back_to_catalog = self.work_page.back
        self.back_to_catalog.clicked.connect(self.show_series_list)
        self.back_to_catalog.setToolTip(f"{self.back_to_catalog.text()} · Alt+←")
        self.work_page.tag_selected.connect(self.filter_library_tag)
        self.work_page.merge.clicked.connect(self.merge_work)
        self.catalog_button = self.work_page.catalog_button
        self.catalog_button.clicked.connect(self.request_catalog)
        self.language_filter = self.work_page.language
        self.language_filter.currentIndexChanged.connect(self.refresh_chapters)
        self.chapters = self.work_page.chapters
        self.chapters.read_requested.connect(self.read_work_chapter)
        self.chapters.download_requested.connect(lambda release: self.queue("chapter", release, "download"))
        self.chapters.reference_requested.connect(lambda release: self.queue("chapter", release, "reference"))
        self.resume_button = self.work_page.resume
        self.resume_button.clicked.connect(self.resume_work)
        self.work_page.first.clicked.connect(self.read_first_work_chapter)
        series_tab = self.tabs.addTab(self.catalog_pages, "Truyện")
        series_tab.clicked.connect(self.show_series_list)

    def show_series_list(self):
        self.catalog_transition.hide()
        self.catalog_pages.setCurrentWidget(self.catalog)
        active_card = next((card for card in self.catalog.cards if card.work_id == self.work_id), None)
        if active_card is not None:
            active_card.setFocus()
        else:
            self.catalog.focus_search()

    def show_work(self, work_id):
        self.catalog_transition.hide()
        source = None
        if self.catalog_pages.currentWidget() is self.catalog and self.catalog.isVisible() and motion_enabled(self):
            card = next((candidate for candidate in self.catalog.cards if candidate.work_id == work_id), None)
            if card is not None and not card.cover.visibleRegion().isEmpty():
                cover = card.cover
                source = cover.grab(), QRect(cover.mapTo(self.catalog_pages, QPoint()), cover.size())
        self.open_work(work_id)
        if self.work_id is not None:
            self.catalog_pages.setCurrentWidget(self.work_page)
            self.back_to_catalog.setFocus()
            if source is not None:
                cover = self.work_page.cover
                target = QRect(cover.mapTo(self.catalog_pages, QPoint()), cover.size())
                self.catalog_transition.run(*source, target)

    def filter_library_tag(self, tag):
        self.show_series_list()
        self.catalog.select_tag(tag)

    def build_reader(self):
        self.reader_page = QWidget()
        page = self.reader_page
        self.reader_toasts = ToastManager(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.reader_header = QWidget()
        bar = QHBoxLayout(self.reader_header)
        bar.setContentsMargins(12, 4, 12, 0)
        self.reader_heading = label("Chọn một chương từ Thư viện.")
        bar.addWidget(self.reader_heading, 1)
        bar.addWidget(reader_tool(ReaderIcon.MENU, "Ẩn hoặc hiện bảng đọc", self.toggle_reader_tools, quiet=True))
        layout.addWidget(self.reader_header)
        reader_body = QWidget()
        body = QHBoxLayout(reader_body)
        self.reader_body_layout = body
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self.reader_stage = QWidget()
        self.reader_stage_layout = QGridLayout(self.reader_stage)
        self.reader_stage_layout.setContentsMargins(0, 0, 0, 0)
        self.reader_stage_layout.addWidget(reader_body, 0, 0)
        self.surface = QStackedWidget()
        self.surface.setObjectName("mangatReaderSurface")
        self.scroll = ScrollArea()
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.image = ReaderArtwork()
        self.scroll.setWidget(self.image)
        self.page_turn = SurfaceTransition(self.scroll.viewport())
        self.strip = ReaderStrip(self.follow_strip, self.sync_translation_effects)
        self.scroll_translation = TranslationOverlay(self.scroll.viewport())
        self.strip_translation = TranslationOverlay(self.strip.viewport())
        for bar in (self.scroll.verticalScrollBar(), self.scroll.horizontalScrollBar()):
            bar.valueChanged.connect(self.sync_translation_effects)
        self.surface.addWidget(self.scroll)
        self.surface.addWidget(self.strip)
        artwork_area = QWidget()
        artwork_layout = QGridLayout(artwork_area)
        artwork_layout.setContentsMargins(0, 0, 0, 0)
        artwork_layout.addWidget(self.surface, 0, 0)
        self.chapter_loading = ChapterLoading("Đang chuyển chương…")
        artwork_layout.addWidget(self.chapter_loading, 0, 0)
        body.addWidget(artwork_area, 1)
        self.reader_input = (self.scroll.viewport(), self.strip.viewport(), self.image, self.strip.background)
        for widget in self.reader_input:
            widget.installEventFilter(self)
        self.window.installEventFilter(self)
        self.zoom_render_timer = QTimer(self)
        self.zoom_render_timer.setSingleShot(True)
        self.zoom_render_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.zoom_render_timer.setInterval(16)
        self.zoom_render_timer.timeout.connect(self.render_zoom)
        self.zoom_anchor = None
        self.reader_click_timer = QTimer(self)
        self.reader_click_timer.setSingleShot(True)
        self.reader_click_timer.timeout.connect(self.finish_reader_click)
        self.pending_reader_click = None
        self.reader_tools = ReaderSidebarScrollArea(self.reader_stage)
        self.reader_tools.setFrameShape(QFrame.Shape.NoFrame)
        self.reader_tools.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.reader_tools.setWidgetResizable(True)
        self.reader_panel = SlidingReaderPanel(self.reader_tools, self.reader_stage)
        sidebar = QFrame()
        sidebar.setObjectName("mangatReaderToolsPanel")
        self.reader_tools.setWidget(sidebar)
        tools = QVBoxLayout(sidebar)
        tools.setContentsMargins(16, 12, 14, 40)
        tools.setSpacing(8)
        layout.addWidget(self.reader_stage, 1)
        self.reading_progress = PageProgress(page)
        self.reading_progress.setRange(0, 0)
        self.reading_progress.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.reading_progress.valueChanged.connect(self.seek_page)
        self.reader_stage_layout.addWidget(self.reading_progress, 0, 0, Qt.AlignmentFlag.AlignBottom)
        self.reader_reopen = reader_tool(ReaderIcon.MENU, "Mở bảng đọc", self.toggle_reader_tools)
        reopen = QWidget(self.reader_stage)
        reopen_layout = QHBoxLayout(reopen)
        reopen_layout.setContentsMargins(0, 8, 8, 0)
        reopen_layout.addWidget(self.reader_reopen)
        self.reader_stage_layout.addWidget(reopen, 0, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
        self.reader_reopen_area = reopen
        self.reader_back_area = QWidget(self.reader_stage)
        back_layout = QHBoxLayout(self.reader_back_area)
        back_layout.setContentsMargins(46, 8, 0, 0)
        self.reader_back = reader_tool(ReaderIcon.BACK, "Về thư viện", self.show_reader_catalog)
        set_hover_hint(self.reader_back, "Về thư viện · Alt+←")
        back_layout.addWidget(self.reader_back)
        self.reader_stage_layout.addWidget(self.reader_back_area, 0, 0,
                                           Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)

        sidebar_header = QHBoxLayout()
        sidebar_header.addWidget(reader_tool(ReaderIcon.CLOSE, "Đóng bảng đọc", self.toggle_reader_tools, quiet=True))
        sidebar_header.addStretch()
        sidebar_header.addWidget(reader_tool(ReaderIcon.CONTEXT, "Ngữ cảnh", self.show_reader_context, quiet=True))
        self.reader_pin = reader_tool(ReaderIcon.PIN, "Ghim bảng đọc", self.toggle_reader_pin, quiet=True)
        self.reader_pin.setCheckable(True)
        sidebar_header.addWidget(self.reader_pin)
        tools.addLayout(sidebar_header)
        tools.addSpacing(4)
        self.reader_book = self.reader_metadata(tools, ReaderIcon.BOOK, "Chưa mở chương", "mangatReaderTitle")
        self.reader_book.setTextFormat(Qt.TextFormat.RichText)
        self.reader_book.setTextInteractionFlags(
            Qt.TextInteractionFlag.LinksAccessibleByMouse | Qt.TextInteractionFlag.LinksAccessibleByKeyboard
        )
        self.reader_book.setToolTip("Mở truyện và danh sách chương")
        self.reader_book.linkActivated.connect(self.show_reader_catalog)
        self.reader_chapter = self.reader_metadata(tools, ReaderIcon.PAGE, "", "mangatReaderChapter")
        tools.addSpacing(8)
        controls = QHBoxLayout()
        self.previous = reader_tool(ReaderIcon.PREVIOUS, "Trang trước", lambda: self.move_page(-1), height=52)
        controls.addWidget(self.previous)
        self.page_picker = ReaderLocationCombo("Trang")
        self.page_picker.setAccessibleName("Chọn trang")
        self.page_picker.currentIndexChanged.connect(self.pick_page)
        controls.addWidget(self.page_picker, 1)
        self.next = reader_tool(ReaderIcon.NEXT, "Trang sau", lambda: self.move_page(1), height=52)
        controls.addWidget(self.next)
        tools.addLayout(controls)
        chapters = QHBoxLayout()
        chapter_previous = reader_tool(ReaderIcon.PREVIOUS, "Chương trước", lambda: self.move_chapter(-1), height=52)
        chapters.addWidget(chapter_previous)
        self.chapter_picker = ReaderLocationCombo("Chương")
        self.chapter_picker.setAccessibleName("Chọn chương")
        self.chapter_picker.currentIndexChanged.connect(self.pick_chapter)
        chapters.addWidget(self.chapter_picker, 1)
        chapter_next = reader_tool(ReaderIcon.NEXT, "Chương sau", lambda: self.move_chapter(1), height=52)
        chapters.addWidget(chapter_next)
        for control, name, hint in ((self.previous, "Trang trước", "Page Up"),
                                    (self.next, "Trang sau", "Page Down")):
            control.setToolTip(f"{name} · {hint}")
        tools.addLayout(chapters)
        self.page_count = label("", QLabel)
        self.page_count.setObjectName("mangatReaderSecondary")
        self.page_count.setAlignment(Qt.AlignmentFlag.AlignRight)
        tools.addWidget(self.page_count)

        self.display_tools, self.display_toggle = self.reader_disclosure(
            tools, "Hiển thị", "displayToolsOpen", "Thu mục hiển thị", "Mở mục hiển thị",
        )
        tools.addWidget(self.display_tools)
        display_tools = self.display_tools.contents
        self.build_reader_settings()
        self.page_flip = SwitchButton()
        self.page_flip.setOnText("Hiệu ứng lật trang")
        self.page_flip.setOffText("Hiệu ứng lật trang")
        self.page_flip.indicator.setAccessibleName("Hiệu ứng lật trang")
        self.page_flip.setToolTip("Dùng khi chuyển trang trong chế độ Một trang ở mức zoom mặc định.")
        self.page_flip.setChecked(self.settings.value("pageFlip", False, type=bool))
        self.page_flip.checkedChanged.connect(self.set_page_flip)
        display_tools.addWidget(self.page_flip)
        self.reader_quick_option(display_tools, self.mode, "Kiểu đọc")
        self.spread_quick = self.reader_quick_option(display_tools, self.spread, "Ghép trang đôi")
        self.reader_quick_option(display_tools, self.fit, "Khung ảnh", settings_tab=1)
        self.reader_quick_option(display_tools, self.direction, "Chiều đọc")
        self.reader_quick_option(display_tools, self.header_mode, "Thanh tiêu đề")
        self.reader_quick_option(display_tools, self.progress_mode, "Tiến độ", settings_tab=0)
        zoom_row = QHBoxLayout()
        for icon, name, action in (
            (ReaderIcon.ZOOM_OUT, "Thu nhỏ ảnh", lambda: self.zoom_by(1 / 1.2)),
            (ReaderIcon.ZOOM_IN, "Phóng to ảnh", lambda: self.zoom_by(1.2)),
        ):
            zoom_row.addWidget(reader_tool(icon, name, action))
        self.zoom_reset = button("100%", lambda: self.set_reader_zoom(1.0), zoom_row)
        self.zoom_reset.setToolTip("Đặt lại mức zoom · Ctrl+0")
        style_reader_button(self.zoom_reset)
        self.zoom_reset.setFixedHeight(38)
        self.fullscreen_button = reader_tool(ReaderIcon.FULLSCREEN, "Toàn màn hình", self.toggle_fullscreen)
        zoom_row.addWidget(self.fullscreen_button)
        display_tools.addLayout(zoom_row)
        settings_button = ReaderActionButton(lambda: self.open_reader_settings())
        settings_button.set_state("", "Cài đặt đọc…", ReaderIcon.SETTINGS)
        display_tools.addWidget(settings_button)
        self.translation_tools, self.translation_toggle = self.reader_disclosure(
            tools, "Bản dịch", "translationToolsOpen", "Thu công cụ dịch", "Mở công cụ dịch", spacing=6,
        )
        self.version = ReaderCombo()
        self.version.setMinimumHeight(36)
        style_reader_button(self.version, selector=True)
        self.version.setAccessibleName("Lớp hiển thị")
        self.version.currentIndexChanged.connect(self.render_page)
        tools.addWidget(self.version)
        translation_tools = self.translation_tools.contents
        tools.addWidget(self.translation_tools)
        self.target = ReaderCombo()
        self.target.setMinimumHeight(34)
        style_reader_button(self.target, selector=True)
        self.target.setAccessibleName("Ngôn ngữ đích")
        from manga_translator.translators.common import VALID_LANGUAGES
        for code in dict.fromkeys((*PREFERRED_LANGUAGE_CODES, *VALID_LANGUAGES)):
            self.target.addItem(language_name(code), code)
        translation_tools.addWidget(self.target)
        self.translation_modes, self.translation_modes_toggle = self.reader_disclosure(
            translation_tools, tr("reader.translation_modes"), "translationModesOpen",
            tr("reader.collapse_translation_modes"), tr("reader.expand_translation_modes"), spacing=6, divider=False,
        )
        translation_tools.addWidget(self.translation_modes)
        modes = self.translation_modes.contents
        self.scene_translation = SwitchButton()
        self.scene_translation.setObjectName("mangatSceneTranslation")
        self.scene_translation.setAccessibleName(tr("reader.scene_translation"))
        self.scene_translation.indicator.setAccessibleName(tr("reader.scene_translation"))
        self.scene_translation.setOnText(tr("reader.scene_translation_on"))
        self.scene_translation.setOffText(tr("reader.scene_translation_off"))
        self.scene_translation.setToolTip(tr("reader.scene_translation_hint"))
        self.scene_translation.checkedChanged.connect(self.save_scene_translation)
        self.target.currentIndexChanged.connect(self.update_scene_translation)
        self.logic.config_service.config_changed.connect(self.update_scene_translation)
        self.update_scene_translation()
        modes.addWidget(self.scene_translation)
        modes.addWidget(label(tr("reader.scene_translation_recommendation"), CaptionLabel))
        self.continuous_translation = SwitchButton()
        self.continuous_translation.setObjectName("mangatContinuousTranslation")
        self.continuous_translation.setAccessibleName(tr("reader.continuous_translation"))
        self.continuous_translation.setOnText(tr("reader.continuous_translation_on"))
        self.continuous_translation.setOffText(tr("reader.continuous_translation_off"))
        self.continuous_translation.setToolTip(tr("reader.continuous_translation_hint"))
        self.continuous_translation.setChecked(self.settings.value("translation/continuous", False, type=bool))
        self.continuous_translation.checkedChanged.connect(self.set_continuous_translation)
        modes.addWidget(self.continuous_translation)
        translation = QHBoxLayout()
        self.translate_button = button("Dịch chương", self.translate, translation, primary=True)
        self.cancel_button = button("Dừng", self.cancel_task, translation)
        self.translate_button.setMinimumHeight(44)
        self.cancel_button.setMinimumHeight(44)
        translation.setStretch(0, 2)
        translation.setStretch(1, 1)
        self.cancel_button.setEnabled(False)
        translation_tools.addSpacing(6)
        translation_tools.addLayout(translation)
        self.continuous_status = label("", CaptionLabel)
        self.continuous_status.hide()
        translation_tools.addWidget(self.continuous_status)
        translation_tools.addSpacing(6)
        self.paired_button = button("Rút ngữ cảnh từ cặp ảnh", self.analyze_pair, translation_tools)
        self.paired_button.hide()
        self.paired_manual = button("Chọn trang đối chiếu", self.pick_pair_pages, translation_tools)
        self.paired_manual.hide()
        self.ocr_button = button("OCR bản tham khảo", self.ocr_reference, translation_tools)
        self.ocr_button.setVisible(False)
        self.note_button = button("Trích dẫn trang", self.reference_note, translation_tools)
        self.note_button.setVisible(False)
        self.extract_button = button("Rút ngữ cảnh", self.analyze_reference, translation_tools)
        self.extract_button.setToolTip("Nhận dạng chữ nếu cần, rồi gửi văn bản từ tối đa 12 trang đến trình dịch đã cấu hình.")
        self.extract_button.setVisible(False)
        for control in self.translation_tools.findChildren(PushButton):
            if control is not self.translate_button:
                style_reader_button(control)

        self.page_tools, self.page_tools_toggle = self.reader_disclosure(
            tools, "Công cụ trang", "pageToolsOpen", "Thu công cụ trang", "Mở công cụ trang",
            spacing=6, default_open=False, full_width=True,
        )
        tools.addWidget(self.page_tools)
        page_tools = self.page_tools.contents
        self.art_repair_button = button("Vẽ lại vùng tranh", self.open_art_repair, page_tools)
        self.art_repair = None
        self.art_repair_button.setEnabled(False)
        self.lettering = ReaderLettering(self, page_tools)
        self.missed_dialogue = None
        self.lettering.toggle.pressed.connect(self.cancel_missed_dialogue)
        self.lettering.toggle.pressed.connect(self.cancel_art_repair)
        self.missed_dialogue_button = button("Dịch ô thoại bị bỏ sót", self.open_missed_dialogue, page_tools)
        self.missed_dialogue_button.setEnabled(False)
        self.text_button = button("Chữ trang này", self.open_reference_text, page_tools)
        self.text_button.setEnabled(False)
        if hasattr(self.window, "_switch_main_page"):
            button("Cấu hình API", lambda: self.window._switch_main_page("env"), page_tools)
        for control in self.page_tools.findChildren(PushButton):
            style_reader_button(control)

        self.reader_feedback = QVBoxLayout()
        tools.addLayout(self.reader_feedback)
        tools.addStretch()
        self.place_reader_panel(self.settings.value("sidebarPinned", False, type=bool))
        self.reader_panel.set_open(True)
        self.tabs.addTab(page, "Đọc")
        self.apply_chrome()
        page.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        for key, action in self.fixed_reader_shortcuts():
            shortcut = QShortcut(QKeySequence(key), page)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(action)
            if key == "Escape":
                self.fullscreen_escape = shortcut
                shortcut.setEnabled(False)
        self.show_page(0)

    def fixed_reader_shortcuts(self):
        return (
            ("PgUp", lambda: self.move_page(-1)), ("PgDown", lambda: self.move_page(1)),
            ("Home", lambda: self.show_page(0)), ("End", lambda: self.show_page(len(self.pages) - 1)),
            ("Escape", self.escape_reader),
            ("Ctrl+=", lambda: self.zoom_by(1.2)), ("Ctrl++", lambda: self.zoom_by(1.2)),
            ("Ctrl+-", lambda: self.zoom_by(1 / 1.2)), ("Ctrl+0", lambda: self.set_reader_zoom(1.0)),
        )

    @staticmethod
    def reader_metadata(layout, icon, text, style):
        row = QHBoxLayout()
        row.setSpacing(12)
        symbol = IconWidget(icon)
        symbol.setFixedSize(23, 23)
        row.addWidget(symbol, alignment=Qt.AlignmentFlag.AlignTop)
        value = label(text, QLabel)
        value.setObjectName(style)
        row.addWidget(value, 1)
        layout.addLayout(row)
        return value

    @staticmethod
    def reader_section(layout, title, action, *, divider, full_width=False):
        if divider:
            divider = QFrame()
            divider.setObjectName("mangatReaderDivider")
            divider.setFixedHeight(1)
            layout.addSpacing(5)
            layout.addWidget(divider)
        heading = label(title, QLabel)
        heading.setObjectName("mangatReaderSection")
        if full_width:
            row = QHBoxLayout(action)
            row.setContentsMargins(4, 0, 10, 0)
            chevron = IconWidget(ReaderIcon.NEXT)
            chevron.setFixedSize(18, 18)
            heading.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            chevron.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            row.addWidget(heading, 1)
            row.addWidget(chevron)
            layout.addWidget(action)
            return chevron.setIcon
        row = QHBoxLayout()
        row.addWidget(heading, 1)
        row.addWidget(action)
        layout.addLayout(row)
        return action.setIcon

    def reader_disclosure(self, layout, title, key, collapse, expand, *, spacing=8, divider=True,
                          default_open=True, full_width=False):
        body = ReaderSectionBody(spacing)
        viewport = self.reader_tools.viewport()

        # Resizing a section moves the controls below it. Invalidate the viewport so
        # Qt paints their new positions instead of reusing pixels from earlier frames.
        def redraw_sidebar(_height=None):
            viewport.update()

        body.motion.valueChanged.connect(redraw_sidebar)
        body.motion.finished.connect(redraw_sidebar)

        def update(expanded, *, animate=False):
            toggle.setChecked(expanded)
            set_icon(ReaderIcon.DOWN if expanded else ReaderIcon.NEXT)
            name = collapse if expanded else expand
            toggle.setAccessibleName(name)
            set_hover_hint(toggle, name)
            body.set_expanded(expanded, animate=animate)
            redraw_sidebar()

        def clicked(expanded):
            self.settings.setValue(key, expanded)
            update(expanded, animate=True)

        if full_width:
            toggle = PushButton()
            toggle.setMinimumHeight(36)
            toggle.clicked.connect(clicked)
            style_reader_button(toggle, quiet=True)
        else:
            toggle = reader_tool(ReaderIcon.NEXT, expand, clicked, height=30, quiet=True)
        toggle.setCheckable(True)
        set_icon = self.reader_section(layout, title, toggle, divider=divider, full_width=full_width)
        update(self.settings.value(key, default_open, type=bool))
        return body, toggle

    def place_reader_panel(self, pinned):
        panel = self.reader_panel
        panel.finish_motion()
        if pinned:
            self.reader_stage_layout.removeWidget(panel)
            self.reader_body_layout.addWidget(panel)
        else:
            self.reader_body_layout.removeWidget(panel)
            self.reader_stage_layout.addWidget(panel, 0, 0, Qt.AlignmentFlag.AlignRight)
            panel.raise_()
            self.reading_progress.raise_()
        panel.finish_motion()
        self.reader_pin.setChecked(pinned)
        self.reader_pin.setIcon(ReaderIcon.PIN if pinned else ReaderIcon.UNPIN)
        name = "Bỏ ghim bảng đọc" if pinned else "Ghim bảng đọc"
        self.reader_pin.setAccessibleName(name)
        self.reader_pin.setToolTip(name)

    def toggle_reader_pin(self, pinned):
        self.settings.setValue("sidebarPinned", pinned)
        self.place_reader_panel(pinned)

    def build_reader_settings(self):
        self.reader_settings = FluentSecondaryDialog(self.reader_page)
        self.reader_settings.setWindowTitle("Cài đặt đọc")
        self.reader_settings.finished.connect(lambda _: self.reader_page.setFocus())
        self.reader_settings.resize(480, 350)
        layout = QVBoxLayout(self.reader_settings)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.addWidget(label("Cài đặt đọc", SubtitleLabel))
        self.reader_settings_tabs = LibraryTabs()
        layout.addWidget(self.reader_settings_tabs, 1)

        page_layout = QWidget()
        options = QFormLayout(page_layout)
        self.mode = self.reader_option(options, "Kiểu đọc", "mode", [
            ("Một trang", "single", ReaderIcon.PAGE),
            ("Hai trang", "double", ReaderIcon.BOOK),
            ("Cuộn dọc", "vertical", ReaderIcon.VERTICAL),
            ("Cuộn ngang", "horizontal", ReaderIcon.HORIZONTAL),
        ])
        self.direction = self.reader_option(options, "Chiều đọc", "direction", [
            ("Trái sang phải", "ltr", ReaderIcon.LEFT_TO_RIGHT),
            ("Phải sang trái", "rtl", ReaderIcon.RIGHT_TO_LEFT),
        ])
        self.spread = self.reader_option(options, "Ghép trang đôi", "spread", [
            ("Ghép từ trang 1", "plain", ReaderIcon.SPREAD),
            ("Bìa đứng riêng", "offset", ReaderIcon.BOOK),
        ])
        self.header_mode = self.reader_option(options, "Thanh tiêu đề", "header", [
            ("Hiện tiêu đề", "show", ReaderIcon.HEADER_SHOWN),
            ("Ẩn tiêu đề", "hide", ReaderIcon.HEADER_HIDDEN),
        ])
        self.progress_mode = self.reader_option(options, "Thanh tiến độ", "progress", [
            ("Tiến độ theo trang", "show", ReaderIcon.PROGRESS),
            ("Vạch sáng", "lightbar", ReaderIcon.LIGHTBAR),
            ("Ẩn tiến độ", "hide", ReaderIcon.PROGRESS_HIDDEN),
        ])
        self.reader_background = self.reader_option(options, "Nền vùng đọc", "background", [
            ("Theo giao diện", "theme", FluentIcon.PALETTE),
            ("Trắng", "white", FluentIcon.PHOTO),
            ("Đen", "black", FluentIcon.PHOTO),
        ])
        self.reader_settings_tabs.addTab(page_layout, "Bố cục")

        fit_page = QWidget()
        self.fit = self.reader_option(QFormLayout(fit_page), "Khung ảnh", "fit", [
            ("Vừa màn hình", "both", ReaderIcon.FIT),
            ("Vừa chiều rộng", "width", ReaderIcon.WIDTH),
            ("Vừa chiều cao", "height", ReaderIcon.HEIGHT),
            ("Tỷ lệ gốc", "actual", ReaderIcon.HEADER_HIDDEN),
        ])
        self.reader_settings_tabs.addTab(fit_page, "Ảnh")

        self.reader_shortcuts = ReaderShortcuts(self.settings, self.reader_page, (
            ("left", "Lật về phía trái", ("Left", "A"), lambda: self.key_page(-1)),
            ("right", "Lật về phía phải", ("Right", "D"), lambda: self.key_page(1)),
            ("previousChapter", "Chương trước", ("[", "Ctrl+Left"), lambda: self.move_chapter(-1)),
            ("nextChapter", "Chương sau", ("]", "Ctrl+Right"), lambda: self.move_chapter(1)),
            ("menu", "Ẩn hoặc hiện bảng đọc", ("M", "F"), self.toggle_reader_tools),
            ("header", "Ẩn hoặc hiện tiêu đề", ("H",), self.toggle_header),
            ("fit", "Đổi khung ảnh", ("I",), lambda: self.cycle_reader_option(self.fit)),
            ("spread", "Đổi cách ghép trang đôi", ("O",), self.toggle_spread_offset),
            ("fullscreen", "Bật hoặc thoát toàn màn hình", ("F11",), self.toggle_fullscreen),
        ), [*BACK_KEYS, *LETTERING_HISTORY_KEYS, *(key for key, _ in self.fixed_reader_shortcuts())])
        self.reader_settings_tabs.addTab(self.reader_shortcuts, "Phím tắt")

        behavior = QWidget()
        behaviors = QFormLayout(behavior)
        self.chapter_boundary = self.reader_option(behaviors, "Khi lật qua đầu hoặc cuối chương", "chapterEdges", [
            ("Sang chương liền kề", "advance", FluentIcon.SKIP_FORWARD),
            ("Dừng trong chương", "stay", FluentIcon.PAUSE),
        ])
        self.artwork_click = self.reader_option(behaviors, "Bấm lên ảnh", "artworkClick", [
            ("Ẩn hoặc hiện bảng đọc", "panel", FluentIcon.MENU),
            ("Lật theo chiều đọc", "directional", FluentIcon.PAGE_RIGHT),
            ("Luôn sang trang sau", "forward", FluentIcon.RIGHT_ARROW),
        ])
        self.double_click = self.reader_option(behaviors, "Nhấp đúp lên vùng đọc", "doubleClick", [
            ("Giữ thao tác bấm", "off", FluentIcon.CLOSE),
            ("Bật hoặc thoát toàn màn hình", "fullscreen", FluentIcon.FULL_SCREEN),
        ])
        self.reader_settings_tabs.addTab(behavior, "Hành vi")
        actions = QHBoxLayout()
        actions.addStretch(1)
        button("Xong", self.reader_settings.accept, actions, primary=True)
        layout.addLayout(actions)

    def open_reader_settings(self, tab=0):
        self.reader_settings_tabs.setCurrentIndex(tab)
        self.reader_settings.open()

    def reader_quick_option(self, tools, combo, title, *, settings_tab=None):
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        control = ReaderActionButton(lambda: self.cycle_reader_option(combo))
        layout.addWidget(control)
        layout.setStretch(0, 1)
        control.setToolTip(f"Đổi {title.lower()}")

        def sync(*_):
            control.set_state(title, combo.currentText(), combo.reader_icons.get(combo.currentData()))

        combo.currentIndexChanged.connect(sync)
        sync()
        if settings_tab is not None:
            gear = reader_tool(ReaderIcon.SETTINGS, f"Cài đặt {title.lower()}",
                               lambda: self.open_reader_settings(settings_tab), height=control.minimumHeight())
            layout.addWidget(gear)
        tools.addWidget(row)
        return row

    @staticmethod
    def cycle_reader_option(combo):
        combo.setCurrentIndex((combo.currentIndex() + 1) % combo.count())

    def toggle_spread_offset(self):
        if self.mode.currentData() == "double":
            self.cycle_reader_option(self.spread)

    def build_memory(self):
        self.context_view = ContextView(self)
        self.context_view.add_requested.connect(self.new_memory)
        self.context_view.edit_requested.connect(self.load_memory)
        self.context_view.edit_linked_requested.connect(self.edit_linked_memory)
        self.context_view.source_requested.connect(self.open_context_source)
        self.context_view.retry_requested.connect(self.retry_memory)
        self.context_view.library_requested.connect(self.context_library_menu)
        self.context_view.back_requested.connect(self.go_back)
        self.tabs.addTab(self.context_view, "Ngữ cảnh")

        self.memory_editor = QDialog(self)
        self.memory_editor.resize(520, 360)
        layout = QVBoxLayout(self.memory_editor)
        self.memory_link = None
        self.memory_hint = label("", CaptionLabel)
        layout.addWidget(self.memory_hint)
        form = QFormLayout()
        self.memory_kind = ReaderCombo()
        for name, kind in KINDS.items():
            self.memory_kind.addItem(name, kind)
        self.memory_language = ReaderCombo()
        self.memory_language.addItem("Mọi ngôn ngữ", "")
        for index in range(self.target.count()):
            self.memory_language.addItem(self.target.itemText(index), self.target.itemData(index))
        self.subject = LineEdit()
        self.subject.setPlaceholderText("Ví dụ A → B hoặc tên thuật ngữ")
        self.value = TextEdit()
        self.value.setAcceptRichText(False)
        self.value.setMaximumHeight(115)
        self.known_from = LineEdit()
        self.known_from.setPlaceholderText("Số chương đã biết, ví dụ 64 hoặc 64.5")
        self.evidence = LineEdit()
        self.evidence.setPlaceholderText("Ví dụ bản tiếng Việt, chương 64, trang 8")
        form.addRow(label("Loại"), self.memory_kind)
        form.addRow(label("Ngôn ngữ đích"), self.memory_language)
        form.addRow(label("Chủ đề"), self.subject)
        form.addRow(label("Nội dung"), self.value)
        form.addRow(label("Biết từ chương"), self.known_from)
        form.addRow(label("Dẫn chứng"), self.evidence)
        layout.addLayout(form)
        self.memory_error = label("", CaptionLabel)
        layout.addWidget(self.memory_error)
        actions = QHBoxLayout()
        actions.addStretch()
        button("Hủy", self.memory_editor.reject, actions)
        button("Lưu ngữ cảnh", self.save_memory, actions, primary=True)
        layout.addLayout(actions)

    def apply_reader_theme(self):
        self.apply_library_background()
        self.catalog.apply_theme()
        self.work_page.apply_theme()
        self.apply_reader_canvas()
        dark = isDarkTheme()
        panel = DARK_READER_PANEL if dark else "#ffffff"
        border = DARK_READER_BORDER if dark else "#dde6f0"
        muted = DARK_READER_MUTED if dark else "#475b74"
        ink = DARK_READER_INK if dark else "#213044"
        self.reader_tools.widget().setStyleSheet(
            f"QFrame#mangatReaderToolsPanel {{ background-color: {panel}; border-left: 1px solid {border}; }}"
            f"QFrame#mangatReaderDivider {{ background-color: {border}; }}"
            f"QLabel#mangatReaderTitle {{ color: {ink}; font-size: 17px; font-weight: 600; }}"
            f"QLabel#mangatReaderChapter {{ color: {ink}; font-size: 15px; }}"
            f"QLabel#mangatReaderSecondary {{ color: {muted}; font-size: 12px; }}"
            f"QLabel#mangatReaderSection {{ color: {muted}; font-size: 13px; font-weight: 600; }}"
        )
        self.update_reader_title()
        for icon in self.reader_tools.findChildren(IconWidget):
            icon.update()
        self.reading_progress.update()
        self.context_view.apply_theme()

    def apply_library_background(self):
        style = ""
        context_view = getattr(self, "context_view", None)
        if isDarkTheme() and any(
            page is not None and self.tabs.currentWidgetIs(page) for page in (self.catalog_pages, context_view)
        ):
            style = f"QWidget#mangat_library {{ background-color: {DARK_READER_BACKGROUND}; }}"
        if self.styleSheet() != style:
            self.setStyleSheet(style)

    def update_reader_title(self, *_):
        if not self.reader_row:
            self.reader_book.setText("Chưa mở chương")
            return
        accent = qconfig.get(qconfig.themeColor)
        if not isDarkTheme():
            accent = accent.darker(145)
        title = escape(self.reader_row["work_title"])
        self.reader_book.setText(f'<a href="catalog" style="color: {accent.name()}; text-decoration: none">{title}</a>')

    def apply_reader_canvas(self):
        cinema = self.fullscreen_state is not None
        color = "#101010" if cinema else (DARK_READER_BACKGROUND if isDarkTheme() else "#e9edf2")
        color = {"white": "#ffffff", "black": "#101010"}.get(self.reader_background.currentData(), color)
        style = f"background-color: {color};"
        self.surface.setStyleSheet(f"QStackedWidget#mangatReaderSurface {{ {style} }}")
        self.scroll.viewport().setStyleSheet(style)
        self.strip.viewport().setStyleSheet(style)
        self.strip.background.setStyleSheet(style)
        self.reading_progress.cinema = cinema
        self.reading_progress.update()

    def reader_option(self, layout, title, key, choices):
        combo = ReaderCombo()
        combo.reader_icons = {value: icon for _, value, icon in choices}
        field_label = label(title, CaptionLabel)
        field_label.setBuddy(combo)
        combo.setAccessibleName(title)
        for name, value, icon in choices:
            combo.addItem(name, value, icon=icon)
        saved = self.settings.value(key, choices[0][1])
        combo.setCurrentIndex(max(0, combo.findData(saved)))
        combo.setIcon(combo.itemIcon(combo.currentIndex()))
        combo.currentIndexChanged.connect(lambda _: self.set_reader_option(key, combo))
        layout.addRow(field_label, combo)
        return combo

    def set_reader_option(self, key, combo):
        combo.setIcon(combo.itemIcon(combo.currentIndex()))
        self.settings.setValue(key, combo.currentData())
        self.apply_chrome()
        if key == "background":
            self.apply_reader_canvas()
        if key == "fit":
            self.set_reader_zoom(1.0)
        if key in {"mode", "fit", "direction", "spread"}:
            self.render_page()

    def on_tab_changed(self, index):
        if not self.tabs.currentWidgetIs(self.reader_page):
            self.cancel_lettering()
        context = self.tabs.currentWidgetIs(self.context_view)
        self.context_from_reader = context and self.tabs.stack.widget(self.active_tab) is self.reader_page
        self.active_tab = index
        self.apply_chrome()
        if context:
            self.refresh_memory()
            self.context_view.back_button.setFocus()

    def on_workspace_changed(self, *_):
        if self.window.stackedWidget.currentWidget() is not self:
            self.cancel_lettering()
        if self.fullscreen_state is not None and self.window.stackedWidget.currentWidget() is not self:
            self.exit_fullscreen()
        else:
            self.update_app_navigation()

    def apply_chrome(self, *_):
        fullscreen = self.fullscreen_state is not None
        reader_open = self.tabs.currentWidgetIs(self.reader_page)
        reading = reader_open and bool(self.pages)
        if fullscreen and not reading:
            self.exit_fullscreen()
            return
        if not reading and self.reader_jump:
            self.clear_reader_jump()
        self.apply_library_background()
        self.update_app_navigation()
        self.layout().setContentsMargins(*((0, 0, 0, 0) if reading or fullscreen else self.LIBRARY_MARGINS))
        self.library_toolbar.setVisible(not fullscreen and not reading)
        self.tabs.pivot.setVisible(not fullscreen and not reading)
        feedback = self.reader_feedback if reading else self.toolbar_feedback
        if not feedback.count():
            for widget in (self.status, self.progress):
                hidden = widget.isHidden()
                feedback.addWidget(widget)
                widget.setVisible(not hidden)
        show_header = not fullscreen and self.header_mode.currentData() == "show"
        self.reader_header.setVisible(show_header)
        self.reader_back_area.setVisible(reader_open)
        self.reader_reopen_area.setVisible(not show_header and not self.reader_panel.is_open)
        progress_mode = self.progress_mode.currentData()
        progress_visible = bool(self.pages) and progress_mode != "hide"
        self.reading_progress.lightbar = progress_mode == "lightbar"
        self.reading_progress.update()
        self.reading_progress.setVisible(progress_visible)
        self.reader_body_layout.setContentsMargins(0, 0, 0, self.reading_progress.COMPACT_SPACE if progress_visible else 0)
        spread_applicable = self.mode.currentData() == "double"
        self.spread_quick.setVisible(spread_applicable)
        self.spread.setEnabled(spread_applicable)

    def update_app_navigation(self, *_):
        navigation = getattr(self.window, "navigationInterface", None)
        if navigation is None or not hasattr(self.window, "stackedWidget"):
            return
        reading = (self.window.stackedWidget.currentWidget() is self
                   and self.tabs.currentWidgetIs(self.reader_page) and bool(self.pages))
        if reading and self.app_navigation_was_hidden is None:
            self.app_navigation_was_hidden = navigation.isHidden()
            navigation.hide()
        elif not reading and self.app_navigation_was_hidden is not None:
            navigation.setVisible(not self.app_navigation_was_hidden)
            self.app_navigation_was_hidden = None

    def toggle_fullscreen(self):
        if self.fullscreen_state is not None:
            self.exit_fullscreen()
            return
        if not self.tabs.currentWidgetIs(self.reader_page) or not self.pages:
            return
        widgets = [self.library_toolbar, self.tabs.pivot]
        widgets.extend(widget for widget in (
            getattr(self.window, "navigationInterface", None),
            getattr(self.window, "titleBar", None),
        ) if widget is not None)
        layouts = [self.layout(), self.reader_page.layout()]
        if getattr(self.window, "widgetLayout", None) is not None:
            layouts.append(self.window.widgetLayout)
        self.fullscreen_state = (
            self.window.windowState() & ~Qt.WindowState.WindowFullScreen,
            [(widget, widget.isHidden()) for widget in widgets],
            [(layout, layout.contentsMargins(), layout.spacing()) for layout in layouts],
            self.reader_panel.is_open,
        )
        self.reader_panel.set_open(False)
        for widget in widgets:
            widget.hide()
        for layout in layouts:
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(0)
        self.fullscreen_escape.setEnabled(True)
        self.fullscreen_button.setAccessibleName("Thoát toàn màn hình")
        self.fullscreen_button.setToolTip("Thoát toàn màn hình · Esc")
        self.apply_chrome()
        self.apply_reader_canvas()
        self.window.showFullScreen()
        self.reader_page.setFocus()

    def exit_fullscreen(self):
        if self.fullscreen_state is None:
            return
        state, widgets, layouts, panel_open = self.fullscreen_state
        self.fullscreen_state = None
        for widget, hidden in widgets:
            widget.setVisible(not hidden)
        for layout, margins, spacing in layouts:
            layout.setContentsMargins(margins)
            layout.setSpacing(spacing)
        self.reader_panel.set_open(panel_open)
        self.fullscreen_escape.setEnabled(
            self.lettering.key is not None or self.missed_dialogue is not None or self.art_repair is not None,
        )
        self.fullscreen_button.setAccessibleName("Toàn màn hình")
        self.fullscreen_button.setToolTip("Toàn màn hình")
        self.apply_chrome()
        self.apply_reader_canvas()
        if self.window.isFullScreen():
            self.window.setWindowState(state)
        if self.reader_page.isVisible():
            self.reader_page.setFocus()

    def set_reader_zoom(self, scale, global_point=None):
        if not self.pages:
            return
        scale = min(4.0, max(0.5, scale))
        if abs(self.reader_zoom - scale) < 0.0001:
            return
        self.reader_zoom = scale
        self.zoom_reset.setText(f"{scale:.0%}")
        area = self.surface.currentWidget()
        viewport = area.viewport()
        point = viewport.mapFromGlobal(global_point) if global_point is not None else viewport.rect().center()
        anchor = None
        if area is self.strip:
            anchor = self.strip.zoom_anchor(self.index, point)
        else:
            bounds = self.reader_image_bounds()
            if bounds:
                x = min(1.0, max(0.0, (point.x() - bounds.x()) / bounds.width()))
                y = min(1.0, max(0.0, (point.y() - bounds.y()) / bounds.height()))
                anchor = (point, x, y)
        self.zoom_anchor = (self.chapter_id, self.index, area, anchor)
        if not self.zoom_render_timer.isActive():
            self.zoom_render_timer.start()

    def zoom_by(self, factor, global_point=None):
        self.set_reader_zoom(self.reader_zoom * factor, global_point)

    def render_zoom(self):
        request, self.zoom_anchor = self.zoom_anchor, None
        if request is None:
            return
        chapter, index, area, anchor = request
        if (chapter, index, area) != (self.chapter_id, self.index, self.surface.currentWidget()):
            anchor = None
        self.layout_reader_artwork(strip_anchor=anchor if area is self.strip else None)
        if anchor is None or area is self.strip:
            return
        QTimer.singleShot(0, lambda: self.restore_paged_zoom(chapter, index, anchor))

    def restore_paged_zoom(self, chapter, index, anchor):
        if (chapter, index, self.scroll) != (self.chapter_id, self.index, self.surface.currentWidget()):
            return
        point, x, y = anchor
        bounds = self.reader_image_bounds()
        if bounds:
            hbar, vbar = self.scroll.horizontalScrollBar(), self.scroll.verticalScrollBar()
            hbar.setValue(hbar.value() + round(bounds.x() + bounds.width() * x - point.x()))
            vbar.setValue(vbar.value() + round(bounds.y() + bounds.height() * y - point.y()))

    def toggle_header(self):
        self.cycle_reader_option(self.header_mode)

    def wide_pages(self):
        cached = getattr(self, "wide_cache", (None, set()))
        if cached[0] != self.chapter_id:
            wide = set()
            for number, path in enumerate(self.pages):
                size = page_size(path)
                if size.width() > size.height():
                    wide.add(number)
            cached = (self.chapter_id, wide)
            self.wide_cache = cached
        return cached[1]

    def groups(self):
        return reader_state.spread_groups(
            len(self.pages), self.mode.currentData() == "double",
            self.spread.currentData() == "offset", self.wide_pages())

    def toggle_reader_tools(self):
        self.reader_panel.set_open(not self.reader_panel.is_open, animate=True)
        self.apply_chrome()
        self.reader_page.setFocus()

    def show_reader_catalog(self, *_):
        self.tabs.setCurrentIndex(0)
        if not self.reader_row:
            self.focus_series_page()
            return
        self.show_work(self.reader_row["work"])
        if self.language_filter.currentData() not in ("", self.reader_row["language"]):
            self.language_filter.setCurrentIndex(0)
        for index in range(self.chapters.count()):
            item = self.chapters.item(index)
            if item.data(USER_ROLE) == self.chapter_id:
                self.chapters.setCurrentItem(item)
                self.chapters.scrollToItem(item)
                break

    def focus_series_page(self):
        if self.catalog_pages.currentWidget() is self.work_page:
            self.back_to_catalog.setFocus()
        else:
            self.catalog.focus_search()

    def can_go_back(self):
        return (not self.tabs.currentWidgetIs(self.catalog_pages)
                or self.catalog_pages.currentWidget() is self.work_page)

    def go_back(self):
        if self.tabs.currentWidgetIs(self.context_view):
            if self.can_return_to_reader():
                self.tabs.setCurrentIndex(1)
                self.reader_page.setFocus()
            else:
                self.tabs.setCurrentIndex(0)
                self.focus_series_page()
        elif self.tabs.currentWidgetIs(self.reader_page):
            self.show_reader_catalog()
        elif self.catalog_pages.currentWidget() is self.work_page:
            self.show_series_list()
        else:
            return False
        return True

    def import_url(self):
        address = self.url.text().strip()
        if match := URL.fullmatch(address):
            self.queue(*match.groups())
            self.url.clear()
            return
        if match := MANGA_PLUS_LINK.fullmatch(address):
            source = QUrl("https://mangaplus.shueisha.co.jp/" + match[1].lower())
            if QDesktopServices.openUrl(source):
                self.status.setText("Đã mở MANGA Plus. Mở chương trong Chrome rồi bấm tiện ích MangaT để nhập.")
            else:
                self.status.setText("Không mở được trình duyệt. Hãy mở link MANGA Plus trong Chrome để nhập.")
            return
        self.status.setText("Dán link truyện hoặc chương MangaDex hay MANGA Plus.")

    def import_pair(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Nhập cặp bản Anh và Việt")
        layout = QFormLayout(dialog)
        english, vietnamese = LineEdit(), LineEdit()
        if self.reader_row and self.reader_row["language"] == "en":
            english.setText(f"https://mangadex.org/chapter/{self.chapter_id}")
        layout.addRow("Link chương bản Anh", english)
        layout.addRow("Link cùng chương bản Việt", vietnamese)
        actions = QHBoxLayout()
        button("Nhập", dialog.accept, actions, primary=True)
        button("Hủy", dialog.reject, actions)
        layout.addRow(actions)
        if not dialog.exec():
            return
        source, reference = (URL.fullmatch(field.text().strip()) for field in (english, vietnamese))
        if not source or not reference or source[1] != "chapter" or reference[1] != "chapter":
            self.status.setText("Nhập hai đường dẫn chương trên MangaDex.")
            return
        self.queue("pair", source[2], "translate", {"reference": reference[2]})

    def start_continuation_job(self, kind, function, *args, **kwargs):
        if self.continuation_job:
            self.status.setText("Thư viện đang xử lý một tác vụ ngữ cảnh.")
            return False
        self.continuation_job = kind, self.analysis_executor.submit(function, *args, **kwargs)
        return True

    def analyze_pair(self, *, selected=None):
        with database() as db:
            pair = db.execute("SELECT source,reference FROM edition_pairs WHERE source=? OR reference=?",
                              (self.chapter_id, self.chapter_id)).fetchone()
        if pair and self.start_continuation_job("pair", continuation.compare, *pair, selected):
            self.status.setText("Gemini đang đọc các cặp ảnh đã khớp từ hai bản…")

    def pick_pair_pages(self):
        raw, accepted = QInputDialog.getText(
            self, "Cặp trang Anh–Việt", "Nhập tối đa 3 cặp, ví dụ 25:24, 26:25 (Anh:Việt)."
        )
        if not accepted:
            return
        try:
            pairs = [tuple(int(value.strip()) for value in part.split(":")) for part in raw.split(",")]
            if not 1 <= len(pairs) <= 3 or any(len(pair) != 2 or min(pair) <= 0 for pair in pairs):
                raise ValueError
        except ValueError:
            self.status.setText("Nhập số trang theo mẫu 25:24, 26:25.")
            return
        self.analyze_pair(selected=pairs)

    def poll_continuation(self):
        if not self.continuation_job:
            revision = self.continuous_run.waiting_revision if self.continuous_run else ""
            with database() as db:
                job = db.execute("""
                    SELECT * FROM chapter_memory_jobs WHERE state='pending'
                    ORDER BY (revision=?) DESC, rowid LIMIT 1
                """, (revision,)).fetchone()
            if not job:
                return
            options = {}
            if job["provider"]:
                options = {"provider": job["provider"], "config": self.logic.config_service.get_config()}
            if self.start_continuation_job(
                "memory", continuation.publish_chapter, job["chapter"], job["target"],
                json.loads(job["paths"]), job["revision"], **options,
            ):
                self.memory_revision = job["revision"]
            return
        if not self.continuation_job[1].done():
            return
        kind, future = self.continuation_job
        self.continuation_job = None
        try:
            result = future.result()
        except ValueError as error:
            self.finish_memory_job("failed")
            self.status.setText(str(error) if len(str(error)) < 250 else "Không đọc được phản hồi API.")
            return
        except Exception as error:
            self.finish_memory_job("failed")
            self.status.setText(f"Tác vụ ngữ cảnh chưa hoàn thành ({type(error).__name__}).")
            return
        if kind == "pair":
            count = sum(note.get("evidence") == "image_ocr" for note in result)
            self.status.setText(f"Đối chiếu ảnh: {count}/{len(result)} câu trích khớp OCR. "
                                "Chỉ các mục đã đối chiếu được đưa vào ngữ cảnh.")
        else:
            self.finish_memory_job("done" if result else "failed")
            self.status.setText("Đã cập nhật bộ nhớ chương." if result else "Chưa có đủ chữ để cập nhật bộ nhớ.")

    def finish_memory_job(self, state):
        if self.memory_revision:
            with database() as db:
                db.execute("UPDATE chapter_memory_jobs SET state=? WHERE revision=?",
                           (state, self.memory_revision))
            self.memory_revision = None

    def retry_memory(self):
        if not self.work_id:
            return
        with database() as db:
            cursor = db.execute("""
                UPDATE chapter_memory_jobs SET state='pending' WHERE state='failed'
                  AND chapter IN (SELECT id FROM chapters WHERE work=?)
            """, (self.work_id,))
        self.status.setText(f"Đã đưa {cursor.rowcount} tác vụ cập nhật bộ nhớ về hàng đợi.")
        self.refresh_memory()

    def queue(self, *args):
        try:
            enqueue(*args)
        except (ValueError, OSError) as error:
            self.status.setText(str(error))
            return False
        self.status.setText("Đã thêm yêu cầu vào hàng đợi.")
        return True

    def show_inbox(self):
        dialog = InboxDialog(self, self.inbox_rows)
        dialog.exec()
        dialog.deleteLater()

    @staticmethod
    def inbox_rows():
        with database() as db:
            jobs = db.execute("""
                SELECT i.*, p.completed, p.total FROM inbox i
                LEFT JOIN inbox_progress p ON p.job = i.id
                ORDER BY i.id DESC LIMIT 25
            """).fetchall()
        status = {"pending": "Đang chờ", "processing": "Đang tải", "done": "Đã nhập", "failed": "Lỗi"}
        kinds = {"title": "Bộ truyện", "chapter": "Chương", "catalog": "Danh sách chương",
                 "pair": "Cặp bản phát hành", "browser": "Ảnh từ trình duyệt"}
        return [
            (status.get(row["state"], "Chưa rõ"), kinds.get(row["kind"], "Yêu cầu khác"),
             str(row["item"]), f"{row['completed']}/{row['total']} trang" if row["total"] else "",
             str(row["error"] or ""))
            for row in jobs
        ]

    def location_busy(self):
        worker = getattr(self.logic, "_translate_future", None)
        return (bool(self.future or self.continuation_job or self.analysis_future
                     or self.reference_scan or self.active_translation or self.chapter_review or self.continuous_run)
                or self.logic.state_manager.is_translating()
                or (worker is not None and not worker.done()))

    def set_location_error(self, error):
        message = ("Không truy cập hoặc ghi được thư viện MangaT. "
                   "Kiểm tra ổ đĩa và quyền ghi trong Cài đặt." if error else "")
        changed = message != self.location_error
        self.location_error = message
        self.setEnabled(not message)
        if message:
            self.status.setText(message)
        elif changed:
            self.status.setText("Đã kết nối với thư viện MangaT.")
        if changed:
            self.availability_changed.emit(message)

    def reload_location(self, *, reopen=True):
        try:
            with database() as db:
                check_writable(library_root())
                if self.future is None:
                    # The desktop instance lock ensures no other worker owns these jobs.
                    db.execute("UPDATE inbox SET state='pending' WHERE state='processing'")
            self.refresh_works()
            if self.chapter_id and (not reopen or not self.open_chapter(self.chapter_id)):
                self.chapter_id = self.reader_row = self.image_path = None
                self.pages = []
                self.tabs.setCurrentIndex(0)
        except (OSError, sqlite3.Error) as error:
            self.set_location_error(error)
        else:
            self.set_location_error(None)

    def poll(self):
        if self.changing_location:
            return
        if self.location_error:
            self.reload_location()
            if self.location_error:
                return
        try:
            if not os.access(library_root(), os.W_OK):
                raise PermissionError()
            self.poll_jobs()
        except (OSError, sqlite3.Error) as error:
            self.set_location_error(error)

    def poll_jobs(self):
        self.poll_chapter_review()
        continuation_job = self.continuation_job
        self.poll_continuation()
        if continuation_job and not self.continuation_job and self.tabs.currentIndex() == 2:
            self.refresh_memory()
        if self.analysis_future and self.analysis_future.done():
            future, self.analysis_future = self.analysis_future, None
            self.extract_button.setEnabled(True)
            try:
                count = future.result()
            except Exception:
                self.status.setText("Không rút hết ngữ cảnh. Kiểm tra cấu hình API. Các mục đã lưu vẫn giữ nguyên.")
            else:
                self.status.setText(f"Đã lưu {count} mục mới có dẫn chứng OCR."
                                    if count else "Không tìm được mục mới có dẫn chứng OCR hợp lệ.")
            self.refresh_memory()
        if self.active_translation:
            state = self.logic.state_manager
            if state.is_translating():
                self.progress.setValue(int(state.get_translation_progress()))
                resource_status = getattr(self.logic, "resource_status_message", "")
                if resource_status and self.cancel_button.isEnabled():
                    self.status.setText(resource_status)
            else:
                self.status.setText(state.get_status_message())
                chapter, language, indices, output = self.active_translation
                self.active_translation = None
                provider, self.active_memory_provider = self.active_memory_provider, ""
                self.translation_page_progress.clear()
                self.cancel_button.setEnabled(self.continuous_run is not None)
                self.progress.hide()
                self.refresh_versions()
                if language:
                    self.refresh_catalog_cards()
                completed = bool(language and indices and self.translation_pages_ready.issuperset(indices.values()))
                if completed:
                    if not self.start_chapter_review(chapter, language, output.name, provider):
                        self.finish_chapter_translation(chapter, language, output.name, provider)
                elif self.continuous_run:
                    self.finish_continuous(tr("reader.continuous_incomplete"))
                if self.reference_scan:
                    chapter, target, paths, config = self.reference_scan
                    self.reference_scan = None
                    self.submit_reference(chapter, target, paths, config)
        if self.continuous_run and not self.active_translation and not self.chapter_review:
            self.advance_continuous()
        if self.future:
            if not self.future.done():
                with database() as db:
                    self.update_catalog_import(db, self.job)
                return
            job = self.job
            state, error, work = "done", "", None
            try:
                work = self.future.result()
            except Exception as exc:
                state, error = "failed", str(exc)[:500]
            if work:
                self.refresh_works(None if job["role"] == "download" else work)
            reveal_delay = self.catalog.finish_import(work)
            with database() as db:
                db.execute("UPDATE inbox SET state=?,error=? WHERE id=?", (state, error, job["id"]))
            self.job = self.future = None
            self.status.setText(error or "Đã nhập vào thư viện MangaT.")
            if state == "failed":
                self.refresh_works()
            landing = None
            if job["kind"] == "chapter" and job["role"] == "translate":
                landing = self.chapter_landings.pop(job["item"], None)
            if self.finish_reader_jump(job, work):
                return
            if work:
                if reveal_delay:
                    timer = QTimer(self, singleShot=True)

                    def navigate_after_reveal():
                        timer.deleteLater()
                        if self.catalog.isVisible():
                            self.finish_import_navigation(job, work, landing)

                    timer.timeout.connect(navigate_after_reveal)
                    timer.start(reveal_delay)
                else:
                    self.finish_import_navigation(job, work, landing)
            return
        with database() as db:
            job = db.execute("SELECT * FROM inbox WHERE state='pending' ORDER BY id LIMIT 1").fetchone()
            if job:
                db.execute("UPDATE inbox SET state='processing' WHERE id=?", (job["id"],))
                db.execute("DELETE FROM inbox_progress WHERE job=?", (job["id"],))
                self.update_catalog_import(db, dict(job))
            else:
                capture = db.execute("""
                    SELECT work, completed, total FROM browser_capture_progress
                    WHERE expires > CAST(strftime('%s', 'now') AS INTEGER)
                    ORDER BY expires DESC, rowid DESC LIMIT 1
                """).fetchone()
                if capture:
                    self.catalog.show_import(canonical_work(db, capture["work"]), capture["completed"], capture["total"])
                elif self.catalog.import_state is not None:
                    self.catalog.finish_import(None)
                if self.catalog.isVisible() and self.catalog.works:
                    totals = dict(db.execute("""
                        SELECT t.work,t.total FROM mangadex_chapter_totals t JOIN works w ON w.id=t.work
                    """))
                    if any(totals.get(work.id) != work.chapter_total for work in self.catalog.works):
                        self.refresh_catalog_cards(db=db)
        if job:
            self.job = dict(job)
            self.future = self.executor.submit(self.import_job, self.job)
            background_capture = job["kind"] == "browser" and self.job["metadata"] == '{"background":true}'
            if job["role"] != "download" and not background_capture and not (
                job["role"] == "translate" and (job["kind"], job["item"]) in self.reader_jumps
            ):
                self.window.switchTo(self)
                self.window.showNormal() if self.window.isMinimized() else self.window.show()
                self.window.raise_()
                self.window.activateWindow()
            self.status.setText("Đang mở ảnh từ tab…" if job["kind"] == "browser" else "Đang tải từ MangaDex…")

    def update_catalog_import(self, db, job):
        if job["kind"] in ("title", "catalog"):
            work_id = job["item"]
        else:
            chapter = db.execute("SELECT work FROM chapters WHERE id=?", (job["item"],)).fetchone()
            work_id = chapter["work"] if chapter else None
            if work_id is None:
                metadata = json.loads(job.get("metadata") or "null")
                if isinstance(metadata, dict):
                    work_id = metadata.get("id")
                    if not isinstance(work_id, str):
                        work_id = None
        progress = db.execute("SELECT completed,total FROM inbox_progress WHERE job=?", (job["id"],)).fetchone()
        self.catalog.show_import(canonical_work(db, work_id) if work_id else None, *(progress or (None, None)))

    def finish_import_navigation(self, job, work, landing):
        if self.reader_row and self.reader_row["work"] == work:
            self.update_scene_translation()
            if job["kind"] == "catalog":
                self.refresh_reader_chapters()
                return
        if job["role"] == "download":
            return
        if job["kind"] in ("chapter", "pair", "browser") and job["role"] == "translate":
            if landing is None:
                self.open_chapter(job["item"])
            elif self.chapter_id == landing[0]:
                self.open_chapter(job["item"], page=landing[1])
        else:
            self.tabs.setCurrentIndex(0)
            if job["kind"] == "title":
                self.show_work(work)

    @staticmethod
    def import_job(job):
        def save_progress(completed, total):
            with database() as db:
                db.execute("""
                    INSERT INTO inbox_progress(job,completed,total) VALUES(?,?,?)
                    ON CONFLICT(job) DO UPDATE SET completed=excluded.completed,total=excluded.total
                """, (job["id"], completed, total))

        client = MangaDex()
        try:
            return client.process(job, save_progress)
        finally:
            client.http.close()

    def refresh_catalog_cards(self, *_args, db=None):
        target = self.target.currentData()
        if db is None:
            with database() as connection:
                works = read_catalog(connection, target)
        else:
            works = read_catalog(db, target)
        self.catalog.set_works(works, target)
        return works

    def refresh_works(self, selected=None):
        selected = selected or self.work_id
        if selected:
            with database() as db:
                selected = canonical_work(db, selected)
        works = self.refresh_catalog_cards()
        if selected not in {work.id for work in works}:
            if self.catalog_pages.currentWidget() is self.work_page:
                self.catalog_pages.setCurrentWidget(self.catalog)
            selected = works[0].id if works else None
        self.open_work(selected)

    def open_work(self, work_id):
        previous = self.work_id
        if work_id:
            with database() as db:
                work_id = canonical_work(db, work_id)
                work = db.execute("""
                    SELECT w.*, c.tags, c.status FROM works w
                    LEFT JOIN work_catalog c ON c.work=w.id WHERE w.id=?
                """, (work_id,)).fetchone()
                languages = db.execute("SELECT DISTINCT language FROM chapters WHERE work=? ORDER BY language",
                                       (work_id,)).fetchall()
                sources = work_urls(db, work_id)
        else:
            work = None
        self.work_id = work_id if work is not None else None
        if work is not None:
            description = work["description"] or ""
            if not ID.fullmatch(work_id) and work_url(work_id, description):
                description = ""
            self.work_page.set_work(work["title"] or work_id, work["cover"], (work["updated"] or "")[:10],
                                    dict(json.loads(work["tags"] or "[]")), work["status"], description,
                                    sources[0] if sources else "", changed=previous != work_id)
            self.work_page.set_sources(sources)
            selected = self.language_filter.currentData() if previous == self.work_id else ""
            with QSignalBlocker(self.language_filter):
                self.language_filter.clear()
                self.language_filter.addItem(detail_text("all_languages"), userData="")
                for row in languages:
                    if row[0]:
                        self.language_filter.addItem(language_name(row[0]), userData=row[0])
                self.language_filter.setCurrentIndex(max(0, self.language_filter.findData(selected)))
                self.language_filter.setVisible(self.language_filter.count() > 1)
        self.catalog_button.setVisible(bool(self.work_id and ID.fullmatch(self.work_id)))
        self.refresh_chapters()
        if previous != self.work_id:
            self.memory_editor.reject()
            self.refresh_memory()

    def merge_work(self):
        selected = self.work_id
        if not selected:
            return
        with database() as db:
            title = db.execute("SELECT title FROM works WHERE id=?", (selected,)).fetchone()
            choices = merge_choices(db, selected)
        if not title or not choices:
            QMessageBox.information(self, detail_text("merge"), detail_text("merge_empty"))
            return
        dialog = MergeWorkDialog(title[0] or selected, choices, self)
        if dialog.exec() != QDialog.DialogCode.Accepted or not (other := dialog.selected_work()):
            return
        if self.location_busy():
            QMessageBox.information(self, detail_text("merge"), detail_text("merge_busy"))
            return
        try:
            with companion_gate(), database() as db:
                db.execute("BEGIN IMMEDIATE")
                pair = merge_destination(canonical_work(db, selected), canonical_work(db, other))
                work = link_work(db, *pair)
                for series in {comix[0] for url in work_urls(db, work) if (comix := comix_series(url))}:
                    group_comix_works(db, work, series)
                if self.reader_row:
                    reader_work = canonical_work(db, self.reader_row["work"])
                    reader_title = db.execute("SELECT title FROM works WHERE id=?", (reader_work,)).fetchone()
        except (OSError, ValueError, sqlite3.Error):
            QMessageBox.warning(self, detail_text("merge"), detail_text("merge_failed"))
            return
        if self.reader_row and reader_title:
            self.reader_row.update(work=reader_work, work_title=reader_title[0])
            self.update_reader_title()
            self.refresh_reader_chapters()
        self.refresh_works(work)
        self.show_work(work)
        self.status.setText(detail_text("merge_done"))

    def request_catalog(self):
        if self.work_id and ID.fullmatch(self.work_id):
            self.queue("catalog", self.work_id)

    @staticmethod
    def release_group_names(groups):
        return [name for group in (groups or "").split(", ")
                if (name := group.strip()) and not ID.fullmatch(name)]

    def refresh_chapters(self, *_):
        selected = self.chapters.currentItem()
        selected = selected.data(USER_ROLE) if selected else None
        self.chapters.clear()
        with database() as db:
            items = db.execute("""
                SELECT c.*, p.furthest_page FROM chapters c
                LEFT JOIN chapter_reading_progress p ON p.chapter=c.id WHERE c.work=?
            """, (self.work_id,)).fetchall()
            total = db.execute("SELECT total FROM mangadex_chapter_totals WHERE work=?", (self.work_id,)).fetchone()
        last_read = self.last_read_chapter() if self.work_id else None
        language = self.language_filter.currentData()
        downloads = 0
        candidates = []
        unique = {number for row in items if (number := numbered_chapter(row["number"])) is not None}
        for row in sorted(items, key=lambda r: (order(r["number"]), order(r["volume"])), reverse=True):
            pages = available_pages(row["pages"])
            downloads += bool(pages)
            if language and language != row["language"]:
                continue
            release = row["id"]
            remote = bool(ID.fullmatch(release))
            progress = ""
            resume = row["resume"] or 0
            if pages and (row["furthest_page"] is not None or resume > 0 or release == last_read):
                progress = "finished" if max(row["furthest_page"] or 0, resume) >= len(pages) - 1 else "started"
            state = detail_text(progress) if progress else detail_text("saved") if pages else ""
            meta = " · ".join(filter(None, (
                language_name(row["language"]), ", ".join(self.release_group_names(row["groups_text"])),
                detail_text("reference_badge") if row["reference"] else "", state if row["title"] else "",
            )))
            name = detail_text("chapter", number=row["number"]) if row["number"] else detail_text("unnumbered")
            title = row["title"] or ""
            item = QListWidgetItem(" · ".join(filter(None, (name, title, meta, state if not title else ""))))
            item.setData(USER_ROLE, release)
            item.setData(CHAPTER_DATA, {"number": name, "title": title, "meta": meta, "state": state,
                                        "download": remote and not pages, "remote": remote, "progress": progress})
            self.chapters.addItem(item)
            if pages or remote:
                number = numbered_chapter(row["number"])
                candidates.append((number is None, number or 0, bool(row["reference"]), not pages, release))
            if release == selected:
                self.chapters.setCurrentItem(item)
        if self.chapters.currentRow() < 0 and self.chapters.count():
            self.chapters.setCurrentRow(0)
        self.first_work_chapter = min(candidates)[-1] if candidates else None
        self.resume_button.setVisible(bool(last_read))
        self.resume_button.setEnabled(bool(last_read))
        primary = "workButton" if last_read else "workPrimary"
        if self.work_page.first.objectName() != primary:
            self.work_page.first.setObjectName(primary)
            self.work_page.first.style().polish(self.work_page.first)
        self.work_page.first.setEnabled(bool(self.first_work_chapter))
        catalog_work = next((work for work in self.catalog.works if work.id == self.work_id), None)
        count = total[0] if total else len(unique) if unique else len(items)
        caption = "chapter_count" if total else "known_chapters" if unique else "releases"
        self.work_page.set_chapter_summary(count, detail_text(caption), downloads,
                                           catalog_work.translated if catalog_work else 0)

    def read_work_chapter(self, chapter):
        if self.open_chapter(chapter):
            return
        if ID.fullmatch(chapter):
            self.queue_work_chapter(chapter)
        else:
            self.status.setText(detail_text("missing_pages"))

    def read_first_work_chapter(self):
        chapter = self.first_work_chapter
        if chapter and not self.open_chapter(chapter, page=0) and ID.fullmatch(chapter):
            self.queue_work_chapter(chapter, page=0)

    def queue_work_chapter(self, chapter, *, page=None):
        if self.queue("chapter", chapter, "translate"):
            self.reader_jumps.pop(("chapter", chapter), None)
            if page is None:
                self.chapter_landings.pop(chapter, None)
            else:
                self.chapter_landings[chapter] = self.chapter_id, page

    def last_read_chapter(self):
        with database() as db:
            row = db.execute("SELECT chapter FROM reading_history WHERE work=?", (self.work_id,)).fetchone()
        return row[0] if row else self.settings.value(f"lastRead/{self.work_id}")

    def resume_work(self):
        chapter = self.last_read_chapter()
        if chapter and not self.open_chapter(chapter):
            self.queue_work_chapter(chapter)

    def open_chapter(self, item, *, page=None):
        with database() as db:
            row = db.execute("""
                SELECT chapters.*, works.title AS work_title FROM chapters
                JOIN works ON works.id=chapters.work WHERE chapters.id=?
            """, (item,)).fetchone()
        pages = available_pages(row["pages"]) if row else []
        if not pages:
            return False
        self.clear_reader_jump()
        self.chapter_id, self.pages = item, pages
        self.reader_row = dict(row)
        self.update_scene_translation()
        with database() as db:
            has_pair = db.execute("SELECT 1 FROM edition_pairs WHERE source=? OR reference=?",
                                  (item, item)).fetchone()
            db.execute("""
                INSERT INTO reading_history(work, chapter) VALUES(?,?)
                ON CONFLICT(work) DO UPDATE SET chapter=excluded.chapter
            """, (row["work"], item))
        self.paired_button.setVisible(bool(has_pair))
        self.paired_manual.setVisible(bool(has_pair))
        if self.work_id == row["work"]:
            self.resume_button.setEnabled(True)
            self.resume_button.show()
        self.ocr_button.setVisible(bool(row["reference"]))
        self.note_button.setVisible(bool(row["reference"]))
        self.extract_button.setVisible(bool(row["reference"]))
        chapter_heading = f"Chương {row['number'] or '—'}"
        title = row["title"]
        if title and title != chapter_heading:
            chapter_heading = title if title.startswith(f"{chapter_heading} · ") else f"{chapter_heading} · {title}"
        self.reader_heading.setText(chapter_heading)
        source_language = language_name(row["language"])
        self.reader_heading.setToolTip(f"{row['work_title']} · {source_language} · {row['groups_text'] or '—'}")
        self.update_reader_title()
        self.reader_chapter.setText(self.reader_heading.text())
        self.page_picker.blockSignals(True)
        self.page_picker.clear()
        for index in range(len(pages)):
            self.page_picker.addItem(f"Trang {index + 1}", index)
        self.page_picker.blockSignals(False)
        if page == -1:
            self.index = len(pages) - 1
        else:
            self.index = reader_state.clamp_index(row["resume"] if page is None else page, len(pages))
        self.image_path = None
        self.refresh_reader_chapters()
        self.refresh_versions(opening_chapter=True)
        self.tabs.setCurrentIndex(1)
        self.show_page(self.index)
        self.reader_page.setFocus()
        return True

    def refresh_reader_chapters(self):
        current = self.reader_row
        with database() as db:
            rows = self.reader_releases(db, current)
        self.chapter_options = list(self.ordered_releases(rows, current).values())
        if all(row["id"] != current["id"] for row in self.chapter_options):
            self.chapter_options.append(current)
        self.chapter_picker.blockSignals(True)
        self.chapter_picker.clear()
        for row in self.chapter_options:
            self.chapter_picker.addItem(f"Chương {row['number'] or '—'}", row["id"])
        self.chapter_picker.setCurrentIndex(self.chapter_picker.findData(current["id"]))
        self.chapter_picker.blockSignals(False)

    @staticmethod
    def reader_releases(db, current, *, references=True):
        language = current["language"] or ""
        return db.execute("""
            SELECT id, number, title, groups_text, language FROM chapters
            WHERE work=? AND (? OR COALESCE(reference, 0)=0) AND (
                language IS ? OR (id LIKE 'local-tab-%' AND COALESCE(language, '')='') OR
                (?='' AND ? LIKE 'local-tab-%')
            )
        """, (current["work"], references, current["language"], language, current["id"])).fetchall()

    @staticmethod
    def ordered_releases(rows, current):
        choices = {}
        for row in sorted(rows, key=lambda r: (r["id"] == current["id"], r["language"] == current["language"],
                                                r["groups_text"] == current["groups_text"], r["id"])):
            chapter = order(row["number"])
            if chapter >= 0:
                choices[chapter] = row
        return dict(sorted(choices.items()))

    def pick_chapter(self, _):
        item = self.chapter_picker.currentData()
        if item and item != self.chapter_id:
            self.open_or_queue_reader_chapter(item)

    def open_or_queue_reader_chapter(self, item, page=None):
        if self.open_chapter(item, page=page):
            return
        with QSignalBlocker(self.chapter_picker):
            self.chapter_picker.setCurrentIndex(self.chapter_picker.findData(self.chapter_id))
        self.queue_reader_jump("chapter", item, page)

    def queue_reader_jump(self, kind, item, page, direction=None):
        key = kind, item
        if key == self.reader_jump:
            return
        if self.queue(kind, item, "translate"):
            self.reader_jumps[key] = page, direction
            self.reader_jump = key
            self.chapter_loading.show()
        else:
            self.reader_toasts.show_error("Không thể mở chương.")

    def clear_reader_jump(self):
        self.reader_jump = None
        self.chapter_loading.hide()

    def finish_reader_jump(self, job, work):
        key = job["kind"], job["item"]
        if job["role"] != "translate" or key not in self.reader_jumps:
            return False
        page, direction = self.reader_jumps.pop(key)
        if key != self.reader_jump:
            return True
        self.clear_reader_jump()
        if work and job["kind"] == "catalog":
            self.refresh_reader_chapters()
            self.move_chapter(direction, page=page)
        elif not work or not self.open_chapter(job["item"], page=page):
            self.reader_toasts.show_error("Không thể tải chương. Hãy thử lại.")
        return True

    def move_chapter(self, direction, *, page=None):
        if not self.reader_row:
            return
        index = self.chapter_picker.currentIndex() + direction
        if 0 <= index < len(self.chapter_options):
            self.open_or_queue_reader_chapter(self.chapter_options[index]["id"], page)
            return
        work = self.reader_row["work"]
        if ID.fullmatch(work):
            with database() as db:
                catalog_ready = db.execute("""
                    SELECT 1 FROM inbox WHERE item=? AND kind IN ('title','catalog') AND state='done'
                """, (work,)).fetchone()
            if not catalog_ready:
                self.queue_reader_jump("catalog", work, page, direction)
                return
        message = ("Đã đến đầu danh sách chương." if direction < 0
                   else "Chưa có chương sau cùng ngôn ngữ nguồn.")
        self.status.setText(message)
        self.reader_toasts.show_info(message)

    def key_page(self, direction):
        self.move_page(reader_state.keyboard_step(direction, self.direction.currentData(), self.mode.currentData()))

    def set_page_flip(self, enabled):
        self.settings.setValue("pageFlip", enabled)
        if not enabled:
            self.page_turn.hide()

    def move_page(self, step):
        if self.mode.currentData() == "double":
            plan = reader_state.spread_step(self.groups(), self.index, step)
        else:
            plan = reader_state.page_step(self.index, step, len(self.pages))
        if plan is None:
            return
        kind, target = plan
        if kind == "page":
            self.page_turn.hide()
            viewport = self.scroll.viewport()
            bounds = self.reader_image_bounds().intersected(viewport.rect())
            source = None
            if (
                self.page_flip.isChecked() and self.mode.currentData() == "single" and self.reader_zoom == 1
                and viewport.isVisible() and not bounds.isEmpty() and motion_enabled(self)
                and not self.scroll_translation.effects
            ):
                source = viewport.grab(bounds)
            self.show_page(target)
            if source is not None and self.index == target:
                direction = -step if self.direction.currentData() == "rtl" else step
                self.page_turn.run(source, bounds, bounds, turn=direction)
        elif self.chapter_boundary.currentData() == "advance":
            self.move_chapter(target, page=0 if target > 0 else -1)

    def pick_page(self, _):
        index = self.page_picker.currentData()
        if index is not None and index != self.index:
            self.show_page(index)

    def seek_page(self, index):
        if self.pages and index != self.index:
            self.show_page(index)

    def follow_strip(self, index):
        if self.pages and index != self.index:
            self.show_page(index, jump=False)

    def show_page(self, index, *, jump=True):
        self.page_turn.hide()
        self.translate_button.setEnabled(bool(self.pages))
        self.previous.setEnabled(bool(self.pages))
        self.next.setEnabled(bool(self.pages))
        self.apply_chrome()
        if not 0 <= index < len(self.pages):
            return
        self.index = index
        self.page_picker.blockSignals(True)
        self.page_picker.setCurrentIndex(index)
        self.page_picker.blockSignals(False)
        self.reading_progress.blockSignals(True)
        self.reading_progress.setRange(0, len(self.pages) - 1)
        self.reading_progress.setValue(index)
        self.reading_progress.blockSignals(False)
        self.reading_progress.update()
        try:
            with database() as db:
                db.execute("UPDATE chapters SET resume=? WHERE id=?", (index, self.chapter_id))
                db.execute("""
                    INSERT INTO chapter_reading_progress(chapter,furthest_page) VALUES(?,?)
                    ON CONFLICT(chapter) DO UPDATE SET furthest_page=excluded.furthest_page
                    WHERE excluded.furthest_page>chapter_reading_progress.furthest_page
                """, (self.chapter_id, index))
            self.render_page()
        except (OSError, sqlite3.Error) as error:
            self.set_location_error(error)
            return
        if jump:
            if self.mode.currentData() in ("single", "double"):
                self.scroll.verticalScrollBar().setValue(0)
                self.scroll.horizontalScrollBar().setValue(0)
            else:
                self.strip.jump(index)

    def refresh_versions(self, *, opening_chapter=False):
        target = self.pending_version_selection.pop(self.chapter_id, self.version.currentData())
        if (getattr(self, "lettering", None) and self.lettering.key is not None
                and self.lettering.key[0] == self.chapter_id and not opening_chapter):
            target = self.version.currentData()
        with database() as db:
            languages = [row[0] for row in db.execute(
                "SELECT DISTINCT language FROM translations WHERE chapter=? ORDER BY language",
                (self.chapter_id,),
            )]
        if opening_chapter:
            preferred = self.target.currentData()
            candidates = sorted(languages, key=lambda language: language != preferred)
            target = next((language for language in candidates
                           if self.saved_translation_paths(self.chapter_id, language)), "")
        self.version.blockSignals(True)
        self.version.clear()
        self.version.addItem("Bản nguồn", "")
        for language in languages:
            self.version.addItem(self.target.itemText(self.target.findData(language)) or language, language)
        self.version.setCurrentIndex(max(0, self.version.findData(target)))
        self.version.blockSignals(False)
        self.render_page()

    @staticmethod
    def saved_translation_paths(chapter, language):
        if not language:
            return {}
        with database() as db:
            rows = db.execute(
                "SELECT page,path FROM translations WHERE chapter=? AND language=?", (chapter, language),
            ).fetchall()
        saved = {}
        for row in rows:
            path = Path(row["path"])
            try:
                if path.is_file() and path.stat().st_size:
                    saved[row["page"]] = row["path"]
            except FileNotFoundError:
                pass
        return saved

    def start_chapter_review(self, chapter, language, revision, provider):
        if language != "VIN":
            return False
        with database() as db:
            record = db.execute("SELECT work,pages FROM chapters WHERE id=?", (chapter,)).fetchone()
        sources = available_pages(record["pages"]) if record else []
        saved = self.saved_translation_paths(chapter, language)
        if not sources or any(index not in saved for index in range(len(sources))):
            return False
        pages = [(index, source, saved[index]) for index, source in enumerate(sources)]
        if not any(lettering_metadata_path(source, path) for _, source, path in pages):
            return False
        if not revision and self.continuous_run and provider in SUPPORTED:
            # The previous run may have closed after saving every page but
            # before review could queue its memory update.
            with database() as db:
                pending = db.execute("""
                    SELECT revision FROM chapter_memory_jobs
                    WHERE chapter=? AND target=? AND state='pending' ORDER BY rowid DESC LIMIT 1
                """, (chapter, language)).fetchone()
                existing = db.execute("""
                    SELECT 1 FROM chapter_summaries WHERE chapter=? AND target=?
                    UNION ALL
                    SELECT 1 FROM chapter_memory_jobs WHERE chapter=? AND target=?
                    LIMIT 1
                """, (chapter, language, chapter, language)).fetchone()
                if not existing:
                    output_runs = {Path(path).parent.name for path in saved.values()}
                    snapshots = db.execute("""
                        SELECT id FROM continuation_snapshots WHERE chapter=? AND target=?
                        ORDER BY created DESC, rowid DESC
                    """, (chapter, language))
                    revision = next((row["id"] for row in snapshots if row["id"] in output_runs), "")
            if pending:
                revision = pending["revision"]
        if chapter == self.chapter_id and 0 <= self.index < len(pages):
            pages.insert(0, pages.pop(self.index))
        from desktop_qt_ui.mangat_review import review_chapter

        cancelled = Event()
        config = self.logic.config_service.get_config().model_dump()
        config["translator"]["translator"] = provider
        config["translator"]["mangat_context"] = self.chapter_context(record["work"], chapter, language)
        translation = getattr(self.logic, "_translate_future", None)

        def run_review():
            if translation is not None:
                translation.result()
            return asyncio.run(review_chapter(
                chapter, language, pages, config, cancelled,
                on_progress=lambda done, total, repaired: self.chapter_review_progress.emit(
                    cancelled, done, total, repaired),
            ))

        future = self.analysis_executor.submit(run_review)
        self.chapter_review = future, cancelled, chapter, language, revision, provider
        self.chapter_review_rendered_count = 0
        self.status.setText("Đang rà soát ô thoại và lời dẫn đã dịch…")
        self.cancel_button.setEnabled(True)
        if self.continuous_run:
            self.continuous_status.setText("Đang rà soát bản dịch trước khi chuyển chương…")
        return True

    def show_chapter_review_progress(self, cancelled, done, total, repaired):
        if not self.chapter_review or self.chapter_review[1] is not cancelled or cancelled.is_set():
            return
        self.status.setText(f"Đang rà soát bản dịch · {done}/{total} trang · Đã sửa {repaired} vùng chữ")
        if repaired > self.chapter_review_rendered_count:
            self.chapter_review_rendered_count = repaired
            if self.chapter_review[2] == self.chapter_id and self.chapter_review[3] == self.version.currentData():
                self.render_page()

    def poll_chapter_review(self):
        if not self.chapter_review or not self.chapter_review[0].done():
            return
        future, cancelled, chapter, language, revision, provider = self.chapter_review
        self.chapter_review = None
        try:
            result = future.result()
        except Exception:
            details = "Không hoàn tất rà soát chương. Các bản dịch đã lưu vẫn đọc được."
        else:
            details = ("Đã dừng rà soát" if cancelled.is_set() else "Đã rà soát chương")
            details += f" · Đã sửa {result.repaired} vùng chữ"
            if result.unresolved:
                details += f" · {result.unresolved} vùng còn cần kiểm tra"
            if result.unreadable:
                details += f" · Thiếu dữ liệu dàn chữ ở {result.unreadable} trang"
        self.status.setText(details)
        self.cancel_button.setEnabled(self.continuous_run is not None)
        if chapter == self.chapter_id:
            self.refresh_versions()
        self.finish_chapter_translation(chapter, language, revision, provider)

    def finish_chapter_translation(self, chapter, language, revision, provider):
        if revision and provider in SUPPORTED:
            self.queue_chapter_memory(chapter, language, revision, provider)
            if self.continuous_run:
                self.continuous_run.waiting_revision = revision
                self.continuous_status.setText(tr(
                    "reader.continuous_waiting_memory", chapter=self.continuous_run.after or "—",
                ))

    def queue_chapter_memory(self, chapter, language, revision, provider):
        outputs = self.saved_translation_paths(chapter, language)
        with database() as db:
            row = db.execute("SELECT pages FROM chapters WHERE id=?", (chapter,)).fetchone()
            pages = json.loads(row["pages"]) if row else []
            if pages and all(index in outputs for index in range(len(pages))):
                db.execute("""INSERT OR IGNORE INTO chapter_memory_jobs
                    (revision,chapter,target,paths,provider) VALUES(?,?,?,?,?)""",
                    (revision, chapter, language, json.dumps(pages), provider))

    def render_page(self, *_):
        if not self.pages or self.index >= len(self.pages):
            self.cancel_lettering()
            if hasattr(self, "page_tools"):
                self.art_repair_button.setEnabled(False)
                self.missed_dialogue_button.setEnabled(False)
                self.text_button.setEnabled(False)
                self.lettering.update_page(None)
            self.reader_display_paths = []
            self.sync_translation_effects()
            return
        language = self.version.currentData()
        versions = self.saved_translation_paths(self.chapter_id, language)
        self.queued_reader_pages.clear()
        run = self.continuous_run
        if run and language in ("", run.language) and any(chapter == self.chapter_id for chapter, _ in run.chapters):
            saved = versions if language == run.language else self.saved_translation_paths(self.chapter_id, run.language)
            self.queued_reader_pages = {(self.chapter_id, i) for i in range(len(self.pages)) if i not in saved}
        translated = versions.get(self.index)
        can_read_text = bool(translated or (self.reader_row and self.reader_row["reference"]))
        self.art_repair_button.setEnabled(not self.lettering.page_pending())
        if self.art_repair is not None and (
            self.art_repair.key != (self.chapter_id, language, self.index, translated)
            or self.lettering.page_pending()
        ):
            self.cancel_art_repair()
        self.text_button.setEnabled(can_read_text)
        set_hover_hint(self.text_button, "Chữ trang này" if can_read_text else "Có chữ trang khi mở bản dịch hoặc bản tham khảo.")
        self.lettering.update_page(translated)
        if self.missed_dialogue is not None and (
            self.missed_dialogue.key != (self.chapter_id, language, self.index, translated)
            or self.lettering.page_pending()
        ):
            self.cancel_missed_dialogue()
        self.missed_dialogue_button.setEnabled(bool(translated and not self.lettering.page_pending()))
        self.missed_dialogue_button.setToolTip(
            "Khoanh vùng chữ OCR đã bỏ sót." if self.missed_dialogue_button.isEnabled()
            else "Mở một trang dịch đã lưu để dịch bổ sung."
        )
        if not translated:
            self.lettering.toggle.setToolTip("Mở bản dịch đã lưu để sửa kiểu chữ.")
        self.page_count.setText(
            f"{self.index + 1} / {len(self.pages)}"
            + (" · Đang hiện bản nguồn" if language and self.index not in versions else "")
        )
        self.reader_display_paths = reader_state.display_paths(self.pages, versions)
        self.layout_reader_artwork()

    def layout_reader_artwork(self, *, strip_anchor=None):
        paths = self.reader_display_paths
        if not self.pages or not 0 <= self.index < len(paths):
            return
        mode, fit = self.mode.currentData(), self.fit.currentData()
        zoom = self.reader_zoom
        rtl = self.direction.currentData() == "rtl"
        if mode not in ("single", "double"):
            self.surface.setCurrentWidget(self.strip)
            self.strip.configure(paths, mode, fit, rtl, self.index, zoom, zoom_anchor=strip_anchor)
            self.sync_translation_effects()
            return
        self.surface.setCurrentWidget(self.scroll)
        if mode == "double":
            groups = self.groups()
            group = groups[reader_state.spread_index(groups, self.index)]
            group = tuple(reversed(group)) if rtl else group
        else:
            group = (self.index,)
        viewport = self.scroll.maximumViewportSize()
        share = QSize(viewport.width() // len(group), viewport.height())
        source_key = tuple(paths[index] for index in group)
        cache_key = group, source_key, share, fit, zoom
        if self.image_path == cache_key:
            self.sync_translation_effects()
            return
        if self.image_path is None:
            self.paged_sources.clear()
        sources = {}
        artwork = {}
        left = 0
        for index in group:
            path = paths[index]
            if path not in sources:
                if path in self.paged_sources:
                    sources[path] = self.paged_sources[path]
                else:
                    size = page_size(path)
                    sources[path] = size, read_artwork(path, size)
            size, pixmap = sources[path]
            if not pixmap.isNull():
                target = QRect(QPoint(left, 0), fit_size(size, share, fit, zoom))
                artwork[index] = pixmap, target
                left += target.width()
        self.paged_sources = sources
        self.image.set_artwork(artwork)
        self.image.setText("" if artwork else "Không mở được ảnh trang này.")
        self.image.setMinimumSize(self.image.artwork_size)
        self.image_path = cache_key
        self.sync_translation_effects()

    def sync_translation_effects(self, *_args):
        chapter = self.chapter_id
        pending, ready = self.queued_reader_pages.copy(), set()
        progress = None
        if self.active_translation and self.pages and self.cancel_button.isEnabled():
            active_chapter, language, indices, _ = self.active_translation
            selected = self.version.currentData()
            if chapter == active_chapter and language and selected in ("", language):
                progress = self.translation_page_progress
                pending = {(chapter, index) for index in indices.values()
                           if index not in self.translation_pages_ready}
                if selected == language:
                    ready = {(chapter, index) for index in self.translation_pages_ready}

        obscured = frozenset(index for _, index in pending)
        self.image.set_obscured_pages(obscured)
        self.strip.set_obscured_pages(obscured)
        if self.pages and self.surface.currentWidget() is self.strip:
            overlay, inactive = self.strip_translation, self.scroll_translation
            viewport = self.strip.viewport()
            artwork = []
            if pending or ready or overlay.effects:
                for index in self.strip.loaded:
                    item = self.strip.labels[index]
                    pixmap = item.pixmap()
                    bounds = QRect(item.mapTo(viewport, QPoint()), item.size())
                    if pixmap and not pixmap.isNull() and bounds.intersects(viewport.rect()):
                        artwork.append(((chapter, index), bounds, pixmap, pixmap.rect()))
        else:
            overlay, inactive = self.scroll_translation, self.strip_translation
            artwork = []
            if self.pages and (pending or ready or overlay.effects):
                origin = self.reader_image_bounds().topLeft()
                artwork = [((chapter, index), rect.translated(origin), pixmap, pixmap.rect())
                           for index, (pixmap, rect) in self.image.artwork.items()]
        inactive.sync((), set(), set())
        launch = self.translation_wave_page
        if launch and (launch != (chapter, self.index) or launch not in pending):
            self.translation_wave_page = launch = None
        wave = launch is not None and any(
            key == launch and bounds.intersects(overlay.parentWidget().rect())
            for key, bounds, _, _ in artwork
        )
        if wave:
            self.translation_wave_page = None
        overlay.sync(artwork, pending, ready, wave_key=launch if wave else None, progress=progress)
        if hasattr(self, "lettering"):
            self.lettering.sync()
        if getattr(self, "missed_dialogue", None) is not None:
            self.missed_dialogue.sync()
        if getattr(self, "art_repair", None) is not None:
            self.art_repair.sync()

    def lettering_artwork(self):
        if self.surface.currentWidget() is self.strip:
            viewport = self.strip.viewport()
            if 0 <= self.index < len(self.strip.labels):
                item = self.strip.labels[self.index]
                return viewport, QRect(item.mapTo(viewport, QPoint()), item.size())
            return viewport, QRect()
        viewport = self.scroll.viewport()
        artwork = self.image.artwork.get(self.index)
        return viewport, artwork[1].translated(self.reader_image_bounds().topLeft()) if artwork else QRect()

    def cancel_lettering(self):
        self.cancel_art_repair()
        self.cancel_missed_dialogue()
        if hasattr(self, "lettering") and self.lettering.key is not None:
            self.lettering.cancel()

    def cancel_missed_dialogue(self):
        if getattr(self, "missed_dialogue", None) is not None:
            self.missed_dialogue.cancel()

    def cancel_art_repair(self):
        if getattr(self, "art_repair", None) is not None:
            self.art_repair.cancel()

    def escape_reader(self):
        if self.art_repair is not None or self.missed_dialogue is not None or self.lettering.key is not None:
            self.cancel_lettering()
        else:
            self.exit_fullscreen()

    def reader_image_bounds(self):
        if not self.image.artwork:
            return QRect()
        rect = self.image.artwork_rect()
        rect.moveTopLeft(self.image.mapTo(self.scroll.viewport(), rect.topLeft()))
        return rect

    def reader_click(self, global_point):
        if hasattr(self, "lettering") and self.lettering.click(global_point):
            return True
        area = self.surface.currentWidget()
        viewport = area.viewport()
        point = viewport.mapFromGlobal(global_point)
        if not viewport.rect().contains(point):
            return False
        if area is self.scroll:
            bounds = self.reader_image_bounds()
        else:
            # Strip labels are passive. Use the full visible page bounds to
            # distinguish artwork from the left and right margins.
            local = self.strip.background.mapFromGlobal(global_point)
            bounds = QRect()
            for item in self.strip.labels:
                if item.geometry().contains(local):
                    bounds = QRect(item.mapTo(viewport, QPoint()), item.size())
                    break
            if not bounds and self.strip.labels:
                item = self.strip.labels[self.index]
                bounds = QRect(item.mapTo(viewport, QPoint()), item.size())
        if not bounds:
            return False
        if bounds.contains(point):
            action = self.artwork_click.currentData()
            if self.reader_panel.is_open or action == "panel":
                self.toggle_reader_tools()
            elif action == "forward":
                self.move_page(1)
            elif action == "directional":
                self.key_page(-1 if point.x() < bounds.center().x() else 1)
            return True
        if bounds.top() <= point.y() <= bounds.bottom():
            self.key_page(-1 if point.x() < bounds.left() else 1)
            return True
        return False

    def finish_reader_click(self):
        pending, self.pending_reader_click = self.pending_reader_click, None
        if pending is not None and pending[:2] == (self.chapter_id, self.index):
            if self.tabs.currentWidgetIs(self.reader_page) and self.reader_click(pending[2]):
                self.reader_page.setFocus()

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Type.WindowStateChange and watched is self.window:
            if self.fullscreen_state is not None and event.oldState() & Qt.WindowState.WindowFullScreen:
                if not self.window.isFullScreen():
                    QTimer.singleShot(0, self.exit_fullscreen)
        if kind == QEvent.Type.Resize and watched in (self.scroll.viewport(), self.strip.viewport()):
            QTimer.singleShot(0, self.layout_reader_artwork)
        if watched is self.image and kind in (QEvent.Type.Move, QEvent.Type.Resize):
            QTimer.singleShot(0, self.sync_translation_effects)
        if watched in self.reader_input and self.pages:
            if self.art_repair is not None and self.art_repair.draw_event(event):
                self.reader_click_origin = None
                return True
            if self.missed_dialogue is not None and self.missed_dialogue.draw_event(event):
                self.reader_click_origin = None
                return True
            if hasattr(self, "lettering") and self.lettering.draw_event(event):
                self.reader_click_origin = None
                return True
            if (kind == QEvent.Type.MouseButtonDblClick and event.button() == Qt.MouseButton.LeftButton
                    and self.double_click.currentData() == "fullscreen"):
                self.reader_click_timer.stop()
                self.pending_reader_click = self.reader_click_origin = None
                if hasattr(self, "lettering") and self.lettering.key is not None:
                    return True
                self.toggle_fullscreen()
                return True
            if kind == QEvent.Type.Wheel and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                delta = event.angleDelta().y() or event.pixelDelta().y()
                self.zoom_by(1.2 ** (delta / 120), event.globalPosition().toPoint())
                return True
            if kind == QEvent.Type.NativeGesture and event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture:
                self.zoom_by(1 + event.value(), event.globalPosition().toPoint())
                return True
            if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                area = self.surface.currentWidget()
                self.reader_click_origin = (
                    event.globalPosition().toPoint(),
                    area.horizontalScrollBar().value(),
                    area.verticalScrollBar().value(),
                )
            if kind == QEvent.Type.MouseMove and event.buttons() & Qt.MouseButton.LeftButton:
                if self.reader_click_origin is not None and self.reader_zoom > 1.0:
                    origin, scroll_x, scroll_y = self.reader_click_origin
                    delta = event.globalPosition().toPoint() - origin
                    if delta.manhattanLength() >= QApplication.startDragDistance():
                        area = self.surface.currentWidget()
                        area.horizontalScrollBar().setValue(scroll_x - delta.x())
                        area.verticalScrollBar().setValue(scroll_y - delta.y())
                        return True
            if kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                point = event.globalPosition().toPoint()
                origin, self.reader_click_origin = self.reader_click_origin, None
                if origin is not None and (point - origin[0]).manhattanLength() < QApplication.startDragDistance():
                    if hasattr(self, "lettering") and self.lettering.click(point):
                        return True
                    if self.double_click.currentData() == "fullscreen":
                        self.pending_reader_click = (self.chapter_id, self.index, point)
                        self.reader_click_timer.start(QApplication.doubleClickInterval())
                        return True
                    if self.reader_click(point):
                        self.reader_page.setFocus()
                        return True
        return super().eventFilter(watched, event)

    def update_scene_translation(self, *_):
        mode = self.logic.config_service.get_config().translator.translator
        work = self.reader_row["work"] if self.reader_row else None
        checked = self.scene_translation_choice(work, self.target.currentData(), mode)
        self.scene_translation.setEnabled(checked is not None)
        with QSignalBlocker(self.scene_translation):
            self.scene_translation.setChecked(bool(checked))

    def scene_translation_choice(self, work, language, mode):
        if work is None or language != "VIN" or mode not in SUPPORTED:
            return None
        key = f"translation/sceneByWork/{work}"
        if self.settings.contains(key):
            return self.settings.value(key, type=bool)
        with database() as db:
            return not has_vietnamese_reference(db, work)

    def save_scene_translation(self, checked):
        if self.reader_row and self.scene_translation.isEnabled():
            self.settings.setValue(f"translation/sceneByWork/{self.reader_row['work']}", checked)

    def set_continuous_translation(self, checked):
        self.settings.setValue("translation/continuous", checked)
        if not checked and self.continuous_run:
            self.finish_continuous(tr("reader.continuous_disabled"))

    def finish_continuous(self, message):
        self.continuous_run = None
        self.queued_reader_pages.clear()
        self.sync_translation_effects()
        self.translate_button.setEnabled(True)
        if not self.active_translation:
            self.cancel_button.setEnabled(False)
        self.continuous_status.setText(message)
        self.continuous_status.show()

    def later_translation_chapters(self, source, after):
        number = order(after)
        with database() as db:
            releases = self.reader_releases(db, source, references=False)
        return deque((release["id"], release["number"])
                     for key, release in self.ordered_releases(releases, source).items() if key > number >= 0)

    def begin_continuous(self, row, language):
        after = row["number"]
        with database() as db:
            catalog_available = db.execute("""
                SELECT 1 FROM inbox WHERE item=? AND kind IN ('title','catalog') AND state='done'
            """, (row["work"],)).fetchone() is not None
        self.continuous_run = ContinuousTranslation(
            row, language, after, self.later_translation_chapters(row, after), catalog_available,
        )
        self.translate_button.setEnabled(False)
        self.cancel_button.setEnabled(True)

    def queue_continuous_acquisition(self, kind, item, *, waiting, failure):
        if self.queue(kind, item, "download"):
            self.continuous_run.acquisition = kind, item
            self.continuous_status.setText(waiting)
            self.continuous_status.show()
        else:
            self.finish_continuous(failure)

    def continuous_acquisition_ready(self, run):
        kind, item = run.acquisition
        with database() as db:
            job = db.execute("SELECT state FROM inbox WHERE kind=? AND item=? AND role='download'",
                             (kind, item)).fetchone()
            if job and job["state"] in ("pending", "processing"):
                return False
            if kind == "chapter":
                row = db.execute("SELECT pages FROM chapters WHERE id=?", (item,)).fetchone()
                pages = available_pages(row["pages"]) if row else []
        run.acquisition = None
        if kind == "chapter" and not pages:
            self.finish_continuous(tr("reader.continuous_download_failed", chapter=run.chapters[0][1]))
            return False
        if kind == "catalog":
            run.catalog_available = bool(job and job["state"] == "done")
            if run.catalog_available:
                run.chapters = self.later_translation_chapters(run.source, run.after)
        return True

    def advance_continuous(self):
        if self.chapter_review:
            return
        run = self.continuous_run
        if run.acquisition and not self.continuous_acquisition_ready(run):
            return
        if run.waiting_revision:
            with database() as db:
                pending = db.execute("SELECT 1 FROM chapter_memory_jobs WHERE revision=? AND state='pending'",
                                     (run.waiting_revision,)).fetchone()
            if pending:
                return
            run.waiting_revision = ""
        if self.logic.state_manager.is_translating():
            return
        work = run.source["work"]
        while True:
            if (not run.catalog_requested and ID.fullmatch(work) and order(run.after) >= 0
                    and (not run.catalog_available or not run.chapters)):
                run.catalog_requested = True
                self.queue_continuous_acquisition(
                    "catalog", work, waiting=tr("reader.continuous_loading_catalog"),
                    failure=tr("reader.continuous_catalog_failed"),
                )
                return
            if not run.chapters:
                message = ("reader.continuous_catalog_failed" if run.catalog_requested and not run.catalog_available
                           else "reader.continuous_done")
                self.finish_continuous(tr(message))
                return
            chapter, number = run.chapters[0]
            with database() as db:
                row = db.execute("SELECT pages FROM chapters WHERE id=?", (chapter,)).fetchone()
            pages = available_pages(row["pages"]) if row else []
            if not pages:
                if ID.fullmatch(chapter):
                    self.queue_continuous_acquisition(
                        "chapter", chapter, waiting=tr("reader.continuous_downloading", chapter=number),
                        failure=tr("reader.continuous_download_failed", chapter=number),
                    )
                else:
                    self.finish_continuous(tr("reader.continuous_missing", chapter=number))
                return
            run.chapters.popleft()
            run.after = number
            saved = self.saved_translation_paths(chapter, run.language)
            pending = [(index, path) for index, path in enumerate(pages) if index not in saved]
            if pending:
                if not self.start_chapter_translation(chapter, work, run.language, pages, pending,
                                                      priority_page=pending[0][1], number=number):
                    self.finish_continuous(tr("reader.continuous_could_not_start", chapter=number))
                return

    def translate(self):
        if not self.pages or self.active_translation or self.chapter_review or self.continuous_run:
            return
        language, chapter = self.target.currentData(), self.chapter_id
        pages = self.pages
        continuous = self.continuous_translation.isChecked()
        saved = self.saved_translation_paths(chapter, language)
        pending = [(index, path) for index, path in enumerate(pages) if index not in saved]
        saved_count = len(pages) - len(pending)
        redo = False
        if saved_count:
            dialog = ReaderTranslationDialog(
                self.reader_page, language=language_name(language), saved=saved_count, total=len(pages),
                continuous=continuous,
            )
            choice = dialog.exec()
            dialog.deleteLater()
            if (choice == QDialog.DialogCode.Rejected or self.active_translation
                    or (chapter, language) != (self.chapter_id, self.target.currentData())
                    or self.pages is not pages):
                return
            if choice == ReaderTranslationDialog.REDO:
                redo = True
                pending = list(enumerate(pages))
            else:
                saved = self.saved_translation_paths(chapter, language)
                pending = [(index, path) for index, path in enumerate(pages) if index not in saved]
        row = self.reader_row
        self.update_scene_translation()
        self.continuous_status.hide()
        if continuous:
            self.begin_continuous(row, language)
        if not pending:
            self.pending_version_selection[chapter] = language
            self.refresh_versions()
            provider = self.logic.config_service.get_config().translator.translator
            if self.start_chapter_review(chapter, language, "", provider):
                return
            self.status.setText(f"Đã dịch đủ {len(self.pages)} trang sang {language_name(language)}.")
            if self.continuous_run:
                self.advance_continuous()
            return
        if not self.start_chapter_translation(chapter, row["work"], language, pages, pending,
                                              priority_page=pages[self.index], redo=redo, number=row["number"]):
            if self.continuous_run:
                self.finish_continuous(tr("reader.continuous_could_not_start", chapter=row["number"] or "—"))

    def start_chapter_translation(self, chapter, work, language, pages, pending, *, priority_page, number, redo=False):
        mode = self.logic.config_service.get_config().translator.translator
        if mode in {"none", "original"}:
            self.status.setText("Chọn trình dịch trong Cài đặt để dịch chương.")
            return False
        scene = bool(self.scene_translation_choice(work, language, mode))
        context = self.chapter_context(work, chapter, language)
        rag_work = ""
        if scene and all(item["kind"] == "external_style_example" for item in context):
            with database() as db:
                if not has_vietnamese_reference(db, work):
                    rag_work = work
        # Each attempt writes only missing pages into a fresh folder. An unindexed
        # output left by an interrupted worker must not suppress that page on retry.
        run = continuation.snapshot(chapter, language, context, resume=False,
                                    scene_translation=scene, rag_work=rag_work)
        output = library_root() / "translations" / chapter / language / run
        with database() as db:
            lettering_samples = load_lettering_samples(db, work, language)
            ocr_styles = load_ocr_styles(db, chapter)
        if not self.logic.start_library_translation(
            [path for _, path in pending], str(output), language, context,
            scene_translation=scene, rag_work=rag_work, reuse_checkpoints=not redo,
            priority_page=priority_page, notify_success=self.continuous_run is None,
            lettering_samples=lettering_samples, ocr_styles=ocr_styles,
        ):
            return False
        indices = {os.path.normcase(os.path.abspath(path)): index for index, path in pending}
        self.active_translation = (chapter, language, indices, output)
        self.active_memory_provider = mode
        self.translation_wave_page = None
        self.translation_pages_ready.clear()
        self.translation_page_progress.clear()
        self.cancel_button.setEnabled(True)
        self.pending_version_selection[chapter] = language if len(pending) < len(pages) else ""
        if chapter == self.chapter_id:
            if self.index in indices.values():
                self.translation_wave_page = (chapter, self.index)
            self.refresh_versions()
        else:
            self.render_page()
        self.progress.setValue(0)
        self.progress.show()
        details = f"Đang dịch {len(pending)}/{len(pages)} trang sang {language_name(language)}."
        if scene:
            details += "\n" + tr("reader.scene_translation_running")
        elif context and mode not in SUPPORTED:
            details += "\nTrình dịch này bỏ qua ngữ cảnh MangaT."
        self.status.setText(details)
        if self.continuous_run:
            self.continuous_status.setText(tr("reader.continuous_running", chapter=number or "—"))
            self.continuous_status.show()
        return True

    def ocr_reference(self):
        if not self.pages or self.active_translation or self.chapter_review or self.continuous_run:
            return False
        output = library_root() / "reference-ocr" / self.chapter_id
        if self.logic.start_library_translation(self.pages, str(output), self.target.currentData(),
                                                [], reference=True):
            self.active_translation = (self.chapter_id, "", {}, output)
            self.render_page()
            self.cancel_button.setEnabled(True)
            self.progress.setValue(0)
            self.progress.show()
            self.status.setText("Đang OCR bản tham khảo. Sau khi chạy xong, chọn Chữ trang này.")
            return True
        return False

    def analyze_reference(self):
        if self.analysis_future or self.reference_scan or not self.pages:
            return
        with database() as db:
            row = db.execute("SELECT * FROM chapters WHERE id=? AND reference=1",
                             (self.chapter_id,)).fetchone()
        if not row or order(row["number"]) < 0:
            self.status.setText("Bản tham khảo cần có số chương để áp dụng đúng thứ tự truyện.")
            return
        self.logic.main_view._flush_all_pending_env_vars(wait=True)
        config = self.logic.config_service.get_config()
        if config.translator.translator not in SUPPORTED:
            self.status.setText("Để rút ngữ cảnh, hãy chọn trình dịch OpenAI hoặc Gemini trong Cài đặt.")
            return
        if not self.logic._validate_runtime_api_requirements(config):
            return
        target = self.target.currentData()
        request = (dict(row), target, tuple(self.pages), config)
        if read_pages(self.pages):
            self.submit_reference(*request)
        elif self.ocr_reference():
            self.reference_scan = request
            self.extract_button.setEnabled(False)
            self.status.setText("Đang OCR. App sẽ tự rút ngữ cảnh sau khi có chữ.")

    def submit_reference(self, chapter, target, paths, config):
        pages = sample_pages(read_pages(paths))
        if not pages:
            self.extract_button.setEnabled(True)
            self.status.setText("Không tìm thấy chữ OCR để rút ngữ cảnh.")
            return
        self.extract_button.setEnabled(False)
        self.status.setText(f"Đang phân tích chữ OCR từ {len(pages)}/{len(paths)} trang…")
        self.analysis_future = self.analysis_executor.submit(
            lambda: asyncio.run(extract_memory(chapter, target, pages, config))
        )

    def cancel_task(self):
        if self.continuous_run:
            self.finish_continuous(tr("reader.continuous_stopped"))
        if self.chapter_review:
            self.chapter_review[1].set()
            self.cancel_button.setEnabled(False)
            self.status.setText("Đang dừng rà soát…")
        if self.active_translation and self.logic.stop_task():
            self.reference_scan = None
            self.extract_button.setEnabled(self.analysis_future is None)
            self.cancel_button.setEnabled(False)
            self.status.setText("Đang dừng tác vụ…")
            self.sync_translation_effects()

    def open_art_repair(self):
        from .mangat_art_repair import Repair
        if self.art_repair is not None:
            self.cancel_art_repair()
            return
        if not self.pages or self.lettering.page_pending():
            return
        self.cancel_lettering()
        try:
            self.art_repair = Repair(self, self.page_tools.contents)
        except (OSError, ValueError) as exc:
            self.status.setText(str(exc))
            return
        self.reader_click_timer.stop()
        self.pending_reader_click = self.reader_click_origin = None
        self.fullscreen_escape.setEnabled(True)
        self.art_repair.start()

    def open_missed_dialogue(self):
        from .mangat_missed_dialogue import MissedDialogue

        if self.missed_dialogue is not None:
            self.cancel_missed_dialogue()
            return
        if not self.pages or self.lettering.page_pending():
            return
        chapter, language = self.chapter_id, self.version.currentData()
        path = self.saved_translation_paths(chapter, language).get(self.index)
        if not path:
            return
        self.cancel_lettering()
        try:
            self.missed_dialogue = MissedDialogue(
                self, language, path, lambda: self.missed_dialogue_config(chapter, language),
                self.page_tools.contents,
            )
        except (OSError, ValueError, TypeError, KeyError) as error:
            self.status.setText(str(error))
            return
        self.reader_click_timer.stop()
        self.pending_reader_click = self.reader_click_origin = None
        self.fullscreen_escape.setEnabled(True)
        self.missed_dialogue.start()

    def missed_dialogue_config(self, chapter, language):
        from desktop_qt_ui.mangat_missed_dialogue import SelectionError, selection_config

        settings = self.logic.config_service.get_config()
        config = selection_config(settings.model_dump(mode="json"))
        if config.translator.translator in {"none", "original"}:
            raise SelectionError("Chọn trình dịch trong Cài đặt để dịch ô thoại.")
        self.logic.main_view._flush_all_pending_env_vars(wait=True)
        if not self.logic._validate_runtime_api_requirements(config):
            raise SelectionError("Kiểm tra trình dịch và kết nối trong Cấu hình API rồi chọn lại vùng.")
        work = self.reader_row["work"]
        config.translator.target_lang = language
        config.translator.mangat_context = self.chapter_context(work, chapter, language)
        if language == "VIN":
            config.render.mangat_reader_dialogue_style = True
            with database() as db:
                config.render.mangat_reader_lettering_samples = load_lettering_samples(db, work, language)
            if reader_font := getattr(settings.render, "mangat_reader_font_family", ""):
                config.render.font_family = reader_font
        return config

    def open_reference_text(self):
        from manga_translator.utils.path_manager import find_json_path, get_original_txt_path

        if not self.pages:
            return
        image = self.pages[self.index]
        path = Path(get_original_txt_path(image, create_dir=False))
        notes = []
        language = self.version.currentData()
        translated = self.saved_translation_paths(self.chapter_id, language).get(self.index)
        revision_file = Path(translated).with_suffix(".lettering.json") if translated else None
        sidecar = revision_file if revision_file and revision_file.is_file() else find_json_path(image)
        if sidecar:
            try:
                with Path(sidecar).open(encoding="utf-8") as file:
                    payload = json.load(file)
                entry = payload.get(str(Path(image).absolute()), payload)
                recorded = entry.get("last_output_path")
                if translated and sidecar != revision_file and recorded and Path(recorded).resolve() != Path(translated).resolve():
                    entry = {}
                for row in entry.get("regions", ()):
                    if translated and row.get("target_lang") != language:
                        continue
                    note = row.get("reader_layout_fallback")
                    if isinstance(note, dict) and note.get("text"):
                        notes.append(note["text"])
            except (OSError, ValueError, AttributeError, TypeError):
                pass
        source_text = ""
        if path.is_file():
            with path.open(encoding="utf-8", errors="replace") as file:
                source_text = file.read(100_000)
        if not notes and not source_text:
            self.status.setText("Trang này chưa có chữ lưu riêng." if translated else
                                "Chưa có chữ OCR cho trang này. Hãy chạy OCR bản tham khảo trước.")
            return
        from PyQt6.QtWidgets import QDialog

        dialog = QDialog(self)
        dialog.setWindowTitle(f"Chữ trang này · Trang {self.index + 1}")
        dialog.resize(600, 470)
        layout = QVBoxLayout(dialog)
        text = TextEdit()
        text.setReadOnly(True)
        content = ["Bản dịch của các ô giữ ảnh gốc\n\n" + "\n\n".join(notes)] if notes else []
        if source_text:
            content.append(source_text)
        text.setPlainText("\n\n".join(content))
        layout.addWidget(text)
        button("Đóng", dialog.accept, layout)
        dialog.exec()

    def reference_note(self):
        with database() as db:
            row = db.execute("SELECT work,number,language,groups_text FROM chapters WHERE id=?",
                             (self.chapter_id,)).fetchone()
        if not row:
            return
        self.refresh_works(row["work"])
        self.tabs.setCurrentIndex(2)
        self.new_memory()
        self.known_from.setText(row["number"] or "")
        self.evidence.setText(
            f"MangaDex · chương {row['number'] or '—'} · trang {self.index + 1} · "
            f"{row['language'] or '—'} · {row['groups_text'] or '—'}"[:250]
        )
        self.subject.setFocus()

    def record_page_progress(self, path, stage):
        percent = {"preprocessed": 25, "translated": 50, "rendered": 75}.get(stage)
        if percent is None or not self.active_translation or not self.cancel_button.isEnabled():
            return
        chapter, _, indices, _ = self.active_translation
        index = indices.get(os.path.normcase(os.path.abspath(path)))
        if index is None or index in self.translation_pages_ready:
            return
        if percent <= self.translation_page_progress.get(index, 0):
            return
        self.translation_page_progress[index] = percent
        key = (chapter, index)
        self.scroll_translation.set_page_progress(key, percent)
        self.strip_translation.set_page_progress(key, percent)

    def record_output(self, info):
        if not self.active_translation or info.get("skipped") or not info.get("output_path"):
            return
        chapter, language, indices, output = self.active_translation
        source = info.get("source_path")
        index = indices.get(os.path.normcase(os.path.abspath(source))) if source else None
        path = Path(info["output_path"]).resolve()
        if (index is None or index in self.translation_pages_ready
                or not path.is_relative_to(output.resolve()) or not path.is_file()):
            return
        with database() as db:
            db.execute("INSERT OR REPLACE INTO translations VALUES (?,?,?,?)",
                       (chapter, language, index, str(path)))
        if not self.translation_pages_ready:
            self.pending_version_selection[chapter] = language
        self.translation_pages_ready.add(index)
        self.translation_page_progress.pop(index, None)
        if chapter == self.chapter_id:
            self.refresh_versions()
        elif (0 <= self.index < len(self.pages)
              and os.path.normcase(os.path.abspath(self.pages[self.index])) == os.path.normcase(os.path.abspath(source))):
            self.render_page()

    def show_reader_context(self):
        if self.reader_row and self.reader_row["work"] != self.work_id:
            self.open_work(self.reader_row["work"])
        self.tabs.setCurrentIndex(2)

    def can_return_to_reader(self):
        return bool(self.context_from_reader and self.reader_row and self.pages
                    and self.reader_row["work"] == self.work_id)

    def refresh_memory(self):
        title, can_retry = "", False
        source, linked, error = None, [], ""
        entries = work_context(self.work_id)
        if self.work_id:
            with database() as db:
                row = db.execute("SELECT title FROM works WHERE id=?", (self.work_id,)).fetchone()
                title = row["title"] if row else ""
                can_retry = bool(db.execute("""
                    SELECT 1 FROM chapter_memory_jobs j JOIN chapters c ON c.id=j.chapter
                     WHERE c.work=? AND j.state='failed' LIMIT 1
                """, (self.work_id,)).fetchone())
            try:
                source = self.context_source()
                if source:
                    linked = linked_memory(source, self.work_id, include_edited=False)
            except (OSError, ValueError, sqlite3.Error):
                error = "Kho ngữ cảnh liên kết không đọc được."
        series_back = ("Về chi tiết truyện" if self.catalog_pages.currentWidget() is self.work_page
                       else tr("catalog.back"))
        self.context_view.set_work(self.work_id, title, linked + entries, can_retry=can_retry,
                                   linked_path=source, link_error=error,
                                   back_to_reader=self.can_return_to_reader(), series_back=series_back)
        if error:
            self.status.setText(error)

    def chapter_context(self, work, chapter, language):
        try:
            source = self.context_source(work)
        except (OSError, ValueError):
            source = None
        return continuation.continuation_context(chapter, language, linked_source=source)

    def context_source(self, work=None):
        work = self.work_id if work is None else work
        key = f"contextSource/{work}"
        if self.settings.contains(key):
            value = self.settings.value(key, "", type=str)
            return Path(value) if value else None
        return configured_source(work)

    def context_library_menu(self):
        if not self.work_id:
            return
        menu = QMenu(self.context_view)
        menu.addAction("Liên kết kho ngữ cảnh…", self.choose_context_library)
        if self.context_view.linked_path:
            menu.addAction("Ngắt liên kết kho", self.unlink_context_library)
        anchor = self.context_view.library_button
        menu.exec(anchor.mapToGlobal(QPoint(0, anchor.height())))

    def choose_context_library(self):
        work = self.work_id
        filename, _ = QFileDialog.getOpenFileName(
            self, "Liên kết kho ngữ cảnh", str(library_root(require_available=False)), "SQLite (*.sqlite3 *.sqlite *.db);;Tất cả (*)"
        )
        if not filename or work != self.work_id:
            return
        try:
            source = Path(filename).resolve()
            if not linked_memory(source, work):
                self.status.setText("Kho đã chọn chưa có mục bộ nhớ cho bộ truyện này.")
                return
        except (OSError, ValueError, sqlite3.Error):
            self.status.setText("Không đọc được kho bộ nhớ đã chọn.")
            return
        self.settings.setValue(f"contextSource/{work}", str(source))
        self.refresh_memory()

    def unlink_context_library(self):
        if self.work_id:
            self.settings.setValue(f"contextSource/{self.work_id}", "")
            self.refresh_memory()

    def open_context_source(self, release, page):
        if page < 1:
            return
        with database() as db:
            local = db.execute("SELECT pages FROM chapters WHERE id=? AND work=?",
                               (release, self.work_id)).fetchone()
        if local and page <= len(json.loads(local["pages"])) and self.open_chapter(release):
            self.show_page(page - 1)
            return
        try:
            release = identifier(release)
        except ValueError:
            self.status.setText("Trang dẫn chứng chưa có trong thư viện.")
            return
        if QDesktopServices.openUrl(QUrl(f"https://mangadex.org/chapter/{release}/{page}")):
            self.status.setText("Đã mở trang dẫn chứng trên MangaDex.")
        else:
            self.status.setText("Không mở được trình duyệt cho trang dẫn chứng.")

    def load_memory(self, memory_id):
        with database() as db:
            row = db.execute("SELECT * FROM memory WHERE id=? AND work=?",
                             (memory_id, self.work_id)).fetchone()
        if not row:
            return
        self.memory_id = row["id"]
        self.memory_link = None
        self.memory_kind.setCurrentIndex(self.memory_kind.findData(row["kind"]))
        self.memory_language.setCurrentIndex(max(0, self.memory_language.findData(row["target_language"])))
        self.subject.setText(row["subject"])
        self.value.setPlainText(row["value"])
        self.known_from.setText(row["known_from"])
        self.evidence.setText(row["evidence"])
        self.open_memory_editor("Chỉnh sửa ngữ cảnh")

    def edit_linked_memory(self, entry):
        draft = entry.linked_note
        if not draft or draft.work != self.work_id:
            return
        self.memory_id = None
        self.memory_link = entry
        self.memory_kind.setCurrentIndex(self.memory_kind.findData(draft.kind))
        target_index = self.memory_language.findData(draft.target)
        if target_index < 0:
            self.memory_language.addItem(draft.target, draft.target)
            target_index = self.memory_language.count() - 1
        self.memory_language.setCurrentIndex(target_index)
        self.subject.setText(entry.title)
        self.value.setPlainText(entry.content)
        self.known_from.setText(draft.known_from)
        self.evidence.setText(draft.evidence or entry.source)
        self.open_memory_editor("Tạo bản sửa ngữ cảnh")

    def new_memory(self):
        if not self.work_id:
            return
        self.memory_id = None
        self.memory_link = None
        self.memory_kind.setCurrentIndex(0)
        self.memory_language.setCurrentIndex(max(0, self.memory_language.findData(self.target.currentData())))
        for field in (self.subject, self.value, self.known_from, self.evidence):
            field.clear()
        self.open_memory_editor("Thêm mục ngữ cảnh")

    def open_memory_editor(self, title):
        self.memory_error.clear()
        self.memory_hint.setVisible(self.memory_link is not None)
        self.memory_hint.setText("Bản sửa được lưu vào bộ nhớ của truyện, kèm dẫn chứng từ mục gốc.")
        self.memory_editor.setWindowTitle(title)
        self.memory_editor.open()
        self.subject.setFocus()

    def save_memory(self):
        if not self.work_id:
            self.memory_error.setText("Chọn một bộ truyện trước khi lưu ngữ cảnh.")
            return
        kind = self.memory_kind.currentData()
        subject, value = self.subject.text().strip(), self.value.toPlainText().strip()
        chapter, evidence = self.known_from.text().strip(), self.evidence.text().strip()
        if not kind or not subject or not value or not evidence:
            self.memory_error.setText("Chọn loại và điền chủ đề, nội dung, dẫn chứng trước khi lưu.")
            return
        if (chapter and order(chapter) < 0) or (kind in ("short", "long") and not chapter):
            self.memory_error.setText("Nhập số chương hợp lệ cho ngữ cảnh theo diễn biến.")
            return
        if len(value) > 1800 or any(len(text) > 250 for text in (subject, evidence)):
            self.memory_error.setText("Nội dung tối đa 1.800 ký tự, chủ đề và dẫn chứng tối đa 250.")
            return
        fields = kind, subject, value, chapter, evidence, self.memory_language.currentData()
        try:
            with database() as db:
                memory_id = save_context_note(db, self.work_id, fields,
                                              memory_id=self.memory_id, linked_entry=self.memory_link)
        except ValueError as error:
            self.memory_error.setText(str(error))
            return
        except sqlite3.Error:
            self.memory_error.setText("Chưa lưu được thay đổi vào thư viện. Hãy thử lại.")
            return
        self.memory_editor.accept()
        self.refresh_memory()
        self.context_view.reveal_memory(memory_id)
        self.status.setText("Đã lưu ngữ cảnh vào bộ truyện.")
