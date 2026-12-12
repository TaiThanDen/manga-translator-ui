"""Series details and chapter navigation for the desktop library."""

from urllib.parse import urlsplit

from PyQt6.QtCore import QRect, QRectF, QSize, Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QDesktopServices, QFont, QImageReader, QLinearGradient, QPainter, QPainterPath, QPixmap
from PyQt6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMenu, QPushButton,
    QScrollArea, QSizePolicy, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget,
)
from qfluentwidgets import FlowLayout, FluentIcon, isDarkTheme
from ui.widgets.wheel_filter import TopLevelComboBox as ComboBox

from desktop_qt_ui.ui.mangat_catalog_view import STATUS_COLORS, tag_name, words
from desktop_qt_ui.mangat_catalog import search_text
from desktop_qt_ui.ui.mangat_i18n import tr
from desktop_qt_ui.ui.mangat_reader_controls import (
    DARK_READER_BACKGROUND, DARK_READER_BORDER, DARK_READER_INK, DARK_READER_MUTED,
)
from ui.theme import ACTION_BUTTON_HEIGHT, resolve_theme_color
from ui.widgets.motion_feedback import RollingStat, copy_confirmation


ROLE = Qt.ItemDataRole.UserRole
CHAPTER_DATA = ROLE + 1
ROW_HEIGHT = 57


def text(key, **values):
    return tr(f"work_detail.{key}", **values)


def plain(value="", style=""):
    label = QLabel(value)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setObjectName(style)
    return label


def command(label, style="workButton", icon=None):
    button = QPushButton(label)
    button.setObjectName(style)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    if icon is not None:
        button.setIcon(icon.icon())
        button.setIconSize(QSize(16, 16))
    return button


class WorkBanner(QFrame):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(230)
        self.cover = QPixmap()
        self.texture = QPixmap()
        self.accent = QColor("#4279b5")
        self.title = ""
        self.title_size = 30
        self.title_insets = (170, 60)

    def set_title(self, title):
        self.title = title
        self.setAccessibleName(title)
        self.update()

    def fit_title(self, size, left, top):
        self.title_size = size
        self.title_insets = left, top
        self.update()

    def set_art(self, path):
        self.cover = QPixmap()
        if path:
            reader = QImageReader(path)
            reader.setAutoTransform(True)
            size = reader.size()
            if size.isValid():
                reader.setScaledSize(size.scaled(640, 640, Qt.AspectRatioMode.KeepAspectRatio))
            self.cover = QPixmap.fromImage(reader.read())
        self.texture = self.cover.scaled(32, 48, Qt.AspectRatioMode.KeepAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(self.rect().adjusted(0, 0, 0, 14)), 11, 11)
        painter.setClipPath(shape)
        base = QLinearGradient(0, 0, self.width(), self.height())
        base.setColorAt(0, self.accent.darker(190))
        base.setColorAt(1, QColor("#172338"))
        painter.fillRect(self.rect(), base)
        if not self.texture.isNull():
            art = self.texture.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding)
            target = QRectF((self.width() - art.width()) / 2, (self.height() - art.height()) / 2,
                            art.width(), art.height())
            painter.setOpacity(0.65)
            painter.drawPixmap(target, self.texture, QRectF(self.texture.rect()))
            painter.setOpacity(1)
        shade = QLinearGradient(0, 0, 0, self.height())
        shade.setColorAt(0, QColor(13, 23, 36, 12))
        shade.setColorAt(0.52, QColor(13, 23, 36, 74))
        shade.setColorAt(1, QColor(12, 21, 36, 230))
        painter.fillRect(self.rect(), shade)
        font = QFont("Sans Serif")
        font.setStyleHint(QFont.StyleHint.SansSerif)
        font.setWeight(QFont.Weight.Bold)
        painter.setPen(Qt.GlobalColor.white)
        left, top = self.title_insets
        title_rect = self.rect().adjusted(left, top, -20, -14)
        flags = (Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft).value | Qt.TextFlag.TextWordWrap.value
        for size in range(self.title_size, 17, -2):
            font.setPixelSize(size)
            painter.setFont(font)
            bounds = painter.boundingRect(title_rect, flags, self.title)
            if bounds.height() <= title_rect.height() and bounds.width() <= title_rect.width():
                break
        painter.drawText(title_rect, flags, self.title)


