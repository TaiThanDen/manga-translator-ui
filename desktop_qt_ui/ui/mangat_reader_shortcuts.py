"""Reader-only shortcut settings and dispatch."""

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import QFormLayout, QHBoxLayout, QKeySequenceEdit, QLineEdit, QWidget
from qfluentwidgets import CaptionLabel, PushButton
from ui.widgets.wheel_filter import TopLevelComboBox as ComboBox

from desktop_qt_ui.ui.mangat_i18n import tr


def shortcut_label(sequence):
    text = sequence.toString(QKeySequence.SequenceFormat.PortableText)
    prefix, separator, key = text.rpartition("+")
    arrows = {"Left": "←", "Right": "→", "Up": "↑", "Down": "↓"}
    return prefix + separator + arrows.get(key, key)


class ReaderKeySequenceEdit(QKeySequenceEdit):
    """Keep the key capture field consistent with the Vietnamese Reader."""

    def __init__(self):
        super().__init__()
        self.setMaximumSequenceLength(1)
        self.setAccessibleName("Ghi phím tắt mới")
        self.keySequenceChanged.connect(self.refresh_text)
        self.editingFinished.connect(self.refresh_text)
        self.refresh_text()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.refresh_text()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_text()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.refresh_text()

    def refresh_text(self, *_):
        field = self.findChild(QLineEdit)
        if field is not None:
            field.setPlaceholderText(tr("qt.Press shortcut"))
            field.setText(shortcut_label(self.keySequence()))


class ReaderShortcuts(QWidget):
    def __init__(self, settings, reader, actions, reserved):
        super().__init__()
        self.settings = settings
        self.defaults = {key: [QKeySequence(name) for name in keys] for key, _, keys, _ in actions}
        self.shortcuts = {}
        self.reserved = [QKeySequence(key) for key in reserved]
        form = QFormLayout(self)
        self.action_picker = ComboBox()
        self.action_picker.setAccessibleName("Chọn thao tác để đổi phím")
        form.addRow("Thao tác", self.action_picker)
        self.current = CaptionLabel()
        self.current.setWordWrap(True)
        form.addRow("Phím đang dùng", self.current)
        controls = QHBoxLayout()
        self.editor = ReaderKeySequenceEdit()
        controls.addWidget(self.editor, 1)
        save = PushButton("Gán phím")
        save.clicked.connect(self.save)
        controls.addWidget(save)
        reset = PushButton("Đặt lại")
        reset.clicked.connect(self.reset)
        controls.addWidget(reset)
        form.addRow(controls)
        self.feedback = CaptionLabel()
        self.feedback.setWordWrap(True)
        form.addRow(self.feedback)
        fixed = CaptionLabel("Home / End · Đầu / cuối chương\n"
                             "Page Up / Page Down · Trang trước / sau\n"
                             "Ctrl + cuộn / chụm hai ngón · Zoom   |   Ctrl + 0 · Đặt lại zoom\n"
                             "Esc · Thoát toàn màn hình   |   Alt+← · Quay lại\n"
                             "Khi sửa chữ · Ctrl+Z · Hoàn tác   |   Ctrl+Shift+Z · Làm lại")
        fixed.setWordWrap(True)
        form.addRow(fixed)
        for key, title, _, action in actions:
            shortcut = QShortcut(reader)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(action)
            shortcut.setKeys(self.defaults[key])
            self.shortcuts[key] = shortcut
            self.action_picker.addItem(title, userData=key)
        for key, shortcut in self.shortcuts.items():
            sequence = QKeySequence(settings.value(f"keybinds/{key}", "", type=str))
            if sequence.count() == 1 and not self.conflicts(key, sequence):
                shortcut.setKeys([sequence])
        self.action_picker.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def conflicts(self, key, sequence):
        return sequence in self.reserved or any(
            sequence in self.defaults[other] or sequence in shortcut.keys()
            for other, shortcut in self.shortcuts.items() if other != key
        )

    def refresh(self, *_):
        key = self.action_picker.currentData()
        names = (shortcut_label(sequence) for sequence in self.shortcuts[key].keys())
        self.current.setText(" / ".join(names))
        self.editor.clear()
        self.feedback.clear()

    def save(self):
        key = self.action_picker.currentData()
        sequence = self.editor.keySequence()
        if sequence.isEmpty():
            self.feedback.setText("Nhấn một phím hoặc tổ hợp phím để gán.")
        elif self.conflicts(key, sequence):
            self.feedback.setText("Phím này đã được dùng cho thao tác khác.")
        else:
            self.shortcuts[key].setKeys([sequence])
            self.settings.setValue(f"keybinds/{key}", sequence.toString(QKeySequence.SequenceFormat.PortableText))
            self.refresh()

    def reset(self):
        key = self.action_picker.currentData()
        self.shortcuts[key].setKeys(self.defaults[key])
        self.settings.remove(f"keybinds/{key}")
        self.refresh()
