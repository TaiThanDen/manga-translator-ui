"""Lazy page rendering for MangaT's continuous reader."""

from PyQt6.QtCore import QPoint, QRect, QSize, Qt, QTimer
from PyQt6.QtGui import QImageReader, QPainter, QPixmap
from PyQt6.QtWidgets import QLabel, QBoxLayout, QFrame, QScrollArea, QWidget


def read_pixmap(path, size):
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    if size.isValid():
        reader.setScaledSize(size)
    return QPixmap.fromImage(reader.read())


def page_size(path):
    size = QImageReader(path).size()
    return size if size.isValid() else QSize(720, 1080)


def fit_size(source, viewport, fit, zoom=1.0):
    w, h = max(100, viewport.width() - 24), max(100, viewport.height() - 16)
    scale = {"both": min(w / source.width(), h / source.height()),
             "width": w / source.width(), "height": h / source.height(),
             "actual": 1}[fit]
    scale = min(min(scale, 1) * zoom, 3000 / max(source.width(), source.height()))
    return QSize(max(1, round(source.width() * scale)), max(1, round(source.height() * scale)))


def read_artwork(path, source):
    """Keep a bounded source pixmap and scale it when painting."""
    if max(source.width(), source.height()) > 3000:
        source = source.scaled(QSize(3000, 3000), Qt.AspectRatioMode.KeepAspectRatio)
    return read_pixmap(path, source)


