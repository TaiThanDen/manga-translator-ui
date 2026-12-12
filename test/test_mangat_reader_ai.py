import subprocess
import unittest
from unittest.mock import patch

import _bootstrap  # noqa: F401
import mangat_native
from desktop_qt_ui.mangat_reader_ai import classify


class ReaderSelectionTests(unittest.TestCase):
    def test_only_requested_roles_and_matching_observed_ids(self):
        request = {"roles": ["cover", "title", "chapters"], "candidates": [
            {"id": 0, "kind": "image", "label": "Poster"},
            {"id": 1, "kind": "title", "label": "Night Train"},
            {"id": 2, "kind": "link", "label": "Chapter 1"}]}
        answer = {"cover": False, "title": 0, "chapters": [1, 2, 2, 77, "https://other.test"],
                  "reader": 2}
        self.assertEqual(classify(request, answer), {"chapters": [2]})
        self.assertEqual(classify(request, {"cover": 0, "title": 1}),
                         {"cover": 0, "title": 1, "chapters": []})

    def test_step_accepts_only_an_observed_integer(self):
        request = {"roles": ["step"], "candidates": [{"id": 0, "kind": "open", "label": "Archive"}]}
        self.assertEqual(classify(request, {"step": 0}), {"step": 0})
        for invalid in (-1, 1, False, "0", {"url": "https://example.org"}):
            self.assertEqual(classify(request, {"step": invalid}), {})

    def test_native_reports_provider_limit_without_exposing_diagnostics(self):
        error = subprocess.CalledProcessError(29, ["reader-ai"])
        with patch("mangat_native.subprocess.run", side_effect=error):
            with self.assertRaisesRegex(ValueError, "HTTP 429"):
                mangat_native.reader_ai({"roles": ["step"], "candidates": [
                    {"id": 0, "kind": "open", "label": "Archive"}]})

    def test_native_rejects_unbounded_evidence_before_provider(self):
        with patch("mangat_native.subprocess.run") as run:
            with self.assertRaises(ValueError):
                mangat_native.reader_ai({"roles": ["title"], "candidates": [
                    {"id": 0, "kind": "title", "label": "a" * 181}]})
            run.assert_not_called()
