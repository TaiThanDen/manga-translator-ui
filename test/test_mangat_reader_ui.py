import _bootstrap  # noqa: F401

from concurrent.futures import Future
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PyQt6.QtCore import (
    QAbstractAnimation, QCoreApplication, QEvent, QObject, QPoint, QPointF, QSettings, QTimer, Qt, QTranslator, pyqtSignal,
)
from PyQt6.QtGui import QColor, QEnterEvent, QImage, QKeySequence, QNativeGestureEvent, QPalette, QPointingDevice, QShortcut
from PyQt6.QtQml import QJSValue
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QAbstractButton, QApplication, QLineEdit, QWidget
from qfluentwidgets import Theme, qconfig, setTheme

from desktop_qt_ui import mangat_store
from desktop_qt_ui.ui import mangat_library
from ui.theme import apply_application_theme, get_current_theme, resolve_theme_color


class ReaderLogic(QObject):
    file_translated = pyqtSignal(dict)
    file_translation_progress = pyqtSignal(str, str)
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
        root = Path(temporary.name).resolve()
        settings = QSettings(str(root / "reader.ini"), QSettings.Format.IniFormat)
        settings.setValue("progress", "light")
        settings.setValue("chapterBoundary", "stay")
        settings.setValue("sidebarPinned", True)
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
        window._switch_main_page = Mock()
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
        if name in ("Đóng bảng đọc", "Mở bảng đọc", "Ẩn hoặc hiện bảng đọc"):
            motion = self.reader.reader_panel.motion
            motion.setCurrentTime(motion.duration())
        self.app.processEvents()

    def test_page_tools_open_from_the_heading_and_keep_translation_accessible(self):
        reader = self.reader
        self.assertFalse(reader.page_tools.isVisible())
        self.assertFalse(reader.art_repair_button.isVisible())
        self.assertTrue(reader.translate_button.isVisible())
        header = reader.page_tools_toggle
        QTest.mouseClick(header, Qt.MouseButton.LeftButton, pos=QPoint(24, header.height() // 2))
        reader.page_tools.motion.setCurrentTime(reader.page_tools.motion.duration())
        self.assertTrue(reader.art_repair_button.isVisible())
        self.assertTrue(reader.lettering.toggle.isVisible())
        self.assertTrue(reader.text_button.isVisible())
        self.assertFalse(reader.text_button.isEnabled())
        self.click("Cấu hình API")
        reader.window._switch_main_page.assert_called_once_with("env")
        with mangat_store.database() as db:
            db.execute("INSERT INTO translations VALUES ('1','VIN',0,?)", (reader.pages[0],))
        reader.refresh_versions()
        reader.version.setCurrentIndex(reader.version.findData("VIN"))
        self.assertTrue(reader.text_button.isEnabled())
        self.assertTrue(reader.settings.value("pageToolsOpen", type=bool))
        reader.translation_toggle.click()
        reader.translation_tools.motion.setCurrentTime(reader.translation_tools.motion.duration())
        self.assertTrue(reader.art_repair_button.isVisible())
        self.assertTrue(reader.version.isVisible())
        header.setFocus()
        QTest.keyClick(header, Qt.Key.Key_Space)
        reader.page_tools.motion.setCurrentTime(reader.page_tools.motion.duration())
        self.assertFalse(reader.art_repair_button.isVisible())
        self.assertFalse(reader.settings.value("pageToolsOpen", type=bool))

    def test_translation_page_exposes_preserved_art_notes(self):
        reader = self.reader
        image = Path(reader.pages[0])
        image.with_suffix(".lettering.json").write_text(json.dumps({"regions": [
            {"target_lang": "VIN", "reader_layout_fallback": {"text": "Ha ha!"}},
        ]}), encoding="utf-8")
        with mangat_store.database() as db:
            db.execute("INSERT INTO translations VALUES ('1','VIN',0,?)", (str(image),))
        reader.refresh_versions()
        reader.version.setCurrentIndex(reader.version.findData("VIN"))
        self.assertTrue(reader.text_button.isEnabled())
        with patch("PyQt6.QtWidgets.QDialog.exec", return_value=0), patch.object(
            mangat_library.TextEdit, "setPlainText"
        ) as show_text:
            reader.open_reference_text()
        self.assertIn("Ha ha!", show_text.call_args.args[-1])
        reader.show_page(1)
        self.assertFalse(reader.text_button.isEnabled())

    def test_pasted_manga_plus_link_opens_official_site_without_queuing(self):
        reader = self.reader
        with (patch.object(reader, 'queue') as queue,
              patch.object(mangat_library.QDesktopServices, 'openUrl', return_value=True) as open_url):
            reader.url.setText('https://mangaplus.shueisha.co.jp/viewer/1000486?from=share')
            reader.import_url()
            self.assertEqual(open_url.call_args.args[0].toString(), 'https://mangaplus.shueisha.co.jp/viewer/1000486')
            self.assertIn('Chrome', reader.status.text())
            open_url.reset_mock()
            reader.url.setText('https://mangaplus.shueisha.co.jp.example/viewer/1000486')
            reader.import_url()
            open_url.assert_not_called()
            queue.assert_not_called()

    def test_lettering_uses_qt_mosaic_on_wayland(self):
        from desktop_qt_ui.ui.mangat_lettering_image_fx import LetteringImageEffect

        for platform in ("wayland", "wayland-egl"):
            with self.subTest(platform=platform), patch.object(QApplication, "platformName", return_value=platform):
                self.assertFalse(LetteringImageEffect.available())

    def test_lettering_preview_regenerates_and_only_confirmation_publishes(self):
        import cv2
        import numpy as np
        from PIL import Image
        from manga_translator.utils.path_manager import get_json_path, get_inpainted_path

        reader = self.reader
        source = reader.pages[0]
        cleaned = np.full((600, 400, 3), 184, dtype=np.uint8)
        glyphs = np.zeros(cleaned.shape[:2], dtype=np.uint8)
        cv2.putText(glyphs, "CAPTION", (72, 175), cv2.FONT_HERSHEY_SIMPLEX, .92, 255, 2)
        original = cleaned.copy()
        original[cv2.dilate(glyphs, np.ones((7, 7), np.uint8)) > 0] = 255
        original[glyphs > 0] = 130
        Image.fromarray(original).save(source)
        Image.fromarray(cleaned).save(get_inpainted_path(source))
        output = self.start_chapter_translation()
        output.mkdir(parents=True, exist_ok=True)
        translated = str(output / "translated.png")
        baseline = cleaned.copy()
        baseline[glyphs > 0] = 80
        Image.fromarray(baseline).save(translated)
        region = dict(lines=[[[67, 148], [213, 148], [213, 182], [67, 182]]],
                      center=[140, 164], render_box_rect_local=[-74, -23, 74, 23],
                      text="CAPTION", texts=["CAPTION"], translation="Chú thích", font_size=20,
                      fg_colors=[130, 130, 130], bg_colors=[0, 0, 0], stroke_width=.07,
                      target_lang="VIN", direction="h", angle=0)
        Path(get_json_path(source)).write_text(json.dumps({
            source: {"regions": [region], "last_output_path": translated},
        }), encoding="utf-8")
        self.assertFalse(reader.lettering.toggle.isEnabled())
        reader.record_output({"source_path": source, "output_path": translated})
        self.assertEqual(reader.version.currentData(), "VIN")
        self.assertTrue(reader.lettering.toggle.isEnabled())
        self.assertIsNotNone(reader.active_translation)
        reader.lettering.timer.setInterval(2)

        def wait_for(phase):
            for _ in range(200):
                QTest.qWait(10)
                if reader.lettering.overlay and reader.lettering.overlay.phase == phase:
                    return
            self.fail(f"Lettering never reached {phase}: {reader.lettering.hint.text()}")

        reader.page_tools_toggle.click()
        reader.page_tools.motion.setCurrentTime(reader.page_tools.motion.duration())
        with patch("desktop_qt_ui.ui.mangat_lettering_view.EglWave.available", return_value=False):
            self.click("Sửa kiểu chữ")
            wait_for("fallback_wave")
            wait_for("pick")
            overlay = reader.lettering.overlay
            point = overlay.target(overlay.regions[0].bounds).center().toPoint()
            QTest.mouseClick(overlay.parentWidget(), Qt.MouseButton.LeftButton, pos=point)
            wait_for("review")
            self.assertIsNotNone(reader.lettering.draft, reader.lettering.hint.text())
            self.assertEqual(reader.lettering.appearance, "outlined_gray")
            self.assertEqual(reader.saved_translation_paths("1", "VIN")[0], translated)
            edit_key = reader.lettering.key
            self.save_translated_page(output, 1)
            self.assertEqual(reader.lettering.key, edit_key)
            controls = reader.lettering.actions
            self.assertTrue(controls.isVisible())
            self.assertIs(controls.parentWidget(), overlay.parentWidget())
            self.assertTrue(reader.lettering.remember.isVisible())
            self.assertIs(reader.lettering.remember.parentWidget(), controls)
            self.assertLess(reader.lettering.confirm.height(), 32)
            target_rect = overlay.target(overlay.active.bounds).toAlignedRect()
            self.assertGreater(controls.geometry().top(), target_rect.bottom())
            viewport = overlay.parentWidget()
            initial = reader.lettering.preview.copy()

            def draw_outline(button, outline):
                self.click(button)
                points = [overlay.target((x, y, x, y)).topLeft().toPoint() for x, y in outline]
                QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=points[0])
                for point in points[1:]:
                    QTest.mouseMove(viewport, point)
                QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=points[0])
                wait_for("review")

            draw_outline("Khoanh vùng đặt chữ", [(215, 205), (343, 205), (341, 303), (211, 292)])
            self.assertTrue(reader.lettering.confirm.isEnabled(), reader.lettering.hint.text())
            self.assertIsNotNone(reader.lettering.target_outline)
            self.assertGreater(np.mean(np.array(reader.lettering.draft["reader_repair_points"])[:, 0]), 215)
            moved = reader.lettering.preview.copy()
            draw_outline("Khoanh vùng chữ thừa", [(70, 151), (111, 151), (113, 175), (70, 175)])
            self.assertTrue(reader.lettering.confirm.isEnabled(), reader.lettering.hint.text())
            self.assertEqual(len(reader.lettering.erase_outlines), 1)
            self.assertTrue(reader.lettering.draft["reader_drawn_target"])
            cleaned = reader.lettering.preview.copy()
            self.click("Tạo lại")
            wait_for("review")
            self.assertEqual(reader.lettering.style, "soft_outline")

            def history_step(modifiers, expected):
                QTest.keyClick(viewport, Qt.Key.Key_Z, modifiers)
                wait_for("review")
                np.testing.assert_array_equal(reader.lettering.preview, expected)

            undo = Qt.KeyboardModifier.ControlModifier
            redo = undo | Qt.KeyboardModifier.ShiftModifier
            history_step(undo, cleaned)
            self.assertEqual(reader.lettering.style, "white_outline")
            history_step(undo, moved)
            self.assertFalse(reader.lettering.erase_outlines)
            history_step(undo, initial)
            self.assertIsNone(reader.lettering.target_outline)
            self.assertFalse(reader.lettering.undo_shortcut.isEnabled())
            history_step(redo, moved)
            history_step(redo, cleaned)
            self.assertEqual(len(reader.lettering.erase_outlines), 1)
            history_step(undo, moved)
            self.click("Tạo lại")
            wait_for("review")
            self.assertFalse(reader.lettering.redo_shortcut.isEnabled())
            self.assertEqual(reader.saved_translation_paths("1", "VIN")[0], translated)
            outside = overlay.bounds.bottomRight().toPoint() - QPoint(24, 24)
            dimmed = viewport.grab().toImage().pixelColor(outside).lightness()
            self.click("Hủy")
            self.assertFalse(controls.isVisible())
            self.assertIsNone(reader.lettering.overlay)
            self.assertFalse(reader.lettering.undo_shortcut.isEnabled())
            self.assertFalse(reader.lettering.redo_shortcut.isEnabled())
            self.assertGreater(viewport.grab().toImage().pixelColor(outside).lightness(), dimmed)
            self.assertEqual(reader.saved_translation_paths("1", "VIN")[0], translated)

            self.click("Sửa kiểu chữ")
            wait_for("pick")
            overlay = reader.lettering.overlay
            point = overlay.target(overlay.regions[0].bounds).center().toPoint()
            QTest.mouseClick(overlay.parentWidget(), Qt.MouseButton.LeftButton, pos=point)
            wait_for("review")
            self.click("Tạo lại")
            wait_for("review")
            self.assertEqual(reader.lettering.style, "soft_outline")
            self.click("Ghi nhớ kiểu cho mọi truyện")
            self.assertTrue(reader.lettering.remember.isChecked())
            self.click("Xác nhận")
            self.assertFalse(controls.isVisible())
            self.assertGreater(viewport.grab().toImage().pixelColor(outside).lightness(), dimmed)

        published = Path(reader.saved_translation_paths("1", "VIN")[0])
        self.assertIsNotNone(reader.active_translation)
        reader.record_output({"source_path": source, "output_path": translated})
        self.assertEqual(reader.saved_translation_paths("1", "VIN")[0], str(published))
        self.assertNotEqual(str(published), translated)
        self.assertTrue(np.array_equal(np.array(Image.open(translated)), baseline))
        result = np.array(Image.open(published))
        x0, y0, x1, y1 = overlay.regions[0].bounds
        target = np.zeros(result.shape[:2], bool)
        target[y0:y1, x0:x1] = True
        self.assertTrue(np.array_equal(result[~target], baseline[~target]))
        self.assertFalse(np.array_equal(result[target], baseline[target]))
        saved = json.loads(published.with_suffix(".lettering.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["regions"][0]["translation"], region["translation"])
        with mangat_store.database() as db:
            from desktop_qt_ui.mangat_lettering import load_lettering_samples
            for work in ("work", "another-work"):
                self.assertEqual(load_lettering_samples(db, work, "VIN"), {"outlined_gray": "soft_outline"})
                self.assertEqual(load_lettering_samples(db, work, "ENG"), {})

    def test_lettering_blocks_only_saved_pages_the_worker_is_replacing(self):
        reader = self.reader
        for index in (0, 1):
            with mangat_store.database() as db:
                db.execute("INSERT INTO translations VALUES ('1','VIN',?,?)", (index, reader.pages[index]))
        reader.refresh_versions()
        reader.version.setCurrentIndex(reader.version.findData("VIN"))
        self.assertTrue(reader.lettering.toggle.isEnabled())

        def start(chapter, index):
            reader.logic.get_config = lambda: SimpleNamespace(translator=SimpleNamespace(translator="gemini"))
            reader.logic.start_library_translation = Mock(return_value=True)
            page = reader.pages[index]
            with (patch.object(mangat_library.continuation, "continuation_context", return_value=[]),
                  patch.object(mangat_library.continuation, "snapshot", return_value="redo-fixture")):
                self.assertTrue(reader.start_chapter_translation(
                    chapter, "work", "VIN", reader.pages, [(index, page)], priority_page=page, number=chapter, redo=True,
                ))

        start("1", 0)
        self.assertFalse(reader.lettering.toggle.isEnabled())
        reader.lettering.start_or_cancel()
        self.assertIsNone(reader.lettering.key)
        reader.show_page(1)
        self.assertTrue(reader.lettering.toggle.isEnabled())
        self.save_translated_page(reader.active_translation[3], 0)
        reader.show_page(0)
        self.assertTrue(reader.lettering.toggle.isEnabled())

    def test_open_chapter_prefers_saved_target_translation_and_keeps_resume(self):
        reader = self.reader
        reader.target.setCurrentIndex(reader.target.findData("VIN"))
        source = reader.pages.copy()
        translated = Path(source[2]).with_name("vietnamese.png")
        image = QImage(source[2])
        image.fill(Qt.GlobalColor.green)
        self.assertTrue(image.save(str(translated)))
        with mangat_store.database() as db:
            db.execute("UPDATE chapters SET resume=2 WHERE id='2'")
            db.executemany("INSERT INTO translations VALUES ('2',?,?,?)", [
                ("ENG", 2, source[2]), ("VIN", 2, str(translated)),
            ])

        reader.move_chapter(1)

        self.assertEqual(reader.chapter_id, "2")
        self.assertEqual(reader.index, 2)
        self.assertEqual(reader.version.currentData(), "VIN")
        self.assertEqual(reader.reader_display_paths[2], str(translated))
        self.assertEqual(reader.reader_display_paths[0], source[0])

        reader.version.setCurrentIndex(reader.version.findData(""))
        reader.refresh_versions()
        self.assertEqual(reader.version.currentData(), "")
        self.assertEqual(reader.reader_display_paths, source)
        reader.move_chapter(-1)
        self.assertEqual(reader.version.currentData(), "")
        reader.move_chapter(1)
        self.assertEqual(reader.version.currentData(), "VIN")

    def test_open_chapter_uses_another_saved_language_or_source_for_missing_files(self):
        reader = self.reader
        reader.target.setCurrentIndex(reader.target.findData("VIN"))
        missing = str(Path(reader.pages[0]).with_name("missing.png"))
        with mangat_store.database() as db:
            db.executemany("INSERT INTO translations VALUES (?, ?, 0, ?)", [
                ("1", "VIN", missing), ("2", "VIN", missing), ("2", "ENG", reader.pages[0]),
            ])

        self.assertTrue(reader.open_chapter("2"))
        self.assertEqual(reader.version.currentData(), "ENG")
        self.assertTrue(reader.open_chapter("1"))
        self.assertEqual(reader.version.currentData(), "")

    def test_catalog_uses_inline_search_without_ctrl_k(self):
        reader = self.reader
        with mangat_store.database() as db:
            db.execute("INSERT INTO works(id,title) VALUES ('other','Vườn hoa')")
        reader.refresh_works()
        reader.tabs.setCurrentIndex(0)
        reader.show_series_list()
        catalog = reader.catalog
        self.assertNotIn(QKeySequence("Ctrl+K"), [shortcut.key() for shortcut in catalog.findChildren(QShortcut)])
        catalog.search.setFocus()
        QTest.keyClicks(catalog.search, "vuon")
        QTest.keyClick(catalog.search, Qt.Key.Key_Return)
        self.assertEqual([card.work_id for card in catalog.cards], ["other"])

    def test_tag_chip_clears_the_actual_catalog_filter(self):
        reader = self.reader
        with mangat_store.database() as db:
            db.execute("INSERT INTO work_catalog(work,tags) VALUES ('work',?)", (json.dumps({"a": "Action"}),))
        reader.refresh_works()
        reader.tabs.setCurrentIndex(0)
        reader.show_series_list()
        view = reader.catalog
        view.select_tag("a")
        self.assertEqual(view.query.tag, "a")
        view.tag_motion.setCurrentTime(view.tag_motion.duration())
        self.assertTrue(view.active_tag.isVisible())
        view.active_tag.click()
        self.assertEqual(view.query.tag, "")
        view.tag_motion.setCurrentTime(view.tag_motion.duration())
        self.assertFalse(view.active_tag.isVisible())

    def test_catalog_filters_stay_above_the_series_list_at_wide_width(self):
        reader = self.reader
        reader.tabs.setCurrentIndex(0)
        reader.show_series_list()
        reader.window.resize(1320, 800)
        reader.resize(1320, 800)
        catalog = reader.catalog
        catalog.toggle.setChecked(True)
        self.app.processEvents()
        self.assertLess(catalog.panel.geometry().bottom(), catalog.result.geometry().top())
        self.assertLess(catalog.result.geometry().bottom(), catalog.scroll.geometry().top())
        self.assertEqual(catalog.columns, 2)

    def test_api_routing_summary_tracks_preference_independently_of_search(self):
        from manga_translator.api_connections import CONNECTIONS_ENV, Connection, ConnectionStore
        from ui.main_page.pages.api_connections_page import ApiConnectionsPage

        primary = Connection("one", "openai", "First gateway", "https://example.com/v1", ("first",), "fixture")
        backup = Connection("two", "openai", "Backup gateway", "https://example.org/v1", ("second",), "fixture", True)
        env = {CONNECTIONS_ENV: ConnectionStore([primary, backup], primary.id).serialize()}
        config = SimpleNamespace(load_env_vars=lambda: env, get_current_preset=lambda: "fixture")
        view = SimpleNamespace(controller=SimpleNamespace(config_service=config), _t=lambda key: key)
        page = ApiConnectionsPage(view, self.reader.window)
        page.refresh()
        self.assertEqual(page.route_primary[2].text(), primary.name)
        self.assertEqual(page.route_fallback[2].text(), backup.name)
        page.search.setText("backup")
        self.assertEqual(len(page.status_labels), 1)
        self.assertEqual(page.route_primary[2].text(), primary.name)
        env[CONNECTIONS_ENV] = ConnectionStore([primary, backup]).serialize()
        page.refresh()
        self.assertEqual(page.route_primary[2].text(), primary.name)
        self.assertEqual(page.route_fallback[2].text(), backup.name)
        env[CONNECTIONS_ENV] = ConnectionStore([primary, backup], use_selected_engine=True).serialize()
        page.refresh()
        self.assertEqual(page.route_primary[2].text(), "Selected translation engine")
        self.assertTrue(page.route_fallback[0].isHidden())
        page.add.click()
        self.assertIsNotNone(page.editor)
        page.close_editor()

    def test_reader_turn_is_visual_and_direct_seek_cancels_it(self):
        reader = self.reader
        self.assertFalse(reader.page_flip.isChecked())
        reader.move_page(1)
        self.assertEqual(reader.index, 1)
        self.assertFalse(reader.page_turn.isVisible())
        self.click("Hiệu ứng lật trang")
        self.assertTrue(reader.settings.value("pageFlip", False, type=bool))
        reader.move_page(-1)
        self.assertEqual(reader.index, 0)
        self.assertTrue(reader.page_turn.isVisible())
        self.click("Hiệu ứng lật trang")
        self.assertFalse(reader.page_turn.isVisible())
        self.assertFalse(reader.settings.value("pageFlip", True, type=bool))
        self.click("Hiệu ứng lật trang")
        reader.move_page(1)
        self.assertTrue(reader.page_turn.isVisible())
        reader.seek_page(3)
        self.assertEqual(reader.index, 3)
        self.assertFalse(reader.page_turn.isVisible())

    def test_chapter_import_finishes_after_library_refresh(self):
        reader = self.reader
        item = "33333333-3333-3333-3333-333333333333"
        mangat_store.enqueue("chapter", item)
        future = Future()
        with patch.object(reader.executor, "submit", return_value=future), \
                patch.object(reader.window, "switchTo", create=True):
            reader.poll_jobs()
        with mangat_store.database() as db:
            self.assertEqual(db.execute("SELECT state FROM inbox WHERE item=?", (item,)).fetchone()[0],
                             "processing")
            db.execute("INSERT INTO chapters(id,work,number,pages) VALUES(?,'work','3',?)",
                       (item, json.dumps(reader.pages)))
        future.set_result("work")
        refresh_works = reader.refresh_works

        def refresh_and_check(work):
            refresh_works(work)
            with mangat_store.database() as db:
                state = db.execute("SELECT state FROM inbox WHERE item=?", (item,)).fetchone()[0]
            self.assertEqual(state, "processing")
            self.assertTrue(any(reader.chapters.item(index).data(mangat_library.USER_ROLE) == item
                                for index in range(reader.chapters.count())))

        with patch.object(reader, "refresh_works", side_effect=refresh_and_check):
            reader.poll_jobs()
        self.assertEqual(reader.chapter_id, item)
        with mangat_store.database() as db:
            self.assertEqual(db.execute("SELECT state FROM inbox WHERE item=?", (item,)).fetchone()[0], "done")

    def test_background_browser_import_keeps_desktop_focus_unchanged(self):
        reader = self.reader
        with mangat_store.database() as db:
            db.execute(
                "INSERT INTO inbox(kind,item,role,metadata) VALUES ('browser','2','translate',?)",
                ('{"background":true}',),
            )
        future = Future()
        with patch.object(reader.executor, "submit", return_value=future), \
                patch.object(reader.window, "activateWindow") as activate, \
                patch.object(reader.window, "raise_") as raise_window:
            reader.poll_jobs()
            future.set_result("work")
            reader.poll_jobs()
        activate.assert_not_called()
        raise_window.assert_not_called()
        self.assertEqual(reader.chapter_id, "2")

    def test_import_card_animates_from_queue_progress_and_reveals_saved_work(self):
        reader = self.reader
        reader.tabs.setCurrentIndex(0)
        reader.show_series_list()
        view = reader.catalog
        item = "44444444-4444-4444-4444-444444444444"
        mangat_store.enqueue("title", item)
        future = Future()
        with patch.object(reader.executor, "submit", return_value=future), \
                patch.object(reader.window, "switchTo", create=True):
            reader.poll_jobs()
        self.app.processEvents()
        self.assertTrue(view.import_placeholder.isVisible())
        self.assertTrue(view.import_mosaic.timer.isActive())
        with mangat_store.database() as db:
            db.execute("INSERT INTO inbox_progress VALUES (?,2,5)", (reader.job["id"],))
            db.execute("INSERT INTO works (id,title) VALUES (?,'Imported title')", (item,))
        reader.poll_jobs()
        self.assertEqual(view.import_mosaic.notice.text(), "Đang tải 2/5 trang")
        future.set_result(item)
        reader.poll_jobs()
        self.assertTrue(view.import_mosaic.revealing)
        self.assertEqual(view.import_mosaic.parentWidget().work_id, item)
        self.assertFalse(view.import_placeholder.isVisible())
        QTest.qWait(520)
        self.assertFalse(view.import_mosaic.isVisible())
        self.assertFalse(view.import_mosaic.timer.isActive())
        self.assertEqual(reader.work_id, item)
        self.assertIs(reader.catalog_pages.currentWidget(), reader.work_page)

        reader.show_series_list()
        failed_id = "55555555-5555-5555-5555-555555555555"
        mangat_store.enqueue("title", failed_id)
        failed = Future()
        with patch.object(reader.executor, "submit", return_value=failed), \
                patch.object(reader.window, "switchTo", create=True):
            reader.poll_jobs()
        failed.set_exception(OSError("Import failed"))
        reader.poll_jobs()
        self.assertFalse(view.import_placeholder.isVisible())
        self.assertFalse(view.import_mosaic.timer.isActive())
        self.assertEqual(reader.status.text(), "Import failed")

    def test_browser_import_card_appears_before_a_chapter_is_saved(self):
        from desktop_qt_ui.mangat_browser_capture import save_capture_progress, stop_capture_progress

        reader = self.reader
        reader.tabs.setCurrentIndex(0)
        reader.show_series_list()
        view = reader.catalog
        capture = "44444444-4444-4444-4444-444444444444"
        work = "local-work-tab-fixture"
        save_capture_progress(capture, work)
        reader.poll_jobs()
        self.assertTrue(view.import_placeholder.isVisible())
        self.assertTrue(view.import_mosaic.timer.isActive())
        self.assertEqual(view.import_mosaic.notice.text(), "Đang nhập truyện…")
        self.assertIsNone(reader.future)

        save_capture_progress(capture, work, 2, 5)
        reader.poll_jobs()
        self.assertEqual(view.import_mosaic.notice.text(), "Đang tải 2/5 trang")
        stop_capture_progress(capture)
        reader.poll_jobs()
        self.assertFalse(view.import_placeholder.isVisible())
        self.assertFalse(view.import_mosaic.timer.isActive())

        save_capture_progress(capture, work)
        reader.poll_jobs()
        with mangat_store.database() as db:
            db.execute("INSERT INTO works (id,title) VALUES (?,'Browser fixture')", (work,))
            db.execute("INSERT INTO chapters (id,work) VALUES ('browser-fixture',?)", (work,))
            db.execute("INSERT INTO inbox (kind,item,role) VALUES ('browser','browser-fixture','download')")
        stop_capture_progress(capture)
        future = Future()
        with patch.object(reader.executor, "submit", return_value=future):
            reader.poll_jobs()
        future.set_result(work)
        reader.poll_jobs()
        self.assertTrue(view.import_mosaic.revealing)
        self.assertEqual(view.import_mosaic.parentWidget().work_id, work)
        self.assertFalse(view.import_placeholder.isVisible())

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

    def test_sidebar_slides_and_can_reverse_without_resizing_overlay_artwork(self):
        reader = self.reader
        reader.place_reader_panel(False)
        self.app.processEvents()
        panel = reader.reader_panel
        width = reader.surface.width()
        reader.toggle_reader_tools()
        panel.motion.setCurrentTime(panel.motion.duration() // 3)
        offset = reader.reader_tools.x()
        self.assertGreater(offset, 0)
        self.assertLess(offset, panel.width())
        self.assertEqual(reader.surface.width(), width)
        reader.toggle_reader_tools()
        self.assertEqual(reader.reader_tools.x(), offset)
        panel.motion.setCurrentTime(panel.motion.duration())
        self.assertTrue(reader.reader_tools.isVisible())
        self.assertEqual(reader.reader_tools.x(), 0)
        self.assertEqual(reader.surface.width(), width)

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
        self.assertEqual(sidebar.grab().toImage().pixelColor(corner.toPoint()).name(), "#202020")
        setTheme(Theme.LIGHT, save=False)
        self.app.processEvents()
        self.assertEqual(sidebar.grab().toImage().pixelColor(corner.toPoint()).name(), "#ffffff")
        enter = QEnterEvent(corner, corner, QPointF(sidebar.mapToGlobal(corner.toPoint())))
        QCoreApplication.sendEvent(sidebar, enter)
        QTest.qWait(160)
        self.assertEqual(sidebar.grab().toImage().pixelColor(corner.toPoint()).name(), "#ffffff")

    def test_quick_option_icon_remains_visible_when_switching_theme(self):
        self.addCleanup(setTheme, qconfig.theme, save=False)
        control = next(button for button in self.reader.findChildren(mangat_library.ReaderActionButton)
                       if button.accessibleName() == "Kiểu đọc: Một trang")
        for theme in (Theme.LIGHT, Theme.DARK):
            with self.subTest(theme=theme):
                setTheme(theme, save=False)
                self.app.processEvents()
                image = control.grab().toImage().copy(control.state_icon.geometry())
                levels = [image.pixelColor(x, y).lightness()
                          for y in range(image.height()) for x in range(image.width())]
                self.assertGreater(max(levels) - min(levels), 95)

    def test_series_link_updates_accent_and_returns_to_the_active_chapter(self):
        reader = self.reader
        self.addCleanup(apply_application_theme, get_current_theme(), self.app)
        for theme in ("sunset", "forest"):
            apply_application_theme(theme, self.app)
            self.assertIn(resolve_theme_color(theme).lower(), reader.reader_book.text())

        with mangat_store.database() as db:
            db.execute("INSERT INTO works (id,title) VALUES ('other','Another series')")
        for navigation in (reader.reader_book, reader.reader_back):
            reader.refresh_works("other")
            self.assertEqual(reader.work_id, "other")
            self.assertTrue(reader.open_chapter("1", page=2))
            self.app.processEvents()
            self.assertTrue(navigation.isVisible())
            point = QPoint(6, 10) if navigation is reader.reader_book else navigation.rect().center()
            QTest.mouseClick(navigation, Qt.MouseButton.LeftButton, pos=point)
            self.assertEqual(reader.tabs.currentIndex(), 0)
            self.assertEqual(reader.work_id, "work")
            self.assertEqual(reader.chapters.currentItem().data(mangat_library.USER_ROLE), "1")
            self.assertEqual(reader.index, 2)

    def test_series_card_counts_complete_chapters_in_current_target_language(self):
        reader = self.reader
        with mangat_store.database() as db:
            db.execute("INSERT INTO mangadex_chapter_totals(work,total) VALUES ('work', 12)")
            db.executemany("INSERT INTO translations VALUES ('1','VIN',?,?)", enumerate(reader.pages))
            db.execute("INSERT INTO translations VALUES ('2','VIN',0,?)", (reader.pages[0],))

        reader.show_series_list()
        reader.tabs.setCurrentIndex(0)
        reader.refresh_catalog_cards()
        self.app.processEvents()
        self.assertIn("Đã dịch 1/12 chương", [label.text() for label in reader.catalog.cards[0].texts])
        reader.target.setCurrentIndex(reader.target.findData("ENG"))
        self.app.processEvents()
        self.assertIn("Đã dịch 0/12 chương", [label.text() for label in reader.catalog.cards[0].texts])

    def test_catalog_and_detail_span_wide_dark_library(self):
        reader = self.reader
        self.addCleanup(apply_application_theme, get_current_theme(), self.app)
        apply_application_theme("dark", self.app)
        reader.window.resize(1680, 820)
        reader.resize(1680, 820)
        reader.tabs.setCurrentIndex(0)
        reader.show_series_list()
        self.app.processEvents()

        charcoal = mangat_library.DARK_READER_BACKGROUND
        self.assertEqual(reader.catalog.grab().toImage().pixelColor(5, 95).name(), charcoal)
        self.assertEqual(reader.grab().toImage().pixelColor(5, 350).name(), charcoal)

        reader.show_work("work")
        self.app.processEvents()
        detail = reader.work_page
        self.assertGreater(detail.banner.width(), 1500)
        self.assertGreaterEqual(detail.banner.width(), detail.viewport().width() - 32)
        self.assertEqual(detail.viewport().grab().toImage().pixelColor(4, 100).name(), charcoal)
        self.assertEqual(detail.resume.font().pixelSize(), 19)
        self.assertEqual(detail.first.font().pixelSize(), 19)
        self.assertEqual(detail.resume.palette().color(QPalette.ColorRole.ButtonText).name(), "#ffffff")
        cover = str(Path(reader.pages[0]))
        detail.set_work("Reader fixture", cover, "", {}, "", "",
                        "https://reader.example/chapter-1", changed=False)
        self.app.processEvents()
        self.assertFalse(detail.banner.cover.isNull())
        self.assertLess(detail.chapters.y(), 65)
        wide_geometry = detail.cover.width(), detail.banner.title_size, detail.first.height()
        reader.window.resize(800, 820)
        reader.resize(800, 820)
        self.app.processEvents()
        for wide, narrow in zip(wide_geometry, (
            detail.cover.width(), detail.banner.title_size, detail.first.height(),
        )):
            self.assertGreater(wide, narrow)

    def test_series_tab_returns_to_the_same_catalog_query(self):
        reader = self.reader
        reader.tabs.setCurrentIndex(0)
        reader.catalog.search.setText("Reader")
        reader.catalog.apply()
        reader.show_work("work")
        self.assertIs(reader.catalog_pages.currentWidget(), reader.work_page)

        QTest.mouseClick(reader.tabs.pivot.widget("0"), Qt.MouseButton.LeftButton)
        self.assertIs(reader.catalog_pages.currentWidget(), reader.catalog)
        self.assertEqual(reader.catalog.search.text(), "Reader")

        reader.show_work("work")
        reader.tabs.setCurrentIndex(2)
        QTest.mouseClick(reader.tabs.pivot.widget("0"), Qt.MouseButton.LeftButton)
        self.assertEqual(reader.tabs.currentIndex(), 0)
        self.assertIs(reader.catalog_pages.currentWidget(), reader.catalog)

    def test_merge_uses_title_suggestion_and_reader_can_advance_across_sources(self):
        reader = self.reader
        remote = "44444444-4444-4444-4444-444444444444"
        browser = "local-work-tab-catalog"
        local = "local-tab-115"
        cover = reader.pages[0]
        paths = json.dumps(reader.pages)
        with mangat_store.database() as db:
            db.execute("INSERT INTO works(id,title) VALUES(?,'Some Manga - The Story')", (remote,))
            db.execute("INSERT INTO works(id,title,description,cover) VALUES(?,?,?,?)",
                       (browser, "Some Manga The Story", "https://reader.example/title/some-manga", cover))
            db.executemany("INSERT INTO chapters(id,work,number,language,groups_text,pages) VALUES(?,?,?,?,?,?)",
                           [("chapter-114", remote, "114", "en", "", paths),
                            (local, browser, "115", "", "", paths)])
        self.assertTrue(reader.open_chapter("chapter-114"))
        reader.tabs.setCurrentIndex(0)
        reader.show_work(browser)
        selected = []

        def select_match():
            dialog = QApplication.activeModalWidget()
            item = dialog.matches.item(0)
            selected.append(item.text())
            dialog.matches.setCurrentItem(item)
            dialog.accept()

        QTimer.singleShot(0, select_match)
        with patch.object(reader, "location_busy", return_value=False):
            reader.work_page.merge.click()
        self.assertIn("Tên trùng khớp", selected[0])
        self.assertEqual(reader.work_id, remote)
        self.assertEqual(reader.work_page.sources.count(), 2)
        self.assertEqual(reader.work_page.art_path, cover)
        self.assertEqual([row["id"] for row in reader.chapter_options], ["chapter-114", local])
        self.assertTrue(reader.open_chapter(local))
        self.assertEqual([row["id"] for row in reader.chapter_options], ["chapter-114", local])

    def test_work_detail_retains_completed_progress_and_downloads_without_opening(self):
        reader = self.reader
        remote = "44444444-4444-4444-4444-444444444444"
        synopsis = "Nội dung giới thiệu của bộ truyện. " * 18
        with mangat_store.database() as db:
            db.execute("UPDATE works SET description=? WHERE id='work'", (synopsis,))
            db.execute("INSERT INTO work_catalog(work,tags) VALUES ('work',?)", (json.dumps({"a": "Action"}),))
            db.execute("INSERT INTO chapters(id,work,number,language) VALUES (?,'work','3','en')", (remote,))
        reader.show_page(len(reader.pages) - 1)
        reader.show_page(1)
        reader.show_reader_catalog()
        self.app.processEvents()

        detail = reader.work_page
        self.assertGreater(detail.tag_bar.y(), detail.first.y())
        self.assertLess(len(detail.description.text()), len(synopsis))
        QTest.mouseClick(detail.more, Qt.MouseButton.LeftButton)
        self.assertEqual(detail.description.text(), synopsis.strip())
        chapters = reader.chapters
        finished = next(chapters.item(i) for i in range(chapters.count())
                        if chapters.item(i).data(mangat_library.USER_ROLE) == "1")
        self.assertEqual(finished.data(mangat_library.CHAPTER_DATA)["progress"], "finished")

        reader.language_filter.setCurrentIndex(reader.language_filter.findData("en"))
        self.assertEqual(chapters.count(), 1)
        detail.ensureWidgetVisible(chapters)
        self.app.processEvents()
        row = chapters.visualItemRect(chapters.item(0))
        QTest.mouseMove(chapters.viewport(), QPoint(20, row.center().y()))
        self.assertEqual(chapters.viewport().cursor().shape(), Qt.CursorShape.PointingHandCursor)
        with patch.object(reader, "queue", return_value=True) as queue:
            point = chapters.download_rect(row).center()
            QTest.mouseClick(chapters.viewport(), Qt.MouseButton.LeftButton, pos=point)
            queue.assert_called_once_with("chapter", remote, "download")
        self.assertEqual(reader.tabs.currentIndex(), 0)

        reader.language_filter.setCurrentIndex(reader.language_filter.findData("ja"))
        QTest.mouseClick(detail.first, Qt.MouseButton.LeftButton)
        self.assertEqual((reader.chapter_id, reader.index), ("1", 0))
        self.assertEqual(reader.tabs.currentIndex(), 1)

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
        self.assertTrue(reader.reading_progress.isVisible())
        reader.progress_mode.setCurrentIndex(reader.progress_mode.findData("hide"))
        self.assertFalse(reader.reading_progress.isVisible())
        reader.progress_mode.setCurrentIndex(reader.progress_mode.findData("show"))
        self.assertTrue(reader.reading_progress.isVisible())
        reader.show_page(4)
        reader.chapter_boundary.setCurrentIndex(reader.chapter_boundary.findData("stay"))
        reader.move_page(1)
        self.assertEqual((reader.chapter_id, reader.index), ("1", 4))
        reader.chapter_boundary.setCurrentIndex(reader.chapter_boundary.findData("advance"))
        reader.move_page(1)
        self.assertEqual((reader.chapter_id, reader.index), ("2", 0))
        self.assertTrue(reader.chapter_loading.isHidden())
        self.assertTrue(reader.open_chapter("1"))
        self.assertEqual(reader.index, 4)

    def test_boundary_lands_at_first_or_last_page_through_buttons_and_margin(self):
        reader = self.reader
        with mangat_store.database() as db:
            db.execute("UPDATE chapters SET resume=3 WHERE id='2'")
        reader.show_page(4)
        self.click("Trang sau")
        self.assertEqual((reader.chapter_id, reader.index), ("2", 0))
        self.click("Trang trước")
        self.assertEqual((reader.chapter_id, reader.index), ("1", 4))
        for side, chapter, page in (("right", "2", 0), ("left", "1", 4)):
            viewport = reader.scroll.viewport()
            bounds = reader.reader_image_bounds()
            x = viewport.width() - 2 if side == "right" else 1
            self.assertFalse(bounds.contains(QPoint(x, bounds.center().y())))
            QTest.mouseClick(reader.image, Qt.MouseButton.LeftButton, pos=reader.image.mapFrom(
                viewport, QPoint(x, bounds.center().y()),
            ))
            self.assertEqual((reader.chapter_id, reader.index), (chapter, page))

    def test_boundary_landing_waits_for_chapter_download(self):
        reader = self.reader
        item = "22222222-2222-2222-2222-222222222222"
        reader.chapter_boundary.setCurrentIndex(reader.chapter_boundary.findData("advance"))
        reader.show_page(4)
        reader.toggle_fullscreen()
        with mangat_store.database() as db:
            paths = db.execute("SELECT pages FROM chapters WHERE id='2'").fetchone()[0]
            db.execute("UPDATE chapters SET id=?, pages='[]' WHERE id='2'", (item,))
        reader.refresh_reader_chapters()
        reader.move_page(1)
        reader.move_page(1)
        self.assertEqual((reader.chapter_id, reader.index), ("1", 4))
        loading = reader.chapter_loading
        self.assertTrue(loading.isVisible())
        self.assertEqual(loading.accessibleName(), "Đang chuyển chương…")
        self.assertTrue(loading.timer.isActive())
        with mangat_store.database() as db:
            jobs = db.execute("SELECT kind,item,role,state FROM inbox").fetchall()
            self.assertEqual([tuple(job) for job in jobs], [("chapter", item, "translate", "pending")])
        future = Future()
        with patch.object(reader.executor, "submit", return_value=future):
            reader.poll_jobs()
        self.assertEqual(reader.job["item"], item)
        self.assertIs(reader.future, future)
        self.assertTrue(loading.isVisible())
        QTest.qWait(55)
        self.assertTrue(loading.badge.orb_frame.isCallable())

        with mangat_store.database() as db:
            db.execute("UPDATE chapters SET pages=?, resume=2 WHERE id=?", (paths, item))
        future.set_result("work")
        reader.poll_jobs()
        self.assertEqual((reader.chapter_id, reader.index), (item, 0))
        self.assertFalse(loading.isVisible())
        self.assertFalse(loading.timer.isActive())

    def finish_reader_import(self, kind, item, result):
        with mangat_store.database() as db:
            db.execute("INSERT OR IGNORE INTO inbox(kind,item,role) VALUES (?,?,'translate')", (kind, item))
            job = db.execute("SELECT id FROM inbox WHERE kind=? AND item=? AND role='translate'",
                             (kind, item)).fetchone()[0]
        reader = self.reader
        reader.job = {"id": job, "kind": kind, "item": item, "role": "translate"}
        reader.future = Future()
        if isinstance(result, Exception):
            reader.future.set_exception(result)
        else:
            reader.future.set_result(result)
        reader.poll_jobs()

    def test_chapter_lookup_keeps_loading_until_pages_arrive(self):
        reader = self.reader
        work = "11111111-1111-1111-1111-111111111111"
        with mangat_store.database() as db:
            db.execute("INSERT INTO works(id,title) VALUES(?,'MangaDex fixture')", (work,))
            db.execute("UPDATE chapters SET work=? WHERE id='2'", (work,))
        self.assertTrue(reader.open_chapter("2"))
        with patch.object(reader, "queue", return_value=True) as queue:
            reader.move_chapter(1, page=0)
            queue.assert_called_once_with("catalog", work, "translate")
            chapter_paths = json.dumps(reader.pages)
            with mangat_store.database() as db:
                db.execute("INSERT INTO chapters(id,work,number,language,pages) VALUES ('3',?,'3','ja','[]')", (work,))
            self.finish_reader_import("catalog", work, work)
            queue.assert_called_with("chapter", "3", "translate")
        self.assertTrue(reader.chapter_loading.isVisible())
        self.assertEqual(reader.chapter_id, "2")
        with mangat_store.database() as db:
            db.execute("UPDATE chapters SET pages=? WHERE id='3'", (chapter_paths,))
        self.finish_reader_import("chapter", "3", "work")
        self.assertEqual((reader.chapter_id, reader.index), ("3", 0))
        self.assertTrue(reader.chapter_loading.isHidden())

    def test_browser_capture_reader_stops_at_local_chapter_boundary(self):
        reader = self.reader
        with mangat_store.database() as db:
            db.execute("UPDATE chapters SET title='Chương 2 · Ảnh từ tab' WHERE id='2'")
        self.assertTrue(reader.open_chapter("2", page=-1))
        self.assertEqual(reader.reader_heading.text(), "Chương 2 · Ảnh từ tab")
        reader.chapter_boundary.setCurrentIndex(reader.chapter_boundary.findData("advance"))
        with patch.object(reader, "queue") as queue, patch.object(reader.reader_toasts, "show_info") as info:
            reader.move_page(1)
            queue.assert_not_called()
            info.assert_called_once_with("Chưa có chương sau cùng ngôn ngữ nguồn.")
        self.assertEqual((reader.chapter_id, reader.index), ("2", len(reader.pages) - 1))

    def test_chapter_download_failure_clears_loading_and_can_be_retried(self):
        reader = self.reader
        with mangat_store.database() as db:
            db.execute("UPDATE chapters SET pages='[]' WHERE id='1'")
        self.assertTrue(reader.open_chapter("2"))
        with patch.object(reader, "queue", return_value=True) as queue:
            reader.move_chapter(-1, page=-1)
            self.assertTrue(reader.chapter_loading.isVisible())
            with patch.object(reader.reader_toasts, "show_error") as error:
                self.finish_reader_import("chapter", "1", OSError("Network unavailable"))
            error.assert_called_once_with("Không thể tải chương. Hãy thử lại.")
            self.assertTrue(reader.chapter_loading.isHidden())
            self.assertFalse(reader.chapter_loading.timer.isActive())
            self.assertEqual((reader.chapter_id, reader.index), ("2", 0))
            reader.move_chapter(-1, page=-1)
            self.assertEqual(queue.call_count, 2)
            self.assertTrue(reader.chapter_loading.isVisible())
        reader.show_reader_catalog()
        self.assertTrue(reader.chapter_loading.isHidden())
        with mangat_store.database() as db:
            db.execute("UPDATE chapters SET pages=? WHERE id='1'", (json.dumps(reader.pages),))
        self.finish_reader_import("chapter", "1", "work")
        self.assertEqual(reader.tabs.currentIndex(), 0)
        self.assertEqual(reader.chapter_id, "2")

    def test_segment_click_and_reader_margins(self):
        reader = self.reader
        progress = reader.reading_progress
        goal = QPoint(progress.width() * 7 // 10, progress.height() - 2)
        QTest.mouseMove(progress, goal)
        QTest.mouseClick(progress, Qt.MouseButton.LeftButton, pos=goal)
        self.assertEqual(reader.index, 3)
        self.assertEqual(progress.hover_page, 3)
        expanded_color = progress.grab().toImage().pixelColor(goal.x(), progress.height() - 10)
        self.assertEqual(progress.width(), reader.reader_body_layout.parentWidget().width())
        viewport_size = reader.scroll.viewport().size()
        QCoreApplication.sendEvent(progress, QEvent(QEvent.Type.Leave))
        self.assertIsNone(progress.hover_page)
        compact = progress.grab().toImage()
        self.assertNotEqual(compact.pixelColor(goal.x(), progress.height() - 10), expanded_color)
        self.assertNotEqual(compact.pixelColor(goal.x(), progress.height() - 2),
                            compact.pixelColor(32, progress.height() - 2))
        self.assertEqual(reader.scroll.viewport().size(), viewport_size)

        reader.toggle_reader_tools()
        QTest.qWait(reader.reader_panel.DURATION + 40)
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
        motion = reader.reader_panel.motion
        motion.setCurrentTime(motion.duration())
        self.app.processEvents()
        QTest.mouseClick(reader.image, Qt.MouseButton.LeftButton, pos=reader.image.rect().center())
        motion.setCurrentTime(motion.duration())
        self.assertTrue(reader.reader_tools.isHidden())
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

    def test_paged_zoom_reuses_decoded_images_and_keeps_pointer_anchor(self):
        reader = self.reader
        reader.mode.setCurrentIndex(reader.mode.findData("double"))
        QTest.qWait(45)
        viewport = reader.scroll.viewport()
        point = viewport.rect().center()
        source_keys = {index: pixmap.cacheKey() for index, (pixmap, _) in reader.image.artwork.items()}
        with patch.object(mangat_library, "read_artwork", side_effect=AssertionError("zoom decoded a page")):
            reader.set_reader_zoom(2.1, viewport.mapToGlobal(point))
            QTest.qWait(45)
            first = reader.reader_image_bounds()
            point = viewport.rect().center()
            fraction = (point.y() - first.y()) / first.height()
            for scale in (2.5, 2.7, 2.3, 2.1):
                reader.set_reader_zoom(scale, viewport.mapToGlobal(point))
                QTest.qWait(40)
                bounds = reader.reader_image_bounds()
                self.assertAlmostEqual((point.y() - bounds.y()) / bounds.height(), fraction, delta=0.01)
        self.assertEqual({index: pixmap.cacheKey() for index, (pixmap, _) in reader.image.artwork.items()},
                         source_keys)

    def test_strip_zoom_preserves_in_page_offset_and_cached_artwork(self):
        reader = self.reader
        reader.mode.setCurrentIndex(reader.mode.findData("vertical"))
        reader.show_page(1)
        QTest.qWait(60)
        strip = reader.strip
        strip.verticalScrollBar().setValue(strip.labels[1].y() + 40)
        QTest.qWait(70)
        item = strip.labels[1]
        local = QPoint(item.width() // 2, item.height() // 2)
        point = item.mapTo(strip.viewport(), local)
        start_pixmap = item.pixmap().cacheKey()
        for scale in (1.2, 1.5, 1.3, 1.0):
            reader.set_reader_zoom(scale, strip.viewport().mapToGlobal(point))
            QTest.qWait(45)
            before = item.mapFrom(strip.viewport(), point)
            self.assertAlmostEqual(before.y() / item.height(), 0.5, delta=0.025)
            self.assertEqual(item.pixmap().cacheKey(), start_pixmap)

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
        self.assertTrue(reader.library_toolbar.isHidden())
        self.assertTrue(reader.tabs.pivot.isHidden())
        self.assertTrue(reader.reader_tools.isVisible())
        self.assertEqual(reader.index, 2)

    def test_context_from_fullscreen_restores_chrome_and_returns_to_same_page(self):
        reader = self.reader
        reader.show_page(2)
        QTest.keyClick(reader.reader_page, Qt.Key.Key_F11)
        self.app.processEvents()
        self.assertTrue(reader.window.isFullScreen())
        self.assertTrue(reader.reader_back.isVisible())
        self.click("Mở bảng đọc")
        self.click("Ngữ cảnh")
        self.assertFalse(reader.window.isFullScreen())
        self.assertTrue(reader.library_toolbar.isVisible())
        self.assertTrue(reader.tabs.pivot.isVisible())
        self.assertTrue(reader.context_view.back_button.isVisible())
        QTest.mouseClick(reader.context_view.back_button, Qt.MouseButton.LeftButton)
        self.assertTrue(reader.tabs.currentWidgetIs(reader.reader_page))
        self.assertEqual((reader.chapter_id, reader.index), ("1", 2))
        self.assertFalse(reader.window.isFullScreen())

    def test_context_opened_from_series_returns_to_series_view(self):
        reader = self.reader
        reader.show_reader_catalog()
        self.assertTrue(reader.catalog_pages.currentWidget() is reader.work_page)
        for origin, expected in ((reader.work_page, "Về chi tiết truyện"),
                                 (reader.catalog, "Về danh sách truyện")):
            reader.tabs.setCurrentIndex(2)
            self.assertEqual(reader.context_view.back_button.text(), expected)
            QTest.mouseClick(reader.context_view.back_button, Qt.MouseButton.LeftButton)
            self.assertTrue(reader.tabs.currentWidgetIs(reader.catalog_pages))
            self.assertIs(reader.catalog_pages.currentWidget(), origin)
            reader.show_series_list()

    def test_pinned_and_overlay_sidebar_keep_reader_and_library_actions_accessible(self):
        reader = self.reader
        reader.show_page(2)
        pinned_width = reader.surface.width()
        self.click("Bỏ ghim bảng đọc")
        self.assertGreater(reader.surface.width(), pinned_width)
        overlay_width = reader.surface.width()
        self.click("Đóng bảng đọc")
        self.assertEqual(reader.surface.width(), overlay_width)
        self.click("Ẩn hoặc hiện bảng đọc")
        self.assertEqual(reader.surface.width(), overlay_width)
        self.click("Thu công cụ dịch")
        reader.translation_tools.motion.setCurrentTime(reader.translation_tools.motion.duration())
        self.assertTrue(reader.version.isVisible())
        self.assertFalse(reader.translate_button.isVisible())
        self.click("Mở công cụ dịch")
        reader.translation_tools.motion.setCurrentTime(reader.translation_tools.motion.duration())
        self.assertTrue(reader.translate_button.isVisible())
        self.click("Ngữ cảnh")
        self.assertEqual(reader.tabs.currentIndex(), 2)
        self.assertTrue(reader.library_toolbar.isVisible())
        link = reader.context_view.back_button
        self.assertTrue(link.isVisible())
        self.assertFalse(link.icon().isNull())
        self.assertEqual(link.text(), "Reader fixture")
        for position in (link.rect().center(), QPoint(14, link.height() // 2)):
            QTest.mouseClick(link, Qt.MouseButton.LeftButton, pos=position)
            self.app.processEvents()
            self.assertTrue(reader.tabs.currentWidgetIs(reader.reader_page))
            self.assertEqual((reader.chapter_id, reader.index), ("1", 2))
            self.click("Ngữ cảnh")
        link.setFocus()
        QTest.keyClick(link, Qt.Key.Key_Space)
        self.assertTrue(reader.tabs.currentWidgetIs(reader.reader_page))
        self.assertEqual(reader.index, 2)
        self.assertIs(reader.status.parentWidget(), reader.reader_tools.widget())
        self.click("Ghim bảng đọc")
        self.assertEqual(reader.surface.width(), pinned_width)

    def test_display_and_translation_modes_collapse_independently_and_reverse_smoothly(self):
        reader = self.reader
        for toggle, body, key, control in (
            (reader.display_toggle, reader.display_tools, "displayToolsOpen", reader.page_flip),
            (reader.translation_modes_toggle, reader.translation_modes, "translationModesOpen", reader.scene_translation),
        ):
            with self.subTest(section=key):
                height = body.height()
                toggle.click()
                self.assertEqual(body.motion.state(), QAbstractAnimation.State.Running)
                body.motion.setCurrentTime(75)
                self.app.processEvents()
                middle = body.height()
                self.assertLess(middle, height)
                self.assertGreater(middle, 0)
                self.assertFalse(reader.settings.value(key, type=bool))

                toggle.click()
                self.assertEqual(body.motion.startValue(), middle)
                body.motion.setCurrentTime(body.motion.duration())
                self.app.processEvents()
                self.assertTrue(control.isVisible())
                self.assertEqual(body.height(), height)

                toggle.click()
                body.motion.setCurrentTime(body.motion.duration())
                self.app.processEvents()
                self.assertFalse(control.isVisible())
                self.assertTrue(reader.target.isVisible())
                self.assertTrue(reader.translate_button.isVisible())
                self.assertTrue(reader.version.isVisible())
        self.assertFalse(reader.continuous_translation.isVisible())

    def test_collapsing_display_repaints_the_native_sidebar(self):
        if self.app.platformName() != "xcb":
            self.skipTest("Requires the native Qt X11 backing store")
        reader = self.reader
        self.addCleanup(setTheme, qconfig.theme, save=False)
        setTheme(Theme.DARK, save=False)
        with mangat_store.database() as db:
            db.execute("UPDATE works SET title='Reader fixture with a two-line chapter title' WHERE id='work'")
            db.execute("UPDATE chapters SET title='Sidebar disclosure rendering' WHERE id='1'")
        self.assertTrue(reader.open_chapter("1"))
        reader.window.resize(1090, 850)
        reader.resize(1090, 850)
        self.assertTrue(QTest.qWaitForWindowExposed(reader.window))
        viewport = reader.reader_tools.viewport()

        def capture_sidebar():
            origin = viewport.mapTo(reader.window, QPoint())
            # Leave out the independently animated scrollbar.
            return reader.window.screen().grabWindow(
                reader.window.winId(), origin.x(), origin.y(), viewport.width() - 12, viewport.height(),
            ).toImage()

        for pinned in (False, True):
            with self.subTest(pinned=pinned):
                reader.place_reader_panel(pinned)
                QTest.qWait(100)
                QTest.mouseClick(reader.display_toggle, Qt.MouseButton.LeftButton)
                QTest.mouseMove(reader.reader_back, QPoint(10, 10))
                QTest.qWait(reader.display_tools.motion.duration() + 80)
                self.assertTrue(reader.display_tools.isHidden())
                settled = capture_sidebar()
                self.assertFalse(settled.isNull())

                viewport.repaint()
                QTest.qWait(30)
                self.assertTrue(settled == capture_sidebar(), "The sidebar changed after a forced repaint")

                QTest.mouseClick(reader.display_toggle, Qt.MouseButton.LeftButton)
                QTest.qWait(reader.display_tools.motion.duration() + 80)

    def test_reader_shortcut_can_be_reassigned_and_reset_without_conflicts(self):
        reader = self.reader
        reader.open_reader_settings(2)
        keys = reader.reader_shortcuts
        keys.action_picker.setCurrentIndex(keys.action_picker.findData("right"))
        keys.editor.setKeySequence(QKeySequence("Home"))
        keys.save()
        self.assertIn("đã được dùng", keys.feedback.text())
        keys.editor.setKeySequence(QKeySequence("Alt+Left"))
        keys.save()
        self.assertIn("đã được dùng", keys.feedback.text())
        keys.editor.setKeySequence(QKeySequence("K"))
        keys.save()
        self.assertEqual(reader.settings.value("keybinds/right"), "K")
        reader.reader_settings.accept()
        reader.window.activateWindow()
        self.assertTrue(QTest.qWaitForWindowActive(reader.window))
        reader.reader_page.setFocus()
        QTest.keyClick(reader.reader_page, Qt.Key.Key_K)
        self.assertEqual(reader.index, 1)
        keys.reset()
        QTest.keyClick(reader.reader_page, Qt.Key.Key_D)
        self.assertEqual(reader.index, 2)

    def test_reader_shortcut_text_ignores_chinese_qt_labels(self):
        class ChineseQt(QTranslator):
            def isEmpty(self):
                return False

            def translate(self, context, text, disambiguation=None, n=-1):
                return {
                    ("QKeySequenceEdit", "Press shortcut"): "按快捷方式",
                    ("QShortcut", "Left"): "左方向",
                    ("QShortcut", "Up"): "上方向",
                }.get((context, text))

        translator = ChineseQt()
        self.assertTrue(self.app.installTranslator(translator))
        self.addCleanup(self.app.removeTranslator, translator)
        self.assertEqual(QKeySequence("Left").toString(QKeySequence.SequenceFormat.NativeText), "左方向")
        self.reader.open_reader_settings(2)
        keys = self.reader.reader_shortcuts
        field = keys.editor.findChild(QLineEdit)
        self.assertEqual(keys.current.text(), "← / A")
        self.assertEqual(field.placeholderText(), "Nhấn phím hoặc tổ hợp phím")

        QTest.keyClick(keys.editor, Qt.Key.Key_Up, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(field.text(), "Shift+↑")
        keys.save()
        self.assertEqual(keys.current.text(), "Shift+↑")
        self.assertEqual(self.reader.settings.value("keybinds/left"), "Shift+Up")
        self.assertEqual(field.placeholderText(), "Nhấn phím hoặc tổ hợp phím")
        self.reader.reader_settings.accept()

    def test_double_click_fullscreen_does_not_also_turn_page(self):
        reader = self.reader
        reader.artwork_click.setCurrentIndex(reader.artwork_click.findData("forward"))
        reader.double_click.setCurrentIndex(reader.double_click.findData("fullscreen"))
        point = reader.image.artwork_rect().center()
        QTest.mouseClick(reader.image, Qt.MouseButton.LeftButton, pos=point)
        self.assertTrue(reader.reader_click_timer.isActive())
        QTest.mouseDClick(reader.image, Qt.MouseButton.LeftButton, pos=point)
        self.app.processEvents()
        self.assertTrue(reader.window.isFullScreen())
        self.assertEqual(reader.index, 0)
        self.assertIsNone(reader.pending_reader_click)
        reader.exit_fullscreen()

    def test_new_series_defaults_to_rag_and_free_translation(self):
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

    def test_reader_passes_linked_context_in_both_translation_modes(self):
        reader = self.reader
        reader.logic.get_config = lambda: SimpleNamespace(translator=SimpleNamespace(translator="openai_hq"))
        reader.logic.start_library_translation = Mock(return_value=False)
        reader.target.setCurrentIndex(reader.target.findData("VIN"))
        reader.update_scene_translation()
        reader.logic.config_changed.emit()
        source = mangat_store.ROOT / "linked.sqlite3"
        reader.settings.setValue("contextSource/work", str(source))
        records = [dict(kind="address", subject="A → B", value="tôi / cô")]
        with patch.object(mangat_library.continuation, "continuation_context", return_value=records) as context:
            for scene in (False, True):
                reader.save_scene_translation(scene)
                reader.translate()
                context.assert_called_with("1", "VIN", linked_source=source)
                run = reader.logic.start_library_translation.call_args
                self.assertEqual(run.args[3], records)
                self.assertEqual(run.kwargs["scene_translation"], scene)

    def translate_after_choice(self, button, expected_text):
        clicked = []

        def choose():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, mangat_library.ReaderTranslationDialog):
                control = getattr(dialog, button)
                clicked.append(control.text())
                QTest.mouseClick(control, Qt.MouseButton.LeftButton)
            elif dialog:
                dialog.reject()

        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(choose)
        timer.start(0)
        try:
            self.reader.translate()
        finally:
            timer.stop()
        self.assertEqual(clicked, [expected_text])

    def test_resume_translates_only_missing_pages_and_queues_memory_for_the_whole_chapter(self):
        reader = self.reader
        reader.logic.get_config = lambda: SimpleNamespace(translator=SimpleNamespace(translator="gemini"))
        reader.logic.start_library_translation = Mock(return_value=True)
        reader.logic.state_manager = Mock()
        reader.logic.state_manager.is_translating.return_value = False
        reader.logic.state_manager.get_status_message.return_value = "Done"
        reader.target.setCurrentIndex(reader.target.findData("VIN"))
        old_output = mangat_store.ROOT / "translations" / "1" / "VIN" / "old-run"
        old_output.mkdir(parents=True)
        saved = old_output / "existing.png"
        self.assertTrue(QImage(reader.pages[0]).save(str(saved)))
        with mangat_store.database() as db:
            db.execute("INSERT INTO translations VALUES ('1','VIN',0,?)", (str(saved),))
            db.execute("INSERT INTO translations VALUES ('1','VIN',1,?)", (str(old_output / "missing.png"),))
            db.execute("INSERT INTO translations VALUES ('1','ENG',4,?)", (str(saved),))

        with patch.object(mangat_library.continuation, "continuation_context", return_value=[]):
            self.translate_after_choice("continue_button", "Dịch tiếp 4 trang")
            args = reader.logic.start_library_translation.call_args.args
            self.assertEqual(args[0], reader.pages[1:])
            self.assertEqual(reader.version.currentData(), "VIN")
            self.assertEqual(reader.reader_display_paths[0], str(saved))
            self.assertNotIn(0, reader.image.obscured_pages)
            first_output = reader.active_translation[3]
            resumed_page = self.save_translated_page(first_output, 1)
            reader.poll_jobs()
            with mangat_store.database() as db:
                self.assertIsNone(db.execute("SELECT revision FROM chapter_memory_jobs").fetchone())

            self.translate_after_choice("continue_button", "Dịch tiếp 3 trang")
            self.assertEqual(reader.logic.start_library_translation.call_args.args[0], reader.pages[2:])
            output = reader.active_translation[3]
            self.assertNotEqual(output, first_output)
            for index in (2, 3, 4):
                self.save_translated_page(output, index)
            reader.poll_jobs()

        result = reader.saved_translation_paths("1", "VIN")
        self.assertEqual(result[0], str(saved))
        self.assertEqual(result[1], resumed_page)
        with mangat_store.database() as db:
            job = db.execute("SELECT revision,paths FROM chapter_memory_jobs").fetchone()
        self.assertEqual(job["revision"], output.name)
        self.assertEqual(json.loads(job["paths"]), reader.pages)

    def test_completed_target_is_displayed_without_starting_translation(self):
        reader = self.reader
        reader.target.setCurrentIndex(reader.target.findData("VIN"))
        reader.logic.start_library_translation = Mock()
        with mangat_store.database() as db:
            db.executemany("INSERT INTO translations VALUES ('1','VIN',?,?)", enumerate(reader.pages))
        with patch.object(mangat_library.continuation, "snapshot") as snapshot:
            self.translate_after_choice("continue_button", "Mở bản dịch")
        snapshot.assert_not_called()
        reader.logic.start_library_translation.assert_not_called()
        self.assertEqual(reader.version.currentData(), "VIN")
        self.assertIn("Đã dịch đủ 5 trang", reader.status.text())

    def test_finished_chapter_is_reviewed_before_queuing_memory(self):
        from desktop_qt_ui.mangat_review import ReviewResult
        from manga_translator.config import Config, Translator

        reader = self.reader
        config = Config()
        config.translator.translator = Translator.openai_hq
        reader.logic.get_config = lambda: config
        reader.logic.start_library_translation = Mock(return_value=True)
        reader.logic.state_manager = Mock()
        reader.logic.state_manager.is_translating.return_value = False
        reader.logic.state_manager.get_status_message.return_value = "Done"
        reader.target.setCurrentIndex(reader.target.findData("VIN"))
        review = Future()
        with (patch.object(mangat_library.continuation, "continuation_context", return_value=[]),
              patch.object(mangat_library, "lettering_metadata_path", return_value="fixture.json"),
              patch.object(reader.analysis_executor, "submit", return_value=review)):
            reader.translate()
            output = reader.active_translation[3]
            for index in range(len(reader.pages)):
                self.save_translated_page(output, index)
            reader.poll_jobs()
            self.assertIs(reader.chapter_review[0], review)
            reader.show_chapter_review_progress(reader.chapter_review[1], 2, 5, 1)
            self.assertIn("2/5 trang", reader.status.text())
            with mangat_store.database() as db:
                self.assertIsNone(db.execute("SELECT revision FROM chapter_memory_jobs").fetchone())
            review.set_result(ReviewResult(repaired=2))
            reader.poll_jobs()

        self.assertIsNone(reader.chapter_review)
        self.assertIn("Đã sửa 2 vùng chữ", reader.status.text())
        with mangat_store.database() as db:
            self.assertEqual(db.execute("SELECT revision FROM chapter_memory_jobs").fetchone()[0], output.name)

    def test_continuous_translation_recovers_unqueued_memory_after_review(self):
        from desktop_qt_ui.mangat_review import ReviewResult
        from manga_translator.config import Config

        reader = self.reader
        reader.logic.get_config = Config
        reader.continuous_translation.setChecked(True)
        revision = mangat_library.continuation.snapshot("1", "VIN", [], resume=False)
        output = mangat_store.library_root() / "translations" / "1" / "VIN" / revision
        output.mkdir(parents=True)
        saved = []
        for index, source in enumerate(reader.pages):
            destination = output / f"{index}.png"
            self.assertTrue(QImage(source).save(str(destination)))
            saved.append(str(destination))
        with mangat_store.database() as db:
            db.executemany("INSERT INTO translations VALUES ('1','VIN',?,?)", enumerate(saved))
        reader.begin_continuous(reader.reader_row, "VIN")
        review = Future()
        with (patch.object(reader, "chapter_context", return_value=[]),
              patch.object(mangat_library, "lettering_metadata_path", return_value="fixture.json"),
              patch.object(reader.analysis_executor, "submit", return_value=review)):
            self.assertTrue(reader.start_chapter_review("1", "VIN", "", "openai_hq"))
        review.set_result(ReviewResult())
        reader.poll_chapter_review()
        with mangat_store.database() as db:
            job = db.execute("SELECT revision,state FROM chapter_memory_jobs WHERE chapter='1'").fetchone()
        self.assertEqual(job["state"], "pending")
        self.assertEqual(job["revision"], revision)
        self.assertEqual(reader.continuous_run.waiting_revision, revision)

    def test_continuous_translation_waits_for_memory_and_resumes_later_chapters_in_background(self):
        reader = self.reader
        reader.logic.get_config = lambda: SimpleNamespace(translator=SimpleNamespace(translator="gemini"))
        reader.logic.start_library_translation = Mock(return_value=True)
        reader.logic.state_manager = Mock()
        reader.logic.state_manager.is_translating.return_value = False
        reader.logic.state_manager.get_status_message.return_value = "Done"
        reader.target.setCurrentIndex(reader.target.findData("VIN"))
        with mangat_store.database() as db:
            paths = json.dumps(reader.pages)
            db.executemany("""
                INSERT INTO chapters (id,work,number,language,groups_text,pages,reference)
                VALUES (?,'work',?,?,'Fixture',?,?)
            """, (("3", "3", "ja", paths, 0), ("4", "4", "ja", "[]", 0), ("5", "5", "ja", paths, 0),
                  ("reference", "2.5", "ja", "[]", 1), ("english", "2.6", "en", "[]", 0)))
            db.executemany("INSERT INTO translations VALUES ('2','VIN',?,?)", enumerate(reader.pages))
            db.execute("INSERT INTO translations VALUES ('3','VIN',0,?)", (reader.pages[0],))

        self.assertFalse(reader.continuous_translation.isChecked())
        reader.continuous_translation.setChecked(True)
        with patch.object(reader, "poll_continuation"), \
                patch.object(mangat_library.continuation, "continuation_context", return_value=[]) as context:
            reader.translate()
            first = reader.active_translation[3]
            for index in range(len(reader.pages)):
                self.save_translated_page(first, index)
            reader.poll_jobs()
            self.assertIsNone(reader.active_translation)
            self.assertTrue(reader.cancel_button.isEnabled())
            self.assertEqual(reader.logic.start_library_translation.call_count, 1)

            reader.open_chapter("3", page=1)
            self.assertIn(("3", 1), reader.scroll_translation.effects)
            self.assertNotIn(("3", 0), reader.queued_reader_pages)
            reader.open_chapter("1", page=3)
            reader.target.setCurrentIndex(reader.target.findData("ENG"))
            with mangat_store.database() as db:
                db.execute("UPDATE chapter_memory_jobs SET state='done' WHERE revision=?", (first.name,))
            reader.poll_jobs()
            self.assertEqual(reader.active_translation[:2], ("3", "VIN"))
            job = reader.logic.start_library_translation.call_args
            self.assertEqual(job.args[0], reader.pages[1:])
            self.assertEqual(job.kwargs["priority_page"], reader.pages[1])
            self.assertFalse(job.kwargs["notify_success"])
            self.assertEqual(context.call_args.args, ("3", "VIN"))
            self.assertEqual((reader.chapter_id, reader.index), ("1", 3))

            output = reader.active_translation[3]
            for index in range(1, len(reader.pages)):
                self.save_translated_page(output, index)
            reader.poll_jobs()
            with mangat_store.database() as db:
                db.execute("UPDATE chapter_memory_jobs SET state='failed' WHERE revision=?", (output.name,))
            reader.poll_jobs()
            self.assertIsNone(reader.continuous_run)
            self.assertIn("Chương 4 chưa đủ trang nguồn", reader.continuous_status.text())
            self.assertEqual(reader.logic.start_library_translation.call_count, 2)
            self.assertEqual(reader.saved_translation_paths("3", "VIN")[0], reader.pages[0])

    def test_continuous_translation_stops_after_incomplete_chapter_or_user_action(self):
        reader = self.reader
        reader.logic.get_config = lambda: SimpleNamespace(translator=SimpleNamespace(translator="google"))
        reader.logic.start_library_translation = Mock(return_value=True)
        reader.logic.stop_task = Mock(return_value=True)
        reader.logic.state_manager = Mock()
        reader.logic.state_manager.is_translating.return_value = False
        reader.logic.state_manager.get_status_message.return_value = "Done"

        for action, message in ((None, "còn trang chưa dịch"), ("toggle", "Đã tắt dịch liên tục"),
                                ("stop", "Đã dừng dịch liên tục")):
            with self.subTest(action=action):
                reader.logic.start_library_translation.reset_mock()
                reader.logic.stop_task.reset_mock()
                reader.continuous_translation.setChecked(True)
                reader.translate()
                if action == "toggle":
                    reader.continuous_translation.setChecked(False)
                elif action == "stop":
                    reader.cancel_task()
                reader.poll_jobs()
                self.assertIsNone(reader.continuous_run)
                self.assertIsNone(reader.active_translation)
                self.assertEqual(reader.logic.start_library_translation.call_count, 1)
                self.assertEqual(reader.logic.stop_task.call_count, int(action == "stop"))
                self.assertIn(message, reader.continuous_status.text())

    def test_continuous_translation_can_start_after_a_saved_chapter_and_finish(self):
        reader = self.reader
        reader.logic.get_config = lambda: SimpleNamespace(translator=SimpleNamespace(translator="google"))
        reader.logic.start_library_translation = Mock(return_value=True)
        reader.logic.state_manager = Mock()
        reader.logic.state_manager.is_translating.return_value = False
        reader.logic.state_manager.get_status_message.return_value = "Done"
        reader.target.setCurrentIndex(reader.target.findData("VIN"))
        reader.continuous_translation.setChecked(True)
        with mangat_store.database() as db:
            db.executemany("INSERT INTO translations VALUES ('1','VIN',?,?)", enumerate(reader.pages))
        self.translate_after_choice("continue_button", "Dịch từ chương kế tiếp")
        self.assertEqual(reader.active_translation[:2], ("2", "VIN"))
        for index in range(len(reader.pages)):
            self.save_translated_page(reader.active_translation[3], index)
        reader.poll_jobs()
        self.assertIsNone(reader.continuous_run)
        self.assertIn("Đã dịch hết", reader.continuous_status.text())
        self.assertEqual(reader.chapter_id, "1")

    def start_continuous_after_saved_chapter(self, *, catalog_available):
        reader = self.reader
        work = "11111111-1111-1111-1111-111111111111"
        with mangat_store.database() as db:
            db.execute("INSERT INTO works (id,title) VALUES (?, 'MangaDex fixture')", (work,))
            db.execute("UPDATE chapters SET work=? WHERE id='1'", (work,))
            db.execute("UPDATE reading_history SET work=? WHERE chapter='1'", (work,))
            db.executemany("INSERT INTO translations VALUES ('1','VIN',?,?)", enumerate(reader.pages))
            if catalog_available:
                db.execute("INSERT INTO inbox(kind,item,role,state) VALUES ('title',?,'translate','done')", (work,))
        self.assertTrue(reader.open_chapter("1"))
        reader.show_page(3)
        reader.logic.get_config = lambda: SimpleNamespace(translator=SimpleNamespace(translator="google"))
        reader.logic.start_library_translation = Mock(return_value=True)
        reader.logic.state_manager = Mock()
        reader.logic.state_manager.is_translating.return_value = False
        reader.logic.state_manager.get_status_message.return_value = "Done"
        reader.target.setCurrentIndex(reader.target.findData("VIN"))
        reader.continuous_translation.setChecked(True)
        return work

    def test_continuous_translation_discovers_and_downloads_the_next_release_without_navigating(self):
        reader = self.reader
        work = self.start_continuous_after_saved_chapter(catalog_available=False)
        preferred = "22222222-2222-2222-2222-222222222222"
        self.translate_after_choice("continue_button", "Dịch từ chương kế tiếp")
        catalog_future, chapter_future = Future(), Future()
        with patch.object(reader.executor, "submit", side_effect=(catalog_future, chapter_future)) as submit:
            reader.poll_jobs()
            self.assertEqual((reader.job["kind"], reader.job["item"], reader.job["role"]),
                             ("catalog", work, "download"))
            with mangat_store.database() as db:
                db.executemany("""INSERT INTO chapters(id,work,number,language,groups_text,reference)
                                  VALUES (?,?, '2',?,?,?)""", (
                    (preferred, work, "ja", "Fixture", 0),
                    ("33333333-3333-3333-3333-333333333333", work, "ja", "Other", 0),
                    ("english", work, "en", "Fixture", 0), ("reference", work, "ja", "Fixture", 1),
                ))
            catalog_future.set_result(work)
            reader.poll_jobs()
            reader.poll_jobs()
            self.assertEqual((reader.job["kind"], reader.job["item"], reader.job["role"]),
                             ("chapter", preferred, "download"))
            reader.poll_jobs()
            self.assertEqual(submit.call_count, 2)
            self.assertIn("Đang tải ảnh nguồn chương 2", reader.continuous_status.text())
            reader.logic.start_library_translation.assert_not_called()
            with mangat_store.database() as db:
                db.execute("UPDATE chapters SET pages=? WHERE id=?", (json.dumps(reader.pages), preferred))
            chapter_future.set_result(work)
            reader.poll_jobs()
            reader.logic.start_library_translation.assert_not_called()
            reader.poll_jobs()
        self.assertEqual(reader.active_translation[:2], (preferred, "VIN"))
        self.assertEqual(reader.logic.start_library_translation.call_args.args[0], reader.pages)
        self.assertEqual((reader.chapter_id, reader.index), ("1", 3))
        self.assertFalse(reader.chapter_loading.isVisible())

    def test_continuous_translation_keeps_local_chapters_available_when_catalog_lookup_fails(self):
        reader = self.reader
        work = self.start_continuous_after_saved_chapter(catalog_available=False)
        with mangat_store.database() as db:
            db.execute("UPDATE chapters SET work=? WHERE id='2'", (work,))
        self.translate_after_choice("continue_button", "Dịch từ chương kế tiếp")
        catalog = Future()
        with patch.object(reader.executor, "submit", return_value=catalog) as submit:
            reader.poll_jobs()
            catalog.set_exception(OSError("catalog unavailable"))
            reader.poll_jobs()
            reader.poll_jobs()
            self.assertEqual(reader.active_translation[:2], ("2", "VIN"))
            for index in range(len(reader.pages)):
                self.save_translated_page(reader.active_translation[3], index)
            reader.poll_jobs()
        submit.assert_called_once()
        self.assertIsNone(reader.continuous_run)
        self.assertIn("Không tải được danh sách chương", reader.continuous_status.text())

    def test_continuous_translation_retries_incomplete_download_and_stays_stopped_after_cancel(self):
        reader = self.reader
        work = self.start_continuous_after_saved_chapter(catalog_available=True)
        chapter = "22222222-2222-2222-2222-222222222222"
        missing = Path(reader.pages[0]).with_name("missing.png")
        paths = [reader.pages[0], str(missing)]
        with mangat_store.database() as db:
            db.execute("""INSERT INTO chapters(id,work,number,language,groups_text,pages)
                          VALUES (?,?,'2','ja','Fixture',?)""", (chapter, work, json.dumps(paths)))
        first, retry = Future(), Future()
        with patch.object(reader.executor, "submit", side_effect=(first, retry)) as submit:
            self.translate_after_choice("continue_button", "Dịch từ chương kế tiếp")
            reader.poll_jobs()
            first.set_exception(OSError("download interrupted"))
            reader.poll_jobs()
            reader.poll_jobs()
            self.assertIsNone(reader.continuous_run)
            self.assertIn("Không tải đủ ảnh nguồn chương 2", reader.continuous_status.text())
            reader.logic.start_library_translation.assert_not_called()

            self.translate_after_choice("continue_button", "Dịch từ chương kế tiếp")
            reader.poll_jobs()
            self.assertEqual(submit.call_count, 2)
            reader.cancel_task()
            missing.touch()
            retry.set_result(work)
            reader.poll_jobs()
            reader.poll_jobs()
        self.assertIsNone(reader.continuous_run)
        self.assertIn("Đã dừng dịch liên tục", reader.continuous_status.text())
        reader.logic.start_library_translation.assert_not_called()
        self.assertEqual((reader.chapter_id, reader.index), ("1", 3))
        with mangat_store.database() as db:
            self.assertEqual(db.execute("SELECT state FROM inbox WHERE item=?", (chapter,)).fetchone()[0], "done")

    def test_reader_can_cancel_or_explicitly_retranslate_a_saved_chapter(self):
        reader = self.reader
        reader.logic.get_config = lambda: SimpleNamespace(translator=SimpleNamespace(translator="gemini"))
        reader.logic.start_library_translation = Mock(return_value=True)
        reader.target.setCurrentIndex(reader.target.findData("VIN"))
        with mangat_store.database() as db:
            db.execute("INSERT INTO translations VALUES ('1','VIN',0,?)", (reader.pages[0],))
        with patch.object(mangat_library.continuation, "snapshot") as snapshot:
            self.translate_after_choice("cancel_button", "Hủy")
        snapshot.assert_not_called()
        reader.logic.start_library_translation.assert_not_called()
        with patch.object(mangat_library.continuation, "continuation_context", return_value=[]):
            self.translate_after_choice("redo_button", "Dịch lại toàn bộ")
        self.assertEqual(reader.logic.start_library_translation.call_args.args[0], reader.pages)
        self.assertEqual(reader.saved_translation_paths("1", "VIN")[0], reader.pages[0])
        output = reader.active_translation[3]
        translated_page = self.save_translated_page(output, 0)
        self.assertEqual(reader.saved_translation_paths("1", "VIN")[0], translated_page)
        self.assertTrue(Path(reader.pages[0]).is_file())

    def test_completed_openai_run_queues_memory_even_after_switching_provider(self):
        reader = self.reader
        reader.logic.get_config = lambda: SimpleNamespace(translator=SimpleNamespace(translator="openai_hq"))
        reader.logic.state_manager = Mock()
        reader.logic.state_manager.is_translating.return_value = False
        reader.logic.state_manager.get_status_message.return_value = "Done"
        reader.logic.start_library_translation = Mock(return_value=True)
        reader.target.setCurrentIndex(reader.target.findData("VIN"))
        reader.translate()
        output = reader.active_translation[3]
        reader.logic.get_config = lambda: SimpleNamespace(translator=SimpleNamespace(translator="none"))
        for index in range(len(reader.pages)):
            self.save_translated_page(output, index)
        reader.poll_jobs()
        with mangat_store.database() as db:
            job = db.execute("SELECT revision,provider,state FROM chapter_memory_jobs").fetchone()
        self.assertEqual(tuple(job), (output.name, "openai_hq", "pending"))
        with patch.object(reader, "start_continuation_job", return_value=True) as start:
            reader.poll_continuation()
        self.assertEqual(start.call_args.kwargs["provider"], "openai_hq")

    def start_chapter_translation(self):
        reader = self.reader
        reader.logic.get_config = lambda: SimpleNamespace(translator=SimpleNamespace(translator="gemini"))
        reader.logic.start_library_translation = Mock(return_value=True)
        reader.target.setCurrentIndex(reader.target.findData("VIN"))
        with (patch.object(mangat_library.continuation, "continuation_context", return_value=[]),
              patch.object(mangat_library.continuation, "snapshot", return_value="fixture-run")):
            reader.translate()
        return reader.active_translation[3]

    def save_translated_page(self, output, index):
        reader = self.reader
        destination = output / f"translated-{index}.png"
        destination.parent.mkdir(parents=True, exist_ok=True)
        image = QImage(reader.pages[index])
        image.fill(Qt.GlobalColor.green)
        self.assertTrue(image.save(str(destination)))
        reader.logic.file_translated.emit({
            "source_path": reader.pages[index],
            "output_path": str(destination),
        })
        self.app.processEvents()
        return str(destination)

    def test_chapter_translation_waiting_overlay_starts_after_web_wave(self):
        reader = self.reader
        overlay = reader.scroll_translation
        wave = Mock(active={("1", 0)}, closed=False, start_failed=False)
        with (patch("desktop_qt_ui.ui.mangat_translation_overlay.EglWave.available", return_value=False),
              patch("desktop_qt_ui.ui.mangat_translation_overlay.web_wave_available", return_value=True),
              patch("desktop_qt_ui.ui.mangat_translation_overlay.WebWave", return_value=wave)):
            self.start_chapter_translation()
        bounds = overlay.effects[("1", 0)].bounds
        source_point = bounds.topLeft() + QPoint(15, 15)
        viewport = reader.scroll.viewport()
        self.assertEqual(viewport.grab().toImage().pixelColor(source_point), QColor(Qt.GlobalColor.white))
        self.assertIsNone(overlay.badge.orb_frame)
        wave.closed = True
        overlay.finish_wave(wave, wave.active)
        self.assertNotEqual(viewport.grab().toImage().pixelColor(source_point), QColor(Qt.GlobalColor.white))
        self.assertTrue(overlay.badge.orb_frame.isCallable())

    def test_chapter_translation_reveals_each_saved_page(self):
        reader = self.reader
        with (patch("desktop_qt_ui.ui.mangat_translation_overlay.EglWave.available", return_value=False),
              patch("desktop_qt_ui.ui.mangat_translation_overlay.web_wave_available", return_value=False)):
            output = self.start_chapter_translation()
        overlay = reader.scroll_translation
        self.assertIn(("1", 0), overlay.effects)
        self.assertIsNotNone(overlay.effects[("1", 0)].qt_wave_started)
        QTest.qWait(850)
        self.assertEqual(overlay.effects[("1", 0)].bounds, reader.reader_image_bounds())
        self.assertTrue(overlay.isVisible())
        self.assertTrue(overlay.timer.isActive())
        self.assertIsNone(overlay.egl_wave)
        self.assertIsNone(overlay.web_wave)
        reader.scroll.viewport().grab()
        self.assertTrue(overlay.badge.orb_frame.isCallable())
        first = overlay.badge.orb_frame.call([QJSValue(0.25)]).toVariant()
        second = overlay.badge.orb_frame.call([QJSValue(0.5)]).toVariant()
        self.assertTrue(first and second)
        self.assertNotEqual(first, second)

        self.save_translated_page(output, 0)
        self.assertEqual(reader.version.currentData(), "VIN")
        self.assertIsNotNone(reader.active_translation)
        self.assertIsNotNone(overlay.effects[("1", 0)].finished)
        self.assertEqual(reader.image.pixmap().toImage().pixelColor(10, 10),
                         QColor(Qt.GlobalColor.green))
        QTest.qWait(400)
        self.assertFalse(overlay.isVisible())
        self.assertFalse(overlay.timer.isActive())

        reader.show_page(1)
        self.assertEqual(set(overlay.effects), {("1", 1)})
        self.assertIn(1, reader.image.obscured_pages)
        point = overlay.effects[("1", 1)].bounds.topLeft() + QPoint(10, 10)
        self.assertNotEqual(reader.scroll.viewport().grab().toImage().pixelColor(point),
                            QColor(Qt.GlobalColor.cyan))
        reader.version.setCurrentIndex(0)
        self.save_translated_page(output, 1)
        self.assertEqual(reader.version.currentData(), "")
        self.assertFalse(overlay.isVisible())

        reader.show_page(2)
        self.assertTrue(overlay.isVisible())
        reader.logic.stop_task = Mock(return_value=True)
        reader.cancel_task()
        reader.show_page(3)
        self.assertFalse(overlay.isVisible())
        self.assertFalse(reader.image.obscured_pages)

    def test_translation_overlay_tracks_each_spread_and_visible_strip_page(self):
        reader = self.reader
        reader.mode.setCurrentIndex(reader.mode.findData("double"))
        reader.show_page(3)
        self.app.processEvents()
        output = self.start_chapter_translation()
        self.assertEqual(set(reader.scroll_translation.effects), {("1", 3), ("1", 4)})
        self.save_translated_page(output, 3)
        self.assertIsNotNone(reader.scroll_translation.effects[("1", 3)].finished)
        self.assertIsNone(reader.scroll_translation.effects[("1", 4)].finished)

        reader.mode.setCurrentIndex(reader.mode.findData("vertical"))
        reader.show_page(4)
        self.app.processEvents()
        self.assertIn(("1", 4), reader.strip_translation.effects)
        self.assertFalse(reader.scroll_translation.isVisible())
        scroll = reader.strip.verticalScrollBar().value()
        path = self.save_translated_page(output, 4)
        self.assertEqual(reader.strip.paths[4], path)
        self.assertEqual(reader.strip.verticalScrollBar().value(), scroll)
        self.assertIsNotNone(reader.strip_translation.effects[("1", 4)].finished)

    def test_translation_badge_tracks_each_page_by_source_path(self):
        reader = self.reader
        with patch("desktop_qt_ui.ui.mangat_translation_overlay.EglWave.available", return_value=False):
            output = self.start_chapter_translation()
        overlay = reader.scroll_translation
        progress = reader.logic.file_translation_progress
        self.assertIsNone(overlay.effects[("1", 0)].progress)
        progress.emit(reader.pages[0], "preprocessed")
        progress.emit(reader.pages[1], "translated")
        progress.emit(reader.pages[1], "preprocessed")
        self.assertEqual(overlay.effects[("1", 0)].progress, 25)
        reader.show_page(1)
        self.assertEqual(overlay.effects[("1", 1)].progress, 50)
        progress.emit(reader.pages[1], "rendered")
        self.assertEqual(overlay.effects[("1", 1)].progress, 75)
        with patch("desktop_qt_ui.ui.mangat_translation_overlay.monotonic", return_value=50.0):
            self.save_translated_page(output, 1)
            progress.emit(reader.pages[1], "preprocessed")
            self.assertEqual(overlay.effects[("1", 1)].progress, 100)
        reader.show_page(2)
        self.assertIsNone(overlay.effects[("1", 2)].progress)

    def test_reader_reveal_gets_a_painted_frame_after_event_loop_delay(self):
        from PyQt6.QtGui import QPainter

        reader = self.reader
        output = self.start_chapter_translation()
        overlay = reader.scroll_translation
        with patch("desktop_qt_ui.ui.mangat_translation_overlay.monotonic", return_value=50.0):
            self.save_translated_page(output, 0)
        effect = overlay.effects[("1", 0)]
        # Emulate the task completing while Windows is busy and misses paint events.
        effect.reveal_started = None
        with patch("desktop_qt_ui.ui.mangat_translation_overlay.monotonic", return_value=51.0):
            overlay.tick()
        self.assertEqual(overlay.effects[("1", 0)].progress, 100)
        image = QImage(overlay.size(), QImage.Format.Format_ARGB32)
        painter = QPainter(image)
        try:
            overlay.paint_page(painter, effect, 51.0)
        finally:
            painter.end()
        self.assertEqual(effect.reveal_started, 51.0)
        with patch("desktop_qt_ui.ui.mangat_translation_overlay.monotonic", return_value=52.0):
            overlay.tick()
        self.assertNotIn(("1", 0), overlay.effects)

    def test_pending_strip_page_is_obscured_as_soon_as_it_scrolls_into_view(self):
        reader = self.reader
        reader.mode.setCurrentIndex(reader.mode.findData("vertical"))
        self.start_chapter_translation()
        strip = reader.strip
        viewport = strip.viewport()
        for _ in range(100):
            effects = reader.strip_translation.effects
            below_viewport = [
                index for index in sorted(strip.loaded)
                if ("1", index) not in effects
                and strip.labels[index].mapTo(viewport, QPoint()).y() >= viewport.height()
            ]
            if effects and below_viewport:
                break
            QTest.qWait(20)
        else:
            self.fail("Expected a visible overlay and a preloaded page below the viewport")
        page = below_viewport[0]
        self.assertIn(page, strip.labels[page].obscured_pages)
        strip.verticalScrollBar().setValue(strip.labels[page].y() - 8)
        self.assertIn(("1", page), reader.strip_translation.effects)
