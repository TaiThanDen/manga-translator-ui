import _bootstrap  # noqa: F401

import ast
import json
from pathlib import Path
from string import Formatter
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import QApplication, QDialogButtonBox, QFileDialog, QLabel

from desktop_qt_ui.ui import mangat_i18n
from services.i18n_service import I18nManager
from ui.qt_localization import VietnameseQtTranslator

LOCALE = Path(mangat_i18n.LOCALE_DIR) / "vi_VN.json"


class I18nTests(unittest.TestCase):
    def test_locale_file_is_valid_flat_string_map(self):
        data = json.loads(LOCALE.read_text(encoding="utf-8"))
        self.assertTrue(data)
        self.assertTrue(all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()))

    def test_desktop_catalog_covers_english_keys_and_preserves_format_fields(self):
        english = json.loads(LOCALE.with_name("en_US.json").read_text(encoding="utf-8"))
        vietnamese = mangat_i18n.load()
        formatter = Formatter()

        def format_fields(text):
            return sorted(
                (field, spec, conversion or "")
                for _, field, spec, conversion in formatter.parse(text)
                if field is not None
            )

        for key, text in english.items():
            with self.subTest(key=key):
                self.assertTrue(vietnamese[key].strip())
                self.assertEqual(format_fields(vietnamese[key]), format_fields(text))

    def test_desktop_translation_calls_have_vietnamese_entries(self):
        missing = []
        desktop = LOCALE.parent.parent
        vietnamese = mangat_i18n.load()
        for source in desktop.rglob("*.py"):
            tree = ast.parse(source.read_text(encoding="utf-8"))
            for call in ast.walk(tree):
                if not isinstance(call, ast.Call) or not call.args:
                    continue
                name = getattr(call.func, "attr", getattr(call.func, "id", ""))
                if name not in {"_t", "_tr", "translate_ui"}:
                    continue
                key = call.args[0]
                if isinstance(key, ast.Constant) and isinstance(key.value, str) and key.value not in vietnamese:
                    missing.append(f"{source.relative_to(desktop)}:{call.lineno}: {key.value}")
        self.assertEqual(missing, [])

    def test_desktop_language_switch_and_auto_detection(self):
        manager = I18nManager(config_language="en_US")
        self.assertEqual(manager.get_available_locales()["vi_VN"].name, "Tiếng Việt")
        self.assertEqual(manager.translate("About Application"), "About Application")
        self.assertTrue(manager.set_locale("vi_VN"))
        self.assertEqual(manager.translate("About Application"), "Giới thiệu ứng dụng")
        self.assertEqual(
            manager.translate("Current Version: {version}", version="3.0.4"),
            "Phiên bản hiện tại: 3.0.4",
        )

        with patch("locale.getdefaultlocale", return_value=("vi", "UTF-8")):
            self.assertEqual(I18nManager().get_current_locale(), "vi_VN")

    def test_missing_vietnamese_entry_uses_english_label(self):
        with TemporaryDirectory() as tmp:
            for code, label in (("en_US", "English label"), ("zh_CN", "中文标签")):
                Path(tmp, f"{code}.json").write_text(
                    json.dumps({"example": label}), encoding="utf-8"
                )
            manager = I18nManager(locale_dir=tmp, config_language="vi_VN")
            self.assertEqual(manager.translate("example"), "English label")

    def test_qt_dialog_controls_and_missing_source_are_translated_correctly(self):
        app = QApplication.instance() or QApplication([])
        translator = VietnameseQtTranslator(mangat_i18n.load())
        self.assertTrue(app.installTranslator(translator))
        self.addCleanup(app.removeTranslator, translator)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.assertEqual(buttons.button(QDialogButtonBox.StandardButton.Cancel).text(), "Hủy")
        dialog = QFileDialog(options=QFileDialog.Option.DontUseNativeDialog)
        self.assertIn("Tên tệp:", {label.text().replace("&", "") for label in dialog.findChildren(QLabel)})
        self.assertEqual(QCoreApplication.translate("QFileDialog", "Unmapped text"), "Unmapped text")

    def test_reader_displays_language_names_without_changing_codes(self):
        self.assertEqual(mangat_i18n.language_name("en"), "Tiếng Anh")
        self.assertEqual(mangat_i18n.language_name("zh-hk"), "Tiếng Trung phồn thể")
        self.assertEqual(mangat_i18n.language_name("JPN"), "Tiếng Nhật")
        self.assertEqual(mangat_i18n.language_name("CNR"), "Tiếng Montenegro")
        self.assertEqual(mangat_i18n.language_name("custom-value"), "custom-value")

    def test_known_key_with_values(self):
        text = mangat_i18n.tr("local.imported", title="A", count=3)
        self.assertIn("3 trang", text)

    def test_missing_key_falls_back_to_key(self):
        self.assertEqual(mangat_i18n.tr("no.such.key"), "no.such.key")

    def test_bad_placeholder_does_not_raise(self):
        with TemporaryDirectory() as tmp:
            Path(tmp, "vi_VN.json").write_text('{"k": "{missing}"}', encoding="utf-8")
            self.assertEqual(mangat_i18n.tr("k", directory=tmp, other=1), "{missing}")

    def test_unreadable_locale_returns_key(self):
        with TemporaryDirectory() as tmp:
            self.assertEqual(mangat_i18n.tr("k", directory=tmp), "k")


if __name__ == "__main__":
    unittest.main()
