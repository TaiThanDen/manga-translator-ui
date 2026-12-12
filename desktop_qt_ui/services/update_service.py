"""Background MangaT release checks for the desktop UI."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

from packaging.version import InvalidVersion, Version
from PyQt6.QtCore import QObject, QThread, pyqtSignal, pyqtSlot

REPOSITORY_URL = "https://github.com/TaiThanDen/MangaT"
LATEST_RELEASE_API = "https://api.github.com/repos/TaiThanDen/MangaT/releases/latest"
INSTALLER_NAMES = {"win32": "MangaT-Setup-x64.exe", "linux": "mangat_amd64.deb"}
CHUNK_SIZE = 1024 * 1024


@dataclass(frozen=True)
class ReleaseInstaller:
    name: str
    url: str
    size: int
    sha256: str


@dataclass(frozen=True)
class UpdateInfo:
    current_version: str
    latest_version: str
    release_url: str
    release_notes: str
    installer: ReleaseInstaller | None = None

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
    """Read the latest published stable release from the distribution repository."""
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
    try:
        version = Version(tag)
    except InvalidVersion:
        return no_release
    if version.is_prerelease or version.is_devrelease:
        return no_release
    return UpdateInfo(
        current_version=current_version,
        latest_version=str(version),
        release_url=f"{REPOSITORY_URL}/releases/tag/{quote(tag, safe='')}",
        release_notes=release.get("body") or "",
        installer=_release_installer(release.get("assets", []), tag, sys.platform),
    )


def _release_installer(assets, tag: str, platform: str) -> ReleaseInstaller | None:
    name = INSTALLER_NAMES.get(platform)
    if name is None or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
        return None
    url = f"{REPOSITORY_URL}/releases/download/{tag}/{name}"
    for asset in assets:
        if asset.get("name") != name or asset.get("browser_download_url") != url:
            continue
        size = asset.get("size")
        digest = asset.get("digest") or ""
        if (
            asset.get("state") == "uploaded"
            and type(size) is int and size > 0
            and re.fullmatch(r"sha256:[a-f0-9]{64}", digest)
        ):
            return ReleaseInstaller(name, url, size, digest.removeprefix("sha256:"))
    return None


def installed_update_command() -> tuple[Path, ...] | None:
    entry = os.environ.get("MANGAT_INSTALLED_ENTRY")
    if not entry:
        return None
    bundle = Path(entry).absolute().parent
    if sys.platform == "win32":
        command = (bundle / "MangaTUpdater.exe", bundle / "MangaT.exe")
    elif sys.platform == "linux" and bundle == Path("/usr/lib/mangat"):
        command = (Path("/usr/bin/python3"), bundle / "mangat_updater.py", Path("/usr/bin/mangat"))
        if not Path("/usr/bin/pkexec").is_file():
            return None
    else:
        return None
    return command if all(path.is_file() for path in command) else None


class _InstallerRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != "https" or target.netloc not in {
            "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com",
        }:
            raise OSError("Unexpected download redirect from GitHub")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download_installer(installer: ReleaseInstaller, target: Path, progress, cancelled: Event):
    request = Request(installer.url, headers={"User-Agent": "MangaT"})
    digest = hashlib.sha256()
    received = 0
    last_percent = -1
    opener = build_opener(_InstallerRedirect())
    with opener.open(request, timeout=15) as response, target.open("xb") as output:
        while not cancelled.is_set():
            chunk = response.read1(min(CHUNK_SIZE, installer.size - received + 1))
            if not chunk:
                break
            received += len(chunk)
            if received > installer.size:
                break
            digest.update(chunk)
            output.write(chunk)
            percent = received * 100 // installer.size
            if percent != last_percent:
                progress(percent)
                last_percent = percent
    if cancelled.is_set():
        return False
    if received != installer.size or digest.hexdigest() != installer.sha256:
        raise OSError("The installer size or SHA-256 does not match the GitHub release")
    return True


class InstallerDownload(QThread):
    progress = pyqtSignal(int)

    def __init__(self, installer: ReleaseInstaller, parent=None):
        super().__init__(parent)
        self.installer = installer
        self.cancelled = Event()
        self.path: Path | None = None
        self.error = ""

    def run(self):
        directory = None
        try:
            directory = Path(tempfile.mkdtemp(prefix="mangat-update-"))
            target = directory / self.installer.name
            if download_installer(self.installer, target, self.progress.emit, self.cancelled):
                self.path = target
        except Exception as exc:
            self.error = str(exc)
        finally:
            if directory is not None and self.path is None:
                shutil.rmtree(directory, ignore_errors=True)


def install_after_close(window, target: Path, info: UpdateInfo) -> bool:
    """Arm the platform updater only after the normal window close succeeds."""
    command = installed_update_command()
    if command is None or info.installer is None:
        raise OSError("MangaT updater is unavailable")
    marker = target.parent / "ready"
    with marker.open("xb", buffering=0) as ready:
        if sys.platform == "win32":
            helper = target.parent / command[0].name
            shutil.copyfile(command[0], helper)
            command = (helper, *command[1:])
            process_options = {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
        else:
            command = (command[0], "-I", *command[1:])
            process_options = {"start_new_session": True}
        process = subprocess.Popen(
            [*map(str, command), str(target), info.installer.sha256, info.latest_version, str(os.getpid())],
            cwd=target.parent, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, **process_options,
        )
        try:
            if window.close():
                ready.write(b"1")
                return True
        except BaseException:
            _stop_updater(process)
            raise
        _stop_updater(process)
        return False


def _stop_updater(process):
    if process.poll() is None:
        process.terminate()
    process.wait(timeout=3)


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
