import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from desktop_qt_ui import mangat_continuation as continuation
from desktop_qt_ui import mangat_store as store


class ContinuationTest(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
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


if __name__ == "__main__":
    unittest.main()