class ChapterRows(QListWidget):
    read_requested = pyqtSignal(str)
    download_requested = pyqtSignal(str)
    reference_requested = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("workChapterRows")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(self.ScrollMode.ScrollPerPixel)
        self.setItemDelegate(ChapterRowPainter(self))
        self.setAccessibleName(text("chapters"))
        self.press_item = None

    @staticmethod
    def download_rect(rect):
        return QRect(rect.right() - 51, rect.y() + 11, 36, 34)

    def mousePressEvent(self, event):
        self.press_item = self.itemAt(event.position().toPoint()) if event.button() == Qt.MouseButton.LeftButton else None
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        point = event.position().toPoint()
        item = self.itemAt(point)
        super().mouseReleaseEvent(event)
        if event.button() != Qt.MouseButton.LeftButton or item is None or item is not self.press_item:
            return
        self.press_item = None
        if item.data(CHAPTER_DATA)["download"] and self.download_rect(self.visualItemRect(item)).contains(point):
            self.download_requested.emit(item.data(ROLE))
        else:
            self.read_requested.emit(item.data(ROLE))

    def keyPressEvent(self, event):
        item = self.currentItem()
        if item and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.read_requested.emit(item.data(ROLE))
            event.accept()
            return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        item = self.itemAt(event.pos()) if event.reason() == event.Reason.Mouse else self.currentItem()
        if item is None:
            return
        menu = QMenu(self)
        read = menu.addAction(text("open_chapter"))
        row = item.data(CHAPTER_DATA)
        download = menu.addAction(text("download")) if row["download"] else None
        reference = menu.addAction(text("reference")) if row["remote"] else None
        picked = menu.exec(event.globalPos())
        if picked is read:
            self.read_requested.emit(item.data(ROLE))
        elif picked is not None and picked is download:
            self.download_requested.emit(item.data(ROLE))
        elif picked is not None and picked is reference:
            self.reference_requested.emit(item.data(ROLE))


class ChapterRowPainter(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(200, ROW_HEIGHT)

    def paint(self, painter, option, index):
        row = index.data(CHAPTER_DATA)
        if not row:
            super().paint(painter, option, index)
            return
        view = self.parent()
        colors = view.colors
        rect = option.rect.adjusted(0, 0, -1, -3)
        if option.state & QStyle.StateFlag.State_MouseOver:
            row_color = colors["row_hover"]
        elif option.state & QStyle.StateFlag.State_Selected:
            row_color = colors["row_selected"]
        else:
            row_color = colors["row"]
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(colors["focus"] if option.state & QStyle.StateFlag.State_HasFocus else Qt.PenStyle.NoPen)
        painter.setBrush(row_color)
        painter.drawRoundedRect(QRectF(rect.adjusted(1, 1, -1, -1)), 6, 6)
        if row["progress"]:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(colors[row["progress"]])
            painter.drawRoundedRect(QRectF(rect.x() + 1, rect.y() + 5, 3, rect.height() - 10), 1.5, 1.5)

        font = QFont(option.font)
        font.setPixelSize(13)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(colors["ink"])
        left = rect.x() + 13
        column = min(102, int(rect.width() * 0.24))
        flags = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        chapter = painter.fontMetrics().elidedText(row["number"], Qt.TextElideMode.ElideRight, column - 7)
        painter.drawText(QRect(left, rect.y(), column, rect.height()), flags, chapter)
        left += column
        width = max(0, rect.right() - left - (52 if row["download"] else 12))
        title = row["title"] or row["state"]
        if title:
            painter.drawText(QRect(left, rect.y() + 6, width, 20), flags,
                             painter.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, width))
        font.setPixelSize(11)
        font.setWeight(QFont.Weight.Normal)
        painter.setFont(font)
        painter.setPen(colors["muted"])
        painter.drawText(QRect(left, rect.y() + (29 if title else 0), width, 18 if title else rect.height()), flags,
                         painter.fontMetrics().elidedText(row["meta"], Qt.TextElideMode.ElideRight, width))
        if row["download"]:
            area = view.download_rect(option.rect)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(colors["chip"])
            painter.drawRoundedRect(QRectF(area), 12, 12)
            icon = FluentIcon.DOWNLOAD.icon(color=colors["ink"])
            icon.paint(painter, QRect(area.center().x() - 7, area.center().y() - 7, 15, 15))
        painter.restore()


