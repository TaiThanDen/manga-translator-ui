"""Lazy page rendering for MangaT's continuous reader."""

from PyQt6.QtCore import QSize, Qt, QTimer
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


def fit_size(source, viewport, fit):
    w, h = max(100, viewport.width() - 24), max(100, viewport.height() - 16)
    scale = {"both": min(w / source.width(), h / source.height()),
             "width": w / source.width(), "height": h / source.height(),
             "actual": 1}[fit]
    scale = min(scale, 1, 3000 / max(source.width(), source.height()))
    return QSize(max(1, round(source.width() * scale)), max(1, round(source.height() * scale)))


def read_spread(paths, viewport, fit, rtl):
    """Join one or two pages into one pixmap. Right-to-left puts the first page on the right."""
    ordered = list(reversed(paths)) if rtl else list(paths)
    share = QSize(max(100, viewport.width() // max(1, len(ordered))), viewport.height())
    pixmaps = [read_pixmap(path, fit_size(page_size(path), share, fit)) for path in ordered]
    pixmaps = [pixmap for pixmap in pixmaps if not pixmap.isNull()]
    if not pixmaps:
        return QPixmap()
    spread = QPixmap(sum(p.width() for p in pixmaps), max(p.height() for p in pixmaps))
    spread.fill(Qt.GlobalColor.transparent)
    painter = QPainter(spread)
    left = 0
    for pixmap in pixmaps:
        painter.drawPixmap(left, 0, pixmap)
        left += pixmap.width()
    painter.end()
    return spread


class ReaderStrip(QScrollArea):
    def __init__(self, changed):
        super().__init__()
        self.changed = changed
        self.paths = []
        self.labels = []
        self.sizes = []
        self.loaded = set()
        self.mode = "vertical"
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

    def configure(self, paths, mode, fit, rtl, index):
        dimensions = self.viewport().size()
        if dimensions.width() < 140 or dimensions.height() < 140:
            dimensions = self.parentWidget().size()
        signature = (tuple(paths), mode, fit, rtl, dimensions.width(), dimensions.height())
        if signature == getattr(self, "signature", None):
            return
        self.signature = signature
        self.mode = mode
        self.paths = paths
        self.loaded.clear()
        self.labels.clear()
        while self.layout.count():
            self.layout.takeAt(0).widget().deleteLater()
        direction = (QBoxLayout.Direction.TopToBottom if mode == "vertical" else
                     QBoxLayout.Direction.RightToLeft if rtl else QBoxLayout.Direction.LeftToRight)
        self.layout.setDirection(direction)
        self.sizes = [fit_size(page_size(path), dimensions, fit) for path in paths]
        for number, size in enumerate(self.sizes, 1):
            item = QLabel(str(number))
            item.setAlignment(Qt.AlignmentFlag.AlignCenter)
            item.setFixedSize(size)
            self.labels.append(item)
            self.layout.addWidget(item, alignment=Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self.layout.activate()
        self.jump(index)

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

    def update_visible(self):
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
            self.labels[i].setPixmap(QPixmap())
            self.labels[i].setText(str(i + 1))
        for i in wanted - self.loaded:
            pixmap = read_pixmap(self.paths[i], self.sizes[i])
            self.labels[i].setPixmap(pixmap)
            if pixmap.isNull():
                self.labels[i].setText("Không mở được trang này.")
        self.loaded = wanted
        if self.jumping:
            return
        if (not bar.maximum()
                or start in (bar.minimum(), bar.maximum()) and
                edges[self.anchor][0] < end and edges[self.anchor][1] >= start):
            return
        index = min(range(len(edges)), key=lambda i: max(edges[i][0] - marker, marker - edges[i][1], 0))
        self.anchor = index
        self.changed(index)
