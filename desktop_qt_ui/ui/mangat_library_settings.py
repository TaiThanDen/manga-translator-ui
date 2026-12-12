"""MangaT's library location controls in desktop Settings."""

import logging
import sqlite3

from PyQt6.QtCore import Qt, QTimer, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QMessageBox, QVBoxLayout
from qfluentwidgets import BodyLabel, CaptionLabel, CardWidget, IndeterminateProgressBar, PushButton, StrongBodyLabel

from desktop_qt_ui.mangat_library_location import LibraryLocationError, move_library, open_existing_library
from desktop_qt_ui.mangat_store import LibraryBusy, LibraryUnavailable, library_root


TITLE = "Library storage location"
BUSY = "Wait for translation, downloads, or library tasks to finish, then try again."
UNAVAILABLE = "Cannot access the MangaT library. Check the drive and write permissions."
logger = logging.getLogger(__name__)


class CopyProgress(QDialog):
    def reject(self):
        # A copy may be publishing its verified result. Leave it running until it finishes.
        pass


class LibraryLocationCard(CardWidget):
    def __init__(self, parent, translate):
        super().__init__(parent)
        self._t = translate
        self.library = None
        layout = QVBoxLayout(self)
        self.title = StrongBodyLabel(self)
        layout.addWidget(self.title)
        self.hint = BodyLabel(self)
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.path = CaptionLabel(self)
        self.path.setTextFormat(Qt.TextFormat.PlainText)
        self.path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.path.setWordWrap(True)
        layout.addWidget(self.path)
        self.feedback = BodyLabel(self)
        self.feedback.setTextFormat(Qt.TextFormat.PlainText)
        self.feedback.setWordWrap(True)
        layout.addWidget(self.feedback)
        actions = QHBoxLayout()
        self.open_button = PushButton(self)
        self.move_button = PushButton(self)
        self.restore_button = PushButton(self)
        self.open_button.clicked.connect(self.open_folder)
        self.move_button.clicked.connect(self.choose_destination)
        self.restore_button.clicked.connect(lambda: self.choose_destination(existing=True))
        for button in (self.open_button, self.move_button, self.restore_button):
            actions.addWidget(button)
        actions.addStretch()
        layout.addLayout(actions)
        self.refresh()

    def refresh_texts(self):
        self.title.setText(self._t(TITLE))
        self.hint.setText(self._t(
            "Stores manga, images, and reading data for the reader and browser extension. "
            "Regular file translations use the Output Directory setting."
        ))
        self.open_button.setText(self._t("Open library folder"))
        self.move_button.setText(self._t("Move library…"))
        self.restore_button.setText(self._t("Open existing library…"))
        self.show_feedback(self.feedback_key, **self.feedback_values)

    def attach_library(self, library):
        self.library = library
        library.availability_changed.connect(self.refresh)
        self.refresh()

    def refresh(self, *_):
        error = UNAVAILABLE if self.library and self.library.location_error else ""
        try:
            root = library_root(require_available=False)
        except OSError:
            root = None
            error = "Could not read the saved library location."
        self.path.setText(str(root) if root else "")
        self.open_button.setEnabled(bool(root and root.is_dir() and not error))
        self.move_button.setEnabled(bool(self.library and not error))
        self.restore_button.setEnabled(self.library is not None)
        self.show_feedback(error)

    def show_feedback(self, key, **values):
        self.feedback_key = key
        self.feedback_values = values
        self.feedback.setText(self._t(key, **values) if key else "")
        self.feedback.setVisible(bool(key))

    def open_folder(self):
        try:
            root = library_root()
            if not root.is_dir() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(root))):
                raise OSError()
        except OSError:
            self.show_feedback("Could not open the folder. Check the drive and access permissions.")

    def choose_destination(self, *, existing=False):
        if self.library.location_busy():
            self.show_feedback(BUSY)
            return
        try:
            current = library_root(require_available=False)
        except OSError:
            current = None
        label = (self._t("Choose an existing library folder") if existing else
                 self._t("Choose an empty folder for the library"))
        destination = QFileDialog.getExistingDirectory(self, label, str(current) if current and current.is_dir() else "")
        if not destination:
            return
        question = (self._t("Use the library saved in this folder?") if existing else
                    self._t("Copy the entire library to this folder? The original will be kept."))
        if QMessageBox.question(self, self._t(TITLE), question) != QMessageBox.StandardButton.Yes:
            return
        # The folder picker and confirmation run their own event loops. A job may have started.
        if self.library.location_busy():
            self.show_feedback(BUSY)
            return
        self.change_location(destination, existing=existing)

    def change_location(self, destination, *, existing):
        self.library.changing_location = True
        dialog = CopyProgress(self)
        dialog.setWindowTitle(self._t(TITLE))
        dialog.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        layout = QVBoxLayout(dialog)
        layout.addWidget(BodyLabel(self._t("Checking the library…") if existing else
                                   self._t("Copying and verifying the library…"), dialog))
        layout.addWidget(IndeterminateProgressBar(dialog))
        timer = QTimer(dialog)
        try:
            if existing:
                future = self.library.executor.submit(open_existing_library, destination)
            else:
                settings = self.library.settings
                settings.beginGroup("lastRead")
                try:
                    history = {work: settings.value(work) for work in settings.childKeys()}
                finally:
                    settings.endGroup()
                future = self.library.executor.submit(move_library, destination, history=history)
            timer.timeout.connect(lambda: dialog.accept() if future.done() else None)
            timer.start(100)
            dialog.exec()
            changed = future.result()
            self.library.reload_location(reopen=not existing)
        except LibraryLocationError as error:
            self.show_feedback(error.key, **error.values)
        except LibraryBusy:
            self.show_feedback(BUSY)
        except LibraryUnavailable:
            self.show_feedback(UNAVAILABLE)
        except (OSError, ValueError, sqlite3.Error):
            logger.exception("Could not change the library location")
            self.show_feedback("Could not change the library location. Check the selected folder and permissions.")
        else:
            self.refresh()
            if changed is False:
                self.show_feedback("This folder is already in use.")
                return
            if not self.library.location_error:
                self.show_feedback(
                    "Opened the selected library." if existing else "Library moved. The original remains in its previous folder."
                )
        finally:
            timer.stop()
            self.library.changing_location = False