class ReaderArtwork(QLabel):
    def __init__(self, text=""):
        super().__init__(text)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.artwork = {}
        self.artwork_size = QSize(0, 0)
        self.obscured_pages = frozenset()

    def set_obscured_pages(self, pages):
        if self.obscured_pages != pages:
            self.obscured_pages = pages
            self.update()

    def set_artwork(self, artwork):
        if artwork == self.artwork:
            return
        self.artwork = artwork
        bounds = QRect()
        for _, target in artwork.values():
            bounds = bounds.united(target)
        self.artwork_size = bounds.size()
        self.update()

    def pixmap(self):
        first = next(iter(self.artwork.values()), None)
        return first[0] if first else QPixmap()

    def artwork_rect(self):
        content = self.contentsRect()
        offset = QPoint((content.width() - self.artwork_size.width()) // 2,
                        (content.height() - self.artwork_size.height()) // 2)
        return QRect(content.topLeft() + offset, self.artwork_size)

    def paintEvent(self, event):
        if not self.artwork:
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        origin = self.artwork_rect().topLeft()
        for index, (pixmap, target) in self.artwork.items():
            if index not in self.obscured_pages:
                painter.drawPixmap(target.translated(origin), pixmap, pixmap.rect())


class ReaderStrip(QScrollArea):
    def __init__(self, changed, visible_changed):
        super().__init__()
        self.changed = changed
        self.visible_changed = visible_changed
        self.paths = []
        self.source_sizes = []
        self.labels = []
        self.sizes = []
        self.loaded = set()
        self.pixmaps = {}
        self.mode = "vertical"
        self.obscured_pages = frozenset()
        self.anchor = 0
        self.jumping = False
        self.background = QWidget()
        self.background.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.layout = QBoxLayout(QBoxLayout.Direction.TopToBottom, self.background)
        self.layout.setContentsMargins(8, 8, 8, 8)
        self.layout.setSpacing(6)
        self.layout.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self.setWidget(self.background)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.update_visible)
        for bar in (self.verticalScrollBar(), self.horizontalScrollBar()):
            bar.valueChanged.connect(lambda _: self.timer.start(30))

    def configure(self, paths, mode, fit, rtl, index, zoom=1.0, *, zoom_anchor=None):
        dimensions = self.maximumViewportSize()
        if dimensions.width() < 140 or dimensions.height() < 140:
            dimensions = self.parentWidget().size()
        signature = (tuple(paths), mode, fit, rtl, dimensions.width(), dimensions.height(), zoom)
        if signature == getattr(self, "signature", None):
            return
        if (getattr(self, "signature", None) and signature[1:] == self.signature[1:]
                and len(paths) == len(self.paths)):
            changed = [i for i, path in enumerate(paths) if path != self.paths[i]]
            sizes = {i: page_size(paths[i]) for i in changed}
            if all(fit_size(size, dimensions, fit, zoom) == self.sizes[i]
                   for i, size in sizes.items()):
                self.signature = signature
                self.paths = paths
                for i, size in sizes.items():
                    self.source_sizes[i] = size
                    self.pixmaps.pop(i, None)
                self.update_visible()
                return
        reuse_labels = paths == self.paths and mode == self.mode
        if paths != self.paths:
            self.source_sizes = [page_size(path) for path in paths]
            self.pixmaps.clear()
            self.loaded.clear()
        self.signature = signature
        self.mode = mode
        self.paths = paths
        if not reuse_labels:
            self.labels.clear()
            while self.layout.count():
                item = self.layout.takeAt(0).widget()
                item.hide()
                item.deleteLater()
        direction = (QBoxLayout.Direction.TopToBottom if mode == "vertical" else
                     QBoxLayout.Direction.RightToLeft if rtl else QBoxLayout.Direction.LeftToRight)
        self.layout.setDirection(direction)
        self.sizes = [fit_size(size, dimensions, fit, zoom) for size in self.source_sizes]
        for number, size in enumerate(self.sizes, 1):
            if reuse_labels:
                item = self.labels[number - 1]
            else:
                item = ReaderArtwork(str(number))
                item.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                if number - 1 in self.obscured_pages:
                    item.set_obscured_pages(frozenset({number - 1}))
                self.labels.append(item)
                self.layout.addWidget(item, alignment=Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
            item.setFixedSize(size)
        self.layout.activate()
        if zoom_anchor is None:
            self.jump(index)
        else:
            # The scroll area updates its range after the page sizes change.
            self.jumping = True
            QTimer.singleShot(0, lambda: self.restore_zoom_anchor(zoom_anchor))

    def set_obscured_pages(self, pages):
        changed = self.obscured_pages ^ pages
        self.obscured_pages = pages
        for index in changed:
            if index < len(self.labels):
                self.labels[index].set_obscured_pages(frozenset({index}) if index in pages else frozenset())

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        if getattr(self, "loaded", None):
            self.visible_changed()

    def zoom_anchor(self, index, point):
        if not 0 <= index < len(self.labels):
            return None
        local = self.background.mapFrom(self.viewport(), point)
        item = next((item for item in self.labels if item.geometry().contains(local)), self.labels[index])
        return (item, point, (local.x() - item.x()) / max(1, item.width()),
                (local.y() - item.y()) / max(1, item.height()))

    def restore_zoom_anchor(self, anchor):
        item, point, x, y = anchor
        if item not in self.labels:
            return
        origin = item.mapTo(self.viewport(), QPoint())
        hbar, vbar = self.horizontalScrollBar(), self.verticalScrollBar()
        hbar.setValue(hbar.value() + round(origin.x() + item.width() * x - point.x()))
        vbar.setValue(vbar.value() + round(origin.y() + item.height() * y - point.y()))
        self.timer.stop()
        self.jumping = False
        self.update_visible(track_page=False)

    def jump(self, index):
        self.anchor = index
        self.jumping = True
        QTimer.singleShot(0, self.align_page)

    def align_page(self):
        if not 0 <= self.anchor < len(self.labels):
            self.jumping = False
            return
        rect = self.labels[self.anchor].geometry()
        if self.mode == "vertical":
            self.verticalScrollBar().setValue(rect.top() - 8)
        else:
            self.horizontalScrollBar().setValue(rect.center().x() - self.viewport().width() // 2)
        self.update_visible()
        self.jumping = False

    def update_visible(self, *, track_page=True):
        if not self.isVisible() or not self.labels:
            return
        is_vertical = self.mode == "vertical"
        bar = self.verticalScrollBar() if is_vertical else self.horizontalScrollBar()
        length = self.viewport().height() if is_vertical else self.viewport().width()
        start, end = bar.value(), bar.value() + length
        marker = start + length // (4 if is_vertical else 2)
        edges = [(w.geometry().top(), w.geometry().bottom()) if is_vertical else
                 (w.geometry().left(), w.geometry().right()) for w in self.labels]
        wanted = {i for i, (a, b) in enumerate(edges) if a <= end + length and b >= start - length}
        for i in self.loaded - wanted:
            self.pixmaps.pop(i, None)
            self.labels[i].set_artwork({})
            self.labels[i].setText(str(i + 1))
        for i in wanted:
            if i not in self.pixmaps:
                self.pixmaps[i] = read_artwork(self.paths[i], self.source_sizes[i])
            pixmap = self.pixmaps[i]
            if pixmap.isNull():
                self.labels[i].set_artwork({})
                self.labels[i].setText("Không mở được trang này.")
            else:
                self.labels[i].set_artwork({i: (pixmap, QRect(QPoint(), self.sizes[i]))})
        self.loaded = wanted
        self.visible_changed()
        if self.jumping or not track_page:
            return
        if (not bar.maximum()
                or start in (bar.minimum(), bar.maximum()) and
                edges[self.anchor][0] < end and edges[self.anchor][1] >= start):
            return
        index = min(range(len(edges)), key=lambda i: max(edges[i][0] - marker, marker - edges[i][1], 0))
        self.anchor = index
        self.changed(index)
