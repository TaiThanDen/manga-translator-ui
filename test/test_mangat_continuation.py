import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, Mock, patch

from desktop_qt_ui import mangat_continuation as continuation
from desktop_qt_ui import mangat_store as store


class ContinuationTest(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict("os.environ", {"MANGAT_LIBRARY_SETTINGS_DIR": str(Path(temp) / "settings")}))
        self.enterContext(patch.object(store, "ROOT", Path(temp)))
        self.enterContext(patch.object(continuation, "research_examples", return_value=[]))
        with store.database() as db:
            db.executemany("INSERT INTO works(id,title) VALUES (?,?)",
                           [("work", "Fixture"), ("other", "Other work")])
            for number in range(1, 10):
                db.execute("INSERT INTO chapters(id,work,number,language) VALUES (?,?,?,?)",
                           (f"en{number}", "work", str(number), "en"))
            db.execute("INSERT INTO chapters(id,work,number,language) VALUES ('vi7','work','7','vi')")

    def test_context_keeps_five_chapter_window_without_filling_gaps_with_old_chapters(self):
        with store.database() as db:
            for n in (1, 2, 3, 4, 6, 7, 8, 9):
                db.execute("INSERT INTO chapter_summaries VALUES (?,?,?,?)",
                           (f"en{n}", "VIN", f"rev{n}", f"Summary {n}"))
            db.execute("INSERT INTO chapter_summaries VALUES ('en5','JPN','rev','Other language')")
        notes = continuation.continuation_context("en8", "VIN")
        self.assertEqual([row["known_from"] for row in notes], ["7", "6", "4", "3"])

    def test_batch_translation_accepts_config_without_optional_rag_field(self):
        from manga_translator.config import Config
        from manga_translator.manga_translator import MangaTranslator
        from manga_translator.utils import Context

        config = Config(translator={"translator": "gemini_hq", "target_lang": "VIN",
                                    "mangat_page_continuity": True, "mangat_scene_translation": True})
        del config.translator.mangat_rag_work
        engine = Mock(_cancel_check_callback=None, all_page_translations=[], context_size=0)
        provider = Mock(_translate=AsyncMock(return_value=["Xin chào"]))
        ctx = Context(from_lang="ENG")

        with patch("manga_translator.translators.gemini_hq.GeminiHighQualityTranslator", return_value=provider):
            result = asyncio.run(MangaTranslator._batch_translate_texts(
                engine, ["Hello"], config, ctx, batch_original_texts=[{"original_texts": ["Hello"]}]
            ))
        self.assertEqual(result, ["Xin chào"])
        self.assertEqual(ctx.mangat_page_texts, [["Hello"]])
        provider._translate.assert_awaited_once_with("ENG", "VIN", ["Hello"], ctx)

    def test_paired_images_require_corroboration_and_earlier_chapter(self):
        notes = [
            dict(subject="A → B", value="anh–em", page=4, kind="address", evidence="image_ocr"),
            dict(subject="Unconfirmed", value="guess", page=4, kind="address", evidence="image_candidate"),
        ]
        with store.database() as db:
            db.execute("INSERT INTO contrast_notes VALUES ('en7','vi7','rev',?)", (json.dumps(notes),))
        self.assertEqual(continuation.continuation_context("en7", "VIN"), [])
        self.assertEqual(continuation.continuation_context("en8", "ENG"), [])
        result = continuation.continuation_context("en8", "VIN")
        self.assertEqual([(item["subject"], item["evidence_id"]) for item in result], [("A → B", "vi7:4")])

    def test_reference_short_notes_fill_the_window_with_prompt_compatible_evidence(self):
        from manga_translator.config import TranslatorConfig

        with store.database() as db:
            db.executemany("""INSERT INTO memory(work,kind,subject,value,known_from,evidence,target_language)
                              VALUES (?,'short','Event',?,?,'reference',?)""", [
                ("work", "Outside the window", "2", "VIN"),
                ("work", "First scene", "6", "VIN"),
                ("work", "Second scene", "6", "VIN"),
                ("work", "Superseded by chapter summary", "7", "VIN"),
                ("work", "Current chapter", "8", "VIN"),
                ("work", "Another language", "5", "JPN"),
                ("other", "Another work", "5", "VIN"),
            ])
            db.execute("INSERT INTO chapter_summaries VALUES ('en7','VIN','rev','Complete summary')")
        notes = continuation.continuation_context("en8", "VIN")
        self.assertEqual([row["known_from"] for row in notes], ["7", "6"])
        self.assertEqual(notes[0]["value"], "Complete summary")
        self.assertCountEqual(notes[1]["value"].splitlines(), ["First scene", "Second scene"])
        self.assertEqual(len(notes[1]["evidence_id"].split(",")), 2)
        self.assertEqual(TranslatorConfig(mangat_context=notes).mangat_context, notes)

    def test_page_prompt_preserves_directional_address_and_labels_complete_batches(self):
        from manga_translator.config import Config
        from manga_translator.translators.none import NoneTranslator
        from manga_translator.utils import Context

        ctx = Context(config=Config(translator={"mangat_page_continuity": True}),
                      mangat_page_texts=[["One", "Two"], ["Three"]])
        translator = NoneTranslator()
        prompt = translator._build_user_prompt_for_texts(["One", "Two", "Three"], ctx)
        self.assertIn("same listener in the same situation", prompt)
        self.assertIn("Page 1 of this request: input IDs 1–2", prompt)
        self.assertIn("Page 2 of this request: input IDs 3–3", prompt)
        self.assertNotIn("Page 1 of this request", translator._build_user_prompt_for_texts(["Three"], ctx))
        ctx.config.translator.mangat_page_continuity = False
        self.assertNotIn("Vietnamese dialogue continuity", translator._build_user_prompt_for_texts(["One"], ctx))

    def test_page_sidecar_and_resume_use_text_before_lettering(self):
        from manga_translator.config import Config
        from manga_translator.manga_translator import MangaTranslator
        from manga_translator.utils import Context, TextBlock
        from manga_translator.utils.batch_skip import _load_resume_pages
        from manga_translator.utils.path_manager import get_json_path

        image = str(store.ROOT / "page.png")
        translator = MangaTranslator(params={"use_gpu": False, "context_size": 2})
        region = TextBlock(lines=[[[0, 0], [20, 0], [20, 10], [0, 10]]],
                           texts=["You look well."], translation="Nhóc trông kh[BR]ỏe đấy.",
                           translation_pre_layout="Nhóc trông khỏe đấy.")
        ctx = Context(text_regions=[region], original_size=(20, 10))
        self.assertTrue(translator._save_text_to_file(image, ctx, Config(translator={"mangat_page_continuity": True})))
        data = json.loads(Path(get_json_path(image)).read_text())[image]
        self.assertEqual(data["mangat_page_context"][0]["translation"], "Nhóc trông khỏe đấy.")
        records, _ = _load_resume_pages([image], {image}, 2)
        self.assertEqual(records[0][2], data["mangat_page_context"])

    def test_summary_publishes_once_and_retains_source_evidence(self):
        from manga_translator.utils.path_manager import get_json_path

        image = store.ROOT / "test.png"
        image.touch()
        sidecar = Path(get_json_path(str(image)))
        sidecar.write_text(json.dumps({"test.png": {"regions": [
            {"text": "I will return before sunset.", "translation": "Anh sẽ về trước hoàng hôn."}
        ]}}))
        with patch.object(continuation, "ask_gemini", return_value=({
            "summary": "Anh hứa về trước hoàng hôn.",
            "notes": [dict(kind="long", subject="Lời hứa", value="Về trước hoàng hôn",
                           page=1, quote="I will return before sunset.")],
        }, "stub")) as model:
            self.assertTrue(continuation.publish_chapter("en7", "VIN", [str(image)], "new"))
            self.assertFalse(continuation.publish_chapter("en7", "VIN", [str(image)], "new"))
            model.assert_called_once()
            self.assertIn("Anh sẽ về trước hoàng hôn.", model.call_args.args[0])
        with store.database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM memory_sources").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM chapter_summaries").fetchone()[0], 1)

    def _pages(self, chapter, count, seed=0):
        import numpy as np
        from PIL import Image

        paths = []
        for index in range(count):
            blocks = np.random.default_rng(seed + index).integers(0, 255, (24, 16), dtype=np.uint8)
            path = store.ROOT / f"{chapter}-{index}.png"
            Image.fromarray(np.kron(blocks, np.ones((10, 10), dtype=np.uint8))).save(path)
            paths.append(str(path))
        with store.database() as db:
            db.execute("UPDATE chapters SET pages=? WHERE id=?", (json.dumps(paths), chapter))
        return paths

    def test_quote_is_checked_against_source_text_only(self):
        from manga_translator.utils.path_manager import get_json_path

        image = store.ROOT / "quote.png"
        image.touch()
        Path(get_json_path(str(image))).write_text(json.dumps({"quote.png": {"regions": [
            {"text": "I will return before sunset.", "translation": "Anh sẽ về trước hoàng hôn."}
        ]}}))
        reply = ({"summary": "Anh hứa về.", "notes": [
            dict(kind="long", subject="Chỉ có trong bản dịch", value="x", page=1,
                 quote="Anh sẽ về trước hoàng hôn"),
            dict(kind="long", subject="Có trong nguồn", value="y", page=1,
                 quote="I will return before sunset"),
        ]}, "stub")
        with patch.object(continuation, "ask_gemini", return_value=reply):
            self.assertTrue(continuation.publish_chapter("en7", "VIN", [str(image)], "rev"))
        with store.database() as db:
            rows = db.execute("SELECT subject,origin FROM memory").fetchall()
            self.assertEqual([tuple(row) for row in rows], [("Có trong nguồn", "machine_generated")])
            self.assertEqual(db.execute("SELECT count(*) FROM chapter_summaries").fetchone()[0], 1)

    def test_prompt_never_contains_records_outside_the_chapter_window(self):
        from manga_translator.config import TranslatorConfig

        rows = [("long", "9"), ("address", "9"), ("term", "10"), ("style", "8"),
                ("long", "2"), ("term", "1")]
        with store.database() as db:
            for index, (kind, known) in enumerate(rows):
                db.execute("""INSERT INTO memory(work,kind,subject,value,known_from,evidence,target_language)
                              VALUES ('work',?,?,?,?,'e','VIN')""",
                           (kind, f"A{index} → B" if kind == "address" else f"S{index}", "CANARY", known))
            db.execute("""INSERT INTO memory(work,kind,subject,value,known_from,evidence,target_language,origin)
                          VALUES ('work','long','Allowed','in window','7','e','VIN','human_reference')""")
            db.execute("""INSERT INTO memory(work,kind,subject,value,known_from,evidence,target_language,origin)
                          VALUES ('work','term','Undated','no chapter','','e','VIN','human_reference')""")
            db.execute("""INSERT INTO memory(work,kind,subject,value,known_from,evidence,target_language,origin)
                          VALUES ('work','style','Machine','guess','6','e','VIN','machine_generated')""")
        context = continuation.continuation_context("en8", "VIN")
        self.assertNotIn("CANARY", json.dumps(context, ensure_ascii=False))
        by_subject = {row["subject"]: row for row in context}
        self.assertEqual(set(by_subject), {"Allowed", "Undated", "Machine"})
        self.assertNotIn("confidence", by_subject["Allowed"])
        self.assertEqual(by_subject["Machine"]["confidence"], "low")
        self.assertEqual(by_subject["Machine"]["origin"], "machine_generated")
        self.assertTrue(all(isinstance(value, str) for row in context for value in row.values()))
        self.assertEqual(TranslatorConfig(mangat_context=context).mangat_context, context)

    def test_generated_chapter_summaries_are_marked_low_confidence(self):
        with store.database() as db:
            db.execute("INSERT INTO chapter_summaries VALUES ('en7','VIN','rev','Summary')")
        record = continuation.continuation_context("en8", "VIN")[0]
        self.assertEqual((record["origin"], record["confidence"]), ("machine_generated", "low"))

    def test_match_pages_pairs_identical_art_and_leaves_ambiguous_art_unmatched(self):
        from PIL import Image

        source, reference = self._pages("en7", 3), self._pages("vi7", 3)
        self.assertEqual(continuation.match_pages(source, reference), [(1, 1), (2, 2), (3, 3)])
        blank = []
        for index in range(3):
            path = store.ROOT / f"blank{index}.png"
            Image.new("L", (160, 240), 128).save(path)
            blank.append(str(path))
        self.assertEqual(continuation.match_pages(blank, blank), [])
        self.assertEqual(continuation.match_pages([], reference), [])

    def test_compare_marks_only_ocr_confirmed_quotes_and_caches_the_result(self):
        from desktop_qt_ui import mangat_memory

        self._pages("en7", 1)
        self._pages("vi7", 1)
        with self.assertRaises(ValueError):
            continuation.compare("en7", "vi7", [(1, 1)])
        with store.database() as db:
            db.execute("INSERT INTO edition_pairs VALUES ('en7','vi7')")
        reply = ({"same_scene": True, "notes": [
            dict(kind="address", subject="Lan → Minh", value="em gọi anh", quote="Anh đi đâu về đấy hả em"),
            dict(kind="style", subject="Giọng", value="thân mật", quote="Câu này không có trong trang OCR"),
            dict(kind="address", subject="Người nói → Minh", value="x", quote="Anh đi đâu về đấy hả em"),
            dict(kind="fact", subject="Ngắn", value="x", quote="quá ngắn"),
        ]}, "fake")
        with (patch.object(continuation, "ask_gemini", return_value=reply) as model,
              patch.object(continuation, "research_path", return_value=store.ROOT / "absent.sqlite3"),
              patch.object(mangat_memory, "read_pages", return_value={1: "Anh đi đâu về đấy hả em?"})):
            notes = continuation.compare("en7", "vi7", [(1, 1)])
            self.assertEqual([(n["subject"], n["evidence"]) for n in notes],
                             [("Lan → Minh", "image_ocr"), ("Giọng", "image_candidate")])
            self.assertEqual(continuation.compare("en7", "vi7", [(1, 1)]), notes)
            model.assert_called_once()

    def test_snapshot_resumes_a_partial_run_only(self):
        self._pages("en7", 3)
        context = [dict(kind="long", subject="s", value="v", known_from="1", evidence_id="1")]
        first = continuation.snapshot("en7", "VIN", context)
        folder = store.ROOT / "translations" / "en7" / "VIN" / first
        folder.mkdir(parents=True)

        def finish(page):
            path = folder / f"{page + 1:04d}.png"
            path.touch()
            with store.database() as db:
                db.execute("INSERT OR REPLACE INTO translations VALUES ('en7','VIN',?,?)", (page, str(path)))

        finish(0)
        self.assertEqual(continuation.snapshot("en7", "VIN", context), first)
        scene_run = continuation.snapshot("en7", "VIN", context, scene_translation=True)
        self.assertNotEqual(scene_run, first)
        scene_folder = folder.parent / scene_run
        scene_folder.mkdir()
        scene_page = scene_folder / "0002.png"
        scene_page.touch()
        with store.database() as db:
            db.execute("INSERT INTO translations VALUES ('en7','VIN',1,?)", (str(scene_page),))
        self.assertEqual(continuation.snapshot("en7", "VIN", context, scene_translation=True), scene_run)
        self.assertEqual(continuation.snapshot("en7", "VIN", context), first)
        self.assertNotEqual(continuation.snapshot("en7", "VIN", []), first)
        with store.database() as db:
            same = db.execute("SELECT count(*) FROM continuation_snapshots WHERE context=?",
                              (json.dumps(context, ensure_ascii=False),)).fetchone()[0]
        self.assertEqual(same, 1)
        finish(1)
        finish(2)
        self.assertNotEqual(continuation.snapshot("en7", "VIN", context), first)

    def test_scene_workflow_replaces_literal_only_when_enabled_for_vietnamese(self):
        import logging

        from manga_translator.config import Config
        from manga_translator.translators.gemini import GeminiTranslator
        from manga_translator.translators.gemini_hq import GeminiHighQualityTranslator
        from manga_translator.translators.openai import OpenAITranslator
        from manga_translator.translators.openai_hq import OpenAIHighQualityTranslator
        from manga_translator.utils import Context

        custom = {"glossary": {"Person": ["Sample Name"]}}
        for cls, method in (
            (GeminiTranslator, "_get_system_instruction"),
            (GeminiHighQualityTranslator, "_get_system_instruction"),
            (OpenAITranslator, "_get_system_prompt"),
            (OpenAIHighQualityTranslator, "_get_system_prompt"),
        ):
            translator = object.__new__(cls)
            translator.client = None
            translator.logger = logging.getLogger(__name__)
            build = getattr(translator, method)
            scene = Context(config=Config(translator={"mangat_scene_translation": True}))
            default_context = Context(config=Config())
            with self.subTest(translator=cls.__name__):
                baseline = build("JPN", "VIN", custom_prompt_json=custom)
                self.assertEqual(baseline, build("JPN", "VIN", custom_prompt_json=custom, ctx=default_context))
                self.assertIn("LITERAL STAGE", baseline)
                self.assertNotIn("UNDERSTAND THE SCENE", baseline)
                enabled = build("JPN", "VIN", custom_prompt_json=custom, ctx=scene)
                self.assertIn("UNDERSTAND THE SCENE", enabled)
                self.assertNotIn("LITERAL STAGE", enabled)
                self.assertIn("Sample Name", enabled)
                self.assertIn("ONE-TO-ONE MAPPING", enabled)
                self.assertEqual(build("JPN", "ENG"), build("JPN", "ENG", ctx=scene))


