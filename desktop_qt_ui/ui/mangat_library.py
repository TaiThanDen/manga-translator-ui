"""MangaT library, chapter reader and translation context."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from PyQt6.QtCore import QEvent, QSettings, QSize, QTimer, Qt
from PyQt6.QtGui import QIcon, QKeySequence, QPixmap, QShortcut
from PyQt6.QtWidgets import (
    QDialog, QFormLayout, QFrame, QHBoxLayout, QInputDialog, QListWidgetItem, QMessageBox,
    QStackedWidget, QVBoxLayout, QWidget,
)
from qfluentwidgets import (
    BodyLabel, CaptionLabel, CardWidget, ComboBox, FluentIcon, LineEdit, ListWidget, Pivot,
    PrimaryPushButton, ProgressBar, PushButton, ScrollArea, Slider, SubtitleLabel, TextEdit,
    ToolButton, isDarkTheme, qconfig,
)

from desktop_qt_ui.mangat_store import (
    ROOT, URL, MangaDex, database, enqueue, order,
)
from desktop_qt_ui.mangat_memory import SUPPORTED, extract as extract_memory, read_pages, sample_pages
from desktop_qt_ui import mangat_continuation as continuation
from desktop_qt_ui.ui import mangat_reader_state as reader_state
from desktop_qt_ui.ui.mangat_reader_strip import ReaderStrip, fit_size, page_size, read_pixmap, read_spread


KINDS = {
    "Ngữ cảnh ngắn hạn": "short", "Ngữ cảnh dài hạn": "long",
    "Xưng hô": "address", "Từ đặc biệt": "term", "Văn phong": "style",
}
USER_ROLE = Qt.ItemDataRole.UserRole
LANGUAGES = {"VIN": "Tiếng Việt", "ENG": "English", "JPN": "日本語",
             "KOR": "한국어", "CHS": "简体中文", "CHT": "繁體中文"}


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


class ReaderCombo(ComboBox):
    def addItem(self, text, data=None):
        super().addItem(text, userData=data)


class LibraryTabs(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.pivot = Pivot(self)
        layout.addWidget(self.pivot, alignment=Qt.AlignmentFlag.AlignLeft)
        self.stack = QStackedWidget(self)
        layout.addWidget(self.stack, 1)

    def addTab(self, widget, title):
        index = self.stack.addWidget(widget)
        self.pivot.addItem(str(index), title, onClick=lambda: self.setCurrentIndex(index))
        if index == 0:
            self.setCurrentIndex(index)

    def setCurrentIndex(self, index):
        self.pivot.setCurrentItem(str(index))
        self.stack.setCurrentIndex(index)

    def currentIndex(self):
        return self.stack.currentIndex()


class Library(QWidget):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.logic = window.app_logic
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mangat-import")
        self.analysis_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mangat-memory")
        self.job = self.future = self.active_translation = None
        self.analysis_future = self.reference_scan = None
        self.continuation_job = None
        self.memory_revision = None
        self.last_preview = None
        self.chapter_id = self.work_id = self.memory_id = None
        self.index = 0
        self.pages = []
        self.image_path = None
        self.reader_row = None
        self.chapter_options = []
        self.catalog_jump = None
        self.settings = QSettings("MangaT", "Reader")
        self.setObjectName("mangat_library")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 14, 20, 12)
        layout.setSpacing(9)
        self.status = label("Dán link MangaDex hoặc dùng menu chuột phải trong Chrome.", CaptionLabel)
        bar = QHBoxLayout()
        self.url = LineEdit()
        self.url.setPlaceholderText("Link truyện hoặc chương MangaDex")
        self.url.returnPressed.connect(self.import_url)
        bar.addWidget(self.url, 1)
        button("Nhập link", self.import_url, bar, primary=True)
        button("Nhập cặp Anh–Việt", self.import_pair, bar)
        button("Hàng đợi", self.show_inbox, bar)
        layout.addLayout(bar)
        layout.addWidget(self.status)
        self.progress = ProgressBar()
        self.progress.hide()
        layout.addWidget(self.progress)
        self.tabs = LibraryTabs()
        layout.addWidget(self.tabs, 1)
        self.build_catalog()
        self.build_reader()
        self.build_memory()
        self.refresh_works()
        self.apply_reader_theme()
        qconfig.themeChangedFinished.connect(self.apply_reader_theme)
        self.logic.file_translated.connect(self.record_output)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(900)

    def build_catalog(self):
        page = QWidget()
        layout = QHBoxLayout(page)
        self.works = ListWidget()
        self.works.setIconSize(QSize(70, 96))
        self.works.setMaximumWidth(350)
        self.works.setWordWrap(True)
        self.works.currentItemChanged.connect(self.open_work)
        layout.addWidget(self.works, 1)
        card = CardWidget(self)
        detail = QVBoxLayout(card)
        detail.setContentsMargins(16, 13, 16, 14)
        layout.addWidget(card, 3)
        self.heading = label("Thư viện truyện", SubtitleLabel)
        detail.addWidget(self.heading)
        self.description = label("")
        detail.addWidget(self.description)
        bar = QHBoxLayout()
        self.catalog_button = button("Lấy danh sách chương", self.request_catalog, bar)
        self.language_filter = ReaderCombo()
        self.language_filter.currentIndexChanged.connect(self.refresh_chapters)
        bar.addWidget(self.language_filter, 1)
        detail.addLayout(bar)
        self.chapters = ListWidget()
        self.chapters.setWordWrap(True)
        self.chapters.itemDoubleClicked.connect(lambda _: self.chapter_action("translate"))
        detail.addWidget(self.chapters, 1)
        actions = QHBoxLayout()
        self.resume_button = button("Đọc tiếp", self.resume_work, actions, primary=True)
        button("Tải / Đọc", lambda: self.chapter_action("translate"), actions)
        button("Lưu làm tham khảo", lambda: self.chapter_action("reference"), actions)
        detail.addLayout(actions)
        self.tabs.addTab(page, "Truyện")

    def build_reader(self):
        self.reader_page = QWidget()
        page = self.reader_page
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        self.reader_header = QWidget()
        bar = QHBoxLayout(self.reader_header)
        bar.setContentsMargins(0, 0, 0, 0)
        button("‹ Thư viện", lambda: self.tabs.setCurrentIndex(0), bar)
        self.reader_heading = label("Chọn một chương từ Thư viện.", SubtitleLabel)
        bar.addWidget(self.reader_heading, 1)
        button("Tùy chọn đọc", self.toggle_reader_tools, bar)
        layout.addWidget(self.reader_header)
        reopen_row = QHBoxLayout()
        reopen_row.addStretch(1)
        self.reader_reopen = button("Mở bảng đọc", self.toggle_reader_tools, reopen_row)
        self.reader_reopen.setToolTip("Phím M hoặc F")
        layout.addLayout(reopen_row)
        body = QHBoxLayout()
        self.surface = QStackedWidget()
        self.surface.setObjectName("mangatReaderSurface")
        self.scroll = ScrollArea()
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.image = label("")
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scroll.setWidget(self.image)
        self.strip = ReaderStrip(self.follow_strip)
        self.surface.addWidget(self.scroll)
        self.surface.addWidget(self.strip)
        body.addWidget(self.surface, 1)
        for viewport in (self.scroll.viewport(), self.strip.viewport()):
            viewport.installEventFilter(self)
        self.reader_tools = ScrollArea(page)
        self.reader_tools.setFrameShape(QFrame.Shape.NoFrame)
        self.reader_tools.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.reader_tools.setWidgetResizable(True)
        self.reader_tools.setMinimumWidth(260)
        self.reader_tools.setMaximumWidth(304)
        sidebar = CardWidget()
        self.reader_tools.setWidget(sidebar)
        tools = QVBoxLayout(sidebar)
        tools.setContentsMargins(12, 12, 12, 12)
        body.addWidget(self.reader_tools)
        layout.addLayout(body, 1)
        self.reading_progress = Slider(Qt.Orientation.Horizontal)
        self.reading_progress.setRange(0, 0)
        self.reading_progress.setAccessibleName("Tiến độ đọc trong chương")
        self.reading_progress.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.reading_progress.valueChanged.connect(self.seek_page)
        layout.addWidget(self.reading_progress)
        self.reading_lightbar = ProgressBar()
        self.reading_lightbar.setFixedHeight(4)
        self.reading_lightbar.setRange(0, 1)
        self.reading_lightbar.setAccessibleName("Tiến độ đọc trong chương")
        layout.addWidget(self.reading_lightbar)

        sidebar_header = QHBoxLayout()
        sidebar_header.addWidget(label("Điều hướng", SubtitleLabel), 1)
        close_tools = button("×", self.toggle_reader_tools, sidebar_header)
        close_tools.setFixedWidth(32)
        close_tools.setAccessibleName("Đóng bảng đọc")
        close_tools.setToolTip("Đóng bảng đọc · M hoặc F")
        tools.addLayout(sidebar_header)
        self.reader_book = label("", CaptionLabel)
        tools.addWidget(self.reader_book)
        chapters = QHBoxLayout()
        chapter_previous = button("‹", lambda: self.move_chapter(-1), chapters)
        self.chapter_picker = ReaderCombo()
        self.chapter_picker.setAccessibleName("Chọn chương")
        self.chapter_picker.currentIndexChanged.connect(self.pick_chapter)
        chapters.addWidget(self.chapter_picker, 1)
        chapter_next = button("›", lambda: self.move_chapter(1), chapters)
        tools.addLayout(chapters)
        controls = QHBoxLayout()
        self.previous = button("‹", lambda: self.move_page(-1), controls)
        self.page_picker = ReaderCombo()
        self.page_picker.setAccessibleName("Chọn trang")
        self.page_picker.currentIndexChanged.connect(self.pick_page)
        controls.addWidget(self.page_picker, 1)
        self.next = button("›", lambda: self.move_page(1), controls)
        for control, name, hint in (
            (chapter_previous, "Chương trước", "["), (chapter_next, "Chương sau", "]"),
            (self.previous, "Trang trước", "Page Up"), (self.next, "Trang sau", "Page Down"),
        ):
            control.setFixedWidth(32)
            control.setAccessibleName(name)
            control.setToolTip(f"{name} · {hint}")
        tools.addLayout(controls)
        self.page_count = label("", CaptionLabel)
        tools.addWidget(self.page_count)

        tools.addWidget(label("Hiển thị", SubtitleLabel))
        self.build_reader_settings()
        self.reader_quick_option(tools, self.mode, "Kiểu đọc")
        self.spread_quick = self.reader_quick_option(tools, self.spread, "Ghép trang đôi", shortcut="O")
        self.reader_quick_option(tools, self.fit, "Khung ảnh", shortcut="I", settings_tab=1)
        self.reader_quick_option(tools, self.direction, "Chiều đọc")
        self.reader_quick_option(tools, self.header_mode, "Thanh tiêu đề", shortcut="H")
        self.reader_quick_option(tools, self.progress_mode, "Tiến độ", settings_tab=0)
        button("Cài đặt đọc…", lambda: self.open_reader_settings(), tools)
        tools.addWidget(label("Bản dịch", SubtitleLabel))
        self.version = ReaderCombo()
        self.version.setAccessibleName("Lớp hiển thị")
        self.version.currentIndexChanged.connect(self.render_page)
        tools.addWidget(self.version)
        self.target = ReaderCombo()
        from manga_translator.translators.common import VALID_LANGUAGES
        codes = dict(LANGUAGES)
        for code, name in VALID_LANGUAGES.items():
            codes.setdefault(code, name)
        for code, name in codes.items():
            self.target.addItem(name, code)
        tools.addWidget(self.target)
        translation = QHBoxLayout()
        self.translate_button = button("Dịch chương", self.translate, translation, primary=True)
        self.cancel_button = button("Dừng", self.cancel_task, translation)
        self.cancel_button.setEnabled(False)
        tools.addLayout(translation)
        self.preview_button = button("Dịch thử trang · Gemini", self.preview_page, tools)
        self.paired_button = button("Rút ngữ cảnh từ cặp ảnh", self.analyze_pair, tools)
        self.paired_button.hide()
        self.paired_manual = button("Chọn trang đối chiếu", self.pick_pair_pages, tools)
        self.paired_manual.hide()
        if hasattr(self.window, "_switch_main_page"):
            button("Cấu hình API", lambda: self.window._switch_main_page("env"), tools)
        self.ocr_button = button("OCR bản tham khảo", self.ocr_reference, tools)
        self.ocr_button.setVisible(False)
        self.text_button = button("Chữ trang này", self.open_reference_text, tools)
        self.text_button.setVisible(False)
        self.note_button = button("Trích dẫn trang", self.reference_note, tools)
        self.note_button.setVisible(False)
        self.extract_button = button("Rút ngữ cảnh", self.analyze_reference, tools)
        self.extract_button.setToolTip("OCR nếu cần, rồi gửi chữ của tối đa 12 trang sang translator đã cấu hình.")
        self.extract_button.setVisible(False)
        tools.addStretch()
        self.tabs.addTab(page, "Đọc")
        self.apply_chrome()
        page.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        for key, action in (
            ("Left", lambda: self.key_page(-1)), ("A", lambda: self.key_page(-1)),
            ("Right", lambda: self.key_page(1)), ("D", lambda: self.key_page(1)),
            ("PgUp", lambda: self.move_page(-1)), ("PgDown", lambda: self.move_page(1)),
            ("Home", lambda: self.show_page(0)), ("End", lambda: self.show_page(len(self.pages) - 1)),
            ("[", lambda: self.move_chapter(-1)), ("]", lambda: self.move_chapter(1)),
            ("Ctrl+Left", lambda: self.move_chapter(-1)), ("Ctrl+Right", lambda: self.move_chapter(1)),
            ("F", self.toggle_reader_tools), ("M", self.toggle_reader_tools),
            ("H", self.toggle_header), ("I", lambda: self.cycle_reader_option(self.fit)),
            ("O", self.toggle_spread_offset),
        ):
            shortcut = QShortcut(QKeySequence(key), page)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(action)
        self.show_page(0)

    def build_reader_settings(self):
        self.reader_settings = QDialog(self.reader_page)
        self.reader_settings.setWindowTitle("Cài đặt đọc")
        self.reader_settings.resize(480, 350)
        layout = QVBoxLayout(self.reader_settings)
        self.reader_settings_tabs = LibraryTabs()
        layout.addWidget(self.reader_settings_tabs, 1)

        page_layout = QWidget()
        options = QFormLayout(page_layout)
        self.mode = self.reader_option(options, "Kiểu đọc", "mode", [
            ("Một trang", "single"), ("Hai trang", "double"),
            ("Cuộn dọc", "vertical"), ("Cuộn ngang", "horizontal"),
        ])
        self.direction = self.reader_option(options, "Chiều đọc", "direction", [
            ("Trái sang phải", "ltr"), ("Phải sang trái", "rtl"),
        ])
        self.spread = self.reader_option(options, "Ghép trang đôi", "spread", [
            ("Ghép từ trang 1", "plain"), ("Bìa đứng riêng", "offset"),
        ])
        self.header_mode = self.reader_option(options, "Thanh tiêu đề", "header", [
            ("Hiện tiêu đề", "show"), ("Ẩn tiêu đề", "hide"),
        ])
        self.progress_mode = self.reader_option(options, "Thanh tiến độ", "progress", [
            ("Thanh kéo tiến độ", "show"), ("Vạch tiến độ", "light"), ("Ẩn tiến độ", "hide"),
        ])
        self.reader_settings_tabs.addTab(page_layout, "Bố cục")

        fit_page = QWidget()
        self.fit = self.reader_option(QFormLayout(fit_page), "Khung ảnh", "fit", [
            ("Vừa màn hình", "both"), ("Vừa chiều rộng", "width"),
            ("Vừa chiều cao", "height"), ("Tỷ lệ gốc", "actual"),
        ])
        self.reader_settings_tabs.addTab(fit_page, "Ảnh")

        key_page = QWidget()
        keys = QFormLayout(key_page)
        for key, action in (
            ("← / → hoặc A / D", "Lật theo chiều đọc"),
            ("Page Up / Page Down", "Trang trước / sau"),
            ("Home / End", "Đầu / cuối chương"),
            ("[ / ] hoặc Ctrl + ← / →", "Chương trước / sau"),
            ("M hoặc F", "Ẩn / hiện bảng đọc"),
            ("H", "Ẩn / hiện thanh tiêu đề"),
            ("I", "Đổi khung ảnh"),
            ("O", "Đổi cách ghép ở chế độ hai trang"),
        ):
            keys.addRow(label(key, CaptionLabel), label(action))
        self.reader_settings_tabs.addTab(key_page, "Phím tắt")

        behavior = QWidget()
        self.chapter_boundary = self.reader_option(QFormLayout(behavior), "Khi lật ở cuối chương", "chapterBoundary", [
            ("Dừng ở trang cuối", "stay"), ("Sang chương sau", "advance"),
        ])
        self.reader_settings_tabs.addTab(behavior, "Hành vi")
        actions = QHBoxLayout()
        actions.addStretch(1)
        button("Xong", self.reader_settings.accept, actions, primary=True)
        layout.addLayout(actions)

    def open_reader_settings(self, tab=0):
        self.reader_settings_tabs.setCurrentIndex(tab)
        self.reader_settings.open()

    def reader_quick_option(self, tools, combo, title, *, shortcut=None, settings_tab=None):
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        control = button("", lambda: self.cycle_reader_option(combo), layout)
        layout.setStretch(0, 1)
        control.setToolTip(f"Đổi {title.lower()}" + (f" · {shortcut}" if shortcut else ""))

        def sync(*_):
            control.setText(combo.currentText())
            control.setAccessibleName(f"{title}: {combo.currentText()}")

        combo.currentIndexChanged.connect(sync)
        sync()
        if settings_tab is not None:
            gear = ToolButton(FluentIcon.SETTING, row)
            gear.setFixedSize(32, control.sizeHint().height())
            gear.setAccessibleName(f"Cài đặt {title.lower()}")
            gear.setToolTip(gear.accessibleName())
            gear.clicked.connect(lambda: self.open_reader_settings(settings_tab))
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
        page = QWidget()
        layout = QVBoxLayout(page)
        self.memory_title = label("Chọn một bộ truyện để quản lý ngữ cảnh.")
        layout.addWidget(self.memory_title)
        self.memories = ListWidget()
        self.memories.currentItemChanged.connect(self.load_memory)
        layout.addWidget(self.memories, 1)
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
        form.addRow("Loại", self.memory_kind)
        form.addRow("Ngôn ngữ đích", self.memory_language)
        form.addRow("Chủ đề", self.subject)
        form.addRow("Nội dung", self.value)
        form.addRow("Biết từ chương", self.known_from)
        form.addRow("Dẫn chứng", self.evidence)
        layout.addLayout(form)
        actions = QHBoxLayout()
        button("Mục mới", self.new_memory, actions)
        button("Lưu ngữ cảnh", self.save_memory, actions)
        button("Thử lại bộ nhớ chương", self.retry_memory, actions)
        layout.addLayout(actions)
        self.tabs.addTab(page, "Ngữ cảnh")

    def apply_reader_theme(self):
        color = "#1c1c1c" if isDarkTheme() else "#e9edf2"
        style = f"background-color: {color};"
        self.surface.setStyleSheet(f"QStackedWidget#mangatReaderSurface {{ {style} }}")
        self.scroll.viewport().setStyleSheet(style)
        self.strip.viewport().setStyleSheet(style)
        self.strip.background.setStyleSheet(style)

    def reader_option(self, layout, title, key, choices):
        combo = ReaderCombo()
        field_label = label(title, CaptionLabel)
        field_label.setBuddy(combo)
        combo.setAccessibleName(title)
        for name, value in choices:
            combo.addItem(name, value)
        saved = self.settings.value(key, choices[0][1])
        combo.setCurrentIndex(max(0, combo.findData(saved)))
        combo.currentIndexChanged.connect(lambda _: self.set_reader_option(key, combo))
        layout.addRow(field_label, combo)
        return combo

    def set_reader_option(self, key, combo):
        self.settings.setValue(key, combo.currentData())
        self.apply_chrome()
        if key in {"mode", "fit", "direction", "spread"}:
            self.render_page()

    def apply_chrome(self):
        show_header = self.header_mode.currentData() == "show"
        self.reader_header.setVisible(show_header)
        self.reader_reopen.setVisible(not show_header and self.reader_tools.isHidden())
        progress = self.progress_mode.currentData()
        self.reading_progress.setVisible(bool(self.pages) and progress == "show")
        self.reading_lightbar.setVisible(bool(self.pages) and progress == "light")
        spread_applicable = self.mode.currentData() == "double"
        self.spread_quick.setVisible(spread_applicable)
        self.spread.setEnabled(spread_applicable)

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
        self.reader_tools.setVisible(self.reader_tools.isHidden())
        self.apply_chrome()
        self.reader_page.setFocus()
        QTimer.singleShot(0, self.render_page)

    def import_url(self):
        match = URL.fullmatch(self.url.text().strip())
        if not match:
            self.status.setText("Link cần có dạng mangadex.org/title/… hoặc mangadex.org/chapter/…")
            return
        self.queue(*match.groups())
        self.url.clear()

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
            self.status.setText("Nhập hai link chapter MangaDex.")
            return
        self.queue("pair", source[2], "translate", {"reference": reference[2]})

    def start_continuation_job(self, kind, function, *args):
        if self.continuation_job:
            self.status.setText("Đang có một tác vụ Gemini trong Thư viện.")
            return False
        self.continuation_job = kind, self.analysis_executor.submit(function, *args)
        return True

    def preview_page(self, *, with_context=True):
        if not self.pages:
            return
        language, chapter = self.target.currentData(), self.chapter_id
        context = continuation.continuation_context(chapter, language) if with_context else []
        if self.start_continuation_job("preview", continuation.preview,
                                       chapter, self.index + 1, self.pages[self.index], language, context):
            self.status.setText(f"Gemini đang dịch thử trang {self.index + 1}…")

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

    def show_preview(self, result):
        self.last_preview = result
        dialog = QDialog(self)
        dialog.setWindowTitle(f"Dịch thử · Trang {result['page']}")
        dialog.resize(640, 540)
        layout = QVBoxLayout(dialog)
        text = TextEdit()
        text.setReadOnly(True)
        text.setPlainText("\n\n".join(
            line["source"] + "\n" + line["translation"] for line in result["lines"]
        ))
        layout.addWidget(text)
        button("Đóng", dialog.accept, layout)
        self.preview_dialog = dialog
        dialog.open()

    def poll_continuation(self):
        if not self.continuation_job:
            with database() as db:
                job = db.execute("SELECT * FROM chapter_memory_jobs WHERE state='pending' ORDER BY rowid LIMIT 1").fetchone()
            if job and self.start_continuation_job(
                "memory", continuation.publish_chapter, job["chapter"], job["target"],
                json.loads(job["paths"]), job["revision"]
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
            self.status.setText(str(error) if len(str(error)) < 250 else "Không đọc được phản hồi Gemini.")
            return
        except Exception as error:
            self.finish_memory_job("failed")
            self.status.setText(f"Tác vụ Gemini chưa hoàn thành ({type(error).__name__}).")
            return
        if kind == "preview":
            self.status.setText("Đã lưu bản dịch thử dạng văn bản.")
            self.show_preview(result)
        elif kind == "pair":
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

    def queue(self, *args):
        try:
            enqueue(*args)
        except (ValueError, OSError) as error:
            self.status.setText(str(error))
        else:
            self.status.setText("Đã thêm yêu cầu vào hàng đợi.")

    def show_inbox(self):
        with database() as db:
            jobs = db.execute("SELECT * FROM inbox ORDER BY id DESC LIMIT 25").fetchall()
        status = {"pending": "Đang chờ", "done": "Đã nhập", "failed": "Lỗi"}
        rows = [f"{status[row['state']]} · {row['kind']} · {row['item']} {row['error']}"
                for row in jobs]
        if self.job:
            rows.insert(0, f"Đang tải · {self.job['item']}")
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Hàng đợi MangaT")
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText("\n".join(rows) or "Hàng đợi trống.")
        dialog.exec()

    def poll(self):
        self.poll_continuation()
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
            else:
                self.status.setText(state.get_status_message())
                chapter, language, indices, output = self.active_translation
                self.active_translation = None
                self.cancel_button.setEnabled(False)
                self.progress.hide()
                self.refresh_versions()
                if language and indices and self.logic.config_service.get_config().translator.translator in (
                    "gemini", "gemini_hq"
                ):
                    with database() as db:
                        written = db.execute("SELECT path FROM translations WHERE chapter=? AND language=?",
                                             (chapter, language)).fetchall()
                    completed = sum(Path(r[0]).is_relative_to(output) and Path(r[0]).is_file() for r in written)
                    if completed == len(indices):
                        with database() as db:
                            db.execute("""INSERT OR IGNORE INTO chapter_memory_jobs
                                (revision,chapter,target,paths) VALUES(?,?,?,?)""",
                                (output.name, chapter, language, json.dumps(list(indices))))
                if self.reference_scan:
                    chapter, target, paths, config = self.reference_scan
                    self.reference_scan = None
                    self.submit_reference(chapter, target, paths, config)
        if self.future:
            if not self.future.done():
                return
            job = self.job
            state, error, work = "done", "", None
            try:
                work = self.future.result()
            except Exception as exc:
                state, error = "failed", str(exc)[:500]
            self.job = self.future = None
            with database() as db:
                db.execute("UPDATE inbox SET state=?,error=? WHERE id=?", (state, error, job["id"]))
            self.status.setText(error or "Đã nhập vào thư viện MangaT.")
            if work:
                self.refresh_works(work)
                if job["kind"] in ("chapter", "pair") and job["role"] == "translate":
                    self.open_chapter(job["item"])
                elif job["kind"] == "catalog" and self.reader_row and self.reader_row["work"] == work:
                    self.refresh_reader_chapters()
                    if self.catalog_jump:
                        direction, self.catalog_jump = self.catalog_jump, None
                        self.move_chapter(direction)
                else:
                    self.tabs.setCurrentIndex(0)
            elif state == "failed":
                self.catalog_jump = None
                self.refresh_works()
            return
        with database() as db:
            job = db.execute("SELECT * FROM inbox WHERE state='pending' ORDER BY id LIMIT 1").fetchone()
        if job:
            self.job = dict(job)
            self.future = self.executor.submit(self.import_job, self.job)
            self.window.switchTo(self)
            self.window.showNormal() if self.window.isMinimized() else self.window.show()
            self.window.raise_()
            self.window.activateWindow()
            self.status.setText("Đang tải từ MangaDex…")

    @staticmethod
    def import_job(job):
        client = MangaDex()
        try:
            return client.process(job)
        finally:
            client.http.close()

    def refresh_works(self, selected=None):
        selected = selected or self.work_id
        with database() as db:
            works = db.execute("SELECT * FROM works ORDER BY updated DESC, title").fetchall()
        self.works.blockSignals(True)
        self.works.clear()
        for row in works:
            item = QListWidgetItem(row["title"])
            item.setData(USER_ROLE, row["id"])
            item.setSizeHint(QSize(120, 104))
            if row["cover"]:
                item.setIcon(QIcon(row["cover"]))
            self.works.addItem(item)
            if row["id"] == selected:
                self.works.setCurrentItem(item)
        if self.works.currentRow() < 0 and self.works.count():
            self.works.setCurrentRow(0)
        self.works.blockSignals(False)
        self.open_work(self.works.currentItem())

    def open_work(self, item, *_):
        previous = self.work_id
        self.work_id = item.data(USER_ROLE) if item else None
        self.catalog_button.setEnabled(bool(item))
        self.resume_button.setEnabled(bool(item and self.settings.value(f"lastRead/{self.work_id}")))
        if item:
            with database() as db:
                work = db.execute("SELECT * FROM works WHERE id=?", (self.work_id,)).fetchone()
                languages = db.execute("SELECT DISTINCT language FROM chapters WHERE work=? ORDER BY language",
                                       (self.work_id,)).fetchall()
            self.heading.setText(work["title"])
            self.description.setText((work["description"] or "")[:320])
            self.memory_title.setText(work["title"])
            selected = self.language_filter.currentData() if previous == self.work_id else ""
            self.language_filter.blockSignals(True)
            self.language_filter.clear()
            self.language_filter.addItem("Mọi ngôn ngữ", "")
            for row in languages:
                if row[0]:
                    self.language_filter.addItem(row[0], row[0])
            self.language_filter.setCurrentIndex(max(0, self.language_filter.findData(selected)))
            self.language_filter.blockSignals(False)
        self.refresh_chapters()
        if previous != self.work_id:
            self.refresh_memory()

    def request_catalog(self):
        if self.work_id:
            self.queue("catalog", self.work_id)

    def refresh_chapters(self, *_):
        selected = self.chapters.currentItem()
        selected = selected.data(USER_ROLE) if selected else None
        self.chapters.clear()
        with database() as db:
            items = db.execute("SELECT * FROM chapters WHERE work=?", (self.work_id,)).fetchall()
        language = self.language_filter.currentData()
        for row in sorted(items, key=lambda r: (order(r["number"]), order(r["volume"])), reverse=True):
            if language and language != row["language"]:
                continue
            got_pages = bool(json.loads(row["pages"]))
            detail = " · ".join(filter(None, (
                row["language"], row["groups_text"], "Đã tải" if got_pages else None,
                "Tham khảo" if row["reference"] else None,
            )))
            name = "Chương " + (row["number"] or "—")
            item = QListWidgetItem(name + (f" — {row['title']}" if row["title"] else "") + "\n" + detail)
            item.setData(USER_ROLE, row["id"])
            self.chapters.addItem(item)
            if row["id"] == selected:
                self.chapters.setCurrentItem(item)
        if self.chapters.currentRow() < 0 and self.chapters.count():
            self.chapters.setCurrentRow(0)

    def chapter_action(self, role):
        item = self.chapters.currentItem()
        if item:
            item_id = item.data(USER_ROLE)
            if role == "reference" or not self.open_chapter(item_id):
                self.queue("chapter", item_id, role)

    def resume_work(self):
        chapter = self.settings.value(f"lastRead/{self.work_id}")
        if chapter and not self.open_chapter(chapter):
            self.queue("chapter", chapter, "translate")

    def open_chapter(self, item):
        with database() as db:
            row = db.execute("""
                SELECT chapters.*, works.title AS work_title FROM chapters
                JOIN works ON works.id=chapters.work WHERE chapters.id=?
            """, (item,)).fetchone()
        pages = json.loads(row["pages"]) if row else []
        if not pages or not all(Path(path).is_file() for path in pages):
            return False
        self.chapter_id, self.pages = item, pages
        self.reader_row = dict(row)
        with database() as db:
            has_pair = db.execute("SELECT 1 FROM edition_pairs WHERE source=? OR reference=?",
                                  (item, item)).fetchone()
        self.paired_button.setVisible(bool(has_pair))
        self.paired_manual.setVisible(bool(has_pair))
        self.settings.setValue(f"lastRead/{row['work']}", item)
        if self.work_id == row["work"]:
            self.resume_button.setEnabled(True)
        self.ocr_button.setVisible(bool(row["reference"]))
        self.text_button.setVisible(bool(row["reference"]))
        self.note_button.setVisible(bool(row["reference"]))
        self.extract_button.setVisible(bool(row["reference"]))
        self.reader_heading.setText(f"Chương {row['number'] or '—'}"
                                    + (f" · {row['title']}" if row["title"] else ""))
        self.reader_heading.setToolTip(f"{row['work_title']} · {row['language']} · {row['groups_text'] or '—'}")
        self.reader_book.setText(f"{row['work_title']}\n" +
                                 " · ".join(filter(None, (row["language"], row["groups_text"]))))
        self.page_picker.blockSignals(True)
        self.page_picker.clear()
        for index in range(len(pages)):
            self.page_picker.addItem(f"Trang {index + 1}", index)
        self.page_picker.blockSignals(False)
        self.index = max(0, min(row["resume"], len(pages) - 1))
        self.image_path = None
        self.refresh_reader_chapters()
        self.refresh_versions()
        self.tabs.setCurrentIndex(1)
        self.show_page(self.index)
        self.reader_page.setFocus()
        return True

    def refresh_reader_chapters(self):
        current = self.reader_row
        with database() as db:
            rows = db.execute(
                "SELECT id, number, title, groups_text FROM chapters WHERE work=? AND language=?",
                (current["work"], current["language"]),
            ).fetchall()
        choices = {}
        for row in sorted(rows, key=lambda r: (r["id"] == current["id"],
                                                r["groups_text"] == current["groups_text"], r["id"])):
            chapter = order(row["number"])
            if chapter >= 0:
                choices[chapter] = row
        self.chapter_options = [choices[key] for key in sorted(choices)]
        if all(row["id"] != current["id"] for row in self.chapter_options):
            self.chapter_options.append(current)
        self.chapter_picker.blockSignals(True)
        self.chapter_picker.clear()
        for row in self.chapter_options:
            self.chapter_picker.addItem(f"Chương {row['number'] or '—'}", row["id"])
        self.chapter_picker.setCurrentIndex(self.chapter_picker.findData(current["id"]))
        self.chapter_picker.blockSignals(False)

    def pick_chapter(self, _):
        item = self.chapter_picker.currentData()
        if item and item != self.chapter_id:
            if not self.open_chapter(item):
                self.chapter_picker.blockSignals(True)
                self.chapter_picker.setCurrentIndex(self.chapter_picker.findData(self.chapter_id))
                self.chapter_picker.blockSignals(False)
                self.queue("chapter", item, "translate")

    def move_chapter(self, direction):
        if not self.reader_row:
            return
        with database() as db:
            catalog_ready = db.execute("""
                SELECT 1 FROM inbox WHERE item=? AND kind IN ('title','catalog') AND state='done'
            """, (self.reader_row["work"],)).fetchone()
        index = self.chapter_picker.currentIndex() + direction
        if 0 <= index < len(self.chapter_options):
            self.chapter_picker.setCurrentIndex(index)
        elif not catalog_ready and not self.catalog_jump:
            self.catalog_jump = direction
            self.queue("catalog", self.reader_row["work"])
        elif catalog_ready:
            self.status.setText("Đã đến đầu danh sách chương." if direction < 0
                                else "Chưa có chương sau cùng ngôn ngữ nguồn.")

    def key_page(self, direction):
        self.move_page(reader_state.keyboard_step(direction, self.direction.currentData(), self.mode.currentData()))

    def move_page(self, step):
        if self.mode.currentData() == "double":
            plan = reader_state.spread_step(self.groups(), self.index, step)
        else:
            plan = reader_state.page_step(self.index, step, len(self.pages))
        if plan is None:
            return
        kind, target = plan
        if kind == "page":
            self.show_page(target)
        elif target > 0 and self.chapter_boundary.currentData() == "advance":
            self.move_chapter(target)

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
        self.translate_button.setEnabled(bool(self.pages))
        self.preview_button.setEnabled(bool(self.pages))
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
        self.reading_lightbar.setRange(0, len(self.pages))
        self.reading_lightbar.setValue(index + 1)
        with database() as db:
            db.execute("UPDATE chapters SET resume=? WHERE id=?", (index, self.chapter_id))
        self.render_page()
        if jump:
            if self.mode.currentData() in ("single", "double"):
                self.scroll.verticalScrollBar().setValue(0)
                self.scroll.horizontalScrollBar().setValue(0)
            else:
                self.strip.jump(index)

    def refresh_versions(self):
        target = self.version.currentData()
        with database() as db:
            versions = db.execute("SELECT DISTINCT language FROM translations WHERE chapter=?",
                                  (self.chapter_id,)).fetchall()
        self.version.blockSignals(True)
        self.version.clear()
        self.version.addItem("Bản nguồn", "")
        for row in versions:
            self.version.addItem(self.target.itemText(self.target.findData(row[0])) or row[0], row[0])
        self.version.setCurrentIndex(max(0, self.version.findData(target)))
        self.version.blockSignals(False)
        self.render_page()

    def render_page(self, *_):
        if not self.pages or self.index >= len(self.pages):
            return
        language = self.version.currentData()
        versions = {}
        if language:
            with database() as db:
                versions = {row["page"]: row["path"] for row in db.execute(
                    "SELECT page,path FROM translations WHERE chapter=? AND language=?",
                    (self.chapter_id, language),
                ) if Path(row["path"]).is_file()}
        self.page_count.setText(
            f"{self.index + 1} / {len(self.pages)}"
            + (" · Đang hiện bản nguồn" if language and self.index not in versions else "")
        )
        mode, fit = self.mode.currentData(), self.fit.currentData()
        if mode not in ("single", "double"):
            self.surface.setCurrentWidget(self.strip)
            paths = [versions.get(index, path) for index, path in enumerate(self.pages)]
            self.strip.configure(paths, mode, fit, self.direction.currentData() == "rtl", self.index)
            return
        self.surface.setCurrentWidget(self.scroll)
        if mode == "double":
            groups = self.groups()
            group = groups[reader_state.spread_index(groups, self.index)]
            paths = [versions.get(number, self.pages[number]) for number in group]
            rtl = self.direction.currentData() == "rtl"
            viewport = self.scroll.viewport().size()
            cache_key = tuple(paths), viewport.width(), viewport.height(), fit, rtl
            if self.image_path == cache_key:
                return
            pixmap = read_spread(paths, viewport, fit, rtl)
        else:
            path = versions.get(self.index, self.pages[self.index])
            size = fit_size(page_size(path), self.scroll.viewport().size(), fit)
            cache_key = path, size.width(), size.height()
            if self.image_path == cache_key:
                return
            pixmap = read_pixmap(path, size)
        self.image.setMinimumSize(pixmap.size() if not pixmap.isNull() else QSize(0, 0))
        if pixmap.isNull():
            self.image.setPixmap(QPixmap())
            self.image.setText("Không mở được ảnh trang này.")
        else:
            self.image.setPixmap(pixmap)
        self.image_path = cache_key

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize and watched in (self.scroll.viewport(), self.strip.viewport()):
            QTimer.singleShot(0, self.render_page)
        return super().eventFilter(watched, event)

    def translate(self):
        if not self.pages:
            return
        language, chapter = self.target.currentData(), self.chapter_id
        context = continuation.continuation_context(chapter, language)
        output = ROOT / "translations" / chapter / language / continuation.snapshot(chapter, language, context)
        mode = self.logic.config_service.get_config().translator.translator
        if mode in {"none", "original"}:
            self.status.setText("Chọn translator trong cài đặt app để dịch chương.")
            return
        ignores_context = context and mode not in {"openai", "openai_hq", "gemini", "gemini_hq"}
        if self.logic.start_library_translation(self.pages, str(output), language, context):
            self.active_translation = (chapter, language, dict(zip(self.pages, range(len(self.pages)))), output)
            self.cancel_button.setEnabled(True)
            self.progress.setValue(0)
            self.progress.show()
            self.status.setText("Đang dịch. Translator này bỏ qua ngữ cảnh MangaT." if ignores_context
                                else "Đang dịch bằng translator đã chọn trong app…")

    def ocr_reference(self):
        if not self.pages:
            return False
        output = ROOT / "reference-ocr" / self.chapter_id
        if self.logic.start_library_translation(self.pages, str(output), self.target.currentData(),
                                                [], reference=True):
            self.active_translation = (self.chapter_id, "", {}, output)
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
            self.status.setText("Rút ngữ cảnh dùng translator OpenAI hoặc Gemini đã cấu hình trong app.")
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
        if self.active_translation and self.logic.stop_task():
            self.reference_scan = None
            self.extract_button.setEnabled(self.analysis_future is None)
            self.cancel_button.setEnabled(False)
            self.status.setText("Đang dừng tác vụ…")

    def open_reference_text(self):
        from manga_translator.utils.path_manager import get_original_txt_path

        if not self.pages:
            return
        path = Path(get_original_txt_path(self.pages[self.index], create_dir=False))
        if not path.is_file():
            self.status.setText("Chưa có chữ OCR cho trang này. Hãy chạy OCR bản tham khảo trước.")
            return
        from PyQt6.QtWidgets import QDialog

        dialog = QDialog(self)
        dialog.setWindowTitle(f"Chữ từ bản tham khảo · Trang {self.index + 1}")
        dialog.resize(600, 470)
        layout = QVBoxLayout(dialog)
        text = TextEdit()
        text.setReadOnly(True)
        with path.open(encoding="utf-8", errors="replace") as file:
            text.setPlainText(file.read(100_000))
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
        self.new_memory()
        self.known_from.setText(row["number"] or "")
        self.evidence.setText(
            f"MangaDex · chương {row['number'] or '—'} · trang {self.index + 1} · "
            f"{row['language'] or '—'} · {row['groups_text'] or '—'}"[:250]
        )
        self.tabs.setCurrentIndex(2)
        self.subject.setFocus()

    def record_output(self, info):
        if not self.active_translation or info.get("skipped") or not info.get("output_path"):
            return
        chapter, language, indices, output = self.active_translation
        index = indices.get(info.get("source_path"))
        path = Path(info["output_path"]).resolve()
        if index is None or not path.is_relative_to(output.resolve()) or not path.is_file():
            return
        with database() as db:
            db.execute("INSERT OR REPLACE INTO translations VALUES (?,?,?,?)",
                       (chapter, language, index, str(path)))
        if chapter == self.chapter_id:
            self.refresh_versions()

    def refresh_memory(self):
        with database() as db:
            items = db.execute("""
                SELECT memory.*, memory_sources.quote FROM memory
                LEFT JOIN memory_sources ON memory_sources.memory_id=memory.id
                WHERE work=? ORDER BY memory.id DESC
            """, (self.work_id,)).fetchall()
        self.memories.clear()
        names = {value: key for key, value in KINDS.items()}
        for row in items:
            item = QListWidgetItem(f"{names[row['kind']]} · {row['subject']}")
            if row["quote"]:
                item.setToolTip(row["evidence"] + "\n" + row["quote"])
            item.setData(USER_ROLE, dict(row))
            self.memories.addItem(item)
        self.new_memory()

    def load_memory(self, item, *_):
        if not item:
            return
        row = item.data(USER_ROLE)
        self.memory_id = row["id"]
        self.memory_kind.setCurrentIndex(self.memory_kind.findData(row["kind"]))
        self.memory_language.setCurrentIndex(max(0, self.memory_language.findData(row["target_language"])))
        self.subject.setText(row["subject"])
        self.value.setPlainText(row["value"])
        self.known_from.setText(row["known_from"])
        self.evidence.setText(row["evidence"])

    def new_memory(self):
        self.memory_id = None
        self.memories.setCurrentRow(-1)
        self.memory_language.setCurrentIndex(max(0, self.memory_language.findData(self.target.currentData())))
        for field in (self.subject, self.value, self.known_from, self.evidence):
            field.clear()

    def save_memory(self):
        if not self.work_id:
            self.status.setText("Chọn một bộ truyện trước khi lưu ngữ cảnh.")
            return
        kind = self.memory_kind.currentData()
        subject, value = self.subject.text().strip(), self.value.toPlainText().strip()
        chapter, evidence = self.known_from.text().strip(), self.evidence.text().strip()
        if not subject or not value or not evidence:
            self.status.setText("Điền chủ đề, nội dung và dẫn chứng trước khi lưu.")
            return
        if (chapter and order(chapter) < 0) or (kind in ("short", "long") and not chapter):
            self.status.setText("Nhập số chương hợp lệ cho ngữ cảnh theo diễn biến.")
            return
        if len(value) > 1800 or any(len(text) > 250 for text in (subject, evidence)):
            self.status.setText("Nội dung tối đa 1.800 ký tự, chủ đề và dẫn chứng tối đa 250.")
            return
        fields = kind, subject, value, chapter, evidence, self.memory_language.currentData()
        with database() as db:
            if self.memory_id is None:
                db.execute("INSERT INTO memory(work,kind,subject,value,known_from,evidence,target_language) VALUES (?,?,?,?,?,?,?)",
                           (self.work_id, *fields))
            else:
                db.execute("UPDATE memory SET kind=?,subject=?,value=?,known_from=?,evidence=?,target_language=? WHERE id=? AND work=?",
                           (*fields, self.memory_id, self.work_id))
        self.refresh_memory()
        self.status.setText("Đã lưu ngữ cảnh vào bộ truyện.")
