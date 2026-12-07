import _bootstrap  # noqa: F401

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import mangat_store as store
from desktop_qt_ui.mangat_catalog import read_catalog

WORK = "11111111-1111-1111-1111-111111111111"
OTHER = "22222222-2222-2222-2222-222222222222"
EN = "33333333-3333-3333-3333-333333333333"
VI = "44444444-4444-4444-4444-444444444444"


class StoreCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = mock.patch.object(store, "ROOT", Path(tmp.name) / "lib")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.enterContext(mock.patch.object(store, "settings_dir", return_value=Path(tmp.name) / "settings"))


class IdentifierTests(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(store.identifier(WORK), WORK)

    def test_invalid(self):
        for bad in (None, 1, b"x", [], "", "AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA", " " + WORK, WORK + "\n", WORK[:-1], WORK + "0"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                store.identifier(bad)


class AssetUrlTests(unittest.TestCase):
    def test_valid(self):
        for url in ("https://uploads.mangadex.org/covers/a.jpg", "https://mangadex.network/x",
                    "https://abc.mangadex.network:443/data/x.png"):
            self.assertEqual(store.asset_url(url), url)

    def test_invalid(self):
        for url in ("http://uploads.mangadex.org/a", "https://evil.com/a", "https://mangadex.network.evil.com/a",
                    "https://u:p@uploads.mangadex.org/a", "https://uploads.mangadex.org:8443/a",
                    "https://uploads.mangadex.org/a?x=1", "https://uploads.mangadex.org/a#f",
                    "https://evilmangadex.network/a"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                store.asset_url(url)


class OrderChooseTests(unittest.TestCase):
    def test_order(self):
        self.assertEqual(store.order("1.5"), store.order(" 1.5 "))
        self.assertGreater(store.order("10"), store.order("9"))
        for bad in ("abc", "", "NaN", "Infinity", "-Infinity", None, [], {}, "1,5", "0x10"):
            with self.subTest(bad=bad):
                self.assertEqual(store.order(bad), -1)

    def test_choose_text(self):
        self.assertEqual(store.choose_text({"vi": "a", "en": "b"}), "a")
        self.assertEqual(store.choose_text({"vi": "  ", "en": " b "}), "b")
        self.assertEqual(store.choose_text({"ja": "c"}), "c")
        self.assertEqual(store.choose_text({"vi": 5, "ja": "c"}), "c")
        self.assertEqual(store.choose_text(None), "")
        self.assertEqual(len(store.choose_text({"en": "x" * 5000})), 4000)


class EnqueueTests(StoreCase):
    def rows(self):
        with store.database() as db:
            return [dict(r) for r in db.execute("SELECT * FROM inbox")]

    def test_enqueue_and_dedupe(self):
        store.enqueue("title", WORK, metadata={"a": 1})
        store.enqueue("title", WORK, metadata={"a": 2})
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["state"], "pending")

    def test_requeue_failed(self):
        store.enqueue("chapter", EN)
        with store.database() as db:
            db.execute("UPDATE inbox SET state='failed', error='x'")
        store.enqueue("chapter", EN, metadata={"n": 1})
        row = self.rows()[0]
        self.assertEqual((row["state"], row["error"]), ("pending", ""))

    def test_invalid(self):
        for args in (("bogus", WORK), ("title", "bad"), ("title", WORK, "other"),
                     ("pair", EN, {"reference": EN}), ("pair", EN, None), ("pair", EN, {"reference": "x"})):
            with self.subTest(args=args), self.assertRaises((ValueError, AttributeError)):
                if args[0] == "pair":
                    store.enqueue(args[0], args[1], metadata=args[2])
                else:
                    store.enqueue(*args)
        store.enqueue("pair", EN, metadata={"reference": VI})


class DownloadProgressTests(StoreCase):
    def test_progress_counts_written_pages_and_reuses_partial_downloads(self):
        client = store.MangaDex()
        self.addCleanup(client.http.close)
        chapter = {"id": EN, "attributes": {"chapter": "1"},
                   "relationships": [{"type": "manga", "id": WORK}]}
        delivery = {"baseUrl": "https://mangadex.network",
                    "chapter": {"hash": "a" * 32, "data": ["p1.png", "p2.png"]}}
        progress = mock.Mock()
        fail_second = True
        fetched = []

        def save_image(url, path):
            if path.is_file():
                return
            if fail_second and url.endswith("p2.png"):
                raise OSError("download interrupted")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
            fetched.append(path)

        with store.database() as db:
            db.execute("INSERT INTO works(id) VALUES(?)", (WORK,))
        with mock.patch.object(client, "api", side_effect=[{"data": chapter}, delivery] * 2), \
                mock.patch.object(client, "work"), mock.patch.object(client, "image", side_effect=save_image):
            with self.assertRaises(OSError):
                client.chapter(EN, "translate", None, progress)
            self.assertEqual(progress.call_args_list, [mock.call(0, 2), mock.call(1, 2)])
            with store.database() as db:
                self.assertEqual(db.execute("SELECT pages FROM chapters WHERE id=?", (EN,)).fetchone()[0], "[]")
            fail_second = False
            progress.reset_mock()
            self.assertEqual(client.chapter(EN, "translate", None, progress), WORK)
            self.assertEqual(progress.call_args_list, [mock.call(0, 2), mock.call(1, 2), mock.call(2, 2)])
        with store.database() as db:
            stored = db.execute("SELECT pages FROM chapters WHERE id=?", (EN,)).fetchone()[0]
        self.assertEqual(store.available_pages(stored), [str(path) for path in fetched])


class ChapterTotalTests(StoreCase):
    def test_translated_count_requires_all_pages_in_the_selected_language(self):
        output = store.ROOT / "translated.png"
        source = json.dumps(["page-1.png", "page-2.png"])
        with store.database() as db:
            output.touch()
            store.save_chapter_total(db, WORK, 3)
            db.execute("INSERT INTO works(id) VALUES(?)", (WORK,))
            db.executemany("INSERT INTO chapters(id,work,number,pages) VALUES(?,?,?,?)", [
                (EN, WORK, "1", source),
                (VI, WORK, "01.00", source),
                (OTHER, WORK, "2", source),
            ])
            db.executemany("INSERT INTO translations VALUES(?,?,?,?)", [
                (EN, "VIN", 0, str(output)), (EN, "VIN", 1, str(output)),
                (VI, "VIN", 0, str(output)), (VI, "VIN", 1, str(output)),
                (OTHER, "VIN", 0, str(output)), (OTHER, "VIN", 1, str(output.with_name("missing.png"))),
                (OTHER, "ENG", 1, str(output)),
            ])
            work, = read_catalog(db, "VIN")
            self.assertEqual((work.translated, work.chapter_total), (1, 3))
            work, = read_catalog(db, "ENG")
            self.assertEqual(work.translated, 0)

    def test_desktop_catalog_saves_unique_total_only_after_complete_feed(self):
        client = store.MangaDex()
        self.addCleanup(client.http.close)
        items = [
            {"id": item, "attributes": {"chapter": number}, "relationships": []}
            for item, number in ((EN, "1"), (VI, "1.0"), (OTHER, "2.5"))
        ]
        with store.database() as db:
            db.execute("INSERT INTO works(id) VALUES(?)", (WORK,))
        with mock.patch.object(client, "api", return_value={"data": items, "total": len(items)}):
            client.catalog(WORK)
        with mock.patch.object(client, "api", side_effect=[{"data": items[:1], "total": 50}, OSError()]):
            with self.assertRaises(OSError):
                client.catalog(WORK)
        with store.database() as db:
            self.assertEqual(db.execute("SELECT total FROM mangadex_chapter_totals").fetchone()[0], 2)


class DatabaseTests(StoreCase):
    def test_schema_idempotent(self):
        for _ in range(2):
            with store.database() as db:
                names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in ("inbox", "works", "chapters", "memory", "translations", "memory_sources",
                      "edition_pairs", "continuation_snapshots", "chapter_summaries", "contrast_notes",
                      "reader_previews", "chapter_memory_jobs"):
            self.assertIn(table, names)
        with store.database() as db:
            cols = {r[1] for r in db.execute("PRAGMA table_info(memory)")}
        self.assertTrue({"target_language", "origin"} <= cols)

    def test_foreign_keys_enforced(self):
        with self.assertRaises(sqlite3.IntegrityError):
            with store.database() as db:
                db.execute("INSERT INTO chapters(id,work) VALUES(?,?)", (EN, WORK))

    def test_vietnamese_reference_must_be_available_and_marked_for_the_work(self):
        with store.database() as db:
            page = store.ROOT / "page.png"
            page.touch()
            pages = json.dumps([str(page)])
            db.executemany("INSERT INTO works(id,title) VALUES(?,?)", [(WORK, "work"), (OTHER, "other")])
            db.executemany("INSERT INTO chapters(id,work,language,reference,pages) VALUES(?,?,?,?,?)", [
                (EN, WORK, "en", 1, pages),
                (VI, WORK, "vi", 1, "[]"),
                ("other-vi", OTHER, "vi", 1, pages),
            ])
            self.assertTrue(store.has_vietnamese_reference(db, OTHER))
            self.assertFalse(store.has_vietnamese_reference(db, WORK))
            db.execute("UPDATE chapters SET reference=0,pages=? WHERE id=?", (pages, VI))
            self.assertFalse(store.has_vietnamese_reference(db, WORK))
            db.execute("UPDATE chapters SET reference=1 WHERE id=?", (VI,))
            self.assertTrue(store.has_vietnamese_reference(db, WORK))
            page.unlink()
            self.assertFalse(store.has_vietnamese_reference(db, WORK))

    def test_commit_and_rollback(self):
        with store.database() as db:
            db.execute("INSERT INTO works(id,title) VALUES(?,?)", (WORK, "t"))
        with self.assertRaises(RuntimeError):
            with store.database() as db:
                db.execute("INSERT INTO works(id,title) VALUES(?,?)", (OTHER, "u"))
                raise RuntimeError
        with store.database() as db:
            rows = db.execute("SELECT id, title FROM works").fetchall()
        self.assertEqual([(r["id"], r["title"]) for r in rows], [(WORK, "t")])

    def test_timeout_passed(self):
        real = sqlite3.connect
        with mock.patch.object(store.sqlite3, "connect", wraps=real) as connect:
            with store.database():
                pass
        self.assertEqual(connect.call_args.kwargs.get("timeout"), store.DB_TIMEOUT)

    def test_lock_contention_raises(self):
        with store.database():
            pass
        other = sqlite3.connect(store.ROOT / "library.sqlite3", isolation_level=None)
        self.addCleanup(other.close)
        other.execute("BEGIN EXCLUSIVE")
        with mock.patch.object(store, "DB_TIMEOUT", 0.2):
            with self.assertRaises(sqlite3.OperationalError):
                with store.database():
                    pass
        other.execute("ROLLBACK")
        with store.database():
            pass

    def test_legacy_migration(self):
        store.ROOT.mkdir(parents=True)
        legacy = sqlite3.connect(store.ROOT / "library.sqlite3")
        legacy.executescript("""
            CREATE TABLE works (id TEXT PRIMARY KEY, title TEXT);
            CREATE TABLE chapters (id TEXT PRIMARY KEY, work TEXT, reference INTEGER DEFAULT 0);
            CREATE TABLE memory (id INTEGER PRIMARY KEY, work TEXT NOT NULL, kind TEXT NOT NULL,
                subject TEXT NOT NULL, value TEXT NOT NULL, known_from TEXT NOT NULL, evidence TEXT NOT NULL);
            CREATE TABLE memory_sources (memory_id INTEGER PRIMARY KEY, release_id TEXT NOT NULL,
                page INTEGER, quote TEXT, provider TEXT, model TEXT);
        """)
        legacy.execute("INSERT INTO works VALUES(?,?)", (WORK, "t"))
        legacy.execute("INSERT INTO chapters VALUES(?,?,1)", (VI, WORK))
        legacy.execute("INSERT INTO chapters VALUES(?,?,0)", (EN, WORK))
        for i in (1, 2, 3):
            legacy.execute("INSERT INTO memory VALUES(?,?,?,?,?,?,?)", (i, WORK, "term", "s", "v", "", "e"))
        legacy.execute("INSERT INTO memory_sources VALUES(1,?,1,'q','p','m')", (VI,))
        legacy.execute("INSERT INTO memory_sources VALUES(2,?,1,'q','p','m')", (EN,))
        legacy.commit()
        legacy.close()
        with store.database() as db:
            origins = {r["id"]: r["origin"] for r in db.execute("SELECT id, origin FROM memory")}
            self.assertEqual(origins, {1: "ocr_verified", 2: "machine_generated", 3: "human_reference"})
            self.assertEqual(db.execute("SELECT target_language FROM memory WHERE id=1").fetchone()[0], "")
            db.execute("UPDATE memory SET origin='human_reference' WHERE id=1")
        with store.database() as db:
            self.assertEqual(db.execute("SELECT origin FROM memory WHERE id=1").fetchone()[0], "human_reference")


class InstanceLockTests(StoreCase):
    def test_exclusive(self):
        first = store.acquire_instance_lock()
        self.assertIsNotNone(first)
        self.addCleanup(first.close)
        self.assertTrue((store.settings_dir() / "desktop.lock").exists())
        self.assertFalse(store.ROOT.exists())
        self.assertFalse(first.closed)
        self.assertIsNone(store.acquire_instance_lock())
        first.close()
        again = store.acquire_instance_lock()
        self.assertIsNotNone(again)
        again.close()

    def test_unexpected_error_closes_handle(self):
        handles = []
        real_open = Path.open

        def spy(self, *a, **k):
            h = real_open(self, *a, **k)
            handles.append(h)
            return h

        with mock.patch.object(Path, "open", spy), \
                mock.patch.object(store, "_try_lock", side_effect=OSError(37, "ENOLCK")):
            with self.assertRaises(OSError):
                store.acquire_instance_lock()
        self.assertTrue(handles and all(h.closed for h in handles))

    def test_windows_path(self):
        msvcrt = mock.MagicMock()
        msvcrt.LK_NBLCK = 2
        handle = mock.MagicMock()
        with mock.patch.dict("sys.modules", {"msvcrt": msvcrt}):
            self.assertTrue(store._try_lock(handle, True))
            handle.seek.assert_called_with(0)
            msvcrt.locking.assert_called_with(handle.fileno(), 2, 1)
            msvcrt.locking.side_effect = OSError
            self.assertFalse(store._try_lock(handle, True))


class EligibleMemoryTests(StoreCase):
    def add(self, db, kind, known, lang="", work=WORK, subject=None):
        db.execute("INSERT INTO memory(work,kind,subject,value,known_from,evidence,target_language) "
                   "VALUES(?,?,?,?,?,?,?)", (work, kind, subject or f"{kind}:{known}:{lang}", "v", known, "e", lang))

    def test_filtering(self):
        with store.database() as db:
            db.execute("INSERT INTO works(id,title) VALUES(?,?)", (WORK, "a"))
            db.execute("INSERT INTO works(id,title) VALUES(?,?)", (OTHER, "b"))
            self.add(db, "term", "")
            self.add(db, "event", "")
            self.add(db, "style", "")
            self.add(db, "event", "3")
            self.add(db, "event", "4")
            self.add(db, "event", "abc")
            self.add(db, "event", "-1")
            self.add(db, "term", "", "vi")
            self.add(db, "term", "", "", work=OTHER)
            names = lambda ch, lang="": [r["subject"] for r in store.eligible_memory(db, WORK, ch, lang)]
            self.assertEqual(sorted(names("4")), sorted(["term::", "style::", "event:3:"]))
            self.assertEqual(sorted(names("5")), sorted(["term::", "style::", "event:3:", "event:4:"]))
            self.assertEqual(sorted(names("0")), sorted(["term::", "style::"]))
            self.assertEqual(sorted(names("zzz")), sorted(["term::", "style::"]))
            self.assertIn("term::vi", sorted(names("4", "vi")))
            self.assertNotIn("term::vi", names("4", "en"))
            ids = [r["id"] for r in store.eligible_memory(db, WORK, "5")]
            self.assertEqual(ids, sorted(ids, reverse=True))

    def test_numeric_ordering(self):
        with store.database() as db:
            db.execute("INSERT INTO works(id,title) VALUES(?,?)", (WORK, "a"))
            self.add(db, "event", "9")
            self.add(db, "event", "10")
            got = {r["known_from"] for r in store.eligible_memory(db, WORK, "10")}
            self.assertEqual(got, {"9"})
            got = {r["known_from"] for r in store.eligible_memory(db, WORK, "9.5")}
            self.assertEqual(got, {"9"})


if __name__ == "__main__":
    unittest.main()