if __name__ == "__main__":
    unittest.main()

    def test_scene_retrieval_uses_other_works_and_reaches_the_prompt(self):
        import logging
        import sqlite3

        import numpy as np

        from manga_translator import mangat_rag
        from manga_translator.config import Config
        from manga_translator.translators.gemini_hq import GeminiHighQualityTranslator
        from manga_translator.utils import Context

        path = store.ROOT / "research.sqlite3"
        direction = np.zeros((1, 512), dtype="<f4")
        direction[0, 0] = 1
        with sqlite3.connect(path) as db:
            db.executescript("""
                CREATE TABLE vec_turn_map(vec_rowid, turn_id, work_id, language, pronoun_pair, tone);
                CREATE TABLE vec_turns_rowids(chunk_id, chunk_offset);
                CREATE TABLE vec_turns_vector_chunks00(vectors);
                CREATE TABLE dialogue_turns(turn_id, text, is_noise, char_len);
                INSERT INTO vec_turn_map VALUES
                    (1,'same','mangadex:work','vi','ta-ngươi','formal'),
                    (2,'other','other','vi','anh-em','casual_daily');
                INSERT INTO vec_turns_rowids VALUES (1,0), (1,1);
                INSERT INTO dialogue_turns VALUES
                    ('same','Không được lấy lời thoại cùng bộ.',0,34),
                    ('other','Hôm nay mình đi thật sớm nhé.',0,29);
            """)
            db.execute("INSERT INTO vec_turns_vector_chunks00 VALUES (?)", (direction.repeat(2, axis=0).tobytes(),))

        with patch.dict("os.environ", {"MANGAT_RAG_DB": str(path),
                                       "CLOUDFLARE_ACCOUNT_ID": "fixture",
                                       "CLOUDFLARE_API_TOKEN": "fixture"}), \
             patch.object(mangat_rag, "_embed", return_value=direction) as embed:
            records = mangat_rag.style_examples("work", ["This is a source bubble long enough to retrieve examples."])
        embed.assert_called_once()
        self.assertEqual([r["evidence_id"] for r in records], ["2"])

        translator = object.__new__(GeminiHighQualityTranslator)
        translator.logger = logging.getLogger(__name__)
        cfg = Config(translator={"mangat_scene_translation": True,
                                 "mangat_rag_work": "work",
                                 "mangat_context": [{"kind": "external_style_example", "value": "old seed"}]})
        ctx = Context(config=cfg, mangat_rag_examples=records)
        prompt = translator._build_user_prompt_for_texts(["One"], ctx)
        self.assertIn("Hôm nay mình đi thật sớm nhé.", prompt)
        self.assertNotIn("old seed", prompt)
        self.assertNotIn("Không được lấy lời thoại cùng bộ.", prompt)
        self.assertIn("UNDERSTAND THE SCENE", translator._get_system_instruction("ENG", "VIN", ctx=ctx))
        ctx.mangat_rag_examples = []
        self.assertIn("old seed", translator._build_user_prompt_for_texts(["One"], ctx))

    def test_reader_worker_attaches_style_examples_to_the_translation_request(self):
        import asyncio
        import logging
        from unittest.mock import AsyncMock, Mock

        from manga_translator import mangat_rag
        from manga_translator.config import Config
        from manga_translator.manga_translator import MangaTranslator
        from manga_translator.translators import gemini_hq
        from manga_translator.utils import Context

        worker = object.__new__(MangaTranslator)
        worker.context_size = 2
        worker.all_page_translations = []
        worker._cancel_check_callback = None
        worker._build_prev_context = Mock(return_value="")
        translator = object.__new__(gemini_hq.GeminiHighQualityTranslator)
        translator.logger = logging.getLogger(__name__)
        translator.parse_args = Mock()
        translator.set_prev_context = Mock()

        async def translate(_source, _target, texts, ctx):
            request = translator._build_user_prompt_for_texts(texts, ctx)
            self.assertIn("Ví dụ giọng thoại", request)
            self.assertIn("Vietnamese dialogue continuity", request)
            return ["Đã dịch"]

        translator._translate = AsyncMock(side_effect=translate)
        config = Config(translator={"translator": "gemini_hq", "target_lang": "VIN",
                                    "mangat_scene_translation": True, "mangat_page_continuity": True,
                                    "mangat_rag_work": "work"})
        hints = [{"kind": "external_style_example", "value": "Ví dụ giọng thoại"}]
        with (patch.object(mangat_rag, "style_examples", return_value=hints) as retrieve,
              patch.object(gemini_hq, "GeminiHighQualityTranslator", return_value=translator)):
            translated = asyncio.run(worker._batch_translate_texts(
                ["Source bubble"], config, Context(from_lang="ENG"),
            ))
        self.assertEqual(translated, ["Đã dịch"])
        retrieve.assert_called_once_with("work", ["Source bubble"])
