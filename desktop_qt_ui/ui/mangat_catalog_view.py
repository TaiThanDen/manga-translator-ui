"""Search, filters and responsive cards for the MangaT library."""

from dataclasses import replace
from html import escape
from math import ceil

from PyQt6.QtCore import QAbstractAnimation, QPoint, Qt, QVariantAnimation, pyqtSignal
from PyQt6.QtGui import QColor, QImageReader, QPainter, QPainterPath, QPixmap, QTextLayout
from PyQt6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QSizePolicy,
    QVBoxLayout, QWidget,
)
from qfluentwidgets import FluentIcon, IconWidget, RoundMenu, Action, isDarkTheme
from ui.widgets.wheel_filter import TopLevelComboBox as ComboBox

from desktop_qt_ui.mangat_catalog import CatalogQuery, search_text
from desktop_qt_ui.ui.mangat_i18n import language_name, tr
from desktop_qt_ui.ui.mangat_import_mosaic import ImportMosaic, REVEAL_MS
from desktop_qt_ui.ui.mangat_reader_controls import (
    DARK_CARD_BACKGROUND, DARK_READER_BACKGROUND, DARK_READER_BORDER, DARK_READER_INK,
    DARK_READER_MUTED, ReaderIcon,
)
from ui.theme import get_current_theme, resolve_theme_color
from ui.widgets.motion_curves import motion_enabled, spring_curve
from .mangat_surface_motion import SpringSearch


PAGE_SIZE = 16
TWO_COLUMNS_WIDTH = 920
CARD_HEIGHT = 194
STATUS_COLORS = {
    "ongoing": ("#197b42", "#73d39a"),
    "completed": ("#225f9d", "#8ebefb"),
    "hiatus": ("#855e14", "#e6ba69"),
    "cancelled": ("#a03753", "#ef9bae"),
}


def words(key, **values):
    return tr(f"catalog.{key}", **values)


def tag_name(name):
    translated = words(f"tag.{name.casefold()}")
    return name if translated.startswith("catalog.tag.") else translated


def plain_label(text="", name=""):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setObjectName(name)
    return label


class CardText(QLabel):
    """Keep long imported text within the card without widening the grid."""

    def __init__(self, text, name, lines=1):
        super().__init__()
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setObjectName(name)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.source_text = " ".join(text.split())
        self.lines = lines
        self.setToolTip(f"<qt>{escape(self.source_text)}</qt>")
        self.setAccessibleName(self.source_text)

    def resizeEvent(self, event):
        self.update_text()
        super().resizeEvent(event)

    def update_text(self):
        metrics = self.fontMetrics()
        if self.lines == 1:
            self.setText(metrics.elidedText(self.source_text, Qt.TextElideMode.ElideRight, self.width()))
            return
        layout = QTextLayout(self.source_text, self.font())
        # QTextLayout's offsets count UTF-16 code units.
        encoded = self.source_text.encode("utf-16-le")
        layout.beginLayout()
        lines = []
        for index in range(self.lines):
            line = layout.createLine()
            if not line.isValid():
                break
            start = line.textStart() * 2
            if index == self.lines - 1:
                lines.append(metrics.elidedText(encoded[start:].decode("utf-16-le"), Qt.TextElideMode.ElideRight,
                                                self.width()))
                break
            line.setLineWidth(self.width())
            lines.append(encoded[start:start + line.textLength() * 2].decode("utf-16-le").rstrip())
        layout.endLayout()
        self.setText("\n".join(lines))


