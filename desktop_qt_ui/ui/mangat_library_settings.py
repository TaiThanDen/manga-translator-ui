"""MangaT's library location controls in desktop Settings."""

import sqlite3

from PyQt6.QtCore import Qt, QTimer, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QMessageBox, QVBoxLayout
from qfluentwidgets import BodyLabel, CaptionLabel, CardWidget, IndeterminateProgressBar, PushButton, StrongBodyLabel

from desktop_qt_ui.mangat_library_location import move_library, open_existing_library
from desktop_qt_ui.mangat_store import library_root


TITLE = "Vị trí lưu thư viện"
BUSY = "Hãy đợi tác vụ dịch, tải hoặc xử lý thư viện hoàn tất rồi thử lại."


class CopyProgress(QDialog):
    def reject(self):
        # A copy may be publishing its verified result. Leave it running until it finishes.
        pass


class LibraryLocationCard(CardWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.library = None
        layout = QVBoxLayout(self)
        layout.addWidget(StrongBodyLabel(TITLE, self))
        hint = BodyLabel(
            "Lưu truyện, ảnh và dữ liệu đọc của trình đọc và tiện ích trình duyệt. "
            "Bản dịch tệp thông thường vẫn dùng mục Thư mục đầu ra.", self
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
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
        self.open_button = PushButton("Mở thư mục", self)
        self.move_button = PushButton("Chuyển thư viện…", self)
        self.restore_button = PushButton("Mở thư viện có sẵn…", self)
        self.open_button.clicked.connect(self.open_folder)
        self.move_button.clicked.connect(self.choose_destination)
        self.restore_button.clicked.connect(lambda: self.choose_destination(existing=True))
        for button in (self.open_button, self.move_button, self.restore_button):
            actions.addWidget(button)
        actions.addStretch()
        layout.addLayout(actions)
        self.refresh()

    def attach_library(self, library):
        self.library = library
        library.availability_changed.connect(self.refresh)
        self.refresh()

    def refresh(self, *_):
        error = self.library.location_error if self.library else ""
        try:
            root = library_root(require_available=False)
        except OSError as exc:
            root = None
            error = str(exc)
        self.path.setText(str(root) if root else "")
        self.open_button.setEnabled(bool(root and root.is_dir() and not error))
        self.move_button.setEnabled(bool(self.library and not error))
        self.restore_button.setEnabled(self.library is not None)
        self.show_feedback(error)

    def show_feedback(self, message):
        self.feedback.setText(message)
        self.feedback.setVisible(bool(message))

    def open_folder(self):
        try:
            root = library_root()
            if not root.is_dir() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(root))):
                raise OSError()
        except OSError:
            self.show_feedback("Không mở được thư mục. Kiểm tra ổ đĩa và quyền truy cập.")

    def choose_destination(self, *, existing=False):
        if self.library.location_busy():
            self.show_feedback(BUSY)
            return
        try:
            current = library_root(require_available=False)
        except OSError:
            current = None
        label = "Chọn thư mục thư viện có sẵn" if existing else "Chọn thư mục trống để chuyển thư viện"
        destination = QFileDialog.getExistingDirectory(self, label, str(current) if current and current.is_dir() else "")
        if not destination:
            return
        question = ("Dùng thư viện đã lưu trong thư mục này?" if existing else
                    "Sao chép toàn bộ thư viện vào thư mục này? Bản cũ sẽ được giữ lại.")
        if QMessageBox.question(self, TITLE, question) != QMessageBox.StandardButton.Yes:
            return
        # The folder picker and confirmation run their own event loops. A job may have started.
        if self.library.location_busy():
            self.show_feedback(BUSY)
            return
        self.change_location(destination, existing=existing)

    def change_location(self, destination, *, existing):
        self.library.changing_location = True
        dialog = CopyProgress(self)
        dialog.setWindowTitle(TITLE)
        dialog.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        layout = QVBoxLayout(dialog)
        layout.addWidget(BodyLabel("Đang kiểm tra thư viện…" if existing else
                                   "Đang sao chép và kiểm tra thư viện…", dialog))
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
        except (OSError, ValueError, sqlite3.Error) as error:
            self.show_feedback(f"Không thể đổi vị trí thư viện. {error}")
        else:
            self.refresh()
            if changed is False:
                self.show_feedback("Thư mục này đang được dùng.")
                return
            self.show_feedback(self.library.location_error or (
                "Đã mở thư viện đã chọn." if existing else "Đã chuyển thư viện. Bản cũ vẫn còn ở thư mục trước đó."
            ))
        finally:
            timer.stop()
            self.library.changing_location = False
