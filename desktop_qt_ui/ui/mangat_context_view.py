"""A folder explorer for a work's notes, references, and translation history."""

import re
import unicodedata
from collections import Counter

from PyQt6.QtCore import QEasingCurve, QPropertyAnimation, QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractItemView, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QHeaderView, QLabel, QPlainTextEdit, QSizePolicy,
    QScrollArea, QSplitter, QTableWidget, QTableWidgetItem, QToolButton, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)
from qfluentwidgets import FluentIcon, PushButton, SearchLineEdit, isDarkTheme

from ui.widgets.motion_widgets import SegmentedWidget
from desktop_qt_ui.mangat_context import KIND_NAMES, MEMORY_KINDS, SECTIONS
from desktop_qt_ui.ui.mangat_folder_tile import FolderTile


ROOT_SCOPE = ("", "")
TAG_SCOPE = "@tag"
PAGE_QUERY = re.compile(r"\b(?:chuong|trang)\s+\d+(?:\.\d+)?\b")


def search_text(text):
    folded = unicodedata.normalize("NFD", text.casefold()).replace("đ", "d")
    return "".join(char for char in folded if not unicodedata.combining(char))


def matches_search(entry, words, page_terms):
    if page_terms:
        location = search_text(f"{entry.group} {entry.source}")
        if not page_terms.issubset(PAGE_QUERY.findall(location)):
            return False
    if not words:
        return True
    haystack = search_text(" ".join((
        entry.title, entry.kind, entry.source, entry.collection, entry.content, entry.citation,
    )))
    return all(word in haystack for word in words)


def plain_label(text="", name=""):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setObjectName(name)
    return label


def fade_animation(widget, *, duration=170):
    effect = QGraphicsOpacityEffect(widget, opacity=1.0)
    widget.setGraphicsEffect(effect)
    animation = QPropertyAnimation(effect, b"opacity", widget)
    animation.setDuration(duration)
    animation.setEndValue(1.0)
    animation.setEasingCurve(QEasingCurve.Type.OutCubic)
    return animation


def fade_in(animation, opacity):
    animation.stop()
    animation.setStartValue(opacity)
    animation.start()


