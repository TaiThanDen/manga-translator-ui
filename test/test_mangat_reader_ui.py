import _bootstrap  # noqa: F401

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PyQt6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QPointF, QSettings, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QEnterEvent, QImage, QNativeGestureEvent, QPalette, QPointingDevice
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QAbstractButton, QApplication, QWidget
from qfluentwidgets import Theme, qconfig, setTheme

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
        for patcher in (patch.dict("os.environ", {"MANGAT_LIBRARY_SETTINGS_DIR": str(root / "settings")}),
                        patch.object(mangat_store, "ROOT", root),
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

    def test_reader_settings_uses_app_theme_over_desktop_palette(self):
        reader = self.reader
        self.addCleanup(self.app.setPalette, self.app.palette())
        self.addCleanup(setTheme, qconfig.theme, save=False)
        desktop_palette = self.app.palette()
        desktop_palette.setColor(QPalette.ColorRole.Window, QColor("#232323"))
        self.app.setPalette(desktop_palette)
        reader.open_reader_settings(1)
        for theme in (Theme.LIGHT, Theme.DARK):
            with self.subTest(theme=theme):
                setTheme(theme, save=False)
                self.app.processEvents()
                surface = reader.reader_settings.grab().toImage().pixelColor(12, 75)
                if theme == Theme.LIGHT:
                    self.assertGreater(surface.lightness(), 220)
                else:
                    self.assertLess(surface.lightness(), 80)
        reader.reader_settings.accept()

    def test_sidebar_background_stays_white_on_hover_after_switching_to_light(self):
        self.addCleanup(self.app.setPalette, self.app.palette())
        self.addCleanup(setTheme, qconfig.theme, save=False)
        desktop_palette = self.app.palette()
        desktop_palette.setColor(QPalette.ColorRole.Window, QColor("#232323"))
        self.app.setPalette(desktop_palette)
        sidebar = self.reader.reader_tools.widget()
        corner = QPointF(7, 24)
        setTheme(Theme.DARK, save=False)
        self.app.processEvents()
        self.assertLess(sidebar.grab().toImage().pixelColor(corner.toPoint()).lightness(), 80)
        setTheme(Theme.LIGHT, save=False)
        self.app.processEvents()
        self.assertEqual(sidebar.grab().toImage().pixelColor(corner.toPoint()).name(), "#ffffff")
        enter = QEnterEvent(corner, corner, QPointF(sidebar.mapToGlobal(corner.toPoint())))
        QCoreApplication.sendEvent(sidebar, enter)
        QTest.qWait(160)
        self.assertEqual(sidebar.grab().toImage().pixelColor(corner.toPoint()).name(), "#ffffff")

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

    def test_segment_click_and_reader_margins(self):
        reader = self.reader
        progress = reader.reading_progress
        goal = QPoint(progress.width() * 7 // 10, progress.height() - 2)
        QTest.mouseMove(progress, goal)
        QTest.mouseClick(progress, Qt.MouseButton.LeftButton, pos=goal)
        self.assertEqual(reader.index, 3)
        self.assertEqual(progress.hover_page, 3)
        QCoreApplication.sendEvent(progress, QEvent(QEvent.Type.Leave))
        self.assertIsNone(progress.hover_page)

        reader.toggle_reader_tools()
        QTest.qWait(40)
        viewport = reader.scroll.viewport()
        bounds = reader.reader_image_bounds()
        y = bounds.center().y()
        self.assertGreater(bounds.left(), 1)
        for x, page in ((1, 2), (viewport.width() - 2, 3)):
            QTest.mouseClick(reader.image, Qt.MouseButton.LeftButton,
                             pos=reader.image.mapFrom(viewport, QPoint(x, y)))
            self.assertEqual(reader.index, page)
        QTest.mouseClick(reader.image, Qt.MouseButton.LeftButton, pos=reader.image.rect().center())
        self.assertTrue(reader.reader_tools.isVisible())
        self.assertEqual(reader.index, 3)

    def test_native_pinch_scales_paged_and_continuous_images(self):
        reader = self.reader
        for mode in ("single", "vertical"):
            reader.mode.setCurrentIndex(reader.mode.findData(mode))
            reader.set_reader_zoom(1.0)
            QTest.qWait(60)
            area = reader.surface.currentWidget()
            viewport = area.viewport()
            local = viewport.rect().center()
            width = reader.reader_image_bounds().width() if mode == "single" else reader.strip.sizes[0].width()
            event = QNativeGestureEvent(
                Qt.NativeGestureType.ZoomNativeGesture, QPointingDevice.primaryPointingDevice(),
                2, QPointF(local), QPointF(viewport.mapTo(reader.window, local)),
                QPointF(viewport.mapToGlobal(local)), 0.5, QPointF(),
            )
            QCoreApplication.sendEvent(viewport, event)
            QTest.qWait(70)
            self.assertEqual(reader.reader_zoom, 1.5)
            self.assertEqual(reader.index, 0)
            actual = reader.reader_image_bounds().width() if mode == "single" else reader.strip.sizes[0].width()
            self.assertGreater(actual, width)

    def test_fullscreen_uses_existing_window_and_restores_reader_chrome(self):
        reader = self.reader
        reader.show_page(2)
        QTest.keyClick(reader.reader_page, Qt.Key.Key_F11)
        self.app.processEvents()
        self.assertTrue(reader.window.isFullScreen())
        self.assertTrue(reader.library_toolbar.isHidden())
        self.assertTrue(reader.tabs.pivot.isHidden())
        self.assertTrue(reader.reader_tools.isHidden())
        self.assertTrue(reader.reading_progress.isVisible())
        self.assertEqual(reader.index, 2)
        QTest.keyClick(reader.reader_page, Qt.Key.Key_Escape)
        self.app.processEvents()
        self.assertFalse(reader.window.isFullScreen())
        self.assertTrue(reader.library_toolbar.isVisible())
        self.assertTrue(reader.tabs.pivot.isVisible())
        self.assertTrue(reader.reader_tools.isVisible())
        self.assertEqual(reader.index, 2)

    def test_new_series_defaults_to_rag_and_free_translation(self):
        from unittest.mock import Mock

        reader = self.reader
        reader.logic.get_config = lambda: SimpleNamespace(translator=SimpleNamespace(translator="gemini_hq"))
        reader.logic.start_library_translation = Mock(return_value=False)
        reader.target.setCurrentIndex(reader.target.findData("VIN"))
        with patch.object(mangat_library.continuation, "continuation_context", return_value=[]):
            reader.translate()

        self.assertTrue(reader.scene_translation.isChecked())
        first = reader.logic.start_library_translation.call_args
        self.assertTrue(first.kwargs["scene_translation"])
        self.assertEqual(first.kwargs["rag_work"], "work")
        reader.save_scene_translation(False)
        with patch.object(mangat_library.continuation, "continuation_context", return_value=[]):
            reader.translate()
        second = reader.logic.start_library_translation.call_args
        self.assertFalse(second.kwargs["scene_translation"])
        self.assertEqual(second.kwargs["rag_work"], "")
