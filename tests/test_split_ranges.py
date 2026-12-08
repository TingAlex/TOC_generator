"""Sequential section ranges retain the TOC tree without duplicating chapters."""

import copy
import unittest

from tocgen import boundary, split


def entries(*rows: tuple[int, str, int]) -> list[dict]:
    return [dict(level=level, title=title, page=page) for level, title, page in rows]


class SplitRangesTests(unittest.TestCase):
    def test_mask_boundaries_shared_parent_and_three_same_page_sections(self):
        toc = entries((1, "Old", 1), (1, "Parent", 3), (2, "Nested", 3),
                      (3, "First", 3), (3, "Second", 3), (3, "Third", 3), (1, "Fresh", 6))
        original = copy.deepcopy(toc)
        found = boundary.compute_mask_boundaries(toc, 2, 10, {(3, "Parent")})
        self.assertEqual(found, [
            dict(page=3, title="Parent", section_title="First", heading_title="Parent",
                 level=3, pdf_page=5, prev_title="Old", same_page=False),
            dict(page=3, title="Second", section_title="Second", heading_title="Second",
                 level=3, pdf_page=5, prev_title="First", same_page=True),
            dict(page=3, title="Third", section_title="Third", heading_title="Third",
                 level=3, pdf_page=5, prev_title="Second", same_page=True),
        ])
        self.assertEqual(toc, original)
        self.assertEqual(split._section_ranges(toc, 2, 10, {(3, "Parent")}), [
            ("Old", 3, 5, 1), ("First", 5, 5, 3), ("Second", 5, 5, 3),
            ("Third", 5, 7, 3), ("Fresh", 8, 10, 1)])

    def test_mask_boundaries_preserve_exact_overlap_key_and_parent_heading(self):
        toc = entries((1, "Old", 1), (2, "Parent", 3), (3, "Child", 3))
        found = boundary.compute_mask_boundaries(toc, 0, 5, {(3, "Child"), (3, "Parent")})
        self.assertEqual(found[0]["title"], "Child")
        self.assertEqual(found[0]["heading_title"], "Parent")
        self.assertEqual(split._section_ranges(toc, 0, 5, {(3, "Child")})[0][2], 3)
        self.assertEqual(boundary.compute_mask_boundaries(toc, 0, 5, set()), [])
        kept = boundary.compute_mask_boundaries(toc, 0, 5, set(), skip_same_page_parent=False)
        self.assertEqual([(b["title"], b["prev_title"], b["same_page"]) for b in kept],
                         [("Child", "Parent", True)])

    def test_mask_boundaries_bounds_decreasing_pages_and_deduplication(self):
        toc = entries((2, "A", -2), (2, "B", -2), (2, "C", 1), (2, "D", 1),
                      (2, "D", 1), (2, "E", 0), (2, "F", 20))
        found = boundary.compute_mask_boundaries(toc, 0, 5, {(1, "C"), (20, "F")})
        self.assertEqual([(b["page"], b["title"], b["same_page"]) for b in found],
                         [(1, "C", False), (1, "D", True)])
        self.assertEqual(boundary.compute_mask_boundaries([], 0, 5, set()), [])
        self.assertEqual(boundary.compute_mask_boundaries(entries((1, "A", 1)), 0, 5, set()), [])

    def test_planned_slices_retain_full_section_bounds(self):
        planned = split._plan_files([("A", 3, 7, 1)], book="Book",
                                    filtered=entries((1, "A", 1)), offset=2, total_pages=7,
                                    max_pages_per_file=2, prefix_digits=3, prefix_sep="-")
        self.assertEqual([(f["start"], f["end"], f["section_start"], f["section_end"])
                          for f in planned], [(1, 2, 1, 2), (3, 4, 3, 7), (5, 6, 3, 7), (7, 7, 3, 7)])

    def test_parent_before_child_has_no_whole_chapter_duplication(self):
        toc = entries((1, "Ch1", 1), (2, "1.1", 3), (2, "1.2", 8), (1, "Ch2", 15))
        original = copy.deepcopy(toc)
        self.assertEqual(split._section_ranges(toc, 0, 20), [
            ("Ch1", 1, 2, 1), ("1.1", 3, 7, 2),
            ("1.2", 8, 14, 2), ("Ch2", 15, 20, 1),
        ])
        self.assertEqual(toc, original)

    def test_same_page_parent_shell_is_skipped_by_default(self):
        toc = entries((1, "Ch1", 1), (2, "1.1", 1), (3, "1.1.1", 1), (1, "Ch2", 8))
        expected = [("1.1.1", 1, 7, 3), ("Ch2", 8, 12, 1)]
        self.assertEqual(split._section_ranges(toc, 0, 12), expected)
        self.assertEqual(split._section_ranges(toc, 0, 12, skip_same_page_parent=True), expected)
        self.assertEqual(len(toc), 4)  # Full hierarchy is still available for bookmarks.

    def test_same_page_parent_shell_can_be_kept(self):
        toc = entries((1, "Ch1", 1), (2, "1.1", 1), (1, "Ch2", 8))
        self.assertEqual(split._section_ranges(toc, 0, 12, skip_same_page_parent=False), [
            ("Ch1", 1, 1, 1), ("1.1", 1, 7, 2), ("Ch2", 8, 12, 1),
        ])

    def test_same_level_same_page_entries_keep_one_page(self):
        toc = entries((2, "1.1", 5), (2, "1.2", 5), (2, "1.3", 8))
        for skip in (True, False):
            with self.subTest(skip_same_page_parent=skip):
                self.assertEqual(split._section_ranges(toc, 0, 10, skip_same_page_parent=skip), [
                    ("1.1", 5, 5, 2), ("1.2", 5, 7, 2), ("1.3", 8, 10, 2),
                ])

    def test_boundaries_match_transitions_and_shared_extends_only_previous_section(self):
        toc = entries((1, "Ch1", 1), (2, "1.1", 3), (3, "1.1.1", 3),
                      (2, "1.2", 8), (1, "Ch2", 15))
        for skip in (True, False):
            with self.subTest(skip_same_page_parent=skip):
                boundaries = boundary.compute_boundaries(toc, 2, 22, skip_same_page_parent=skip)
                self.assertEqual(boundaries, [
                    dict(page=3, title="1.1", level=2, pdf_page=5, prev_title="Ch1"),
                    dict(page=8, title="1.2", level=2, pdf_page=10, prev_title="1.1.1"),
                    dict(page=15, title="Ch2", level=1, pdf_page=17, prev_title="1.2"),
                ])
                fresh = split._section_ranges(toc, 2, 22, skip_same_page_parent=skip)
                shared = split._section_ranges(
                    toc, 2, 22, {(b["page"], b["title"]) for b in boundaries},
                    skip_same_page_parent=skip)
                previous_titles = {b["prev_title"] for b in boundaries}
                for before, after in zip(fresh, shared):
                    title, start, end, level = before
                    self.assertEqual(after, (title, start, end + (title in previous_titles), level))
                ends = {title: end for title, _, end, _ in fresh}
                for b in boundaries:
                    self.assertEqual(ends[b["prev_title"]], b["pdf_page"] - 1)

    def test_boundaries_ignore_same_or_decreasing_pages_dedupe_and_check_bounds(self):
        toc = entries((1, "a", -2), (2, "b", -1), (2, "c", 1), (2, "d", 1),
                      (2, "e", 3), (2, "f", 2), (2, "e", 3), (1, "g", 12))
        self.assertEqual(boundary.compute_boundaries(toc, 0, 10), [
            dict(page=1, title="c", level=2, pdf_page=1, prev_title="b"),
            dict(page=3, title="e", level=2, pdf_page=3, prev_title="d"),
        ])

    def test_empty_and_single_entry(self):
        self.assertEqual(split._section_ranges([], 2, 10), [])
        self.assertEqual(boundary.compute_boundaries([], 2, 10), [])
        toc = entries((1, "Ch1", 1))
        self.assertEqual(split._section_ranges(toc, 2, 10), [("Ch1", 3, 10, 1)])
        self.assertEqual(boundary.compute_boundaries(toc, 2, 10), [])

    def test_ranges_skip_out_of_bounds_and_cap_end(self):
        toc = entries((1, "Ch1", 1), (1, "Ch2", 9), (1, "Ch3", 20))
        self.assertEqual(split._section_ranges(toc, 2, 12), [
            ("Ch1", 3, 10, 1), ("Ch2", 11, 12, 1),
        ])


if __name__ == "__main__":
    unittest.main()
