import _bootstrap  # noqa: F401

import json
from pathlib import Path
import sys
from time import monotonic

import cv2
import numpy as np
from PIL import Image
from PyQt6.QtCore import QObject, QPoint, QProcess, QSettings, Qt, pyqtSignal
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget
import pytest

from desktop_qt_ui.mangat_lettering import LetteringPage
from desktop_qt_ui.mangat_missed_dialogue import SelectionError, load_ocr_styles, merge_draft, stored_dialogue
from desktop_qt_ui import mangat_store
from desktop_qt_ui.mangat_store import database
from desktop_qt_ui.ui import mangat_library
from manga_translator.config import Config
from manga_translator.reader_ocr_memory import accepted_crops, learned_crops, source_styles


REGION = {
    "target_lang": "VIN", "translation": "Xin chào!", "text": "Hello!",
    "center": [20, 20], "angle": 0, "font_size": 15,
    "lines": [[[12, 14], [25, 14], [25, 23], [12, 23]]],
    "render_box_rect_local": [-8, -6, 5, 3],
}
_app = None


def test_reuses_saved_translation_only_for_a_single_fully_selected_fallback():
    rgb = np.full((100, 100, 3), 255, dtype=np.uint8)
    row = dict(REGION, reader_layout_fallback={"reason": "outside_balloon", "text": "Xin chào!"})
    page = LetteringPage(rgb, rgb, rgb, (), {"regions": [row]})
    region, _ = stored_dialogue(page, (9, 10, 29, 28), "VIN")
    assert region.data["translation"] == "Xin chào!"
    assert not stored_dialogue(page, (16, 10, 29, 28), "VIN")
    assert not stored_dialogue(page, (0, 0, 100, 100), "VIN")
    assert not stored_dialogue(page, (9, 10, 29, 28), "ENG")


@pytest.mark.parametrize("light", [False, True])
def test_confirmed_style_proposes_unrecognized_words_of_the_same_appearance(light):
    ink, paper = (255, 65) if light else (0, 217)
    source = np.full((360, 480, 3), paper, dtype=np.uint8)
    cv2.putText(source, "HELLO", (100, 70), cv2.FONT_HERSHEY_SIMPLEX, .85, (ink,) * 3, 2)
    row = dict(REGION, center=[145, 60], lines=[[[100, 49], [190, 49], [190, 74], [100, 74]]])
    styles = source_styles(source, [row])
    assert styles and styles[0][0] is light

    other = np.full_like(source, paper)
    cv2.putText(other, "GOOD DAY", (170, 170), cv2.FONT_HERSHEY_SIMPLEX, .85, (ink,) * 3, 2)
    proposals = learned_crops(other, styles, [], .7)
    assert proposals and all(135 < line.pts[:, 1].min() < 175 for line in proposals)
    for line in proposals:
        line.text, line.prob = "GOOD DAY", .94
    assert accepted_crops(proposals, proposals, .7) == proposals
    assert not learned_crops(other, styles, proposals, .7)
    proposals[0].prob = .4
    assert proposals[0] not in accepted_crops(proposals, proposals, .7)


def test_draft_preserves_existing_pixels_and_rejects_overlapping_edits():
    source = np.full((60, 60, 3), 255, dtype=np.uint8)
    translated = source.copy()
    translated[30, 30] = 0
    bounds = (10, 10, 50, 50)
    clean = source[10:50, 10:50]
    rendered = clean.copy()
    rendered[10, 12] = 0
    page = LetteringPage(source, source, translated, (), {"regions": []})
    pixels, _, rows = merge_draft(page, bounds, rendered, clean, [REGION])
    assert np.all(pixels[20, 20] == 0)
    assert np.all(pixels[10, 12] == 0)
    assert rows[0]["center"] == [30, 30]
    assert rows[0]["lines"][0][0] == [22, 24]
    assert rows[0]["render_box_rect_local"] == REGION["render_box_rect_local"]
    rendered[20, 20] = 0
    with pytest.raises(SelectionError, match="đè lên"):
        merge_draft(page, bounds, rendered, clean, [REGION])


