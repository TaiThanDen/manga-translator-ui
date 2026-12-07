"""Run the bundled img-fx shader in the selected Reader region."""

from base64 import b64encode
from time import monotonic

from PyQt6.QtCore import QObject, QSize, Qt, QUrl
from PyQt6.QtGui import QColor, QImage
from PyQt6.QtWidgets import QApplication

from desktop_qt_ui.ui.mangat_web_wave import ASSETS


class LetteringImageEffect(QObject):
    @staticmethod
    def available():
        platform = QApplication.platformName()
        # Keep a WebEngine child out of the visible Reader's Wayland surface.
        # The Qt mosaic draws the reveal in the same viewport as the wave.
        return (not platform.startswith("wayland") and platform not in {"offscreen", "minimal"}
                and (ASSETS / "dist" / "lettering-image.js").is_file())

    def __init__(self, overlay, bounds):
        from PyQt6.QtWebEngineWidgets import QWebEngineView

        super().__init__(overlay)
        self.view = QWebEngineView(overlay)
        self.view.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.view.page().setBackgroundColor(QColor(Qt.GlobalColor.transparent))
        self.view.setGeometry(bounds)
        self.view.hide()
        self.state = "starting"
        self.deadline = monotonic() + 2.2
        self.pending = False
        self.view.loadFinished.connect(self.loaded)
        self.view.renderProcessTerminated.connect(self.renderer_terminated)
        self.view.load(QUrl.fromLocalFile(str(ASSETS / "lettering-image.html")))

    def loaded(self, succeeded):
        if self.view is None:
            return
        if succeeded:
            self.view.page().runJavaScript("window.letteringImageReset?.()", self.update_state)
        else:
            self.state = "unavailable"

    def prepare(self, bounds):
        self.view.setGeometry(bounds)
        self.deadline = monotonic() + 2.2
        if self.state not in {"starting", "unavailable"}:
            self.state = "starting"
            self.view.page().runJavaScript("window.letteringImageReset?.()", self.update_state)

    def hide(self):
        self.view.hide()

    def renderer_terminated(self, _status, _code):
        self.state = "unavailable"

    def update_state(self, state):
        self.pending = False
        self.state = state or "unavailable"

    def reveal(self, image):
        if max(image.width(), image.height()) > 640:
            image = image.scaled(QSize(640, 640), Qt.AspectRatioMode.KeepAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
        image = image.convertToFormat(QImage.Format.Format_RGBA8888)
        pixels = b64encode(image.constBits().asstring(image.sizeInBytes())).decode("ascii")
        self.deadline = monotonic() + 2
        self.view.page().runJavaScript(
            f'window.letteringImageReveal("{pixels}", {image.width()}, {image.height()})',
            self.update_state,
        )

    def step(self, bounds, visible):
        self.view.setGeometry(bounds)
        self.view.setVisible(visible and self.state != "unavailable" and not bounds.isEmpty())
        if self.view.isVisible():
            self.view.raise_()
        if self.state == "unavailable" or monotonic() >= self.deadline:
            return False
        if self.state not in {"starting", "visible"} and not self.pending:
            self.pending = True
            self.view.page().runJavaScript("window.letteringImageStatus?.()", self.update_state)
        return True

    def close(self):
        if self.view:
            self.view.hide()
            self.view.deleteLater()
            self.view = None
        self.deleteLater()
