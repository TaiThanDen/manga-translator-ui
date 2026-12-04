from PyQt6.QtCore import QTranslator


class VietnameseQtTranslator(QTranslator):
    """Vietnamese strings for the Qt widgets used by the desktop app."""

    _CONTEXTS = frozenset({
        "QAbstractFileIconProvider", "QApplication", "QColorDialog", "QDialogButtonBox",
        "QFileDialog", "QFileSystemModel", "QInputDialog", "QKeySequenceEdit", "QLineEdit", "QMessageBox",
        "QPlatformTheme", "QWidgetTextControl",
        "ColorDialog", "Dialog", "EditMenu", "LineEditMenu", "MessageBox", "MessageBoxBase",
        "NavigationPanel", "PipsPager", "PlainTextEditMenu", "SwitchButton", "TextEditMenu", "TitleBar",
    })

    def __init__(self, catalog, parent=None):
        super().__init__(parent)
        self._strings = {
            key.removeprefix("qt."): value
            for key, value in catalog.items()
            if key.startswith("qt.")
        }

    def isEmpty(self):
        return not self._strings

    def translate(self, context, sourceText, disambiguation=None, n=-1):
        if context in self._CONTEXTS:
            return self._strings.get(sourceText)
        return None
