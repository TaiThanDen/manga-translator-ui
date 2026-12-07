"""Read-only gallery for the Reader's built-in and remembered lettering styles."""

from collections import defaultdict
from contextlib import closing
import sqlite3

from PyQt6.QtCore import QSignalBlocker, Qt
from PyQt6.QtGui import QBrush, QColor, QPainter
from PyQt6.QtWidgets import (
    QBoxLayout, QButtonGroup, QGridLayout, QHBoxLayout, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)
from qfluentwidgets import (
    CaptionLabel, ComboBox, ScrollArea, SimpleCardWidget, StrongBodyLabel, SubtitleLabel,
)
from qfluentwidgets.common.style_sheet import CustomStyleSheet, addStyleSheet

from desktop_qt_ui import mangat_store
from manga_translator.reader_text import READER_LETTERING_STYLES
from ui.secondary_pages.rich_text_rules_editor import _paint_style_sample


STYLE_LABELS = {
    "white_outline": "Dark gray, white outline",
    "soft_outline": "Gray, thin white outline",
    "strong_outline": "Charcoal, thick white outline",
    "gray_plain": "Gray, no outline",
    "black_plain": "Black, no outline",
    "white_ink": "White, dark outline",
    "black_white_outline": "Black, white outline",
    "white_plain": "White, no outline",
    "source_color": "Keep source text color",
    "black_bold": "Bold black, no outline",
    "black_bold_italic": "Bold italic black, no outline",
    "black_italic": "Italic black, no outline",
}

SOURCE_LABELS = {
    "outlined_gray": "Gray text with white outline",
    "plain_gray": "Plain gray text",
    "outlined_black": "Black text with white outline",
    "plain_black": "Regular black text on light paper",
    "plain_white": "Plain white text",
    "colored_ink": "Colored text",
    "bold": "Bold text",
    "bold_italic": "Bold italic text",
    "plain_italic": "Italic text",
}


def _remembered_styles():
    path = mangat_store.library_root() / mangat_store.DB_NAME
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.2)) as db:
        table = db.execute("SELECT 1 FROM sqlite_master WHERE name='reader_lettering_samples'").fetchone()
        if not table:
            return []
        series = db.execute("""
            SELECT works.id, works.title, samples.language, samples.appearance, samples.style
            FROM reader_lettering_samples AS samples
            JOIN works ON works.id = samples.work
            ORDER BY works.title COLLATE NOCASE, works.id, samples.language, samples.appearance
        """).fetchall()

        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='reader_global_lettering_samples'"
        ).fetchone():
            return series
        global_rows = db.execute("""
            SELECT NULL, 'All series', language, appearance, style
            FROM reader_global_lettering_samples ORDER BY language, appearance
        """).fetchall()
        return global_rows + series


def _rgb(color):
    return "#%02x%02x%02x" % color


class _Specimen(QWidget):
    def __init__(self, background, size, parent=None):
        super().__init__(parent)
        self._background = background
        self._size = size
        self._style = {}
        self._text = ""
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFixedHeight(48 if size < 24 else 62)

    def set_sample(self, preset, text):
        ink, outline, width = READER_LETTERING_STYLES[preset]
        self._text = text
        self._style = {
            "color": _rgb(ink or (137, 59, 81)),
            "stroke": {"color": _rgb(outline), "width": width},
            "bold": preset in ("black_bold", "black_bold_italic"),
            "italic": preset in ("black_italic", "black_bold_italic"),
        }
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            background = {"tile": "#a5a6ab", "light": "#e9e7e1", "dark": "#343940",
                          "pattern": "#8b898b"}
            painter.setBrush(QColor(background[self._background]))
            painter.drawRoundedRect(self.rect(), 6, 6)
            if self._background == "pattern":
                painter.setBrush(QBrush(QColor("#55565c"), Qt.BrushStyle.DiagCrossPattern))
                painter.drawRoundedRect(self.rect(), 6, 6)
        _paint_style_sample(self, self._text, self._style, self._size)


