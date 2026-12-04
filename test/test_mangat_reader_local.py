import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

from desktop_qt_ui import mangat_store
from desktop_qt_ui.ui import mangat_local_import as local


def png_bytes():
    import io
    from PIL import Image
    buffer = io.BytesIO()
    Image.new("RGB", (4, 6), "white").save(buffer, "PNG")
    return buffer.getvalue()


class LocalImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = self.base / "library"
        self.enterContext(patch.dict("os.environ", {"MANGAT_LIBRARY_SETTINGS_DIR": str(self.base / "settings")}))
        patcher = patch.object(mangat_store, "ROOT", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)

    def rows(self):
        with mangat_store.database() as db:
            work = db.execute("SELECT * FROM works").fetchall()
            chapter = db.execute("SELECT * FROM chapters").fetchall()
        return work, chapter

    def test_folder_uses_natural_order_and_ignores_other_files(self):
        folder = self.base / "Series"
        folder.mkdir()
        for name in ("10.png", "2.png", "1.png"):
            (folder / name).write_bytes(b"x")
        (folder / "notes.txt").write_text("hi")
        result = local.import_local(folder)
        self.assertEqual(result["pages"], 3)
        _, chapters = self.rows()
        pages = [Path(p).name for p in json.loads(chapters[0]["pages"])]
        self.assertEqual(pages, ["1.png", "2.png", "10.png"])

    def test_languages_are_not_guessed(self):
        image = self.base / "page.png"
        image.write_bytes(b"x")
        local.import_local(image)
        works, chapters = self.rows()
        self.assertIsNone(works[0]["original_lang"])
        self.assertEqual(chapters[0]["language"], "")

    def test_reimport_keeps_resume_and_single_row(self):
        image = self.base / "page.png"
        image.write_bytes(b"x")
        first = local.import_local(image)
        with mangat_store.database() as db:
            db.execute("UPDATE chapters SET resume=4 WHERE id=?", (first["chapter"],))
        second = local.import_local(image)
        self.assertEqual(first["chapter"], second["chapter"])
        works, chapters = self.rows()
        self.assertEqual((len(works), len(chapters)), (1, 1))
        self.assertEqual(chapters[0]["resume"], 4)

    def test_cbz_pages_extracted_in_order(self):
        archive = self.base / "book.cbz"
        with zipfile.ZipFile(archive, "w") as bundle:
            for name in ("p10.png", "p2.png", "p1.png"):
                bundle.writestr(name, png_bytes())
        result = local.import_local(archive, root=self.root)
        self.assertEqual(result["pages"], 3)
        _, chapters = self.rows()
        pages = json.loads(chapters[0]["pages"])
        # The extractor prefixes each page with its index (0000_p1.png), so compare the original names.
        self.assertEqual([Path(p).name.split("_", 1)[-1] for p in pages], ["p1.png", "p2.png", "p10.png"])
        self.assertEqual([Path(p).name[:4] for p in pages], ["0000", "0001", "0002"])
        self.assertTrue(all(Path(p).is_file() for p in pages))

    def test_errors_are_vietnamese_value_errors(self):
        with self.assertRaises(ValueError) as missing:
            local.import_local(self.base / "nope")
        self.assertIn("Không tìm thấy", str(missing.exception))
        text = self.base / "a.txt"
        text.write_text("x")
        with self.assertRaises(ValueError) as unsupported:
            local.import_local(text)
        self.assertIn("không được hỗ trợ", str(unsupported.exception))
        empty = self.base / "empty"
        empty.mkdir()
        with self.assertRaises(ValueError):
            local.import_local(empty)


if __name__ == "__main__":
    unittest.main()
