import _bootstrap  # noqa: F401

import base64
import hashlib
import io
import json
import os
import sqlite3
import struct
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import mangat_native as native
import mangat_store as store
from desktop_qt_ui.mangat_library_location import move_library
from theme_registry import companion_theme_path, save_companion_language, save_companion_theme

EN = "33333333-3333-3333-3333-333333333333"
VI = "44444444-4444-4444-4444-444444444444"
KEY = b"unit-test-key"


def expected_origin():
    digest = hashlib.sha256(KEY).hexdigest()[:32]
    return "chrome-extension://" + digest.translate(str.maketrans("0123456789abcdef", "abcdefghijklmnop")) + "/"


class FakeStdin:
    def __init__(self, data):
        self.buffer = io.BytesIO(data)


def frame(payload):
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return struct.pack("=I", len(body)) + body


class NativeCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        runtime = self.tmp / "runtime"
        (runtime / "mangat_extension").mkdir(parents=True)
        (runtime / "mangat_extension/manifest.json").write_text(
            json.dumps({"key": base64.b64encode(KEY).decode(), "name": "MangaT · Gửi truyện"},
                       ensure_ascii=False), encoding="utf-8")
        for target, value in ((native, "RUNTIME"), (store, "ROOT")):
            patcher = mock.patch.object(target, value, runtime if value == "RUNTIME" else self.tmp / "lib")
            patcher.start()
            self.addCleanup(patcher.stop)
        self.enterContext(mock.patch.dict(os.environ, {"MANGAT_LIBRARY_SETTINGS_DIR": str(self.tmp / "settings")}))
        self.origin = expected_origin()

    def run_handle(self, data, caller=None, python=True):
        launch = mock.Mock()
        fake = Path(__file__) if python else self.tmp / "missing-python"
        with mock.patch.object(native.sys, "stdin", FakeStdin(data)), \
                mock.patch.object(native, "venv_python", return_value=fake), \
                mock.patch.object(native, "launch", launch):
            result = native.handle(self.origin if caller is None else caller)
        return result, launch

    def inbox(self):
        with store.database() as db:
            return [dict(r) for r in db.execute("SELECT * FROM inbox")]


class OriginTests(NativeCase):
    def test_origin_matches_key(self):
        self.assertEqual(native.origin(), self.origin)

    def test_origin_shape(self):
        value = native.origin()
        self.assertRegex(value, r"^chrome-extension://[a-p]{32}/$")


class CachedCoverTests(NativeCase):
    def setUp(self):
        super().setUp()
        from PIL import Image

        self.cover = store.ROOT / "covers" / EN / "cover.png"
        self.cover.parent.mkdir(parents=True)
        Image.new("RGB", (2, 3), "white").save(self.cover)
        with store.database() as db:
            db.execute("INSERT INTO works(id,title,cover) VALUES(?,?,?)", (EN, "Ga Đêm", str(self.cover)))
            db.execute("INSERT INTO chapters(id,work) VALUES(?,?)", (VI, EN))

    def test_known_chapter_uses_local_cover_before_the_supplied_work(self):
        result, launch = self.run_handle(frame({"kind": "cover", "page": "chapter", "id": VI,
                                               "mangaId": VI}), python=False)
        launch.assert_not_called()
        prefix, data = result["cover"].split(",", 1)
        self.assertEqual(prefix, "data:image/png;base64")
        self.assertEqual(base64.b64decode(data), self.cover.read_bytes())

    def test_native_host_follows_saved_location_for_covers_and_inbox(self):
        destination = self.tmp / "external"
        destination.mkdir()
        with mock.patch("desktop_qt_ui.mangat_store.ROOT", store.ROOT):
            move_library(destination)
        result, _ = self.run_handle(frame({"kind": "cover", "page": "title", "id": EN}), python=False)
        self.assertTrue(result.get("cover", "").startswith("data:image/png;"))
        result, launch = self.run_handle(frame({"kind": "chapter", "id": VI, "role": "translate"}))
        self.assertTrue(result["ok"])
        launch.assert_called_once()
        self.assertEqual(self.inbox()[0]["item"], VI)
        with closing(sqlite3.connect(store.ROOT / store.DB_NAME)) as previous:
            self.assertEqual(previous.execute("SELECT COUNT(*) FROM inbox").fetchone()[0], 0)
        destination.rename(self.tmp / "disconnected")
        with self.assertRaises(store.LibraryUnavailable):
            self.run_handle(frame({"kind": "status"}))
        self.assertFalse(destination.exists())

    def test_unique_title_fallback_ignores_same_name_local_imports(self):
        with store.database() as db:
            db.execute("INSERT INTO works(id,title) VALUES('local-test','Ga Đêm')")
        request = frame({"kind": "cover", "page": "chapter", "id": EN, "title": "Ga Đêm"})
        result, _ = self.run_handle(request)
        self.assertTrue(result["cover"].startswith("data:image/png;"))
        with store.database() as db:
            db.execute("INSERT INTO works(id,title) VALUES(?,?)", (VI, "Ga Đêm"))
        result, _ = self.run_handle(request)
        self.assertEqual(result, {"ok": True})

    def test_cover_outside_its_work_directory_is_ignored(self):
        elsewhere = self.tmp / "outside.png"
        elsewhere.write_bytes(self.cover.read_bytes())
        with store.database() as db:
            db.execute("UPDATE works SET cover=? WHERE id=?", (str(elsewhere), EN))
        result, _ = self.run_handle(frame({"kind": "cover", "page": "title", "id": EN}))
        self.assertEqual(result, {"ok": True})

    def test_cover_can_come_from_a_confirmed_linked_work(self):
        alias = "local-work-tab-cover"
        cover = store.ROOT / "covers" / alias / "cover.png"
        cover.parent.mkdir(parents=True)
        cover.write_bytes(self.cover.read_bytes())
        request = frame({"kind": "cover", "page": "title", "id": EN})
        with store.database() as db:
            db.execute("INSERT INTO works(id,cover) VALUES(?,?)", (alias, str(cover)))
            db.execute("UPDATE works SET cover=? WHERE id=?", (str(cover), EN))
        self.assertEqual(self.run_handle(request)[0], {"ok": True})
        with store.database() as db:
            store.link_work(db, EN, alias)
        self.assertEqual(base64.b64decode(self.run_handle(request)[0]["cover"].split(",")[1]), cover.read_bytes())