class MergeWorkDialog(QDialog):
    def __init__(self, title, choices, parent):
        super().__init__(parent)
        self.setWindowTitle(text("merge"))
        self.resize(630, 410)
        layout = QVBoxLayout(self)
        heading = plain(text("merge_with", title=title))
        heading.setWordWrap(True)
        layout.addWidget(heading)
        query = QLineEdit()
        query.setPlaceholderText(text("merge_search"))
        query.setAccessibleName(text("merge_search"))
        layout.addWidget(query)
        self.matches = QListWidget()
        self.matches.setAccessibleName(text("merge_results"))
        layout.addWidget(self.matches, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        accept = buttons.addButton(text("merge"), QDialogButtonBox.ButtonRole.AcceptRole)
        accept.setEnabled(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.matches.currentItemChanged.connect(lambda item, _: accept.setEnabled(item is not None))
        layout.addWidget(buttons)

        def filter_choices(value):
            self.matches.clear()
            terms = search_text(value).split()
            for work, name, url, match, _ in choices:
                searchable = search_text(f"{name} {url}")
                if not all(term in searchable for term in terms):
                    continue
                label = f"{name} · {text('merge_suggested')}" if match else name
                if url:
                    address = urlsplit(url)
                    label += f"\n{address.netloc}{address.path}"
                item = QListWidgetItem(label)
                item.setData(ROLE, work)
                item.setToolTip(url or name)
                self.matches.addItem(item)

        filter_choices("")
        query.textChanged.connect(filter_choices)
        query.setFocus()

    def selected_work(self):
        item = self.matches.currentItem()
        return item.data(ROLE) if item else None


class WorkDetail(QScrollArea):
    tag_selected = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("workDetail")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        canvas = QWidget()
        canvas.setObjectName("workCanvas")
        panel = QVBoxLayout(canvas)
        panel.setContentsMargins(16, 3, 16, 18)
        panel.setAlignment(Qt.AlignmentFlag.AlignTop)
        panel.setSpacing(12)
        self.setWidget(canvas)

        nav = QHBoxLayout()
        self.back = command(words("back"), "workBack", FluentIcon.LEFT_ARROW)
        nav.addWidget(self.back)
        nav.addStretch()
        self.merge = command(text("merge"))
        nav.addWidget(self.merge)
        panel.addLayout(nav)
        self.hero = QFrame()
        self.hero.setObjectName("workHero")
        hero_box = QVBoxLayout(self.hero)
        hero_box.setContentsMargins(0, 0, 0, 0)
        hero_box.setSpacing(0)
        self.banner = WorkBanner()
        hero_box.addWidget(self.banner)
        self.strip = QVBoxLayout()
        self.strip.setSpacing(9)
        hero_box.addLayout(self.strip)
        self.read_actions = QWidget()
        actions = QHBoxLayout(self.read_actions)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        self.resume = command(text("resume"), "workPrimary")
        self.first = command(text("first"))
        for button in (self.resume, self.first):
            button.setProperty("readingAction", True)
        actions.addWidget(self.resume)
        actions.addWidget(self.first)
        actions.addStretch()
        self.strip.addWidget(self.read_actions)
        self.tag_bar = QWidget()
        self.tags = FlowLayout(self.tag_bar)
        self.tags.setContentsMargins(0, 0, 0, 0)
        self.tags.setHorizontalSpacing(5)
        self.tags.setVerticalSpacing(5)
        self.strip.addWidget(self.tag_bar)
        self.updated = plain(style="workSecondary")
        self.strip.addWidget(self.updated)
        self.strip.addStretch()
        self.cover = QLabel(self.hero)
        self.cover.setObjectName("workCover")
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover.setAccessibleName(text("cover"))
        self.cover.raise_()
        panel.addWidget(self.hero)

        self.intro = QWidget()
        intro = QVBoxLayout(self.intro)
        intro.setContentsMargins(0, 3, 0, 3)
        intro.setSpacing(3)
        self.description = plain(style="workSynopsis")
        self.description.setWordWrap(True)
        self.more = command(text("more"), "workMore")
        self.more.setCheckable(True)
        self.more.toggled.connect(self.expand_description)
        intro.addWidget(self.description)
        intro.addWidget(self.more, alignment=Qt.AlignmentFlag.AlignLeft)
        panel.addWidget(self.intro)

        self.columns = QGridLayout()
        self.columns.setHorizontalSpacing(18)
        self.columns.setVerticalSpacing(14)
        panel.addLayout(self.columns)
        self.main = QWidget()
        main = QVBoxLayout(self.main)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(12)
        main.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.columns.addWidget(self.main, 0, 0, Qt.AlignmentFlag.AlignTop)

        bar = QHBoxLayout()
        chapter_title = plain(text("chapters"), "workSectionTitle")
        bar.addWidget(chapter_title)
        bar.addStretch()
        self.language = ComboBox()
        self.language.setAccessibleName(text("language"))
        self.language.setMinimumWidth(115)
        self.language.setMaximumWidth(185)
        bar.addWidget(self.language)
        self.catalog_button = command(text("fetch"), icon=FluentIcon.SYNC)
        bar.addWidget(self.catalog_button)
        main.addLayout(bar)
        self.chapters = ChapterRows()
        main.addWidget(self.chapters)
        self.empty = plain(text("no_chapters"), "workEmpty")
        self.empty.setWordWrap(True)
        main.addWidget(self.empty)

        self.side = QWidget()
        side = QVBoxLayout(self.side)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(12)
        self.source_box, source = self.section("source")
        self.sources = ComboBox()
        self.sources.setAccessibleName(text("sources"))
        self.sources.currentIndexChanged.connect(self.pick_source)
        source.addWidget(self.sources)
        self.source_url = QLineEdit()
        self.source_url.setObjectName("workSource")
        self.source_url.setReadOnly(True)
        self.source_url.setAccessibleName(text("source"))
        self.source_url.setMinimumWidth(0)
        source.addWidget(self.source_url)
        source_actions = QHBoxLayout()
        self.copy_source = command(text("copy"), icon=FluentIcon.COPY)
        self.copy_source.clicked.connect(self.copy_source_link)
        source_actions.addWidget(self.copy_source)
        open_source = command(text("open_source"), "workBack")
        open_source.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self.source_url.text())))
        source_actions.addWidget(open_source)
        source.addLayout(source_actions)
        side.addWidget(self.source_box)

        stats, values = self.section("stats")
        self.stats_row = QHBoxLayout()
        self.stats_row.setSpacing(7)
        values.addLayout(self.stats_row)
        self.stats = []
        for key in ("chapters", "downloaded", "translated"):
            box = QFrame()
            box.setObjectName("workStat")
            inner = QVBoxLayout(box)
            inner.setContentsMargins(8, 8, 8, 8)
            amount = RollingStat()
            amount.setObjectName("workStatValue")
            caption = plain(text(key), "workSecondary")
            caption.setWordWrap(True)
            inner.addWidget(amount)
            inner.addWidget(caption)
            self.stats_row.addWidget(box, 1)
            self.stats.append((amount, caption))
        side.addWidget(stats)
        side.addStretch()
        self.full_description = ""
        self.preview = ""
        self.art_path = None
        self.wide = None
        self.reflow()
        self.apply_theme()

    @staticmethod
    def section(key):
        frame = QFrame()
        frame.setObjectName("workSection")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(13, 11, 13, 12)
        layout.setSpacing(8)
        layout.addWidget(plain(text(key), "workSectionTitle"))
        return frame, layout

    def reflow(self):
        scale = max(0, min(1, (self.viewport().width() - 700) / 930))
        cover_width = round(134 + 74 * scale)
        cover_height = round(cover_width * 1.43)
        cover_x = round(15 + 8 * scale)
        text_left = cover_x + cover_width + round(15 + 9 * scale)
        banner_height = round(208 + 78 * scale)
        below = round(70 + 25 * scale)
        cover_y = banner_height + below - cover_height
        self.banner.setFixedHeight(banner_height)
        self.banner.fit_title(round(30 + 34 * scale), text_left, cover_y)
        self.strip.setContentsMargins(text_left, 14, 16, 13)
        self.hero.setMinimumHeight(banner_height + below + 19)
        previous_size = self.cover.size()
        self.cover.setGeometry(cover_x, cover_y, cover_width, cover_height)
        if previous_size != self.cover.size():
            self.update_cover()
        button_height = round(40 + 9 * scale)
        self.read_actions.setFixedHeight(button_height)
        for button in (self.resume, self.first):
            button.setMinimumWidth(round(112 + 69 * scale))
            button.setFixedHeight(button_height)

        wide = self.width() >= 785
        if wide == self.wide:
            return
        self.wide = wide
        self.columns.removeWidget(self.side)
        self.columns.addWidget(self.side, 0 if wide else 1, 1 if wide else 0)
        self.columns.setColumnStretch(0, 1)
        self.columns.setColumnStretch(1, 0)
        if wide:
            self.side.setFixedWidth(260)
        else:
            self.side.setMaximumWidth(16777215)
            self.side.setMinimumWidth(0)
        self.side.setSizePolicy(QSizePolicy.Policy.Fixed if wide else QSizePolicy.Policy.Expanding,
                                QSizePolicy.Policy.Preferred)
        self.side.setVisible(True)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.reflow()

    def set_work(self, title, cover, updated, tags, status, description, source, *, changed):
        self.banner.set_title(title)
        if cover != self.art_path or (self.banner.cover.isNull() and cover):
            self.art_path = cover
            self.banner.set_art(cover)
            self.update_cover()
        self.updated.setText(text("updated", date=updated) if updated else "")
        self.updated.setVisible(bool(updated))
        self.tags.takeAllWidgets()
        if status in STATUS_COLORS:
            status_label = plain(words(f"status.{status}"), "workTag")
            status_label.setMinimumHeight(ACTION_BUTTON_HEIGHT)
            status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.tags.addWidget(status_label)
        for tag, name in list(tags.items())[:4]:
            name = tag_name(name)
            pill = command(name[:22] + "…" if len(name) > 22 else name, "workTag")
            pill.setAccessibleName(name)
            pill.clicked.connect(lambda _, key=tag: self.tag_selected.emit(key))
            self.tags.addWidget(pill)
        self.tag_bar.setVisible(self.tags.count() > 0)
        description = (description or "").strip()
        self.full_description = description
        preview = " ".join(description.split())
        self.preview = preview[:230].rsplit(" ", 1)[0] + "…" if len(preview) > 230 else preview
        self.intro.setVisible(bool(description))
        self.more.setVisible(len(preview) > 230)
        if changed or len(preview) <= 230:
            self.more.setChecked(False)
        self.expand_description(self.more.isChecked())
        self.source_url.setText(source)
        self.source_url.setCursorPosition(0)
        self.source_box.setVisible(bool(source))
        if changed:
            self.verticalScrollBar().setValue(0)

    def update_cover(self):
        art = self.banner.cover
        if art.isNull():
            self.cover.setPixmap(FluentIcon.BOOK_SHELF.icon().pixmap(34, 34))
            return
        inset = self.cover.size() - QSize(6, 6)
        pixmap = art.scaled(inset, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                            Qt.TransformationMode.SmoothTransformation)
        target = QPixmap(inset)
        target.fill(Qt.GlobalColor.transparent)
        painter = QPainter(target)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(target.rect()), 6, 6)
        painter.setClipPath(path)
        painter.drawPixmap((target.width() - pixmap.width()) // 2, (target.height() - pixmap.height()) // 2, pixmap)
        painter.end()
        self.cover.setPixmap(target)

    def copy_source_link(self):
        source = self.source_url.text()
        if source:
            QApplication.clipboard().setText(source)
            copy_confirmation(self.copy_source)

    def set_sources(self, urls):
        self.sources.clear()
        for url in urls:
            self.sources.addItem(urlsplit(url).hostname or url, userData=url)
        self.sources.setVisible(len(urls) > 1)
        self.pick_source()
        self.source_box.setVisible(bool(urls))

    def pick_source(self, *_):
        self.source_url.setText(self.sources.currentData() or "")
        self.source_url.setCursorPosition(0)

    def expand_description(self, expanded):
        self.description.setText(self.full_description if expanded else self.preview)
        self.more.setText(text("less" if expanded else "more"))

    def set_chapter_summary(self, count, caption, downloaded, translated):
        self.stats[0][1].setText(caption)
        for (amount, _), value in zip(self.stats, (count, downloaded, translated)):
            amount.setText(str(value))
        has_rows = bool(self.chapters.count())
        self.chapters.setVisible(has_rows)
        self.chapters.setFixedHeight(ROW_HEIGHT * min(7, max(1, self.chapters.count())))
        self.empty.setVisible(not has_rows)

    def apply_theme(self, *_):
        dark = isDarkTheme()
        accent = QColor(resolve_theme_color())
        self.banner.accent = accent
        self.banner.update()
        surface, background, ink, muted, border, row, hover = (
            ("#282828", DARK_READER_BACKGROUND, DARK_READER_INK, DARK_READER_MUTED,
             DARK_READER_BORDER, "#2f2f2f", "#3c3c3c") if dark
            else ("#ffffff", "#eff3f8", "#1b2b41", "#51617a", "#d8e2ed", "#f2f5fa", "#e4eefb")
        )
        focus = accent.name() if dark else accent.darker(155).name()
        primary = accent.darker(135).name() if dark else focus
        chip = "#3b3b3b" if dark else "#e3ebf7"
        self.back.setIcon(FluentIcon.LEFT_ARROW.icon(color=QColor(ink)))
        self.catalog_button.setIcon(FluentIcon.SYNC.icon(color=QColor(ink)))
        self.chapters.colors = {k: QColor(v) for k, v in {
            "row": row, "row_selected": hover, "row_hover": "#494949" if dark else "#dceafa",
            "ink": ink, "muted": muted, "focus": focus, "chip": chip,
            "started": focus, "finished": "#67c98d" if dark else "#278550",
        }.items()}
        self.chapters.viewport().update()
        self.setStyleSheet(f"""
            QScrollArea#workDetail, QWidget#workCanvas {{ background: {background}; border: 0; border-radius: 9px; }}
            QFrame#workHero, QFrame#workSection {{ background: {surface}; border-radius: 10px; }}
            QLabel {{ background: transparent; color: {ink}; }}
            QLabel#workSectionTitle {{ font-size: 14px; font-weight: 700; }}
            QLabel#workSecondary, QLabel#workEmpty {{ color: {muted}; font-size: 12px; }}
            QLabel#workSynopsis {{ font-size: 16px; }}
            QLabel#workCover {{ background: {row}; border: 1px solid {border}; border-radius: 8px; }}
            QLabel#workTag, QPushButton#workTag {{
                background: {chip}; color: {ink}; border: 1px solid transparent;
                border-radius: 9px; padding: 3px 8px; font-size: 11px;
            }}
            QPushButton#workTag:hover {{ background: {hover}; }}
            QPushButton#workTag:focus {{ border-color: {focus}; }}
            QFrame#workStat {{ background: {row}; border-radius: 6px; }}
            QLabel#workStatValue {{ font-size: 20px; font-weight: 700; }}
            QListWidget#workChapterRows {{ background: transparent; outline: 0; border: 0; }}
            QScrollBar:vertical {{ background: {background}; border: 0; width: 10px; margin: 2px 0; }}
            QScrollBar::handle:vertical {{ background: {border}; border-radius: 4px; min-height: 29px; margin: 0 1px; }}
            QScrollBar::handle:vertical:hover {{ background: {muted}; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
            QPushButton#workButton, QPushButton#workPrimary, QPushButton#workBack, QLineEdit#workSource {{
                color: {ink}; background: {row}; border: 1px solid {border}; border-radius: 6px;
                min-height: 20px; padding: 5px 9px; font-size: 12px; font-weight: 600;
            }}
            QPushButton#workPrimary {{ background: {primary}; border-color: {primary}; color: #fff; }}
            QPushButton#workButton[readingAction="true"], QPushButton#workPrimary[readingAction="true"] {{
                font-size: 19px; font-weight: 500;
            }}
            QPushButton#workMore {{
                color: {focus}; background: transparent; border: 1px solid transparent;
                border-radius: 5px; padding: 3px 0; font-size: 14px; font-weight: 600;
            }}
            QPushButton#workMore:hover {{ text-decoration: underline; }}
            QPushButton#workMore:focus {{ border-color: {focus}; }}
            QPushButton#workBack {{ background: transparent; border-color: transparent; }}
            QLineEdit#workSource {{ font-size: 11px; font-weight: 400; }}
            QPushButton#workButton:hover, QPushButton#workBack:hover {{ background: {hover}; }}
            QPushButton#workPrimary:hover {{ background: {QColor(primary).lighter(113).name()}; }}
            QPushButton#workButton:focus, QPushButton#workBack:focus, QLineEdit#workSource:focus {{
                border-color: {focus};
            }}
            QPushButton#workPrimary:focus {{ border-color: {ink}; }}
            QPushButton#workPrimary:disabled, QPushButton#workButton:disabled {{ color: {muted}; background: {row}; }}
        """)
        self.update_cover()
