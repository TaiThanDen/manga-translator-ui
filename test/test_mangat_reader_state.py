import importlib.util
from pathlib import Path
import unittest

MODULE = Path(__file__).resolve().parents[1] / "desktop_qt_ui" / "ui" / "mangat_reader_state.py"
spec = importlib.util.spec_from_file_location("mangat_reader_state", MODULE)
state = importlib.util.module_from_spec(spec)
spec.loader.exec_module(state)


def order(number):
    try:
        return float(number)
    except (TypeError, ValueError):
        return -1


def row(id, number, groups="g"):
    return {"id": id, "number": number, "groups_text": groups}


class PagingTests(unittest.TestCase):
    def test_clamp_index(self):
        self.assertEqual(state.clamp_index(5, 3), 2)
        self.assertEqual(state.clamp_index(-1, 3), 0)
        self.assertEqual(state.clamp_index(4, 0), 0)

    def test_page_step(self):
        self.assertEqual(state.page_step(0, 1, 3), ("page", 1))
        self.assertEqual(state.page_step(2, 1, 3), ("chapter", 1))
        self.assertEqual(state.page_step(0, -1, 3), ("chapter", -1))
        self.assertIsNone(state.page_step(0, 1, 0))

    def test_keyboard_step_flips_only_for_rtl_paged_modes(self):
        self.assertEqual(state.keyboard_step(1, "rtl", "single"), -1)
        self.assertEqual(state.keyboard_step(1, "rtl", "horizontal"), -1)
        self.assertEqual(state.keyboard_step(1, "rtl", "vertical"), 1)
        self.assertEqual(state.keyboard_step(1, "ltr", "single"), 1)


class ChapterTests(unittest.TestCase):
    def test_choices_prefer_current_edition_and_sort(self):
        current = row("b", "2", "mine")
        rows = [row("a", "2", "other"), current, row("c", "1"), row("d", "x")]
        options = state.chapter_choices(rows, current, order)
        self.assertEqual([r["id"] for r in options], ["c", "b"])

    def test_current_appended_when_number_invalid(self):
        current = row("z", "extra")
        options = state.chapter_choices([row("a", "1")], current, order)
        self.assertEqual([r["id"] for r in options], ["a", "z"])

    def test_move_plan(self):
        self.assertEqual(state.chapter_move_plan(0, 1, 3, False, False), ("select", 1))
        self.assertEqual(state.chapter_move_plan(2, 1, 3, False, False), ("fetch_catalog", 1))
        self.assertIsNone(state.chapter_move_plan(2, 1, 3, False, True))
        self.assertEqual(state.chapter_move_plan(0, -1, 3, True, False), ("edge", -1))


class PageStateTests(unittest.TestCase):
    pages = ["/s/0.png", "/s/1.png"]

    def test_source_when_no_language(self):
        result = state.page_state(0, self.pages, {}, "", exists=lambda p: True)
        self.assertEqual(result.kind, "source")

    def test_translated_and_fallback(self):
        versions = {0: "/t/0.png"}
        shown = state.page_state(0, self.pages, versions, "vi", exists=lambda p: True)
        self.assertEqual((shown.kind, shown.path), ("translated", "/t/0.png"))
        fallback = state.page_state(1, self.pages, versions, "vi", exists=lambda p: True)
        self.assertEqual((fallback.kind, fallback.path), ("fallback_source", "/s/1.png"))
        self.assertTrue(fallback.readable)

    def test_missing_file_is_flagged_not_raised(self):
        result = state.page_state(0, self.pages, {}, "", exists=lambda p: False)
        self.assertEqual(result.kind, "missing")
        self.assertFalse(result.readable)

    def test_display_and_compare_paths(self):
        versions = {1: "/t/1.png"}
        self.assertEqual(state.display_paths(self.pages, versions), ["/s/0.png", "/t/1.png"])
        self.assertEqual(state.compare_paths(self.pages, versions, 1), ("/s/1.png", "/t/1.png"))
        self.assertEqual(state.compare_paths(self.pages, versions, 0), ("/s/0.png", None))


class EditionTests(unittest.TestCase):
    def test_original_never_inferred_from_edition(self):
        info = state.edition_summary({"language": "vi"}, {"original_lang": None})
        self.assertFalse(info["original_known"])
        self.assertEqual(info["original_language"], "")
        self.assertFalse(info["edition_is_original"])

    def test_known_original(self):
        info = state.edition_summary({"language": "en"}, {"original_lang": "ja"})
        self.assertTrue(info["original_known"])
        self.assertFalse(info["edition_is_original"])
        same = state.edition_summary({"language": "ja"}, {"original_lang": "ja"})
        self.assertTrue(same["edition_is_original"])


class SpreadTests(unittest.TestCase):
    def test_single_pages(self):
        self.assertEqual(state.spread_groups(3, False), [(0,), (1,), (2,)])

    def test_pairs_and_odd_tail(self):
        self.assertEqual(state.spread_groups(5, True), [(0, 1), (2, 3), (4,)])

    def test_offset_keeps_cover_alone(self):
        self.assertEqual(state.spread_groups(5, True, True), [(0,), (1, 2), (3, 4)])

    def test_wide_page_stands_alone(self):
        self.assertEqual(state.spread_groups(5, True, False, {1}), [(0,), (1,), (2, 3), (4,)])

    def test_empty(self):
        self.assertEqual(state.spread_groups(0, True), [])
        self.assertIsNone(state.spread_step([], 0, 1))

    def test_index_and_step(self):
        groups = state.spread_groups(5, True)
        self.assertEqual(state.spread_index(groups, 3), 1)
        self.assertEqual(state.spread_step(groups, 1, 1), ("page", 2))
        self.assertEqual(state.spread_step(groups, 4, 1), ("chapter", 1))
        self.assertEqual(state.spread_step(groups, 0, -1), ("chapter", -1))
        self.assertEqual(state.spread_step(groups, 4, -1), ("page", 2))


class ResumeDebouncerTests(unittest.TestCase):
    def setUp(self):
        self.writes, self.scheduled = [], 0

        def schedule():
            self.scheduled += 1

        self.debouncer = state.ResumeDebouncer(lambda c, i: self.writes.append((c, i)), schedule)

    def test_scrolling_coalesces_into_one_write(self):
        for index in range(50):
            self.debouncer.note("c1", index)
        self.assertEqual(self.writes, [])
        self.debouncer.flush()
        self.assertEqual(self.writes, [("c1", 49)])
        self.debouncer.flush()
        self.assertEqual(len(self.writes), 1)

    def test_chapter_change_flushes_previous(self):
        self.debouncer.note("c1", 3)
        self.debouncer.note("c2", 0)
        self.assertEqual(self.writes, [("c1", 3)])
        self.assertEqual(self.debouncer.pending, ("c2", 0))


if __name__ == "__main__":
    unittest.main()
