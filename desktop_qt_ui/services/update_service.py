"""Background MangaT release checks for the desktop UI."""
from __future__ import annotations

import json
from dataclasses import dataclass
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from packaging.version import InvalidVersion, Version
from PyQt6.QtCore import QObject, QThread, pyqtSignal, pyqtSlot

REPOSITORY_URL = "https://github.com/TaiThanDen/manga-translator-ui"
LATEST_RELEASE_API = "https://api.github.com/repos/TaiThanDen/manga-translator-ui/releases/latest"


@dataclass(frozen=True)
class UpdateInfo:
    current_version: str
    latest_version: str
    release_url: str
    release_notes: str

    @property
    def is_update_available(self) -> bool:
        return compare_versions(self.latest_version, self.current_version) > 0


def compare_versions(left: str, right: str) -> int:
    """Compare release versions, returning zero for an unknown version."""
    try:
        left_version = Version(left)
        right_version = Version(right)
    except InvalidVersion:
        return 0
    return (left_version > right_version) - (left_version < right_version)


def fetch_latest_release(current_version: str, timeout: float = 10.0) -> UpdateInfo:
    """Read the latest published stable release from the MangaT runtime fork."""
    request = Request(
        LATEST_RELEASE_API,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "MangaT"},
    )
    no_release = UpdateInfo(current_version, "", "", "")
    try:
        with urlopen(request, timeout=timeout) as response:
            release = json.load(response)
    except HTTPError as error:
        if error.code == 404:
            return no_release
        raise

    if release.get("draft") or release.get("prerelease"):
        return no_release
    tag = release["tag_name"]
    latest_version = str(Version(tag))
    return UpdateInfo(
        current_version=current_version,
        latest_version=latest_version,
        release_url=f"{REPOSITORY_URL}/releases/tag/{quote(tag, safe='')}",
        release_notes=release.get("body") or "",
    )


class _UpdateWorker(QObject):
    finished = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, current_version: str):
        super().__init__()
        self.current_version = current_version

    @pyqtSlot()
    def run(self):
        try:
            self.finished.emit(
                fetch_latest_release(self.current_version)
            )
        except Exception as exc:
            self.failed.emit(str(exc))


class UpdateChecker(QObject):
    """Run one release check without blocking the Qt event loop."""

    check_finished = pyqtSignal(object)
    check_failed = pyqtSignal(str)
    checking_changed = pyqtSignal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._thread: QThread | None = None
        self._worker: _UpdateWorker | None = None

    def check(self, current_version: str):
        if self._thread is not None and self._thread.isRunning():
            return False
        self._worker = _UpdateWorker(current_version)
        self._thread = QThread(self)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.finished.connect(self._on_finished)
        self._worker.failed.connect(self._on_failed)
        self._worker.finished.connect(self._thread.quit)
        self._worker.failed.connect(self._thread.quit)
        self._worker.finished.connect(self._worker.deleteLater)
        self._worker.failed.connect(self._worker.deleteLater)
        self._thread.finished.connect(self._on_thread_finished)
        self._thread.finished.connect(self._thread.deleteLater)
        self.checking_changed.emit(True)
        self._thread.start()
        return True

    def _on_finished(self, info: UpdateInfo):
        self.check_finished.emit(info)

    def _on_failed(self, message: str):
        self.check_failed.emit(message)

    def _on_thread_finished(self):
        self._thread = None
        self._worker = None
        self.checking_changed.emit(False)

    def stop(self):
        if self._thread is not None and self._thread.isRunning():
            self._thread.quit()
            self._thread.wait(1000)
        self._thread = None
        self._worker = None
