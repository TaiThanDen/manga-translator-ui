import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from desktop_qt_ui import mangat_library_location as location
from desktop_qt_ui import mangat_store as store


class LibraryLocationTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(TemporaryDirectory())
        self.base = Path(temporary).resolve()
        self.source = self.base / "original"
        self.target = self.base / "external drive"
        self.target.mkdir()
        self.enterContext(patch.object(store, "ROOT", self.source))
        self.enterContext(patch.dict(os.environ, {"MANGAT_LIBRARY_SETTINGS_DIR": str(self.base / "settings")}))
        self.page = self.asset("pages/source.png")
        self.linear = self.asset("reference-ocr/vietnamese.png")
        self.cover = self.asset("covers/cover.png")
        self.translation = self.asset("translations/lettered.png")
        self.sidecar = self.asset("pages/source_translations.json", json.dumps({self.page: {"regions": []}}))
        with store.database() as db:
            db.execute("INSERT INTO works(id,title,cover) VALUES('work','Fixture',?)", (self.cover,))
            db.execute("INSERT INTO chapters(id,work,pages,resume) VALUES('en','work',?,1)", (json.dumps([self.page]),))
            db.execute("INSERT INTO chapters(id,work,pages,reference) VALUES('vi','work',?,1)", (json.dumps([self.linear]),))
            db.execute("INSERT INTO translations VALUES('en','VIN',0,?)", (self.translation,))
            db.execute("INSERT INTO memory(work,kind,subject,value,known_from,evidence) "
                       "VALUES('work','term','Fixture','Ngữ cảnh','1','fixture')")
            db.execute("INSERT INTO edition_pairs VALUES('en','vi')")
            db.execute("INSERT INTO continuation_snapshots(id,chapter,target,context) VALUES('run','en','VIN','[]')")
            db.execute("INSERT INTO chapter_memory_jobs(revision,chapter,target,paths) VALUES('run','en','VIN',?)",
                       (json.dumps([self.page]),))

    def asset(self, relative, content="fixture"):
        path = self.source / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return str(path)

    def test_rebases_managed_paths_and_retains_original(self):
        with closing(sqlite3.connect(self.source / store.DB_NAME)) as wal:
            wal.execute("PRAGMA journal_mode=WAL")
            wal.execute("UPDATE works SET title='Committed WAL title'")
            wal.commit()
            self.assertTrue(location.move_library(self.target, history={"work": "en"}))
        self.assertEqual(store.library_root(), self.target)
        self.assertEqual(store.selected_library(), self.target)
        with store.database() as db:
            self.assertEqual(tuple(db.execute("SELECT title,cover FROM works").fetchone()),
                             ("Committed WAL title", str(self.target / "covers/cover.png")))
            rows = db.execute("SELECT pages,resume,reference FROM chapters ORDER BY id").fetchall()
            self.assertEqual(tuple(rows[0][1:]), (1, 0))
            self.assertEqual(json.loads(rows[0][0]), [str(self.target / "pages/source.png")])
            self.assertEqual(json.loads(rows[1][0]), [str(self.target / "reference-ocr/vietnamese.png")])
            self.assertEqual(db.execute("SELECT chapter FROM reading_history").fetchone()[0], "en")
            self.assertEqual(db.execute("SELECT path FROM translations").fetchone()[0],
                             str(self.target / "translations/lettered.png"))
            self.assertEqual(db.execute("SELECT value FROM memory").fetchone()[0], "Ngữ cảnh")
            self.assertEqual(json.loads(db.execute("SELECT paths FROM chapter_memory_jobs").fetchone()[0]),
                             [str(self.target / "pages/source.png")])
        self.assertIn(str(self.target / "pages/source.png"),
                      json.loads((self.target / "pages/source_translations.json").read_text()))
        self.assertIn(self.page, json.loads(Path(self.sidecar).read_text()))
        location.open_existing_library(self.source)
        with store.database() as db:
            self.assertEqual(db.execute("SELECT cover FROM works").fetchone()[0], self.cover)

    def test_missing_drive_never_recreates_database(self):
        location.move_library(self.target)
        detached = self.base / "detached"
        self.target.rename(detached)
        self.target.mkdir()
        with self.assertRaises(store.LibraryUnavailable), store.database():
            self.fail("An empty mount point cannot be opened as a library")
        self.assertEqual(list(self.target.iterdir()), [])
        self.target.rmdir()
        detached.rename(self.target)
        with store.database() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM works").fetchone()[0], 1)

    def test_verification_and_write_errors_keep_source_active(self):
        with patch.object(location, "check_writable", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                location.move_library(self.target)
        Path(self.translation).unlink()
        with self.assertRaisesRegex(ValueError, "lettered.png"):
            location.move_library(self.target)
        self.assertIsNone(store.selected_library())
        self.assertEqual(list(self.target.iterdir()), [])
        self.assertEqual(store.library_root(), self.source)

    def test_failure_saving_selection_rolls_back_the_copy(self):
        with patch.object(store, "save_library_location", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                location.move_library(self.target)
        self.assertEqual(list(self.target.iterdir()), [])
        self.assertEqual(store.library_root(), self.source)

    def test_active_companion_and_nonempty_destination_block_move(self):
        with store.companion_gate(), self.assertRaises(store.LibraryBusy):
            location.move_library(self.target)
        (self.target / "existing.txt").write_text("do not alter")
        with self.assertRaisesRegex(ValueError, "thư mục trống"):
            location.move_library(self.target)
        self.assertEqual((self.target / "existing.txt").read_text(), "do not alter")
        self.assertIsNone(store.selected_library())
