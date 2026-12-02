import _bootstrap  # noqa: F401

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PyQt6.QtCore import QCoreApplication, QEvent, QObject, QSettings, Qt, pyqtSignal
from PyQt6.QtGui import QImage
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QAbstractButton, QApplication, QWidget

from desktop_qt_ui import mangat_store
from desktop_qt_ui.ui import mangat_library


class ReaderLogic(QObject):
    file_translated = pyqtSignal(str)
    config_changed = pyqtSignal()

    def get_config(self):
        return SimpleNamespace(translator=SimpleNamespace(translator="none"))


class ReaderUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        settings = QSettings(str(root / "reader.ini"), QSettings.Format.IniFormat)
        for patcher in (patch.object(mangat_store, "ROOT", root),
                        patch.object(mangat_library, "QSettings", return_value=settings)):
            patcher.start()
            self.addCleanup(patcher.stop)

        paths = []
        for index, width in enumerate((400, 400, 850, 400, 400)):
            image = QImage(width, 600, QImage.Format.Format_RGB32)
            image.fill(Qt.GlobalColor.cyan if index % 2 else Qt.GlobalColor.white)
            path = str(root / f"page-{index}.png")
            self.assertTrue(image.save(path))
            paths.append(path)
        with mangat_store.database() as db:
            db.execute("INSERT INTO works (id,title) VALUES ('work','Reader fixture')")
            for chapter in ("1", "2"):
                db.execute("""INSERT INTO chapters (id,work,number,language,groups_text,pages)
                              VALUES (?,'work',?,'ja','Fixture',?)""", (chapter, chapter, json.dumps(paths)))

        window = QWidget()
        self.addCleanup(self.close_window, window)
        logic = ReaderLogic(window)
        logic.config_service = logic
        window.app_logic = logic
        self.reader = mangat_library.Library(window)
        self.reader.timer.stop()
        self.addCleanup(self.reader.executor.shutdown)
        self.addCleanup(self.reader.analysis_executor.shutdown)
        self.reader.resize(980, 620)
        window.resize(980, 620)
        window.show()
        self.reader.show()
        self.assertTrue(self.reader.open_chapter("1"))
        self.app.processEvents()

    def close_window(self, window):
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def click(self, name):
        control = next(widget for widget in self.reader.findChildren(QAbstractButton)
                       if widget.isVisible() and (widget.accessibleName() or widget.text()) == name)
        QTest.mouseClick(control, Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def test_quick_controls_settings_and_reopening(self):
        reader = self.reader
        self.assertGreater(reader.reader_tools.verticalScrollBar().maximum(), 0)
        self.assertFalse(reader.spread_quick.isVisible())
        self.click("Kiểu đọc: Một trang")
        self.assertEqual(reader.mode.currentData(), "double")
        self.assertTrue(reader.spread_quick.isVisible())
        self.click("Cài đặt khung ảnh")
        self.assertTrue(reader.reader_settings.isVisible())
        self.assertEqual(reader.reader_settings_tabs.currentIndex(), 1)
        reader.fit.setCurrentIndex(reader.fit.findData("width"))
        reader.reader_settings.accept()
        self.app.processEvents()
        self.click("Khung ảnh: Vừa chiều rộng")
        self.assertEqual(reader.settings.value("fit"), "height")
        self.click("Cài đặt tiến độ")
        self.assertEqual(reader.reader_settings_tabs.currentIndex(), 0)
        reader.reader_settings.accept()
        self.app.processEvents()
        self.click("Thanh tiêu đề: Hiện tiêu đề")
        self.click("Đóng bảng đọc")
        self.assertTrue(reader.reader_tools.isHidden())
        self.assertTrue(reader.reader_reopen.isVisible())
        self.click("Mở bảng đọc")
        self.assertTrue(reader.reader_tools.isVisible())

    def test_page_anchor_spread_direction_progress_and_chapter_boundary(self):
        reader = self.reader
        reader.show_page(1)
        for mode in ("double", "vertical", "horizontal", "single"):
            reader.mode.setCurrentIndex(reader.mode.findData(mode))
            self.app.processEvents()
            self.assertEqual(reader.index, 1)
        reader.reading_progress.setValue(3)
        self.assertEqual(reader.index, 3)
        reader.show_page(1)
        reader.mode.setCurrentIndex(reader.mode.findData("double"))
        self.assertEqual(reader.groups(), [(0, 1), (2,), (3, 4)])
        reader.direction.setCurrentIndex(reader.direction.findData("rtl"))
        reader.reader_page.setFocus()
        QTest.keyClick(reader.reader_page, Qt.Key.Key_Left)
        self.assertEqual(reader.index, 2)
        QTest.keyClick(reader.reader_page, Qt.Key.Key_O)
        self.assertEqual(reader.spread.currentData(), "offset")
        self.assertEqual(reader.groups(), [(0,), (1,), (2,), (3, 4)])
        reader.progress_mode.setCurrentIndex(reader.progress_mode.findData("light"))
        self.assertTrue(reader.reading_lightbar.isVisible())
        self.assertFalse(reader.reading_progress.isVisible())
        self.assertEqual(reader.reading_lightbar.value(), 3)
        reader.show_page(4)
        reader.move_page(1)
        self.assertEqual((reader.chapter_id, reader.index), ("1", 4))
        reader.chapter_boundary.setCurrentIndex(reader.chapter_boundary.findData("advance"))
        reader.move_page(1)
        self.assertEqual((reader.chapter_id, reader.index), ("2", 0))
        self.assertTrue(reader.open_chapter("1"))
        self.assertEqual(reader.index, 4)