class ContextView(QFrame):
    add_requested = pyqtSignal()
    edit_requested = pyqtSignal(int)
    edit_linked_requested = pyqtSignal(object)
    source_requested = pyqtSignal(str, int)
    retry_requested = pyqtSignal()
    library_requested = pyqtSignal()
    back_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("mangatContext")
        self.work = None
        self.work_title = ""
        self.entries = []
        self.visible_entries = []
        self.nodes = {}
        self.scope = ROOT_SCOPE
        self.mode = "folders"
        self.linked_path = None
        self.detail_key = None

        outer = QHBoxLayout(self)
        outer.setContentsMargins(1, 1, 1, 1)
        splitter = QSplitter()
        splitter.setChildrenCollapsible(False)
        outer.addWidget(splitter)

        sidebar = QFrame(objectName="contextSidebar")
        sidebar.setMinimumWidth(200)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(12, 12, 12, 12)
        side.setSpacing(9)
        header = QHBoxLayout()
        header.addWidget(plain_label("Thư viện ngữ cảnh", "contextSidebarTitle"), 1)
        self.add_button = QToolButton(text="+", objectName="contextAdd")
        self.add_button.setToolTip("Thêm mục ngữ cảnh")
        self.add_button.setAccessibleName("Thêm mục ngữ cảnh")
        self.add_button.clicked.connect(self.add_requested)
        header.addWidget(self.add_button)
        self.library_button = QToolButton(text="⋯", objectName="contextAdd")
        self.library_button.setAccessibleName("Kho ngữ cảnh liên kết")
        self.library_button.setToolTip("Kho ngữ cảnh liên kết")
        self.library_button.clicked.connect(self.library_requested)
        header.addWidget(self.library_button)
        side.addLayout(header)
        self.search = SearchLineEdit()
        self.search.setPlaceholderText("Tìm ngữ cảnh…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.render_entries)
        side.addWidget(self.search)
        self.modes = SegmentedWidget()
        self.modes.addItem("folders", "Thư mục", onClick=lambda: self.set_mode("folders"))
        self.modes.addItem("tags", "Nhãn", onClick=lambda: self.set_mode("tags"))
        self.modes.setCurrentItem(self.mode)
        side.addWidget(self.modes)
        self.tree = QTreeWidget(objectName="contextTree")
        self.tree.setColumnCount(2)
        self.tree.setHeaderHidden(True)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.tree.header().resizeSection(1, 36)
        self.tree.setIndentation(15)
        self.tree.setUniformRowHeights(True)
        self.tree.currentItemChanged.connect(self.change_scope)
        side.addWidget(self.tree, 1)
        self.retry = PushButton("Thử lại bộ nhớ chương")
        self.retry.clicked.connect(self.retry_requested)
        side.addWidget(self.retry)
        splitter.addWidget(sidebar)

        main = QFrame(objectName="contextMain")
        main.setMinimumWidth(340)
        layout = QVBoxLayout(main)
        layout.setContentsMargins(20, 14, 20, 16)
        layout.setSpacing(10)
        self.back_button = PushButton()
        self.back_button.setObjectName("contextBack")
        self.back_button.setIconSize(QSize(16, 16))
        self.back_button.setMinimumWidth(40)
        self.back_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_button.clicked.connect(self.back_requested.emit)
        self.back_to_reader = False
        self.breadcrumb = plain_label("", "contextBreadcrumb")
        self.breadcrumb.setWordWrap(True)
        self.breadcrumb.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        route = QHBoxLayout()
        self.home = QToolButton(text="‹", objectName="contextAdd")
        self.home.setAccessibleName("Về tất cả ngữ cảnh")
        self.home.setToolTip("Về tất cả ngữ cảnh")
        self.home.clicked.connect(lambda: self.select_scope(ROOT_SCOPE))
        route.addWidget(self.back_button)
        route.addWidget(self.home)
        route.addWidget(self.breadcrumb)
        route.addStretch()
        layout.addLayout(route)
        self.folder_heading = plain_label("Thư mục", "contextHeading")
        layout.addWidget(self.folder_heading)
        self.folder_scroll = QScrollArea(objectName="contextFolderScroll")
        self.folder_scroll.setWidgetResizable(True)
        self.folder_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.folder_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.folder_scroll.setFixedHeight(186)
        folder_strip = QWidget(objectName="contextFolderStrip")
        self.folder_layout = QHBoxLayout(folder_strip)
        self.folder_layout.setContentsMargins(0, 0, 0, 0)
        self.folder_layout.setSpacing(12)
        self.folder_scroll.setWidget(folder_strip)
        layout.addWidget(self.folder_scroll)
        self.folders = {}
        self.folder_motion = fade_animation(self.folder_scroll)
        listing = QHBoxLayout()
        self.list_heading = plain_label("Nội dung ngữ cảnh", "contextHeading")
        listing.addWidget(self.list_heading, 1)
        self.result_count = plain_label("", "contextMuted")
        listing.addWidget(self.result_count)
        layout.addLayout(listing)
        self.empty = plain_label("", "contextEmpty")
        self.empty.setWordWrap(True)
        layout.addWidget(self.empty)
        content = QSplitter()
        content.setChildrenCollapsible(False)
        layout.addWidget(content, 1)
        self.table = QTableWidget(0, 4, objectName="contextTable")
        self.table.setHorizontalHeaderLabels(("Chủ đề", "Loại", "Chương / trang", "Kho"))
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(35)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        headers = self.table.horizontalHeader()
        for column in (0, 2):
            headers.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        for column in (1, 3):
            headers.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.currentCellChanged.connect(self.show_entry)
        content.addWidget(self.table)
        self.table_motion = fade_animation(self.table)

        self.detail = QFrame(objectName="contextDetail")
        self.detail_motion = fade_animation(self.detail, duration=190)
        self.detail.setMinimumWidth(225)
        detail_layout = QVBoxLayout(self.detail)
        detail_layout.setContentsMargins(12, 9, 12, 10)
        detail_heading = QHBoxLayout()
        self.detail_title = plain_label("", "contextSidebarTitle")
        self.detail_title.setWordWrap(True)
        detail_heading.addWidget(self.detail_title, 1)
        close = QToolButton(text="×", objectName="contextAdd")
        close.setAccessibleName("Đóng chi tiết")
        close.clicked.connect(self.close_detail)
        detail_heading.addWidget(close, alignment=Qt.AlignmentFlag.AlignTop)
        detail_layout.addLayout(detail_heading)
        self.detail_source = plain_label("", "contextMuted")
        self.detail_source.setWordWrap(True)
        detail_layout.addWidget(self.detail_source)
        self.detail_text = QPlainTextEdit(readOnly=True, objectName="contextText")
        detail_layout.addWidget(self.detail_text, 1)
        actions = QHBoxLayout()
        self.open_source = PushButton("Mở trang nguồn")
        self.open_source.setToolTip("Mở trong trình đọc nếu đã tải, hoặc mở trên MangaDex")
        self.open_source.clicked.connect(self.open_current_source)
        actions.addWidget(self.open_source)
        self.edit = PushButton("Chỉnh sửa")
        self.edit.clicked.connect(self.edit_current)
        actions.addWidget(self.edit)
        actions.addStretch()
        detail_layout.addLayout(actions)
        self.open_pair = PushButton("Mở trang bản Anh")
        self.open_pair.clicked.connect(self.open_paired_source)
        detail_layout.addWidget(self.open_pair, alignment=Qt.AlignmentFlag.AlignLeft)
        content.addWidget(self.detail)
        content.setStretchFactor(0, 3)
        content.setStretchFactor(1, 2)
        self.detail.hide()
        splitter.addWidget(main)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([252, 900])
        self.apply_theme()

    def set_work(self, work, title, entries, *, can_retry=False, linked_path=None, link_error="",
                 back_to_reader=False, series_back="Về danh sách truyện"):
        same_work = self.work == work
        self.work = work
        self.work_title = title
        self.back_to_reader = back_to_reader
        destination = "Quay lại chương đang đọc" if back_to_reader else series_back
        self.back_button.setText((title if back_to_reader else destination).replace("&", "&&"))
        self.back_button.setAccessibleName(f"{destination} · {title}" if back_to_reader else destination)
        self.back_button.setToolTip(f"{destination} · Alt+←")
        self.entries = entries
        self.linked_path = linked_path
        self.add_button.setEnabled(bool(work))
        self.library_button.setEnabled(bool(work))
        self.search.setEnabled(bool(work))
        self.retry.setVisible(can_retry)
        self.library_button.setToolTip(link_error or "Kho ngữ cảnh liên kết")
        if not same_work:
            self.scope = ROOT_SCOPE
            self.search.clear()
            self.close_detail()
        self.rebuild_tree()

    def set_mode(self, mode):
        if mode != self.mode:
            self.mode = mode
            self.scope = ROOT_SCOPE
            self.rebuild_tree()
            self.animate_scope()

    def rebuild_tree(self):
        expanded = {key for key, node in self.nodes.items() if node.isExpanded()}
        self.tree.blockSignals(True)
        self.tree.clear()
        self.nodes = {}
        root = self.add_node(self.tree, ROOT_SCOPE, "Tất cả ngữ cảnh", len(self.entries))
        if self.mode == "tags":
            tags = Counter(entry.kind for entry in self.entries)
            names = dict.fromkeys((*KIND_NAMES.values(), *tags))
            for name in names:
                if tags[name]:
                    self.add_node(root, (TAG_SCOPE, name), name, tags[name])
        else:
            self.add_folder_nodes(root)
            if self.scope == ROOT_SCOPE and ("memory", "") not in expanded:
                expanded.add(("memory", ""))
        for key in expanded | {ROOT_SCOPE}:
            if key in self.nodes:
                self.nodes[key].setExpanded(True)
        self.scope = self.scope if self.scope in self.nodes else ROOT_SCOPE
        self.select_scope(self.scope)
        self.tree.blockSignals(False)
        self.render_folders()
        self.render_entries()

    def add_folder_nodes(self, root):
        counts = Counter(entry.section for entry in self.entries)
        groups = Counter((entry.section, entry.group) for entry in self.entries)
        for section, (name, _) in SECTIONS.items():
            branch = self.add_node(root, (section, ""), name, counts[section])
            children = [group for owner, group in groups if owner == section]
            if section == "memory":
                children = list(dict.fromkeys((*MEMORY_KINDS.values(), *children)))
            for group in children:
                self.add_node(branch, (section, group), group, groups[section, group])

    def add_node(self, parent, key, text, count):
        node = QTreeWidgetItem(parent, [text, str(count)])
        node.setData(0, Qt.ItemDataRole.UserRole, key)
        node.setIcon(0, self.node_icon(key))
        node.setTextAlignment(1, Qt.AlignmentFlag.AlignCenter)
        node.setToolTip(0, text)
        self.nodes[key] = node
        return node

    @staticmethod
    def node_icon(key):
        return (FluentIcon.TAG if key[0] == TAG_SCOPE else FluentIcon.FOLDER).icon()

    def select_scope(self, scope):
        node = self.nodes[scope]
        if node.parent():
            node.parent().setExpanded(True)
        self.tree.setCurrentItem(node)
        self.tree.scrollToItem(node)

    def change_scope(self, node, _previous):
        if node:
            self.scope = node.data(0, Qt.ItemDataRole.UserRole)
            self.render_folders()
            self.render_entries()
            self.animate_scope()

    def animate_scope(self):
        if self.folder_scroll.isVisible():
            fade_in(self.folder_motion, 0.30)
        if self.table.isVisible():
            fade_in(self.table_motion, 0.48)

    def render_folders(self):
        while self.folder_layout.count():
            item = self.folder_layout.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        self.folders = {}
        node = self.nodes[self.scope]
        self.folder_heading.setText("Nhãn" if self.mode == "tags" else "Thư mục")
        show_tiles = bool(node.childCount() and self.work)
        self.folder_heading.setVisible(show_tiles)
        self.folder_scroll.setVisible(show_tiles)
        if not show_tiles:
            return
        self.folder_scroll.horizontalScrollBar().setValue(0)
        for index in range(node.childCount()):
            child = node.child(index)
            scope = child.data(0, Qt.ItemDataRole.UserRole)
            unit = SECTIONS[scope[0]][1] if self.scope == ROOT_SCOPE and scope[0] in SECTIONS else "mục"
            title, count = child.text(0), f"{child.text(1)} {unit}"
            if self.mode == "tags":
                tile = QToolButton(text=f"{title}\n{count}", objectName="contextFolder")
                tile.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
                tile.setIconSize(QSize(38, 38))
                tile.setIcon(FluentIcon.TAG.icon())
                tile.setFixedSize(174, 147)
                tile.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                tile = FolderTile(title, count, preview_papers=scope == ("memory", ""))
            tile.clicked.connect(lambda _, target=scope: self.select_scope(target))
            self.folder_layout.addWidget(tile, alignment=Qt.AlignmentFlag.AlignVCenter)
            self.folders[scope] = tile
        self.folder_layout.addStretch()

    def render_entries(self):
        previous = self.current_entry()
        section, group = self.scope
        raw_query = search_text(" ".join(self.search.text().split()))
        page_terms = set(PAGE_QUERY.findall(raw_query))
        query = PAGE_QUERY.sub(" ", raw_query).split()
        self.visible_entries = [
            entry for entry in self.entries
            if (entry.kind == group if section == TAG_SCOPE else
                (not section or entry.section == section) and (not group or entry.group == group))
            and matches_search(entry, query, page_terms)
        ]
        title = self.work_title or "Chọn một bộ truyện trong tab Truyện"
        self.breadcrumb.setText("  /  ".join(filter(None, (
            title if not self.back_to_reader else "",
            "Nhãn" if section == TAG_SCOPE else SECTIONS[section][0] if section else "", group,
        ))))
        self.breadcrumb.setVisible(bool(self.breadcrumb.text()))
        self.home.setVisible(self.scope != ROOT_SCOPE)
        self.result_count.setText(f"{len(self.visible_entries)} mục" if self.work else "")
        self.table.blockSignals(True)
        self.table.clearContents()
        self.table.setRowCount(len(self.visible_entries))
        selected_row = -1
        for row, entry in enumerate(self.visible_entries):
            for column, value in enumerate((entry.title, entry.kind, entry.source, entry.collection)):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                self.table.setItem(row, column, item)
            if previous and entry.key == previous.key:
                selected_row = row
        self.table.setCurrentCell(selected_row, 0 if selected_row >= 0 else -1)
        self.table.blockSignals(False)
        self.show_entry(selected_row)
        self.table.setVisible(bool(self.visible_entries))
        self.empty.setVisible(not self.visible_entries)
        if not self.work:
            self.empty.setText("Hãy chọn một bộ truyện để xem ngữ cảnh.")
        elif raw_query:
            self.empty.setText("Không tìm thấy mục phù hợp trong thư mục này.")
        else:
            self.empty.setText("Thư mục này chưa có mục ngữ cảnh.")

    def current_entry(self):
        row = self.table.currentRow()
        return self.visible_entries[row] if 0 <= row < len(self.visible_entries) else None

    def reveal_memory(self, memory_id):
        if not any(entry.memory_id == memory_id for entry in self.visible_entries):
            self.search.clear()
            scope = ("memory", "")
            self.select_scope(scope if scope in self.nodes else ROOT_SCOPE)
        for row, entry in enumerate(self.visible_entries):
            if entry.memory_id == memory_id:
                self.table.setCurrentCell(row, 0)
                self.table.scrollToItem(self.table.item(row, 0))
                break

    def show_entry(self, row, *_):
        entry = self.visible_entries[row] if 0 <= row < len(self.visible_entries) else None
        if not entry:
            self.detail_key = None
            self.detail.hide()
            return
        self.detail_title.setText(entry.title)
        collection = "Kho liên kết · Chỉ đọc" if entry.key[0] == "linked" else entry.collection
        self.detail_source.setText(" · ".join(filter(None, (entry.kind, entry.source, collection))))
        self.detail_text.setPlainText(entry.content + (f"\n\nDẫn chứng\n{entry.citation}" if entry.citation else ""))
        self.open_source.setVisible(bool(entry.release and entry.page))
        self.open_pair.setVisible(bool(entry.paired_release and entry.paired_page))
        self.edit.setText("Tạo bản sửa" if entry.linked_note else "Chỉnh sửa")
        self.edit.setVisible(entry.memory_id is not None or entry.linked_note is not None)
        self.detail.show()
        if entry.key != self.detail_key:
            self.detail_key = entry.key
            fade_in(self.detail_motion, 0.25)

    def close_detail(self):
        self.table.setCurrentCell(-1, -1)
        self.detail.hide()

    def edit_current(self):
        entry = self.current_entry()
        if entry and entry.linked_note:
            self.edit_linked_requested.emit(entry)
        elif entry and entry.memory_id is not None:
            self.edit_requested.emit(entry.memory_id)

    def open_current_source(self):
        entry = self.current_entry()
        if entry and entry.release and entry.page:
            self.source_requested.emit(entry.release, entry.page)

    def open_paired_source(self):
        entry = self.current_entry()
        if entry and entry.paired_release and entry.paired_page:
            self.source_requested.emit(entry.paired_release, entry.paired_page)

    def apply_theme(self):
        self.back_button.setIcon(FluentIcon.LEFT_ARROW.icon())
        dark = isDarkTheme()
        surface, canvas = ("#24272b", "#202226") if dark else ("#ffffff", "#f7f8f9")
        ink, muted = ("#f0f2f4", "#bcc1c7") if dark else ("#22262c", "#616871")
        border, hover = ("#3b3e44", "#31353b") if dark else ("#e0e3e8", "#eceff3")
        selected, accent = ("#2f4258", "#8cbcff") if dark else ("#e6edf7", "#295d99")
        for tile in self.folders.values():
            if self.mode == "tags":
                tile.setIcon(FluentIcon.TAG.icon())
            tile.update()
        for key, node in self.nodes.items():
            node.setIcon(0, self.node_icon(key))
        self.setStyleSheet(f"""
            #mangatContext {{ background: {surface}; border: 1px solid {border}; border-radius: 7px; }}
            #contextSidebar, #contextDetail {{ background: {surface}; }}
            #contextMain {{ background: {canvas}; }}
            QSplitter::handle {{ background: {border}; width: 1px; }}
            QLabel {{ color: {ink}; }}
            #contextHeading {{ font-size: 18px; font-weight: 600; }}
            #contextSidebarTitle {{ font-size: 14px; font-weight: 600; }}
            #contextMuted, #contextBreadcrumb, #contextEmpty {{ color: {muted}; }}
            #contextBreadcrumb {{ padding: 8px 0; border-bottom: 1px solid {border}; font-size: 13px; }}
            #contextBack {{ color: {ink}; background: transparent; border: 1px solid transparent;
                                  border-radius: 4px; padding: 6px 8px 6px 32px; font-size: 13px; }}
            #contextBack:hover {{ background: {hover}; }}
            #contextBack:focus {{ border-color: {accent}; }}
            #contextEmpty {{ padding: 12px; background: {surface}; border: 1px solid {border}; border-radius: 5px; }}
            #contextAdd {{ color: {ink}; border: 0; border-radius: 4px; min-width: 27px; min-height: 27px; font-size: 18px; }}
            #contextAdd:hover {{ background: {hover}; }}
            #contextTree {{ color: {ink}; background: {surface}; border: 0; outline: 0; font-size: 13px; }}
            #contextTree::item {{ min-height: 27px; border-radius: 4px; }}
            #contextTree::item:hover {{ background: {hover}; }}
            #contextTree::item:selected {{ color: {ink}; background: {selected}; }}
            #contextFolderScroll, #contextFolderStrip {{ background: {canvas}; border: none; }}
            #contextFolder {{ color: {ink}; background: {surface}; border: 1px solid {border};
                             border-radius: 9px; padding: 7px; font-size: 13px; }}
            #contextFolder:hover {{ background: {hover}; border-color: {accent}; }}
            #contextFolder:focus {{ border-color: {accent}; }}
            #contextTable, #contextText {{ color: {ink}; background: {surface}; alternate-background-color: {canvas};
                                        border: 1px solid {border}; border-radius: 5px; outline: 0; font-size: 13px; }}
            #contextTable {{ selection-background-color: {selected}; selection-color: {ink}; }}
            #contextTable::item {{ padding: 3px 7px; }}
            QHeaderView::section {{ color: {muted}; background: {canvas}; padding: 7px;
                                     border: none; border-bottom: 1px solid {border}; }}
        """)