class CatalogCover(QFrame):
    def __init__(self, path):
        super().__init__()
        self.setObjectName("catalogCover")
        self.setFixedSize(122, 174)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.art = QPixmap()
        if path:
            reader = QImageReader(path)
            reader.setAutoTransform(True)
            size = reader.size()
            if size.isValid() and max(size.width(), size.height()) > 500:
                reader.setScaledSize(size.scaled(500, 500, Qt.AspectRatioMode.KeepAspectRatio))
            self.art = QPixmap.fromImage(reader.read())
        if self.art.isNull():
            fallback = QVBoxLayout(self)
            fallback.setContentsMargins(4, 4, 4, 4)
            icon = IconWidget(ReaderIcon.BOOK, self)
            icon.setFixedSize(26, 26)
            icon.setAccessibleName(words("cover_missing"))
            fallback.addStretch()
            fallback.addWidget(icon, alignment=Qt.AlignmentFlag.AlignHCenter)
            fallback.addStretch()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.art.isNull():
            return
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        path = QPainterPath()
        path.addRoundedRect(0, 0, self.width(), self.height(), 6, 6)
        painter.setClipPath(path)
        art = self.art.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                              Qt.TransformationMode.SmoothTransformation)
        painter.drawPixmap((self.width() - art.width()) // 2, (self.height() - art.height()) // 2, art)


class CatalogCard(QPushButton):
    def __init__(self, work, target, open_work, select_tag):
        super().__init__()
        self.work_id = work.id
        self.setObjectName("catalogCard")
        self.setAccessibleName(work.title)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(CARD_HEIGHT)
        self.clicked.connect(lambda: open_work(work.id))
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 10, 10, 10)
        row.setSpacing(13)
        self.cover = CatalogCover(work.cover)
        row.addWidget(self.cover)
        body = QVBoxLayout()
        body.setSpacing(4)
        row.addLayout(body, 1)

        editions = ", ".join(sorted((language_name(code) for code in work.editions if code), key=search_text))
        self.texts = [CardText(work.title, "cardTitle", lines=2)]
        if editions:
            self.texts.append(CardText(words("edition_label", name=editions), "cardMeta"))
        for line in self.texts:
            self.add_text(body, line)

        stats = QHBoxLayout()
        stats.setSpacing(6)
        total = work.chapter_total
        icon = IconWidget(ReaderIcon.PAGE)
        icon.setFixedSize(14, 14)
        icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        stats.addWidget(icon)
        has_total = bool(total) and total >= work.translated
        count = CardText(words("translated_total" if has_total else "translated",
                               count=work.translated, total=total), "cardMeta")
        summary = words("translated_hint" if has_total else "translated_unknown_hint",
                        language=language_name(target))
        count.setToolTip(summary)
        count.setAccessibleDescription(summary)
        self.texts.append(count)
        stats.addWidget(count, 1)
        if work.status in STATUS_COLORS:
            status = plain_label(f"●  {words(f'status.{work.status}')}", "cardStatus")
            status.setProperty("status", work.status)
            status.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            stats.addWidget(status)
        body.addLayout(stats)

        if work.tags:
            tags = QHBoxLayout()
            tags.setSpacing(5)
            shown = list(work.tags)[:2]
            for key in shown:
                name = tag_name(work.tags[key])
                chip = QPushButton(name)
                chip.setObjectName("catalogChip")
                chip.setToolTip(f"<qt>{escape(words('filter_tag', name=name))}</qt>")
                chip.setCursor(Qt.CursorShape.PointingHandCursor)
                chip.setMaximumWidth(106)
                chip.clicked.connect(lambda _, tag=key: select_tag(tag))
                tags.addWidget(chip)
            extra = {key: tag_name(name) for key, name in work.tags.items() if key not in shown}
            if extra:
                more = QPushButton(f"+{len(extra)}")
                more.setObjectName("catalogChip")
                more.setAccessibleName(words("more_tags"))
                more.setCursor(Qt.CursorShape.PointingHandCursor)
                more.clicked.connect(lambda: self.show_tags(more, extra, select_tag))
                tags.addWidget(more)
            tags.addStretch()
            body.addLayout(tags)

        if work.description.strip():
            description = CardText(work.description, "cardSynopsis", lines=4)
            self.texts.append(description)
            self.add_text(body, description)
        body.addStretch()

    @staticmethod
    def add_text(layout, text, stretch=0):
        text.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(text, stretch)

    @staticmethod
    def show_tags(button, tags, select_tag):
        menu = RoundMenu(parent=button)
        for key, name in tags.items():
            action = Action(name, parent=menu)
            action.triggered.connect(lambda _, tag=key: select_tag(tag))
            menu.addAction(action)
        menu.exec(button.mapToGlobal(QPoint(0, button.height())))

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
        else:
            super().keyPressEvent(event)