class HandleTests(NativeCase):
    def test_wrong_origin(self):
        for caller in ("", "chrome-extension://evil/", self.origin.rstrip("/")):
            with self.subTest(caller=caller), self.assertRaises(ValueError):
                self.run_handle(frame({"kind": "title", "id": EN}), caller=caller or "x")
        self.assertEqual(self.inbox(), [])

    def test_empty_stdin(self):
        for data in (b"", b"\x01\x00"):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.run_handle(data)

    def test_length_limits(self):
        with self.assertRaises(ValueError):
            self.run_handle(struct.pack("=I", 0))
        with self.assertRaises(ValueError):
            self.run_handle(struct.pack("=I", 65537) + b"x" * 65537)
        self.assertEqual(self.inbox(), [])

    def test_invalid_json(self):
        with self.assertRaises(json.JSONDecodeError):
            self.run_handle(frame(b"{not json"))

    def test_bad_kind_or_shape(self):
        for payload in ([1, 2], "title", {"kind": "bogus", "id": EN}, {"id": EN}, {"kind": "catalog", "id": EN}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.run_handle(frame(payload))
        self.assertEqual(self.inbox(), [])

    def test_missing_python(self):
        with self.assertRaises(ValueError):
            self.run_handle(frame({"kind": "title", "id": EN}), python=False)

    def test_bad_id_and_role(self):
        for payload in ({"kind": "title", "id": "nope"}, {"kind": "title"},
                        {"kind": "title", "id": EN, "role": "other"}):
            with self.subTest(payload=payload), self.assertRaises((ValueError, TypeError)):
                self.run_handle(frame(payload))

    def test_pair_requires_reference(self):
        for metadata in (None, {}, {"reference": "x"}, {"reference": EN}):
            with self.subTest(metadata=metadata), self.assertRaises(ValueError):
                self.run_handle(frame({"kind": "pair", "id": EN, "metadata": metadata}))
        self.assertEqual(self.inbox(), [])

    def test_success_enqueues_and_launches(self):
        result, launch = self.run_handle(frame({"kind": "chapter", "id": EN, "role": "reference"}))
        self.assertEqual(result, {"ok": True})
        launch.assert_called_once()
        rows = self.inbox()
        self.assertEqual([(r["kind"], r["item"], r["role"], r["state"]) for r in rows],
                         [("chapter", EN, "reference", "pending")])

    def test_chapter_total_can_arrive_before_import_and_ignores_invalid_updates(self):
        message = {"kind": "chapter-total", "id": EN, "total": 21}
        result, launch = self.run_handle(frame(message))
        self.assertEqual(result, {"ok": True})
        launch.assert_not_called()
        for total in (True, -1, "21", 100001):
            with self.subTest(total=total), self.assertRaises(ValueError):
                self.run_handle(frame({**message, "total": total}))
        with store.database() as db:
            self.assertEqual(tuple(db.execute("SELECT work,total FROM mangadex_chapter_totals").fetchone()),
                             (EN, 21))
        self.assertEqual(self.inbox(), [])

    def test_pair_success_and_duplicate(self):
        message = {"kind": "pair", "id": EN, "role": "translate", "metadata": {"reference": VI}}
        self.run_handle(frame(message))
        self.run_handle(frame(message))
        self.assertEqual(len(self.inbox()), 1)


ID3 = "55555555-5555-5555-5555-555555555555"


class BrowserCaptureTests(NativeCase):
    def test_only_recognized_reader_page_queries_are_retained(self):
        from mangat_browser_capture import rendered_source

        self.assertEqual(rendered_source({"source": "https://www.gunnerkrigg.com/?p=17"}),
                         "https://www.gunnerkrigg.com/?p=17")
        self.assertEqual(rendered_source({"source": "https://rice-boy.com/rb/index.php?c=001"}),
                         "https://rice-boy.com/rb/index.php?c=001")
        for source in ("https://other.example/?p=17",
                       "https://rice-boy.com/rb/index.php?c=001&token=secret",
                       "https://rice-boy.com/rb/index.php?c=1",
                       "https://rice-boy.com/rb/?c=001",
                       "https://www.gunnerkrigg.com/?p=17&token=secret",
                       "https://www.gunnerkrigg.com/archives/?p=17"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                rendered_source({"source": source})

    def capture_frames(self, url=None):
        from PIL import Image

        data = io.BytesIO()
        Image.new("RGB", (2, 3), "white").save(data, "PNG")
        return [
            {"kind": "browser-capture", "id": EN, "count": 1, "title": "Ga Đêm", "chapter": "11"},
            {"kind": "chunk", "data": base64.b64encode(data.getvalue()).decode()},
            {"kind": "page", "number": 9,
             "url": url or "https://s1.mangadex.network/data/" + "a" * 32 + "/p9.png"},
            {"kind": "finish"},
        ]

    def test_browser_capture_imports_once_with_provenance_and_opens_locally(self):
        payload = b"".join(map(frame, self.capture_frames()))
        with mock.patch.object(native, "write_reply") as ack:
            result, launch = self.run_handle(payload)
        self.assertEqual(result, {"ok": True, "pages": 1})
        self.assertEqual(ack.call_count, 3)
        launch.assert_called_once()
        with mock.patch.object(native, "write_reply"):
            self.run_handle(payload)
        job, = self.inbox()
        self.assertEqual(job["kind"], "browser")
        with store.database() as db:
            chapter = db.execute("SELECT * FROM chapters WHERE id=?", (job["item"],)).fetchone()
            work = db.execute("SELECT * FROM works WHERE id=?", (chapter["work"],)).fetchone()
        image, = map(Path, json.loads(chapter["pages"]))
        self.assertEqual(json.loads(image.with_name("capture.json").read_text())["pages"][0]["source_page"], 9)
        self.assertEqual(chapter["language"], "")
        self.assertIsNone(work["original_lang"])
        self.assertEqual(work["description"], "https://mangadex.org/chapter/" + EN)
        client = store.MangaDex()
        try:
            with mock.patch.object(client, "api", side_effect=AssertionError("Capture called API")):
                self.assertEqual(client.process(job), work["id"])
        finally:
            client.http.close()

    def test_capture_progress_is_available_before_any_pages_are_saved(self):
        capture, chunk, page, finish = self.capture_frames()
        source = "https://reader.example/series/chapter-11"
        capture = dict(capture, mode="rendered", source=source, captureId=VI)
        self.run_handle(frame(dict(capture, kind="browser-capture-start")))

        def progress():
            with store.database() as db:
                return [tuple(row) for row in db.execute("SELECT id,completed,total FROM browser_capture_progress")]

        self.assertEqual(progress(), [(VI, 0, 0)])
        self.assertEqual(self.inbox(), [])
        observed = []
        with mock.patch.object(native, "write_reply", side_effect=lambda _: observed.append(progress())):
            self.run_handle(b"".join(map(frame, (capture, chunk, page, finish))))
        self.assertEqual(observed, [[(VI, 0, 1)], [(VI, 0, 1)], [(VI, 1, 1)]])
        self.assertEqual(progress(), [])
        self.assertEqual(len(self.inbox()), 1)

        self.run_handle(frame(dict(capture, kind="browser-capture-start")))
        self.run_handle(frame({"kind": "browser-capture-stop", "captureId": VI}))
        self.assertEqual(progress(), [])

    def test_browser_capture_saves_images_in_the_selected_root(self):
        destination = self.tmp / "external"
        destination.mkdir()
        with store.database():
            pass
        with mock.patch("desktop_qt_ui.mangat_store.ROOT", store.ROOT):
            move_library(destination)
        with mock.patch.object(native, "write_reply"):
            result, _ = self.run_handle(b"".join(map(frame, self.capture_frames())))
        self.assertEqual(result, {"ok": True, "pages": 1})
        with store.database() as db:
            image, = json.loads(db.execute("SELECT pages FROM chapters").fetchone()[0])
        self.assertTrue(Path(image).is_relative_to(destination / "browser-captures"))
        self.assertTrue(Path(image).is_file())
        self.assertFalse((store.ROOT / "browser-captures").exists())

    def test_aborted_or_invalid_capture_publishes_nothing(self):
        for packets in (self.capture_frames()[:-1], self.capture_frames("https://example.org/page.png")):
            with self.subTest(packets=packets), mock.patch.object(native, "write_reply"), self.assertRaises(ValueError):
                self.run_handle(b"".join(map(frame, packets)))
        self.assertEqual(self.inbox(), [])
        with store.database() as db:
            self.assertEqual(list(db.execute("SELECT id FROM browser_capture_progress")), [])
        self.assertEqual(list((store.ROOT / "browser-captures").iterdir()), [])

    def test_other_readers_keep_their_source_url_and_separate_edition(self):
        source = "https://cuutruyen.net/mangas/4844/chapters/99327"
        capture, chunk, page, finish = self.capture_frames()
        capture = dict(capture, mode="rendered", source=source)
        page.pop("url")
        with mock.patch.object(native, "write_reply"):
            result, _ = self.run_handle(b"".join(map(frame, (capture, chunk, page, finish))))
        self.assertEqual(result, {"ok": True, "pages": 1})
        with store.database() as db:
            chapter, = db.execute("SELECT pages FROM chapters").fetchall()
            work, = db.execute("SELECT description,original_lang FROM works").fetchall()
        self.assertEqual(tuple(work), (source, None))
        image, = map(Path, json.loads(chapter["pages"]))
        self.assertEqual(json.loads(image.with_name("capture.json").read_text())["source"], source)
        capture["source"] = source + "?session=untrusted"
        with mock.patch.object(native, "write_reply"), self.assertRaises(ValueError):
            self.run_handle(b"".join(map(frame, (capture, chunk, page, finish))))

    def test_recapture_updates_legacy_title_and_cover_without_replacing_chapter(self):
        from PIL import Image

        capture, chunk, page, finish = self.capture_frames()
        capture = dict(capture, mode="rendered", source="https://reader.example/manga/chapter-11")
        image = io.BytesIO()
        Image.new("RGB", (200, 300), "blue").save(image, "JPEG")
        cover = base64.b64encode(image.getvalue()).decode()

        def receive(**metadata):
            packets = (capture, chunk, page, dict(finish, **metadata))
            with mock.patch.object(native, "write_reply"):
                return self.run_handle(b"".join(map(frame, packets)))[0]

        self.assertEqual(receive(), {"ok": True, "pages": 1})
        with store.database() as db:
            db.execute("UPDATE works SET title='Ga Đêm · Ảnh từ tab'")
            db.execute("UPDATE chapters SET resume=8")
            original = tuple(db.execute("SELECT id, work, pages, resume FROM chapters").fetchone())

        self.assertEqual(receive(cover=cover), {"ok": True, "pages": 1})
        self.assertEqual(receive(cover="invalid"), {"ok": True, "pages": 1})
        with store.database() as db:
            work, = db.execute("SELECT id, title, cover, original_lang FROM works").fetchall()
            chapter, = db.execute("SELECT id, work, pages, resume FROM chapters").fetchall()
        self.assertEqual(work["title"], "Ga Đêm")
        self.assertIsNone(work["original_lang"])
        path = Path(work["cover"])
        self.assertEqual(path.parent, store.ROOT / "covers" / work["id"])
        self.assertEqual(path.read_bytes(), image.getvalue())
        self.assertEqual(tuple(chapter), original)

    def test_reader_batch_groups_catalog_chapters_and_keeps_completed_jobs(self):
        series = "https://reader.example/manga/abc"
        capture, chunk, page, finish = self.capture_frames()
        page.pop("url")
        messages = [
            dict(capture, mode="rendered", source=f"{series}/chapter-{number}", chapter=str(number),
                 seriesSource=series, batchCapture=True)
            for number in (2, 3)
        ]

        def receive(message):
            with mock.patch.object(native, "write_reply"):
                return self.run_handle(b"".join(map(frame, (message, chunk, page, finish))))[0]

        for message in messages:
            self.assertEqual(receive(message), {"ok": True, "pages": 1})
        with store.database() as db:
            chapters = db.execute("SELECT work, number FROM chapters ORDER BY number").fetchall()
            work, = db.execute("SELECT id,description FROM works").fetchall()
            db.execute("UPDATE inbox SET state='done'")
        self.assertEqual(work["description"], series)
        self.assertEqual([tuple(chapter) for chapter in chapters], [(work["id"], "2"), (work["id"], "3")])
        self.assertEqual(receive(messages[0]), {"ok": True, "pages": 1})
        self.assertEqual([job["state"] for job in self.inbox()], ["done", "done"])
        self.assertEqual([job["role"] for job in self.inbox()], ["download", "download"])

        with self.assertRaisesRegex(ValueError, "cùng website"):
            receive(dict(messages[0], seriesSource="https://other.example/manga/xyz"))

    def test_browser_series_links_across_hosts_only_with_matching_pages(self):
        from PIL import Image

        def receive(host, number, color):
            series = f"https://{host}/books/ga-dem"
            capture, _, _, finish = self.capture_frames()
            capture.update(mode="rendered", count=3, source=f"{series}/chapter-{number}",
                           chapter=str(number), seriesSource=series)
            packets = [capture]
            for page in range(1, 4):
                image = io.BytesIO()
                Image.new("RGB", (2 + page, 3), color).save(image, "PNG")
                packets.extend(({"kind": "chunk", "data": base64.b64encode(image.getvalue()).decode()},
                                {"kind": "page", "number": page}))
            with mock.patch.object(native, "write_reply"):
                result, _ = self.run_handle(b"".join(map(frame, [*packets, finish])))
            self.assertEqual(result["pages"], 3)

        receive("reader.example", 11, "white")
        receive("reader-duplicate.example", 11, "black")
        receive("reader-new.example", 12, "blue")
        receive("reader-new.example", 11, "white")
        receive("reader-new.example", 13, "blue")
        with store.database() as db:
            saved = {row["description"]: store.canonical_work(db, row["id"])
                     for row in db.execute("SELECT id,description FROM works")}
            original, moved, duplicate = (saved[f"https://{host}/books/ga-dem"] for host in
                                          ("reader.example", "reader-new.example", "reader-duplicate.example"))
            self.assertEqual(original, moved)
            self.assertNotEqual(original, duplicate)
            self.assertEqual([row[0] for row in db.execute(
                "SELECT number FROM chapters WHERE work=? ORDER BY number", (original,))], ["11", "11", "12", "13"])

    def test_manhwabuddy_slash_variants_merge_without_redownloading_saved_chapter(self):
        import mangat_browser_capture as browser

        series = "https://manhwabuddy.com/manhwa/example"
        capture, chunk, page, finish = self.capture_frames()
        page.pop("url")

        def receive(number, series_url):
            request = dict(capture, mode="rendered", source=f"{series}/chapter-{number}/",
                           chapter=str(number), seriesSource=series_url, batchCapture=True)
            with mock.patch.object(native, "write_reply"):
                return self.run_handle(b"".join(map(frame, (request, chunk, page, finish))))[0]

        with mock.patch.object(browser, "manhwabuddy_series", return_value=""):
            self.assertEqual(receive(202, series + "/")["pages"], 1)
            self.assertEqual(receive(226, series)["pages"], 1)
        with store.database() as db:
            db.execute("UPDATE chapters SET resume=7 WHERE number='226'")
            saved = tuple(db.execute("SELECT id, pages, resume FROM chapters WHERE number='226'").fetchone())

        self.assertEqual(receive(226, series + "/")["pages"], 1)
        self.assertEqual(receive(203, "")["pages"], 1)
        with store.database() as db:
            canonical = browser.browser_work_id("series:" + series + "/")
            self.assertEqual(store.canonical_work(db, browser.browser_work_id("series:" + series)), canonical)
            self.assertEqual([tuple(row) for row in db.execute("SELECT number, work FROM chapters ORDER BY number")],
                             [(number, canonical) for number in ("202", "203", "226")])
            self.assertEqual(tuple(db.execute("SELECT id, pages, resume FROM chapters WHERE number='226'").fetchone()), saved)

    def test_comix_import_repairs_split_works_by_source_id_and_keeps_progress(self):
        from desktop_qt_ui.mangat_catalog import read_catalog

        old = "local-work-tab-old"
        duplicate = "local-work-tab-duplicate"
        other = "local-work-tab-other"
        with store.database() as db:
            for work_id, source in (
                (old, "https://comix.li/title/19zzd-old-slug/9074840-chapter-115"),
                (duplicate, "https://comix.to/title/19zzd-new-slug/9074842-chapter-116"),
                (other, "https://comix.to/title/another-book/1-chapter-115"),
            ):
                db.execute("INSERT INTO works(id,title,description) VALUES(?,?,?)", (work_id, "Ga Đêm", source))
            db.execute("INSERT INTO chapters(id,work,number,resume) VALUES('old-115',?,'115',8)", (old,))
            db.execute("INSERT INTO chapters(id,work,number) VALUES('old-116',?,'116')", (duplicate,))
            db.execute("INSERT INTO reading_history(work,chapter) VALUES(?,'old-115')", (old,))
            db.execute("INSERT INTO translations VALUES('old-115','VIN',0,'saved.png')")
        capture, chunk, page, finish = self.capture_frames()
        page.pop("url")
        for chapter, source in (
            ("117", "https://comix.li/title/19zzd-new-slug/3-chapter-117"),
            ("118", "https://comix.to/title/19zzd-another-slug/4-chapter-118"),
        ):
            capture.update(mode="rendered", source=source, chapter=chapter, backgroundCapture=True)
            with mock.patch.object(native, "write_reply"):
                result, launch = self.run_handle(b"".join(map(frame, (capture, chunk, page, finish))))
                self.assertTrue(result["ok"])
                self.assertTrue(launch.call_args.kwargs["background"])
        with store.database() as db:
            chapters = db.execute("SELECT DISTINCT work FROM chapters").fetchall()
            canonical, = chapters
            work_id = canonical[0]
            self.assertEqual(len(read_catalog(db, "VIN")), 2)
            self.assertEqual(db.execute("SELECT resume FROM chapters WHERE id='old-115'").fetchone()[0], 8)
            self.assertEqual(db.execute("SELECT chapter FROM reading_history WHERE work=?", (work_id,)).fetchone()[0],
                             "old-115")
            self.assertEqual(db.execute("SELECT path FROM translations WHERE chapter='old-115'").fetchone()[0],
                             "saved.png")
            self.assertEqual({r[0] for r in db.execute("SELECT alias FROM browser_work_redirects")}, {old, duplicate})
            self.assertEqual([tuple(r) for r in db.execute("SELECT role,metadata FROM inbox")],
                             [("translate", '{"background":true}')] * 2)

    def test_cross_source_merge_routes_future_browser_and_mangadex_imports(self):
        from desktop_qt_ui.mangat_catalog import read_catalog

        capture, chunk, page, finish = self.capture_frames()
        page.pop("url")

        def receive(source, number, series=None):
            message = dict(capture, mode="rendered", source=source, chapter=str(number), seriesSource=series)
            with mock.patch.object(native, "write_reply"):
                return self.run_handle(b"".join(map(frame, (message, chunk, page, finish))))[0]

        legacy = "local-work-tab-legacy"
        legacy_url = "https://comix.to/title/abc-old-slug/115-chapter-115"
        with store.database() as db:
            db.executemany("INSERT INTO works(id,title,description) VALUES(?,'Ga Đêm',?)",
                           [(EN, "Synopsis"), (legacy, legacy_url)])
            db.execute("INSERT INTO chapters(id,work,number,resume) VALUES('saved-115',?,'115',8)", (legacy,))
            db.execute("INSERT INTO translations VALUES('saved-115','VIN',0,'translated.png')")
            store.link_work(db, EN, legacy)
        self.assertTrue(receive("https://comix.li/title/abc-new-slug/116-chapter-116", 116)["ok"])

        series = "https://reader.example/series/ga-dem"
        self.assertTrue(receive(series + "/chapter-117", 117, series)["ok"])
        with store.database() as db:
            other = db.execute("SELECT work FROM chapters WHERE number='117'").fetchone()[0]
            store.link_work(db, EN, other)
        self.assertTrue(receive(series + "/chapter-118", 118, series)["ok"])
        with store.database() as db:
            db.execute("INSERT INTO works(id,title) VALUES(?,'Ga Đêm')", (VI,))
            store.link_work(db, EN, VI)
            store.MangaDex.chapter_record(db, {
                "id": VI, "attributes": {"chapter": "114", "translatedLanguage": "en"}, "relationships": [],
            }, VI)
            self.assertEqual([tuple(row) for row in db.execute("SELECT number,work FROM chapters ORDER BY number")],
                             [(str(number), EN) for number in range(114, 119)])
            self.assertEqual(db.execute("SELECT resume FROM chapters WHERE id='saved-115'").fetchone()[0], 8)
            self.assertEqual(db.execute("SELECT path FROM translations").fetchone()[0], "translated.png")
            self.assertEqual([work.id for work in read_catalog(db, "VIN")], [EN])


class StatusAndDuplicateTests(NativeCase):
    def put(self, state, error="", kind="chapter", role="translate", item=EN, metadata=None):
        with store.database() as db:
            db.execute("INSERT OR REPLACE INTO inbox(kind,item,role,metadata,state,error) VALUES(?,?,?,?,?,?)",
                       (kind, item, role, json.dumps(metadata), state, error))

    def send(self, payload, **kwargs):
        return self.run_handle(frame(payload), **kwargs)

    def save_chapter(self, item):
        page = self.tmp / (item + ".png")
        page.touch()
        with store.database() as db:
            db.execute("INSERT OR IGNORE INTO works(id,title) VALUES(?,?)", (EN, "Ga Đêm"))
            db.execute("INSERT INTO chapters(id,work,pages) VALUES(?,?,?)",
                       (item, EN, json.dumps([str(page)])))
        return page

    def test_targeted_status_reports_saved_pages_and_keeps_old_job_visible(self):
        self.put("processing")
        with store.database() as db:
            db.execute("INSERT INTO inbox_progress SELECT id,2,3 FROM inbox")
        for index in range(native.STATUS_LIMIT + 1):
            self.put("pending", item="%08d-0000-0000-0000-000000000000" % index)
        result, _ = self.send({"kind": "status", "chapter": EN})
        job = result["jobs"][0]
        self.assertEqual((job["item"], job["state"], job["completed"], job["total"]),
                         (EN, "processing", 2, 3))
        with store.database() as db:
            db.execute("UPDATE inbox SET state='pending' WHERE item=?", (EN,))
        result, _ = self.send({"kind": "status", "chapter": EN})
        self.assertNotIn("total", result["jobs"][0])

    def test_status_is_read_only_and_does_not_launch(self):
        self.put("failed", "MangaDex đang giới hạn yêu cầu. Thử lại sau.")
        self.put("done", "", item=VI)
        result, launch = self.send({"kind": "status"})
        launch.assert_not_called()
        self.assertTrue(result["ok"])
        self.assertEqual(result["protocol"], native.PROTOCOL)
        by_item = {job["item"]: job for job in result["jobs"]}
        self.assertEqual(by_item[EN]["code"], "rate")
        self.assertEqual(by_item[VI]["code"], "")
        for job in result["jobs"]:
            self.assertNotIn("metadata", job)
        self.assertEqual(len(self.inbox()), 2)

    def test_status_works_without_python_and_checks_origin(self):
        result, _ = self.send({"kind": "status"}, python=False)
        self.assertEqual(result["jobs"], [])
        with self.assertRaises(ValueError):
            self.send({"kind": "status"}, caller="chrome-extension://evil/")

    def test_ui_language_follows_desktop_and_is_available_while_library_is_busy(self):
        with mock.patch.object(native, "companion_gate", side_effect=store.LibraryBusy):
            result, _ = self.send({"kind": "ui-language"}, python=False)
            self.assertIsNone(result["uiLanguage"])
            for locale, expected in (("vi_VN", "vi"), ("en_US", "en"), ("vi_VN", "vi"), ("ja_JP", "en")):
                save_companion_language(locale)
                result, launch = self.send({"kind": "ui-language"}, python=False)
                self.assertEqual(result["uiLanguage"], expected)
                launch.assert_not_called()
            with self.assertRaises(ValueError):
                self.send({"kind": "ui-language"}, caller="chrome-extension://evil/")

    def test_status_reports_current_desktop_theme_and_ignores_invalid_state(self):
        result, _ = self.send({"kind": "status"})
        self.assertIsNone(result["appearance"])
        for mode, accent in (("dark", "#59B86D"), ("light", "#4A8EE0")):
            save_companion_theme(mode, accent)
            result, launch = self.send({"kind": "status"}, python=False)
            self.assertEqual(result["appearance"], {"mode": mode, "accent": accent})
            launch.assert_not_called()
        companion_theme_path().write_text("dark invalid-accent\n", encoding="ascii")
        result, _ = self.send({"kind": "status"})
        self.assertIsNone(result["appearance"])

    def test_status_shows_cataloged_chapter_number_and_keeps_unknown_jobs(self):
        self.put("done", item=EN)
        self.put("pending", item=VI)
        with store.database() as db:
            db.execute("INSERT INTO works(id,title) VALUES(?,?)", (EN, "Ga Đêm"))
            db.execute("INSERT INTO chapters(id,work,number) VALUES(?,?,?)", (EN, EN, "12.5"))
        result, _ = self.send({"kind": "status"})
        by_item = {job["item"]: job for job in result["jobs"]}
        self.assertEqual(by_item[EN]["chapter"], "12.5")
        self.assertNotIn("chapter", by_item[VI])

    def test_status_truncates_errors_and_limits_rows(self):
        for index in range(native.STATUS_LIMIT + 5):
            self.put("failed", "x" * 500, item="%08d-0000-0000-0000-000000000000" % index)
        result, _ = self.send({"kind": "status"})
        self.assertEqual(len(result["jobs"]), native.STATUS_LIMIT)
        self.assertTrue(all(len(job["error"]) <= 200 for job in result["jobs"]))

    def test_status_returns_pair_reference_and_ignores_bad_metadata(self):
        self.put("pending", kind="pair", metadata={"reference": VI})
        self.put("pending", kind="pair", item=VI, metadata={"reference": "bad"})
        result, _ = self.send({"kind": "status"})
        by_item = {job["item"]: job for job in result["jobs"]}
        self.assertEqual(by_item[EN]["reference"], VI)
        self.assertNotIn("reference", by_item[VI])

    def test_classify(self):
        self.assertEqual(native.classify(""), "")
        self.assertEqual(native.classify(None), "")
        self.assertEqual(native.classify("Chương dẫn ra website ngoài MangaDex."), "external")
        self.assertEqual(native.classify("MangaDex HTTP 500."), "other")

    def test_active_duplicate_is_reported_and_keeps_one_row(self):
        message = {"kind": "chapter", "id": EN, "role": "translate"}
        first, _ = self.send(message)
        second, launch = self.send(message)
        self.assertEqual(first, {"ok": True})
        self.assertEqual(second, {"ok": True, "duplicate": "pending"})
        launch.assert_called_once()
        self.assertEqual(len(self.inbox()), 1)

    def test_done_is_not_requeued_without_force(self):
        self.put("done")
        self.save_chapter(EN)
        result, launch = self.send({"kind": "chapter", "id": EN, "role": "translate"})
        self.assertEqual(result, {"ok": True, "duplicate": "done"})
        launch.assert_not_called()
        self.assertEqual(self.inbox()[0]["state"], "done")

    def test_missing_saved_page_clears_completion_and_allows_reimport(self):
        self.put("done")
        page = self.save_chapter(EN)
        result, _ = self.send({"kind": "status", "chapter": EN})
        self.assertEqual(result["jobs"][0]["state"], "done")
        page.unlink()
        result, _ = self.send({"kind": "status", "chapter": EN})
        self.assertEqual(result["jobs"][0]["state"], "failed")
        result, launch = self.send({"kind": "chapter", "id": EN, "role": "translate"})
        self.assertEqual(result, {"ok": True})
        launch.assert_called_once()
        self.assertEqual(self.inbox()[0]["state"], "pending")

    def test_force_requeues_done(self):
        self.put("done")
        result, launch = self.send({"kind": "chapter", "id": EN, "role": "translate", "force": True})
        self.assertEqual(result, {"ok": True})
        launch.assert_called_once()
        self.assertEqual(self.inbox()[0]["state"], "pending")

    def test_failed_is_requeued_and_error_cleared(self):
        self.put("failed", "boom")
        result, _ = self.send({"kind": "chapter", "id": EN, "role": "translate"})
        self.assertEqual(result, {"ok": True})
        row = self.inbox()[0]
        self.assertEqual((row["state"], row["error"]), ("pending", ""))

    def test_non_string_id_is_a_value_error(self):
        with self.assertRaises(ValueError):
            self.send({"kind": "chapter", "id": ["x"], "role": "translate"})

    def test_batch_counts_duplicates_and_launches_once(self):
        self.put("done", item=VI)
        self.save_chapter(VI)
        result, launch = self.send({"kind": "batch", "ids": [EN, VI, ID3, EN], "role": "translate"})
        self.assertEqual(result, {"ok": True, "queued": 2, "duplicate": 1})
        launch.assert_called_once()
        states = {row["item"]: row["state"] for row in self.inbox()}
        self.assertEqual(states, {EN: "pending", VI: "done", ID3: "pending"})

    def test_batch_validation_changes_nothing(self):
        bad = ([], "x", [EN, "nope"], [EN] * 0, [("%08d-0000-0000-0000-000000000000" % i)
                                                 for i in range(native.BATCH_LIMIT + 1)])
        for ids in bad:
            with self.subTest(ids=str(ids)[:30]), self.assertRaises(ValueError):
                self.send({"kind": "batch", "ids": ids})
        with self.assertRaises(ValueError):
            self.send({"kind": "batch", "ids": [EN], "role": "other"})
        self.assertEqual(self.inbox(), [])


class FailureTests(unittest.TestCase):
    def test_messages_do_not_echo_error_text(self):
        secret = "/home/someone/secret.txt"
        for error in (sqlite3.OperationalError(secret), OSError(secret), KeyError(secret),
                      json.JSONDecodeError(secret, "{}", 0)):
            with self.subTest(error=type(error).__name__):
                self.assertNotIn(secret, native.failure(error))

    def test_plain_value_error_is_passed_through(self):
        self.assertEqual(native.failure(ValueError("hello")), "hello")

    def test_value_error_subclass_is_generic(self):
        class Custom(ValueError):
            pass
        self.assertNotIn("leak", native.failure(Custom("leak")))


class MainTests(NativeCase):
    def run_main(self, side_effect=None, result=None):
        with (
            tempfile.TemporaryFile(mode="w+", encoding="utf-8") as stdin,
            tempfile.TemporaryFile(mode="w+", encoding="utf-8") as stdout,
            mock.patch.object(native.sys, "stdin", stdin),
            mock.patch.object(native.sys, "stdout", stdout),
            mock.patch.object(native, "handle", side_effect=side_effect, return_value=result),
        ):
            code = native.main(["mangat_native.py", self.origin])
            stdout.buffer.seek(0)
            raw = stdout.buffer.read()
        length, = struct.unpack("=I", raw[:4])
        self.assertEqual(length, len(raw) - 4)
        return code, json.loads(raw[4:])

    def test_success_reply(self):
        self.assertEqual(self.run_main(result={"ok": True}), (0, {"ok": True}))

    def test_every_error_becomes_json(self):
        for error in (sqlite3.OperationalError("database is locked"), OSError("disk"),
                      RuntimeError("boom"), ValueError("nope"), json.JSONDecodeError("m", "{", 0)):
            with self.subTest(error=type(error).__name__):
                code, reply = self.run_main(side_effect=error)
                self.assertEqual(code, 0)
                self.assertFalse(reply["ok"])
                self.assertTrue(reply["error"])

    def test_log_has_class_and_place_but_no_message(self):
        self.run_main(side_effect=RuntimeError("SECRET-TOKEN /home/u/x"))
        text = (store.settings_dir() / "native-host.log").read_text()
        self.assertIn("RuntimeError", text)
        self.assertNotIn("SECRET-TOKEN", text)
        self.assertNotIn("/home/u", text)

    def test_log_rotates_when_large(self):
        store.settings_dir().mkdir(parents=True)
        log = store.settings_dir() / "native-host.log"
        log.write_text("x" * (native.LOG_LIMIT + 1))
        native.log_error(RuntimeError("a"))
        self.assertLess(log.stat().st_size, native.LOG_LIMIT)

    def test_log_failure_never_raises(self):
        with mock.patch.object(native.Path, "mkdir", side_effect=OSError):
            native.log_error(RuntimeError("a"))


class RegistrationTests(NativeCase):
    def test_linux_dirs(self):
        config = self.tmp / "cfg"
        (config / "chromium").mkdir(parents=True)
        (config / "BraveSoftware/Brave-Browser").mkdir(parents=True)
        dirs = native.manifest_dirs("linux", self.tmp, config)
        self.assertEqual(dirs, [config / "google-chrome/NativeMessagingHosts",
                                config / "chromium/NativeMessagingHosts",
                                config / "BraveSoftware/Brave-Browser/NativeMessagingHosts"])

    def test_linux_only_chrome_when_nothing_else(self):
        config = self.tmp / "cfg"
        self.assertEqual(native.manifest_dirs("linux", self.tmp, config),
                         [config / "google-chrome/NativeMessagingHosts"])

    def test_macos_dirs(self):
        base = self.tmp / "Library/Application Support"
        (base / "Microsoft Edge").mkdir(parents=True)
        dirs = native.manifest_dirs("darwin", self.tmp)
        self.assertEqual(dirs, [base / "Google/Chrome/NativeMessagingHosts",
                                base / "Microsoft Edge/NativeMessagingHosts"])

    def test_registry_key_and_manifest(self):
        self.assertEqual(native.registry_key(r"Software\Google\Chrome"),
                         "Software\\Google\\Chrome\\NativeMessagingHosts\\" + store.HOST)
        manifest = json.loads(native.host_manifest("/x/host"))
        self.assertEqual(manifest["name"], store.HOST)
        self.assertEqual(manifest["allowed_origins"], [self.origin])
        self.assertEqual(manifest["path"], "/x/host")
        self.assertEqual(manifest["type"], "stdio")

    def test_unregister_removes_only_existing_manifests(self):
        config = self.tmp / "cfg"
        target = config / "google-chrome/NativeMessagingHosts" / (store.HOST + ".json")
        target.parent.mkdir(parents=True)
        target.write_text("{}")
        with mock.patch.object(native.sys, "platform", "linux"), \
                mock.patch.dict(native.os.environ, {"XDG_CONFIG_HOME": str(config)}):
            native.uninstall()
            native.uninstall()
        self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