class _PresetCard(QToolButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumWidth(120)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.setAutoRaise(False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(5)
        self.specimen = _Specimen("tile", 22, self)
        self.label = StrongBodyLabel(self)
        self.label.setWordWrap(True)
        self.label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.label.setMinimumHeight(37)
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.specimen)
        layout.addWidget(self.label, 1)
        common = """
            QToolButton { border: 1px solid BORDER; border-radius: 9px; background: REST; }
            QToolButton:hover { background: HOVER; }
            QToolButton:checked, QToolButton:focus { border: 2px solid --ThemeColorPrimary; }
        """
        styles = []
        for border, rest, hover in (
            ("#d9dde3", "#fcfcfd", "#eef1f5"),
            ("#43464c", "#292b30", "#33363d"),
        ):
            styles.append(common.replace("BORDER", border).replace("REST", rest).replace("HOVER", hover))
        addStyleSheet(self, CustomStyleSheet(self).setCustomStyleSheet(*styles))

    def set_sample(self, key, text, label):
        self.specimen.set_sample(key, text)
        self.label.setText(label)
        self.setAccessibleName(label)


class LetteringPresetsPanel(ScrollArea):
    def __init__(self, translate, parent=None):
        super().__init__(parent)
        self._t = translate
        self._style = next(iter(READER_LETTERING_STYLES))
        self._layout_mode = None
        self._saved = {}
        self._read_error = False
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setStyleSheet("ScrollArea { border: none; background: transparent; }")
        content = QWidget()
        content.setStyleSheet("QWidget#letteringPresetsContent { background: transparent; }")
        content.setObjectName("letteringPresetsContent")
        self.setWidget(content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 12, 8)
        layout.setSpacing(16)

        self._split = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._split.setSpacing(14)
        layout.addLayout(self._split)
        gallery = QWidget(content)
        gallery_layout = QVBoxLayout(gallery)
        gallery_layout.setContentsMargins(0, 0, 0, 0)
        gallery_layout.setSpacing(8)
        self._grid_title = SubtitleLabel(gallery)
        gallery_layout.addWidget(self._grid_title)
        self._grid = QGridLayout()
        self._grid.setSpacing(8)
        gallery_layout.addLayout(self._grid)
        gallery_layout.addStretch()
        self._split.addWidget(gallery, 3)

        self._group = QButtonGroup(self)
        self._cards = {}
        for key in READER_LETTERING_STYLES:
            card = _PresetCard(gallery)
            self._group.addButton(card)
            card.clicked.connect(lambda checked, style=key: self._select_style(style))
            self._cards[key] = card
        self._cards[self._style].setChecked(True)

        detail = SimpleCardWidget(content)
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(14, 12, 14, 12)
        detail_layout.setSpacing(7)
        self._preview_title = StrongBodyLabel(detail)
        self._style_title = SubtitleLabel(detail)
        self._style_title.setWordWrap(True)
        detail_layout.addWidget(self._preview_title)
        detail_layout.addWidget(self._style_title)
        self._examples = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self._examples.setSpacing(7)
        detail_layout.addLayout(self._examples)
        self._swatches = []
        for background, name in (("light", "Light background"), ("dark", "Dark background"),
                                 ("pattern", "Patterned background")):
            example = QVBoxLayout()
            example.setSpacing(3)
            label = CaptionLabel(detail)
            sample = _Specimen(background, 31, detail)
            example.addWidget(label)
            example.addWidget(sample)
            self._examples.addLayout(example, 1)
            self._swatches.append((name, label, sample))
        self._sample_note = CaptionLabel(detail)
        self._sample_note.setWordWrap(True)
        detail_layout.addWidget(self._sample_note)
        self._split.addWidget(detail, 2, Qt.AlignmentFlag.AlignTop)

        saved_card = SimpleCardWidget(content)
        saved_layout = QVBoxLayout(saved_card)
        saved_layout.setContentsMargins(14, 12, 14, 12)
        saved_layout.setSpacing(8)
        self._saved_title = SubtitleLabel(saved_card)
        self._series = ComboBox(saved_card)
        self._series.setMinimumWidth(0)
        self._series.currentIndexChanged.connect(self._show_saved_rows)
        saved_layout.addWidget(self._saved_title)
        saved_layout.addWidget(self._series)
        self._saved_note = CaptionLabel(saved_card)
        self._saved_note.setWordWrap(True)
        saved_layout.addWidget(self._saved_note)
        self._saved_rows = QVBoxLayout()
        self._saved_rows.setSpacing(8)
        saved_layout.addLayout(self._saved_rows)
        layout.addWidget(saved_card)
        layout.addStretch()

        self._reflow()
        self.refresh_ui_texts()

    def _reflow(self):
        width = self.viewport().width()
        wide = width >= 940
        columns = 3 if wide or width >= 580 else 2 if width >= 330 else 1
        mode = (wide, columns)
        if mode == self._layout_mode:
            return
        self._layout_mode = mode
        self._split.setDirection(QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.BottomToTop)
        self._examples.setDirection(QBoxLayout.Direction.TopToBottom if wide or width < 330
                                    else QBoxLayout.Direction.LeftToRight)
        for index, card in enumerate(self._cards.values()):
            self._grid.removeWidget(card)
            self._grid.addWidget(card, index // columns, index % columns)
        for col in range(3):
            self._grid.setColumnStretch(col, int(col < columns))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_grid"):
            self._reflow()

    def showEvent(self, event):
        super().showEvent(event)
        self._load_saved()

    def _style_name(self, key):
        return self._t(STYLE_LABELS.get(key, "Unknown lettering style"))

    def _select_style(self, key):
        self._style = key
        self._update_preview()
        if self._layout_mode and not self._layout_mode[0]:
            self.ensureWidgetVisible(self._preview_title, 0, 12)

    def _update_preview(self):
        self._style_title.setText(self._style_name(self._style))
        for _, _, sample in self._swatches:
            sample.set_sample(self._style, self._t("Wait for me!"))
        self._sample_note.setVisible(self._style == "source_color")

    def refresh_ui_texts(self):
        self._grid_title.setText(self._t("Built-in dialogue styles"))
        self._preview_title.setText(self._t("Dialogue style preview"))
        self._saved_title.setText(self._t("Remembered by series"))
        self._series.setAccessibleName(self._t("Series with remembered styles"))
        self._sample_note.setText(self._t("Example color. Reader uses the color measured from the source lettering."))
        sample = self._t("Wait for me!")
        for key, card in self._cards.items():
            card.set_sample(key, sample, self._style_name(key))
        for name, label, _ in self._swatches:
            label.setText(self._t(name))
        self._update_preview()
        self._show_saved_rows()

    def _load_saved(self):
        previous = self._series.currentData()
        groups = defaultdict(list)
        self._read_error = False
        try:
            for work, title, language, appearance, style in _remembered_styles():
                groups[(work, title)].append((language, appearance, style))
        except (OSError, sqlite3.Error):
            self._read_error = True
        self._saved = {work: rows for (work, _), rows in groups.items()}
        with QSignalBlocker(self._series):
            self._series.clear()
            for work, title in groups:
                self._series.addItem(self._t(title) if work is None else title, userData=work)
            index = self._series.findData(previous)
            if groups:
                self._series.setCurrentIndex(max(0, index))
        self._show_saved_rows()

    def _show_saved_rows(self):
        while self._saved_rows.count():
            self._saved_rows.takeAt(0).widget().deleteLater()
        rows = self._saved.get(self._series.currentData(), [])
        self._series.setVisible(bool(self._saved))
        self._saved_note.setVisible(not rows)
        self._saved_note.setText(self._t("Could not read remembered styles from the library." if self._read_error
                                        else "Styles remembered in Reader will appear here."))
        if rows:
            self._add_saved_row(self._t("Source lettering"), self._t("Chosen dialogue style"),
                                self._t("Target language"), heading=True)
        for language, appearance, style in rows:
            key = f"lang_{language.upper()}"
            translated = self._t(key)
            self._add_saved_row(self._t(SOURCE_LABELS.get(appearance, "Other source appearance")),
                                self._style_name(style), language if translated == key else translated)

    def _add_saved_row(self, source, chosen, language, heading=False):
        row = QWidget()
        layout = QGridLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        for column, (text, stretch) in enumerate(((source, 2), (chosen, 3), (language, 1))):
            label_cls = StrongBodyLabel if column == 1 and not heading else CaptionLabel
            label = label_cls(text, row)
            label.setWordWrap(True)
            layout.addWidget(label, 0, column)
            layout.setColumnStretch(column, stretch)
        self._saved_rows.addWidget(row)