def test_select_preview_and_save_reader_revision(tmp_path, monkeypatch):
    global _app
    _app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("MANGAT_LIBRARY_SETTINGS_DIR", str(tmp_path / "settings"))
    monkeypatch.setattr(mangat_store, "ROOT", tmp_path)
    with database() as db:
        db.execute("INSERT INTO works (id,title) VALUES ('work','Fixture')")
        db.execute("INSERT INTO works (id,title) VALUES ('other','Another work')")
        db.executemany("""INSERT INTO chapters (id,work,number,language,groups_text,pages)
                          VALUES (?,?,?,?,'Fixture','[]')""", [
            ("chapter", "work", "1", "en"), ("next", "work", "2", "en"),
            ("earlier", "work", "0", "en"), ("different-language", "work", "2", "ja"),
            ("other-work", "other", "2", "en"),
        ])
        db.execute("INSERT INTO translations VALUES ('chapter','VIN',0,?)", (str(tmp_path / "old.png"),))
    drawing = np.full((100, 100, 3), 255, dtype=np.uint8)
    drawing[54:62, [53, 58, 63]] = 0
    drawing[57:59, 53:59] = 0
    source = Image.fromarray(drawing)
    source.save(tmp_path / "source.png")
    old = source.copy()
    old.putpixel((2, 2), (0, 0, 0))
    old.save(tmp_path / "old.png")
    (tmp_path / "old.lettering.json").write_text(
        json.dumps({"regions": [REGION], "last_output_path": str(tmp_path / "old.png")}),
        encoding="utf-8",
    )
    with database() as db:
        db.execute("UPDATE chapters SET pages=? WHERE id='chapter'", (json.dumps([str(tmp_path / "source.png")]),))

    class Logic(QObject):
        file_translated = pyqtSignal(dict)
        file_translation_progress = pyqtSignal(str, str)
        config_changed = pyqtSignal()

        def get_config(self):
            return Config()

    window = QWidget()
    window._switch_main_page = lambda *_: None
    window.app_logic = Logic(window)
    window.app_logic.config_service = window.app_logic
    settings = QSettings(str(tmp_path / "reader.ini"), QSettings.Format.IniFormat)
    settings.setValue("sidebarPinned", True)
    monkeypatch.setattr(mangat_library, "QSettings", lambda *_: settings)
    reader = mangat_library.Library(window)
    reader.timer.stop()
    window.resize(980, 700)
    reader.resize(980, 700)
    window.show()
    assert reader.open_chapter("chapter")
    reader.version.setCurrentIndex(reader.version.findData("VIN"))
    prepared = []

    def prepare_config(*_):
        prepared.append(True)
        return Config()

    monkeypatch.setattr(reader, "missed_dialogue_config", prepare_config)
    reader.missed_dialogue_button.click()
    selection = reader.missed_dialogue
    selection.overlay.animating = False
    actual_start = QProcess.start
    fixture = """
import json, sys
from pathlib import Path
from PIL import Image
folder = Path(json.load(sys.stdin)['folder'])
image = Image.open(folder / 'source.png')
image.save(folder / 'clean.png')
image.putpixel((20, 20), (0, 0, 0))
image.save(folder / 'rendered.png')
(folder / 'regions.json').write_text(sys.argv[1], encoding='utf-8')
(folder / 'status.json').write_text('""', encoding='utf-8')
"""
    monkeypatch.setattr(QProcess, "start", lambda process, *_: actual_start(
        process, sys.executable, ["-c", fixture, json.dumps([REGION])],
    ))
    try:
        _app.processEvents()
        selection.overlay.close_wave()
        selection.overlay.transition("pick")
        assert not prepared
        viewport, bounds = reader.lettering_artwork()
        assert selection.overlay.parentWidget() is viewport
        assert not any(widget.isModal() for widget in _app.topLevelWidgets()
                       if hasattr(widget, "isModal") and widget.isVisible())
        start = bounds.topLeft() + QPoint(round(bounds.width() * .4), round(bounds.height() * .4))
        end = bounds.topLeft() + QPoint(round(bounds.width() * .8), round(bounds.height() * .8))
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(viewport, end)
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)
        deadline = monotonic() + 5
        while not selection.confirm.isEnabled() and monotonic() < deadline:
            QTest.qWait(20)
        assert selection.confirm.isEnabled(), selection.hint.text()
        assert selection.actions.parentWidget() is viewport
        assert selection.actions.isVisible()
        assert selection.actions.y() >= selection.overlay.target(selection.bounds).bottom()
        assert prepared == [True]
        with database() as db:
            assert db.execute("SELECT path FROM translations").fetchone()["path"] == str(tmp_path / "old.png")
            assert not load_ocr_styles(db, "chapter")
        QTest.mouseClick(selection.confirm, Qt.MouseButton.LeftButton)
        assert reader.missed_dialogue is None
        with database() as db:
            saved = Path(db.execute("SELECT path FROM translations").fetchone()["path"])
            styles = load_ocr_styles(db, "chapter")
            assert styles and styles[0][0] is False
            assert load_ocr_styles(db, "next") == styles
            assert not load_ocr_styles(db, "earlier")
            assert not load_ocr_styles(db, "different-language")
            assert not load_ocr_styles(db, "other-work")
            evidence = db.execute("SELECT page, revision FROM reader_ocr_styles").fetchone()
            assert evidence["page"] == 0 and evidence["revision"] == str(saved)
        assert saved != tmp_path / "old.png"
        with Image.open(saved) as image:
            assert image.getpixel((2, 2)) == image.getpixel((60, 60)) == (0, 0, 0)
        with Image.open(tmp_path / "source.png") as original:
            assert original.getpixel((60, 60)) == (255, 255, 255)
        metadata = json.loads(saved.with_suffix(".lettering.json").read_text(encoding="utf-8"))
        assert metadata["regions"][0] == REGION
        assert metadata["regions"][1]["center"] == [60, 60]
        assert saved.with_name(metadata["reader_clean_background"]).is_file()
    finally:
        reader.cancel_missed_dialogue()
        reader.executor.shutdown()
        reader.analysis_executor.shutdown()
        window.close()
