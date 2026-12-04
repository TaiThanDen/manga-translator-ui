import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from desktop_qt_ui import mangat_context, mangat_store


def seed_library(root, subject):
    with patch.object(mangat_store, "ROOT", root), mangat_store.database() as db:
        db.executemany("INSERT INTO works(id, title) VALUES (?, ?)", [
            ("work", "Test work"), ("other", "Other work"),
        ])
        db.executemany("INSERT INTO chapters(id, work, number, language) VALUES (?, ?, ?, ?)", [
            ("en", "work", "3", "en"), ("vi", "work", "3", "vi"), ("other-vi", "other", "4", "vi"),
        ])
        db.executemany("""
            INSERT INTO memory(id, work, kind, subject, value, known_from, evidence, origin)
            VALUES (?, ?, 'address', ?, 'chị / nhóc', '3', 'Bản tiếng Việt', 'ocr_verified')
        """, [(1, "work", subject), (2, "other", "Another work's note")])
        db.execute("""INSERT INTO memory_sources(memory_id, release_id, page, quote, provider, model)
                      VALUES (1, 'vi', 16, 'Dẫn chứng nguồn', 'test', 'test-model')""")
        db.execute("""INSERT INTO contrast_notes(source, reference, revision, notes)
                      VALUES ('en', 'vi', 'r1', ?)""", (json.dumps([{
            "page": 16, "source_page": 18, "subject": "Lucy", "value": "chị / nhóc",
            "kind": "address", "quote": "Dẫn chứng nguồn", "evidence": "image_ocr",
        }]),))
        db.execute("""INSERT INTO continuation_snapshots(id, chapter, target, context)
                      VALUES ('run', 'en', 'VIN', ?)""", (json.dumps({
            "scene_translation": True,
            "context": [{"kind": "long", "subject": "Chủ đề", "known_from": "2", "value": "Nội dung"}],
        }),))


class ContextSourceTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.active = self.root / "active"
        self.linked = self.root / "linked"
        self.enterContext(patch.dict("os.environ", {"MANGAT_LIBRARY_SETTINGS_DIR": str(self.root / "settings")}))
        seed_library(self.active, "Active note")
        seed_library(self.linked, "Linked note")
        store_patch = patch.object(mangat_store, "ROOT", self.active)
        store_patch.start()
        self.addCleanup(store_patch.stop)

    def test_linked_notes_are_scoped_have_distinct_identity_and_keep_provenance(self):
        path = self.linked / "library.sqlite3"
        before = path.read_bytes()
        notes = mangat_context.linked_memory(path, "work")
        self.assertEqual(len(notes), 1)
        note = notes[0]
        self.assertEqual((note.key, note.title, note.release, note.page),
                         (("linked", 1), "Linked note", "vi", 16))
        self.assertIsNone(note.memory_id)
        self.assertIn("Dẫn chứng nguồn", note.citation)
        self.assertIn("test-model", note.citation)
        self.assertEqual(mangat_context.linked_memory(path, "missing"), [])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(mangat_context.work_context("work")[0].title, "Active note")

    def test_same_database_and_missing_source_are_rejected(self):
        for path in (self.active / "library.sqlite3", self.linked / "missing.sqlite3"):
            with self.subTest(path=path), self.assertRaises(OSError):
                mangat_context.linked_memory(path, "work")

    def test_linked_edit_replaces_display_once_and_preserves_original(self):
        path = self.linked / "library.sqlite3"
        before = path.read_bytes()
        original = mangat_context.linked_memory(path, "work")[0]
        fields = ("address", "Lucy → Aegir", "chị / em", "3", "Đã đối chiếu", "VIN")
        with mangat_store.database() as db:
            memory_id = mangat_context.save_context_note(db, "work", fields, linked_entry=original)
        updated = ("address", "Lucy → Aegir", "chị / nhóc", "3", "Đã đối chiếu", "VIN")
        with mangat_store.database() as db:
            self.assertEqual(mangat_context.save_context_note(db, "work", updated, linked_entry=original),
                             memory_id)
        self.assertEqual(mangat_context.linked_memory(path, "work", include_edited=False), [])
        stored = next(entry for entry in mangat_context.work_context("work") if entry.memory_id == memory_id)
        self.assertEqual((stored.content, stored.collection, stored.release, stored.page),
                         ("chị / nhóc", "Bản sửa cục bộ", "vi", 16))
        self.assertIn("Nguồn trước khi sửa", stored.citation)
        self.assertIn("Dẫn chứng nguồn", stored.citation)
        with mangat_store.database() as db:
            for chapter, language, expected in (("3", "VIN", False), ("4", "ENG", False), ("4", "VIN", True)):
                eligible = {row["id"] for row in mangat_store.eligible_memory(db, "work", chapter, language)}
                self.assertEqual(memory_id in eligible, expected)
            with self.assertRaises(ValueError):
                mangat_context.save_context_note(db, "other", updated, linked_entry=original)
        self.assertEqual(path.read_bytes(), before)

    def test_legacy_memory_and_relative_configuration(self):
        path = self.linked / "library.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("ALTER TABLE memory DROP COLUMN origin")
        config = self.root / "context-sources.local.json"
        config.write_text(json.dumps({"work": "linked/library.sqlite3"}), encoding="utf-8")
        with patch.object(mangat_context, "LOCAL_SOURCES", config):
            self.assertEqual(mangat_context.configured_source("work"), path)
            self.assertIsNone(mangat_context.configured_source("other"))
        self.assertIn("Đã đối chiếu OCR", mangat_context.linked_memory(path, "work")[0].citation)

    def test_active_context_keeps_paired_pages_and_scene_payload(self):
        saved, comparison, run = mangat_context.work_context("work")
        self.assertEqual(saved.memory_id, 1)
        self.assertEqual((comparison.release, comparison.page), ("vi", 16))
        self.assertEqual((comparison.paired_release, comparison.paired_page), ("en", 18))
        self.assertEqual(run.kind, "1 mục")
        self.assertIn("Dài hạn · Chủ đề · Chương 2", run.content)