class CatalogView(QFrame):
    work_opened = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("catalogView")
        self.works = []
        self.target = ""
        self.query = CatalogQuery()
        self.cards = []
        self.page = 0
        self.columns = 0
        self.import_state = None
        self.import_slot = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 13, 16, 14)
        layout.setSpacing(10)
        layout.addWidget(plain_label(words("heading"), "catalogHeading"))

        bar = QHBoxLayout()
        bar.setSpacing(7)
        self.search = SpringSearch()
        self.search.setObjectName("catalogSearch")
        self.search.setAccessibleName(words("placeholder"))
        self.search.setPlaceholderText(words("placeholder"))
        self.search.setClearButtonEnabled(True)
        self.search_icon = self.search.addAction(FluentIcon.SEARCH.icon(), QLineEdit.ActionPosition.LeadingPosition)
        self.search.returnPressed.connect(self.apply)
        bar.addWidget(self.search, 1)
        self.toggle = self.make_button(words("show_filters"), "catalogControl", bar)
        self.toggle.setCheckable(True)
        self.toggle.toggled.connect(self.set_filters_visible)
        self.submit = self.make_button(words("search"), "catalogPrimary", bar)
        self.submit.clicked.connect(self.apply)
        layout.addLayout(bar)

        self.panel = QFrame()
        self.panel.setObjectName("catalogFilters")
        panel = QVBoxLayout(self.panel)
        panel.setContentsMargins(12, 10, 12, 10)
        panel.setSpacing(8)
        self.filter_grid = QGridLayout()
        self.filter_grid.setHorizontalSpacing(12)
        self.filter_grid.setVerticalSpacing(7)
        panel.addLayout(self.filter_grid)
        self.filters = {}
        self.fields = {}
        for key in ("sort", "tag", "status", "original", "edition", "availability"):
            self.add_filter(key)
        actions = QHBoxLayout()
        actions.addStretch()
        self.active_tag = QPushButton()
        self.active_tag.setObjectName("catalogChip")
        self.active_tag.hide()
        self.active_tag.clicked.connect(lambda: self.select_tag(""))
        self.tag_motion = QVariantAnimation(self)
        self.tag_motion.setDuration(300)
        self.tag_motion.setEasingCurve(spring_curve(340, 26, 300))
        self.tag_motion.valueChanged.connect(lambda value: self.active_tag.setMaximumWidth(max(0, value)))
        self.tag_motion.finished.connect(lambda: self.active_tag.setVisible(bool(self.query.tag)))
        actions.insertWidget(0, self.active_tag)
        self.reset = self.make_button(words("reset"), "catalogControl", actions)
        self.reset.clicked.connect(self.reset_filters)
        self.make_button(words("apply"), "catalogPrimary", actions).clicked.connect(self.apply)
        panel.addLayout(actions)
        layout.addWidget(self.panel)
        self.set_filters_visible(False)

        self.result = plain_label(name="catalogResult")
        layout.addWidget(self.result)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("catalogScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        canvas = QWidget()
        canvas.setObjectName("catalogCanvas")
        contents = QVBoxLayout(canvas)
        contents.setContentsMargins(0, 0, 3, 0)
        contents.setSpacing(12)
        self.grid = QGridLayout()
        self.grid.setSpacing(8)
        self.import_placeholder = QFrame(canvas)
        self.import_placeholder.setObjectName("catalogImportPlaceholder")
        self.import_placeholder.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.import_placeholder.setFixedHeight(CARD_HEIGHT)
        self.import_placeholder.setAccessibleName(words("importing"))
        self.import_placeholder.hide()
        self.import_mosaic = ImportMosaic(self.import_placeholder)
        contents.addLayout(self.grid)
        self.empty = plain_label(name="catalogEmpty")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setMinimumHeight(105)
        contents.addWidget(self.empty)

        paging = QHBoxLayout()
        paging.addStretch()
        self.previous = self.make_button(words("previous"), "catalogControl", paging)
        self.previous.clicked.connect(lambda: self.turn_page(-1))
        self.page_label = plain_label(name="catalogResult")
        paging.addWidget(self.page_label)
        self.next = self.make_button(words("next"), "catalogControl", paging)
        self.next.clicked.connect(lambda: self.turn_page(1))
        paging.addStretch()
        self.paging = QWidget()
        self.paging.setLayout(paging)
        contents.addWidget(self.paging)
        contents.addStretch()
        self.scroll.setWidget(canvas)
        layout.addWidget(self.scroll, 1)

    @staticmethod
    def make_button(text, name, layout):
        button = QPushButton(text)
        button.setObjectName(name)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(button)
        return button

    def add_filter(self, key):
        field = QWidget()
        layout = QVBoxLayout(field)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        caption = plain_label(words(key), "catalogFilterLabel")
        combo = ComboBox()
        combo.setObjectName("catalogCombo")
        combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        combo.setAccessibleName(caption.text())
        caption.setBuddy(combo)
        layout.addWidget(caption)
        layout.addWidget(combo)
        self.filters[key] = combo
        self.fields[key] = field

    def focus_search(self):
        self.search.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.search.selectAll()

    def set_filters_visible(self, visible):
        self.panel.setVisible(visible)
        self.toggle.setText(words("hide_filters" if visible else "show_filters"))

    def fill_filter(self, key, options):
        combo = self.filters[key]
        previous = combo.currentData()
        combo.clear()
        for value, name in options:
            combo.addItem(name, userData=value)
        combo.setCurrentIndex(max(0, combo.findData(previous)))
        self.fields[key].setVisible(len(options) > 1)
        if combo.findData(getattr(self.query, key)) < 0:
            self.query = replace(self.query, **{key: ""})

    def set_works(self, works, target):
        self.works = works
        self.target = target
        tags = {key: tag_name(name) for work in works for key, name in work.tags.items()}
        self.fill_filter("tag", [("", words("all_tags")), *sorted(tags.items(), key=lambda tag: search_text(tag[1]))])
        self.fill_filter("sort", [(value, words(f"sort.{value or 'recent'}")) for value in ("", "title", "downloaded")])
        for key, codes in (("original", {work.original for work in works}),
                           ("edition", {code for work in works for code in work.editions})):
            options = sorted(((code, language_name(code)) for code in codes if code),
                             key=lambda item: search_text(item[1]))
            self.fill_filter(key, [("", words("all_languages")), *options])
        present = {work.status for work in works}
        statuses = [(value, words(f"status.{value}")) for value in STATUS_COLORS if value in present]
        self.fill_filter("status", [("", words("any_status")), *statuses])
        self.fill_filter("availability", [(value, words(f"availability.{value or 'all'}"))
                                          for value in ("", "downloaded", "catalogued")])
        self.update_tag_chip()
        self.render_results()

    def apply(self):
        previous_tag = self.query.tag
        self.query = CatalogQuery(self.search.text(),
                                  **{key: combo.currentData() or "" for key, combo in self.filters.items()})
        self.page = 0
        self.update_tag_chip(previous_tag != self.query.tag)
        self.render_results(reset_scroll=True)

    def update_tag_chip(self, animate=False):
        if not animate and self.tag_motion.state() == QAbstractAnimation.State.Running and self.query.tag:
            return
        previously_visible = not self.active_tag.isHidden()
        self.tag_motion.stop()
        if self.query.tag:
            combo = self.filters["tag"]
            index = combo.findData(self.query.tag)
            name = combo.itemText(index) if index >= 0 else self.query.tag
            self.active_tag.setText(f"{name}  ×")
            self.active_tag.setAccessibleName(f"{name} · {words('reset')}")
            self.active_tag.show()
        if animate and self.isVisible() and motion_enabled(self) and (self.query.tag or previously_visible):
            self.tag_motion.setStartValue(self.active_tag.width() if previously_visible else 0)
            self.tag_motion.setEndValue(self.active_tag.sizeHint().width() if self.query.tag else 0)
            self.tag_motion.start()
        else:
            self.active_tag.setMaximumWidth(16777215)
            self.active_tag.setVisible(bool(self.query.tag))

    def reset_filters(self):
        self.search.clear()
        for combo in self.filters.values():
            combo.setCurrentIndex(0)
        self.apply()

    def select_tag(self, tag):
        self.filters["tag"].setCurrentIndex(self.filters["tag"].findData(tag))
        self.toggle.setChecked(True)
        self.apply()
        self.filters["tag"].setFocus()

    def turn_page(self, direction):
        self.page += direction
        self.render_results(reset_scroll=True)

    def show_import(self, work_id, completed=None, total=None):
        self.import_state = (work_id, completed, total)
        self.sync_import_overlay()

    def finish_import(self, work_id):
        was_visible = (self.import_state is not None and self.isVisible()
                       and not self.import_mosaic.isHidden())
        self.import_state = None
        self.sync_import_overlay()
        card = next((card for card in self.cards if card.work_id == work_id), None)
        if not was_visible or card is None:
            return 0
        self.import_mosaic.move_to(card)
        self.import_mosaic.start("")
        self.import_mosaic.reveal()
        return REVEAL_MS

    def sync_import_overlay(self):
        work_id, completed, total = self.import_state or (None, None, None)
        target = next((card for card in self.cards if card.work_id == work_id), None)
        slot = (self.import_state is not None and target is None and self.page == 0
                and self.query == CatalogQuery() and not any(work.id == work_id for work in self.works))
        if slot != self.import_slot:
            self.import_slot = slot
            self.import_placeholder.setVisible(slot)
            self.reflow(force=True)
        if self.import_state is None or (target is None and not slot):
            self.import_mosaic.hide()
        else:
            parent = self.import_placeholder if slot else target
            if self.import_mosaic.parentWidget() is not parent:
                self.import_mosaic.move_to(parent)
            self.import_mosaic.start(words("importing_pages", completed=completed, total=total)
                                     if total else words("importing"))
        self.empty.setVisible(not self.cards and not slot)

    def render_results(self, *, reset_scroll=False):
        results = self.query.results(self.works)
        total_pages = max(1, ceil(len(results) / PAGE_SIZE))
        self.page = max(0, min(self.page, total_pages - 1))
        self.result.setText(words("results", count=len(results)))
        self.empty.setText(words("no_results" if self.works else "empty"))
        self.paging.setVisible(total_pages > 1)
        self.previous.setEnabled(self.page > 0)
        self.next.setEnabled(self.page + 1 < total_pages)
        self.page_label.setText(words("page", current=self.page + 1, total=total_pages))
        if self.import_mosaic.parentWidget() is not self.import_placeholder:
            self.import_mosaic.move_to(self.import_placeholder)
        for card in self.cards:
            self.grid.removeWidget(card)
            card.hide()
            card.deleteLater()
        start = self.page * PAGE_SIZE
        self.cards = [CatalogCard(work, self.target, self.work_opened.emit, self.select_tag)
                      for work in results[start:start + PAGE_SIZE]]
        self.reflow(force=True)
        self.sync_import_overlay()
        if reset_scroll:
            self.scroll.verticalScrollBar().setValue(0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.reflow()

    def reflow(self, *, force=False):
        columns = 2 if self.width() >= TWO_COLUMNS_WIDTH else 1
        if not force and columns == self.columns:
            return
        self.columns = columns
        self.grid.setColumnStretch(0, 1)
        self.grid.setColumnStretch(1, columns - 1)
        self.grid.removeWidget(self.import_placeholder)
        entries = [self.import_placeholder, *self.cards] if self.import_slot else self.cards
        for index, card in enumerate(entries):
            self.grid.removeWidget(card)
            self.grid.addWidget(card, index // columns, index % columns)
        displayed = []
        for field in self.fields.values():
            self.filter_grid.removeWidget(field)
            if not field.isHidden():
                displayed.append(field)
        field_columns = 3 if columns == 2 and len(displayed) > 4 else 2
        for index, field in enumerate(displayed):
            self.filter_grid.addWidget(field, index // field_columns, index % field_columns)
        for column in range(3):
            self.filter_grid.setColumnStretch(column, int(column < field_columns))

    def apply_theme(self, *_):
        theme = get_current_theme()
        dark = isDarkTheme()
        accent = QColor(resolve_theme_color(theme))
        back, surface, ink, muted, border = (
            (DARK_READER_BACKGROUND, DARK_CARD_BACKGROUND, DARK_READER_INK, DARK_READER_MUTED, DARK_READER_BORDER) if dark
            else ("#f3f6fa", "#ffffff", "#202d40", "#526177", "#dbe3ed")
        )

        def mix(base, target, amount):
            return QColor.fromRgbF(*(x * (1 - amount) + y * amount for x, y in zip(
                QColor(base).getRgbF()[:3], QColor(target).getRgbF()[:3],
            ))).name()

        def tint(amount):
            return mix(surface, accent, amount)

        primary = accent.name() if dark else mix("#17365d", accent, 0.34)
        primary_ink = "#141a20" if dark else "#ffffff"
        focus = accent.name() if dark else primary
        self.search_icon.setIcon(FluentIcon.SEARCH.icon(color=QColor(muted)))
        self.import_mosaic.set_colors(surface, muted, accent)
        self.setStyleSheet(f"""
            QFrame#catalogView, QScrollArea#catalogScroll, QWidget#catalogCanvas {{
                background: {back}; border: 0; border-radius: 9px;
            }}
            QLabel {{ color: {ink}; background: transparent; }}
            QLabel#catalogHeading {{ font-size: 25px; font-weight: 700; }}
            QLabel#catalogResult, QLabel#catalogFilterLabel {{ color: {muted}; font-size: 12px; font-weight: 600; }}
            QLabel#catalogKey {{
                color: {muted}; background: {surface}; border: 1px solid {border};
                border-radius: 5px; padding: 3px 5px; font-size: 11px;
            }}
            QLineEdit#catalogSearch, QPushButton#catalogControl, QPushButton#catalogPrimary, QPushButton#catalogCombo {{
                color: {ink}; background: {surface}; border: 1px solid {border};
                border-radius: 6px; min-height: 20px; padding: 6px 10px; font-size: 13px;
            }}
            QPushButton#catalogCombo {{ text-align: left; padding-right: 27px; }}
            QLineEdit#catalogSearch {{ selection-background-color: {primary}; selection-color: {primary_ink}; }}
            QPushButton#catalogPrimary {{
                color: {primary_ink}; background: {primary}; border-color: {primary}; font-weight: 600;
            }}
            QPushButton#catalogPrimary:hover {{ background: {mix(primary, '#ffffff', 0.13)}; }}
            QPushButton#catalogPrimary:pressed {{ background: {mix(primary, '#000000', 0.16)}; }}
            QPushButton#catalogControl:hover, QPushButton#catalogControl:checked, QPushButton#catalogCombo:hover {{
                background: {tint(0.12)}; border-color: {tint(0.58)};
            }}
            QPushButton#catalogControl:disabled {{ color: {muted}; background: {back}; }}
            QFrame#catalogFilters {{ background: {tint(0.035)}; border: 1px solid {border}; border-radius: 7px; }}
            QPushButton#catalogCard, QFrame#catalogImportPlaceholder {{
                background: {surface}; border: 1px solid {border}; border-radius: 8px;
            }}
            QLabel#catalogImportNotice {{
                color: {ink}; background: {tint(0.12)}; border-radius: 5px;
                font-size: 12px; padding: 4px 7px;
            }}
            QPushButton#catalogCard:hover {{ background: {tint(0.075)}; border-color: {tint(0.63)}; }}
            QPushButton#catalogCard:pressed {{ background: {tint(0.16)}; }}
            QPushButton#catalogCard:focus, QPushButton#catalogControl:focus, QPushButton#catalogCombo:focus,
            QLineEdit#catalogSearch:focus {{ border-color: {focus}; }}
            QPushButton#catalogPrimary:focus {{ border-color: {ink}; }}
            QLabel#cardTitle {{ font-size: 16px; font-weight: 700; }}
            QLabel#cardMeta {{ color: {muted}; font-size: 12px; }}
            QLabel#cardSynopsis {{ font-size: 13px; }}
            QLabel#cardStatus, QPushButton#catalogChip {{
                background: {tint(0.11)}; border-radius: 4px; padding: 2px 5px;
                font-size: 11px; font-weight: 600;
            }}
            QPushButton#catalogChip {{ color: {ink}; border: 1px solid transparent; }}
            QPushButton#catalogChip:hover {{ background: {tint(0.24)}; }}
            QPushButton#catalogChip:focus {{ border-color: {focus}; }}
            QFrame#catalogCover {{ background: {tint(0.105)}; border-radius: 6px; }}
            QLabel#catalogEmpty {{ color: {muted}; }}
            QScrollBar:vertical {{ background: {back}; border: 0; width: 10px; margin: 2px 0; }}
            QScrollBar::handle:vertical {{ background: {border}; border-radius: 4px; min-height: 29px; margin: 0 1px; }}
            QScrollBar::handle:vertical:hover {{ background: {muted}; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
        """ + "".join(
            f'QLabel#cardStatus[status="{key}"] {{ color: {colors[int(dark)]}; }}'
            for key, colors in STATUS_COLORS.items()
        ))
        for card in self.cards:
            for line in card.texts:
                line.update_text()
