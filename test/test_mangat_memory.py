import asyncio
from concurrent.futures import Future
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from desktop_qt_ui import mangat_continuation as continuation
from desktop_qt_ui import mangat_memory as memory
from desktop_qt_ui import mangat_store as store


class MemoryTest(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict("os.environ", {"MANGAT_LIBRARY_SETTINGS_DIR": str(self.temp / "settings")}))
        self.enterContext(patch.object(store, "ROOT", self.temp))

    def seed(self):
        with store.database() as db:
            db.execute("INSERT INTO works(id,title) VALUES ('work','Fixture')")
            db.execute("INSERT INTO chapters(id,work,number,language,reference) VALUES ('vi3','work','3','vi',1)")
            db.execute("INSERT INTO chapters(id,work,number,language) VALUES ('en8','work','8','en')")

    def test_read_pages_separates_source_from_translation(self):
        from manga_translator.utils.path_manager import get_json_path

        image = self.temp / "p.png"
        image.touch()
        Path(get_json_path(str(image))).write_text(json.dumps({"p.png": {"regions": [
            {"text": "Hello there", "translation": "Xin chào", "translation_pre_layout": "Chào bạn"}]}}))
        self.assertEqual(memory.read_pages([str(image)]), {1: "Hello there"})
        self.assertEqual(memory.read_pages([str(image)], include_translation=True),
                         {1: "Hello there\n→ Chào bạn"})

    def test_parse_notes_requires_quote_in_supplied_text(self):
        pages = {1: "Anh đi đâu về đấy hả em?"}
        payload = json.dumps({"notes": [
            dict(kind="long", subject="a", value="b", page=1, quote="đi đâu về đấy"),
            dict(kind="long", subject="a", value="b", page=1, quote="không có trong trang"),
        ]})
        self.assertEqual(len(memory.parse_notes(payload, pages, True)), 1)

    def test_old_database_gains_origin_without_losing_rows(self):
        db = sqlite3.connect(self.temp / "library.sqlite3")
        db.executescript("""
            CREATE TABLE works (id TEXT PRIMARY KEY, title TEXT, cover TEXT, original_lang TEXT,
                description TEXT, updated TEXT DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE chapters (id TEXT PRIMARY KEY, work TEXT NOT NULL, volume TEXT, number TEXT,
                title TEXT, language TEXT, groups_text TEXT, pages TEXT DEFAULT '[]',
                reference INTEGER DEFAULT 0, resume INTEGER DEFAULT 0);
            CREATE TABLE memory (id INTEGER PRIMARY KEY, work TEXT NOT NULL, kind TEXT NOT NULL,
                subject TEXT NOT NULL, value TEXT NOT NULL, known_from TEXT NOT NULL, evidence TEXT NOT NULL);
            CREATE TABLE memory_sources (memory_id INTEGER PRIMARY KEY, release_id TEXT NOT NULL,
                page INTEGER NOT NULL, quote TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL);
            INSERT INTO works(id,title) VALUES ('work','Old');
            INSERT INTO chapters(id,work,number,language,reference) VALUES ('ref','work','1','vi',1);
            INSERT INTO chapters(id,work,number,language,reference) VALUES ('raw','work','2','en',0);
            INSERT INTO memory VALUES (1,'work','long','a','v','1','e');
            INSERT INTO memory VALUES (2,'work','long','b','v','2','e');
            INSERT INTO memory VALUES (3,'work','term','c','v','','e');
            INSERT INTO memory_sources VALUES (1,'ref',1,'q','gemini','m');
            INSERT INTO memory_sources VALUES (2,'raw',1,'q','gemini','m');
        """)
        db.commit()
        db.close()
        for _ in range(2):  # the second open must be a no-op
            with store.database() as conn:
                origins = dict(conn.execute("SELECT id,origin FROM memory ORDER BY id").fetchall())
        self.assertEqual(origins, {1: "ocr_verified", 2: "machine_generated", 3: "human_reference"})

    def test_save_notes_labels_origin_and_skips_duplicates(self):
        self.seed()
        notes = [("long", "Subject", "Value", 1, "exact quote")]
        with store.database() as db:
            chapter = dict(db.execute("SELECT * FROM chapters WHERE id='vi3'").fetchone())
        self.assertEqual(memory.save_notes(chapter, "VIN", notes, "gemini", "m"), 1)
        self.assertEqual(memory.save_notes(chapter, "VIN", notes, "gemini", "m"), 0)
        self.assertEqual(memory.save_notes(chapter, "VIN", [("long", "Other", "V", 1, "quote 2")],
                                           "gemini", "m", origin="machine_generated"), 1)
        with store.database() as db:
            rows = db.execute("SELECT subject,origin FROM memory ORDER BY id").fetchall()
        self.assertEqual([tuple(row) for row in rows],
                         [("Subject", "ocr_verified"), ("Other", "machine_generated")])

    def test_extract_with_fake_provider_saves_only_quote_checked_notes(self):
        self.seed()
        with store.database() as db:
            chapter = dict(db.execute("SELECT * FROM chapters WHERE id='vi3'").fetchone())
        fake = SimpleNamespace(closed=False, parse_args=lambda config: None)

        async def rotate(call, label):
            return await call()

        async def close():
            fake.closed = True

        fake._run_with_api_rotation, fake._close_current_client = rotate, close
        payloads = []

        async def reply(translator, provider, payload):
            payloads.append(json.loads(payload))
            return json.dumps({"notes": [
                dict(kind="long", subject="Gặp lại", value="Hai người gặp lại", page=1, quote="đi đâu về đấy"),
                dict(kind="long", subject="Bịa", value="x", page=1, quote="câu không tồn tại"),
            ]}), "fake-model"

        config = SimpleNamespace(translator=SimpleNamespace(translator="gemini"))
        pages = {1: "Anh đi đâu về đấy hả em?"}
        with (patch("manga_translator.translators.get_translator", return_value=fake),
              patch.object(memory, "request_notes", reply)):
            self.assertEqual(asyncio.run(memory.extract(chapter, "VIN", pages, config)), 1)
            self.assertEqual(asyncio.run(memory.extract(chapter, "VIN", pages, config)), 0)
        self.assertTrue(fake.closed)
        self.assertEqual(payloads[0]["pages"], {"1": pages[1]})
        with store.database() as db:
            self.assertEqual(db.execute("SELECT origin FROM memory").fetchall()[0][0], "ocr_verified")

    def test_poll_queue_starts_pending_job_then_records_outcome(self):
        try:
            from desktop_qt_ui.ui.mangat_library import Library
        except Exception as error:  # Qt or fluent widgets unavailable in this environment
            self.skipTest(f"Library widget unavailable: {type(error).__name__}")
        self.seed()
        revision = continuation.snapshot("en8", "VIN", [])
        with store.database() as db:
            db.execute("INSERT INTO chapter_memory_jobs(revision,chapter,target,paths) VALUES (?,?,?,?)",
                       (revision, "en8", "VIN", json.dumps(["a.png"])))
        view = SimpleNamespace(continuation_job=None, continuous_run=None, memory_revision=None,
                               status=MagicMock(), start_continuation_job=MagicMock(return_value=True))
        view.finish_memory_job = lambda state: Library.finish_memory_job(view, state)

        def state():
            with store.database() as db:
                return db.execute("SELECT state FROM chapter_memory_jobs").fetchone()[0]

        Library.poll_continuation(view)
        view.start_continuation_job.assert_called_once_with(
            "memory", continuation.publish_chapter, "en8", "VIN", ["a.png"], revision)
        self.assertEqual(view.memory_revision, revision)

        for outcome, expected in ((True, "done"), (False, "failed"), (ValueError("lỗi"), "failed"),
                                  (RuntimeError("boom"), "failed")):
            with store.database() as db:
                db.execute("UPDATE chapter_memory_jobs SET state='pending'")
            view.memory_revision = revision
            future = Future()
            future.set_exception(outcome) if isinstance(outcome, Exception) else future.set_result(outcome)
            view.continuation_job = ("memory", future)
            Library.poll_continuation(view)
            self.assertEqual(state(), expected)
            self.assertIsNone(view.continuation_job)


if __name__ == "__main__":
    unittest.main()
