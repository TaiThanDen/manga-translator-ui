"""Run the bundled Libraries.dev WaveController over Reader page snapshots."""

from json import dumps
import logging
from pathlib import Path
from time import monotonic

from PyQt6.QtCore import QBuffer, QIODevice, QObject, QSize, QTimer, Qt, QUrl
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QApplication


ASSETS = Path(__file__).with_name("libraries_dev")
STARTUP_TIMEOUT = 4.0
PLAY_TIMEOUT = 5.0
MAX_SNAPSHOT_EDGE = 1600
logger = logging.getLogger(__name__)


def web_wave_available():
    # Qt's offscreen and minimal plugins cannot composite Chromium's output.
    return (QApplication.platformName() not in {"offscreen", "minimal"}
            and (ASSETS / "dist" / "waves.js").is_file())


def rect_values(rect):
    return [rect.x(), rect.y(), rect.width(), rect.height()]


class WebWave(QObject):
    def __init__(self, overlay, effects, finished):
        from PyQt6.QtWebEngineWidgets import QWebEngineView

        super().__init__(overlay)
        self.finished = finished
        self.closed = False
        self.start_failed = False
        self.view = QWebEngineView(overlay)
        self.view.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.view.page().setBackgroundColor(QColor(Qt.GlobalColor.transparent))
        self.view.setGeometry(overlay.rect())
        self.view.raise_()
        self.view.show()

        self.pages = {}
        for number, (key, effect) in enumerate(effects.items()):
            snapshot = effect.pixmap.copy(effect.source)
            if max(snapshot.width(), snapshot.height()) > MAX_SNAPSHOT_EDGE:
                snapshot = snapshot.scaled(
                    QSize(MAX_SNAPSHOT_EDGE, MAX_SNAPSHOT_EDGE), Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            buffer = QBuffer()
            buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            if snapshot.save(buffer, "PNG"):
                self.pages[key] = {
                    "id": str(number),
                    "bounds": rect_values(effect.bounds),
                    "src": "data:image/png;base64," + bytes(buffer.data().toBase64()).decode("ascii"),
                }

        self.active = set(self.pages)
        self.loaded = False
        self.playing_at = None
        self.checking = False
        self.deadline = monotonic() + STARTUP_TIMEOUT
        self.timer = QTimer(self)
        self.timer.setInterval(60)
        self.timer.timeout.connect(self.poll)
        self.timer.start()
        self.view.loadFinished.connect(self.prepare)
        self.view.renderProcessTerminated.connect(self.renderer_terminated)
        self.view.load(QUrl.fromLocalFile(str(ASSETS / "waves.html")))

    def prepare(self, succeeded):
        if self.closed:
            return
        if not succeeded:
            self.close("could not load bundled page")
            return
        if not self.active:
            self.close()
            return
        pages = [page for key, page in self.pages.items() if key in self.active]
        self.view.page().runJavaScript(f"window.prepareReaderWaves({dumps(pages)})")
        self.loaded = True
        self.poll()

    def poll(self):
        if not self.active:
            self.close()
        elif monotonic() >= self.deadline:
            self.close("animation timed out" if self.playing_at else "renderer startup timed out")
        elif self.loaded and not self.checking:
            self.checking = True
            self.view.page().runJavaScript("window.readerWaveStatus?.()", self.update_status)

    def update_status(self, status):
        if self.closed:
            return
        self.checking = False
        if not isinstance(status, dict):
            self.close("bundled script did not initialize")
            return
        if self.playing_at is None:
            if status.get("reducedMotion"):
                self.close()
                return
            if status["ready"]:
                self.playing_at = monotonic()
                self.deadline = self.playing_at + PLAY_TIMEOUT
                self.view.page().runJavaScript("window.playReaderWaves()")
            elif status["prepared"]:
                self.close("WebGL2 or image capture unavailable")
            return
        running = set(status["active"])
        ended = {key for key in self.active if self.pages[key]["id"] not in running}
        if ended:
            self.active.difference_update(ended)
            self.finished(self, ended)
            if self.active:
                self.update_positions({})
            else:
                self.close()

    def update_positions(self, effects):
        if self.closed:
            return
        self.view.setGeometry(self.parent().rect())
        for key in self.active & effects.keys():
            self.pages[key]["bounds"] = rect_values(effects[key].bounds)
        if self.loaded:
            positions = {self.pages[key]["id"]: self.pages[key]["bounds"] for key in self.active}
            self.view.page().runJavaScript(f"window.positionReaderWaves({dumps(positions)})")

    def sync(self, effects):
        self.active.intersection_update(key for key, effect in effects.items() if effect.finished is None)
        if self.active:
            self.update_positions(effects)
        else:
            self.close()

    def renderer_terminated(self, status, exit_code):
        self.close(f"renderer exited ({status.name}, {exit_code})")

    def close(self, reason=None):
        if self.closed:
            return
        self.closed = True
        self.start_failed = reason is not None and self.playing_at is None
        self.timer.stop()
        self.view.hide()
        self.view.deleteLater()
        if reason:
            logger.warning("MangaT wave stopped: %s", reason)
        self.finished(self, self.active)
        self.deleteLater()
