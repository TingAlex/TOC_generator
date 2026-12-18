"""Split-plan backend and HTTP integration; all data is synthetic and temporary."""

import contextlib
from copy import deepcopy
import io
import json
from pathlib import Path
import random
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import fitz

from tocgen import boundary, mask_auto, mask_review, paths, split, split_plan, toc


def entries(*rows):
    return [dict(level=lv, title=title, page=page) for lv, title, page in rows]


class PlanModelTests(unittest.TestCase):
    def test_default_and_overrides_do_not_mutate_input(self):
        raw = entries((1, "章", 1), (2, "节", 1), (4, "深层", 1), (1, "下一章", 5))
        before = deepcopy(raw)
        plan = split_plan.build_default_plan(raw, base_level=3)
        self.assertEqual(raw, before)
        self.assertEqual([e["split"] for e in plan["items"]], [False, True, False, True])
        self.assertEqual([e["orig_level"] for e in plan["items"]], [1, 2, 4, 1])
        self.assertEqual([e["split"] for e in split_plan.build_default_plan(
            raw, skip_same_page_parent=False)["items"]], [True, True, False, True])
        plan["items"][0]["override"] = True
        plan["items"][1]["override"] = False
        plan["items"][2]["override"] = True
        before = deepcopy(plan["items"])
        result = split_plan.recompute_splits(plan["items"], 3)
        self.assertEqual([e["split"] for e in result], [True, False, True, True])
        self.assertEqual(plan["items"], before)
        self.assertTrue(all(a is not b for a, b in zip(result, before)))

    def test_next_candidate_can_itself_be_a_skipped_parent(self):
        raw = entries((1, "章", 2), (2, "节", 2), (3, "点", 2))
        self.assertEqual([e["split"] for e in split_plan.build_default_plan(raw)["items"]],
                         [False, False, True])
        plan = split_plan.build_default_plan(raw)
        plan["items"][1]["override"] = False
        self.assertEqual([e["split"] for e in split_plan.recompute_splits(plan["items"], 2)],
                         [True, False, False])

    def test_defaults_match_legacy_ranges_across_levels_and_skip_modes(self):
        rng = random.Random(145)
        raw, page = [], -1
        for i in range(100):
            page += rng.choice([0, 0, 1, 2])
            raw.append(dict(level=rng.randint(1, 6), title=f"Title {i}", page=page))
        for level in range(1, 7):
            for skip in (True, False):
                with self.subTest(level=level, skip=skip):
                    plan = split_plan.build_default_plan(raw, base_level=level,
                                                         skip_same_page_parent=skip)
                    selected = [e for e in plan["items"] if e["split"]]
                    legacy = [e for e in raw if e["level"] <= level]
                    self.assertEqual(split._section_ranges(selected, 2, 200, skip_same_page_parent=False),
                                     split._section_ranges(legacy, 2, 200, skip_same_page_parent=skip))

    def test_validate_normalizes_without_recomputing_explicit_splits(self):
        data = dict(base_level=3, book="ignored", items=[
            dict(level=1, title="  标题  ", page=-2, split=True, pdf_page=9)])
        before = deepcopy(data)
        result = split_plan.validate_plan(data)
        self.assertEqual(result, dict(version=1, base_level=3, items=[
            dict(level=1, orig_level=1, title="  标题  ", page=-2, split=True, override=None)]))
        self.assertEqual(data, before)

    def test_validation_rejects_bad_values_and_empty_splits(self):
        good = split_plan.build_default_plan(entries((1, "A", 1), (2, "B", 2)))
        bad = [None, [], {}, {**good, "items": []}, {**good, "items": {}},
               {**good, "items": [None]}]
        bad += [{**good, "base_level": v} for v in (True, False, 0, 7, 3.0, "3", None)]
        for key, values in {
            "level": [True, 0, 7, 1.0, "1", None],
            "orig_level": [False, 0, 7, 1.0, "1", None],
            "title": ["", " \t", 3, None], "page": [True, 2.0, "2", None],
            "split": [0, 1, "true", None], "override": [0, 1, "true", [], {}],
        }.items():
            for value in values:
                data = deepcopy(good)
                data["items"][0][key] = value
                bad.append(data)
        decreasing = deepcopy(good)
        decreasing["items"][1]["page"] = 0
        bad.append(decreasing)
        for data in bad:
            with self.subTest(data=data), self.assertRaises(ValueError):
                split_plan.validate_plan(data)
        for e in good["items"]:
            e["split"] = False
        with self.assertRaisesRegex(ValueError, "至少保留一条拆分条目"):
            split_plan.validate_plan(good)


class TemporaryBookFixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name, value in (("_DATA_DIR", self.root), ("BOOKS_TODO", self.root / "todo"),
                            ("BOOKS_DONE", self.root / "done"), ("BOOKS_WORK", self.root / "work")):
            p = patch.object(paths, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(split.registry, "load", return_value={})
        p.start()
        self.addCleanup(p.stop)
        self.book = "系列/规划测试"
        paths.work_dir(self.book).mkdir(parents=True)
        self.raw = entries((1, "Old", 1), (1, "Parent", 3), (2, "Child", 3),
                           (2, "Folded", 3), (2, "Later", 5), (1, "Last", 7), (4, "Deep", 7))
        toc.save(paths.toc_parsed_path(self.book), self.raw)
        pdf = paths.books_todo() / f"{self.book}.pdf"
        pdf.parent.mkdir(parents=True)
        with fitz.open() as doc:
            for i in range(9):
                page = doc.new_page(width=100, height=150)
                page.draw_rect(page.rect, color=None, fill=(0.1, 0.3, 0.9))
                page.insert_text((5, 20), f"Page {i + 1}")
            doc.save(pdf)
        paths.boundary_overlap_path(self.book).write_text("3|Parent\n5|Later\n7|Last\n", encoding="utf-8")
        self.toc_bytes = paths.toc_parsed_path(self.book).read_bytes()

    def tearDown(self):
        self.assertEqual(paths.toc_parsed_path(self.book).read_bytes(), self.toc_bytes)

    def plan(self):
        return split_plan.build_default_plan(self.raw)


class PlanStorageTests(TemporaryBookFixture):
    def test_roundtrip_load_reset_and_no_plan_legacy_filter(self):
        plan, saved = split_plan.load_plan(self.book, default_level=2, skip_same_page_parent=False)
        self.assertFalse(saved)
        self.assertFalse(paths.split_plan_path(self.book).exists())
        self.assertEqual(plan, split_plan.build_default_plan(self.raw, base_level=2, skip_same_page_parent=False))
        for level in (1, 2, 3, 6):
            found, from_plan = split_plan.effective_entries(self.book, level=level)
            self.assertFalse(from_plan)
            self.assertEqual(found, [e for e in self.raw if e["level"] <= level])
        self.assertEqual(split_plan.save_plan(self.book, plan), plan)
        self.assertEqual(split_plan.load_plan(self.book, default_level=6), (plan, True))
        split_plan.reset_plan(self.book)
        split_plan.reset_plan(self.book)
        self.assertFalse(paths.split_plan_path(self.book).exists())

    def test_atomic_write_failures_leave_existing_or_missing_plan_unchanged(self):
        for exists in (False, True):
            for failure in ("fsync", "replace", "readback", "mismatch"):
                with self.subTest(exists=exists, failure=failure):
                    split_plan.reset_plan(self.book)
                    if exists:
                        split_plan.save_plan(self.book, self.plan())
                    path = paths.split_plan_path(self.book)
                    before = path.read_bytes() if exists else None
                    changed = self.plan()
                    changed["base_level"] = 1
                    if failure in ("fsync", "replace"):
                        mocker = patch.object(split_plan.os, failure, side_effect=OSError("injected"))
                    elif failure == "readback":
                        mocker = patch.object(split_plan.json, "loads", side_effect=ValueError("injected"))
                    else:
                        mocker = patch.object(split_plan.json, "loads", return_value={})
                    with mocker, self.assertRaises((OSError, ValueError)):
                        split_plan.save_plan(self.book, changed)
                    self.assertEqual(path.read_bytes() if path.exists() else None, before)
                    self.assertEqual({p.name for p in path.parent.iterdir()},
                                     {"toc_parsed.txt", "boundary_overlap.txt"} | ({"toc_plan.json"} if exists else set()))

    def test_delimiters_versions_and_bom(self):
        for title in ('行|分隔', '换行\n标题', '换行\r标题', '空\x00字符'):
            plan = self.plan()
            plan['items'][0]['title'] = title
            with self.assertRaises(ValueError):
                split_plan.save_plan(self.book, plan)
        with self.assertRaises(ValueError):
            split_plan.save_plan(self.book, dict(self.plan(), version=2))
        paths.split_plan_path(self.book).write_text(json.dumps(self.plan()), encoding='utf-8-sig')
        self.assertEqual(split_plan.load_plan(self.book), (self.plan(), True))
        paths.boundary_overlap_path(self.book).write_text('3|Parent', encoding='utf-8-sig')
        paths.boundary_mask_path(self.book).write_text('3|Parent|0.5', encoding='utf-8-sig')
        self.assertIn((3, 'Parent'), split.load_boundary_overlap(self.book))
        self.assertIn((3, 'Parent'), split.load_boundary_mask(self.book))

    def test_invalid_saved_plan_is_not_silently_replaced_with_defaults(self):
        paths.split_plan_path(self.book).write_text('{"items": []}', encoding="utf-8")
        with self.assertRaises(ValueError):
            split_plan.load_plan(self.book)
        with self.assertRaises(ValueError):
            split_plan.effective_entries(self.book)

    def test_aliases_cover_parent_shells_folded_subitems_and_promotions(self):
        plan = self.plan()
        plan["items"][3]["split"] = False
        split_plan.save_plan(self.book, plan)
        found, from_plan = split_plan.effective_entries(self.book, level=1)
        self.assertTrue(from_plan)
        child = found[1]
        self.assertEqual(child["heading_title"], "Parent")
        self.assertEqual(child["alias_titles"], ["Parent", "Folded"])
        for title in ("Parent", "Child", "Folded"):
            with self.subTest(title=title):
                bs = boundary.compute_mask_boundaries(found, 1, 9, {(3, title)}, skip_same_page_parent=False)
                self.assertEqual((bs[0]["title"], bs[0]["heading_title"]), (title, "Parent"))
                self.assertEqual(split._section_ranges(found, 1, 9, {(3, title)},
                                                       skip_same_page_parent=False)[0][2], 4)
        # Promoting a lower-level item keeps the legacy parent key available.
        plan["items"][5]["split"] = False
        plan["items"][6].update(split=True, override=True)
        split_plan.save_plan(self.book, plan)
        found, _ = split_plan.effective_entries(self.book)
        bs = boundary.compute_mask_boundaries(found, 1, 9, {(7, "Last")}, skip_same_page_parent=False)
        self.assertEqual((bs[-1]["title"], bs[-1]["section_title"], bs[-1]["heading_title"]),
                         ("Last", "Deep", "Last"))

    def test_aliases_never_cross_pages_or_another_split_item(self):
        split_plan.save_plan(self.book, self.plan())
        found, _ = split_plan.effective_entries(self.book)
        self.assertEqual(found[1]["alias_titles"], ["Parent"])
        self.assertEqual(found[2]["alias_titles"], [])
        self.assertEqual(found[3]["alias_titles"], [])
        self.assertEqual(found[4]["alias_titles"], ["Deep"])

    def test_preceding_same_or_deeper_level_folded_subitems_stay_in_previous_section(self):
        items = [
            dict(level=1, orig_level=1, title="第5章", page=10, split=False, override=None),
            dict(level=2, orig_level=2, title="第一节", page=10, split=False, override=None),
            dict(level=3, orig_level=3, title="一、单比与交比", page=10, split=True, override=None),
            dict(level=3, orig_level=3, title="3. 交比的概念及性质", page=12, split=False, override=False),
            dict(level=4, orig_level=4, title="4. 交比的射影不变性", page=12, split=False, override=False),
            dict(level=3, orig_level=3, title="二、调和点列与极点极线", page=12, split=True, override=None),
        ]
        split_plan.save_plan(self.book, dict(base_level=3, items=items))
        found, _ = split_plan.effective_entries(self.book)
        self.assertEqual(found[0]["alias_titles"], ["第5章", "第一节"])
        self.assertEqual(found[0]["heading_title"], "第5章")
        # Preceding folded subitems on page 12 must not be pulled into section 二.
        self.assertEqual(found[1]["heading_title"], "二、调和点列与极点极线")
        self.assertEqual(found[1]["alias_titles"], [])

    def test_run_split_merges_subsections_and_preserves_frontmatter_and_bookmarks(self):
        plan = self.plan()
        for item in plan["items"]:
            item["split"] = item["title"] in {"Old", "Parent", "Last"}
        split_plan.save_plan(self.book, plan)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(split.run_split(self.book, level=1, offset=1), 4)
        self.assertIn("目录规划：已启用自定义 toc_plan.json（共 3 个拆分起点）", output.getvalue())
        files = sorted(paths.split_root(self.book).rglob("*.pdf"))
        self.assertEqual([p.name for p in files], ["000-系列_规划测试.pdf", "001-Old.pdf", "002-Parent.pdf", "003-Last.pdf"])
        for path, expected in zip(files, ((1, 1), (2, 4), (4, 8), (8, 9))):
            with fitz.open(path) as doc:
                self.assertEqual(len(doc), expected[1] - expected[0] + 1)
                self.assertIn(f"Page {expected[0]}", doc[0].get_text())
                self.assertIn(f"Page {expected[1]}", doc[-1].get_text())

    def test_run_split_legacy_alias_mask_is_applied_on_both_sides(self):
        plan = self.plan()
        plan["items"][3]["split"] = False
        split_plan.save_plan(self.book, plan)
        paths.boundary_overlap_path(self.book).write_text("3|Folded\n", encoding="utf-8")
        paths.boundary_mask_path(self.book).write_text("3|Folded|0.5\n", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            split.run_split(self.book, offset=1)
        files = {p.name: p for p in paths.split_root(self.book).rglob("*.pdf")}
        for filename, side, y in (("001-Old.pdf", -1, .75), ("002-Child.pdf", 0, .25)):
            with fitz.open(files[filename]) as doc:
                pix = doc[side].get_pixmap(alpha=False)
                self.assertEqual(pix.pixel(pix.width // 2, int(pix.height * y)), (255, 255, 255))
        with fitz.open(files["001-Old.pdf"]) as doc:
            self.assertEqual(len(doc), 3)

    def test_forced_same_page_parent_survives_split_and_mask_auto(self):
        plan = self.plan()
        plan["items"][1].update(split=True, override=True)
        split_plan.save_plan(self.book, plan)
        with contextlib.redirect_stdout(io.StringIO()):
            split.run_split(self.book, offset=1)
        self.assertTrue(any(p.name == "002-Parent.pdf" for p in paths.split_root(self.book).rglob("*.pdf")))
        with patch.object(mask_auto, "_precomputed", return_value=(None, [])):
            ctx = mask_auto._prepare(self.book, 1, 1, False)
        self.assertEqual([(b["section_title"], b["same_page"]) for b in ctx["items"]],
                         [("Parent", False), ("Child", True), ("Folded", True), ("Later", False), ("Last", False)])


class SplitPlanHTTPTests(TemporaryBookFixture):
    def setUp(self):
        super().setUp()
        self.app = mask_review.ReviewApp(offset=1)
        self.server = mask_review.create_server(port=0, app=self.app)
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .01})
        thread.start()
        def stop():
            self.server.shutdown()
            thread.join(timeout=5)
            self.server.server_close()
        self.addCleanup(stop)
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def request(self, endpoint, data=None, expected=200, headers=None):
        request = Request(self.base + endpoint,
                          data=json.dumps(data, ensure_ascii=False).encode("utf-8") if data is not None else None,
                          headers={"Content-Type": "application/json", **(headers or {})})
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as e:
            response = e
        with response:
            payload = json.loads(response.read())
            self.assertEqual(response.status, expected, payload)
            return payload

    def get(self, endpoint):
        return self.request(endpoint + "?" + urlencode({"book": self.book}))

    def test_http_get_save_reset_and_untouched_reviews_notes(self):
        payload = self.get("/api/split-plan")
        self.assertFalse(payload["has_saved_plan"])
        self.assertEqual((payload["offset"], payload["total_pages"], payload["base_level"]), (1, 9, 3))
        self.assertEqual(payload["items"][1]["pdf_page"], 4)
        self.assertEqual(payload["overlap_keys"], [[3, "Parent"], [5, "Later"], [7, "Last"]])
        before = self.get("/api/book")
        self.request("/api/save-page", dict(book=self.book, pdf_page=6, confirmed=True, note="保留备注"))
        reviewed = next(p for p in self.get("/api/book")["pages"] if p["pdf_page"] == 6)
        state_path = paths.boundaries_dir(self.book) / "review_pages.json"
        state_bytes = state_path.read_bytes()
        # Folding the last boundary leaves the other reviewed pages intact.
        for item in payload["items"]:
            if item["title"] == "Last":
                item["split"] = False
        result = self.request("/api/split-plan", payload)
        self.assertTrue(result["plan"]["has_saved_plan"])
        detail = self.get("/api/book")
        self.assertEqual(result["book_detail"], detail)
        self.assertEqual([p["pdf_page"] for p in detail["pages"]], [4, 6])
        self.assertEqual(next(p for p in detail["pages"] if p["pdf_page"] == 6), reviewed)
        self.assertEqual(state_path.read_bytes(), state_bytes)
        self.assertEqual(detail["page_toc"]["8"], ["Last", "Deep"])
        reset = self.request("/api/split-plan", dict(book=self.book, action="reset"))
        self.assertFalse(reset["plan"]["has_saved_plan"])
        self.assertEqual([p["pdf_page"] for p in reset["book_detail"]["pages"]],
                         [p["pdf_page"] for p in before["pages"]])
        self.assertEqual(next(p for p in reset["book_detail"]["pages"] if p["pdf_page"] == 6), reviewed)
        self.assertFalse(paths.split_plan_path(self.book).exists())

    def test_http_zero_pages_remains_listed_and_resettable(self):
        plan = dict(book=self.book, **self.plan())
        for item in plan["items"]:
            item["split"] = item["title"] == "Old"
        saved = self.request("/api/split-plan", plan)
        self.assertEqual(saved["book_detail"]["pages"], [])
        self.assertEqual(saved["book_summary"]["pages"], 0)
        self.assertIn(self.book, [b["book"] for b in self.request("/api/books")["books"]])
        self.assertTrue(self.get("/api/split-plan")["has_saved_plan"])
        self.assertTrue(self.request("/api/split-plan", dict(book=self.book, action="reset"))["book_detail"]["pages"])

    def test_http_merging_same_page_sections_keeps_original_review_for_reset(self):
        original = self.get("/api/book")
        geo = dict(frame_x=[0, 1], vlines=[], cols=[dict(top=.1, bottom=.9)],
                   hcuts=[dict(col=0, y=.3), dict(col=0, y=.7)], owners=[0, 1, 2], patches=[])
        self.request("/api/save-page", dict(book=self.book, pdf_page=4, geometry=geo,
                                             confirmed=True, note="同页备注"))
        original_page = self.get("/api/book")["pages"][0]
        self.assertEqual(original_page["geometry"]["owners"], [0, 1, 2])
        state_path = paths.boundaries_dir(self.book) / "review_pages.json"
        state_bytes = state_path.read_bytes()
        payload = self.get("/api/split-plan")
        for item in payload["items"]:
            if item["title"] in ("Child", "Folded"):
                item["split"] = False
            elif item["title"] == "Parent":
                item.update(split=True, override=True)
        saved = self.request("/api/split-plan", payload)
        changed = saved["book_detail"]["pages"][0]
        self.assertEqual(changed["sections"], ["Old", "Parent"])
        self.assertEqual(changed["note"], "同页备注")
        self.assertFalse(changed["confirmed"])
        self.assertEqual(state_path.read_bytes(), state_bytes)
        reset = self.request("/api/split-plan", dict(book=self.book, action="reset"))
        self.assertEqual(reset["book_detail"]["pages"][0], original_page)
        self.assertEqual(len(reset["book_detail"]["pages"]), len(original["pages"]))

    def test_http_invalid_requests_leave_plan_and_review_files_untouched(self):
        self.get("/api/book")
        valid = dict(book=self.book, **self.plan())
        self.request("/api/split-plan", valid)
        before = {p: p.read_bytes() for p in paths.work_dir(self.book).rglob("*") if p.is_file()}
        invalid = [[], {}, {**valid, "book": "../escape"}, {**valid, "base_level": True},
                   {**valid, "items": []}, {**valid, "items": [None]}]
        no_splits = deepcopy(valid)
        for item in no_splits["items"]:
            item["split"] = False
        invalid.append(no_splits)
        for data in invalid:
            with self.subTest(data=data):
                self.request("/api/split-plan", data, expected=400)
                self.assertEqual({p: p.read_bytes() for p in before}, before)
        self.request("/api/split-plan", expected=400)
        self.request("/api/split-plan?book=unknown", expected=400)

    def test_failed_rebuild_reverts_save_and_reset(self):
        data = dict(book=self.book, **self.plan())
        path = paths.split_plan_path(self.book)
        with patch.object(self.app, 'book', side_effect=ValueError('无法重建')):
            with self.assertRaises(ValueError):
                self.app.save_split_plan(data)
            self.assertFalse(path.exists())
            split_plan.save_plan(self.book, data)
            old = path.read_bytes()
            with self.assertRaises(ValueError):
                self.app.save_split_plan(dict(book=self.book, action='reset'))
            self.assertEqual(path.read_bytes(), old)

    def test_http_large_plan_above_old_limit_and_new_cap(self):
        data = dict(book=self.book, base_level=3, items=[
            dict(level=1, title=f"条目 {i}", page=1, split=i == 0, override=None)
            for i in range(1000)])
        self.assertGreater(len(json.dumps(data).encode()), 65536)
        saved = self.request("/api/split-plan", data)
        self.assertEqual(len(saved["plan"]["items"]), 1000)
        self.request("/api/split-plan", {}, expected=400, headers={"Content-Length": "524289"})

    def test_orig_page_validation_and_shifted_same_page_parent(self):
        raw = entries((3, "6.3 二项式", 1), (2, "第七章", 3), (3, "7.1 条件概率", 3))
        plan = split_plan.build_default_plan(raw, base_level=3)
        self.assertEqual([e["split"] for e in plan["items"]], [True, False, True])
        # Shift L2 chapter -1 to capture the chapter mind-map page at printed p2.
        plan["items"][1].update(page=2, orig_page=3)
        plan["items"] = split_plan.recompute_splits(plan["items"], 3)
        self.assertEqual([e["split"] for e in plan["items"]], [True, True, True])
        self.assertEqual(plan["items"][1]["orig_page"], 3)
        # Matching orig_page == page omits orig_page.
        plan["items"][0].update(orig_page=1)
        validated = split_plan.validate_plan(plan)
        self.assertNotIn("orig_page", validated["items"][0])
        self.assertEqual(validated["items"][1]["orig_page"], 3)
        for bad_val in (True, 2.5, "3"):
            bad = deepcopy(plan)
            bad["items"][1]["orig_page"] = bad_val
            with self.assertRaises(ValueError):
                split_plan.validate_plan(bad)
        saved = self.request("/api/split-plan", dict(book=self.book, **plan))
        self.assertEqual(saved["plan"]["items"][1]["orig_page"], 3)
        loaded, is_custom = split_plan.load_plan(self.book)
        self.assertTrue(is_custom)
        self.assertEqual(loaded["items"][1]["orig_page"], 3)
        eff, _ = split_plan.effective_entries(self.book)
        ranges = split._section_ranges(eff, 0, 10, skip_same_page_parent=False)
        self.assertEqual([(t, s, e) for t, s, e, _ in ranges],
                         [("6.3 二项式", 1, 1), ("第七章", 2, 2), ("7.1 条件概率", 3, 10)])

    def test_resplit_replaces_stale_files_and_mid_split_failure_keeps_existing_output(self):
        with contextlib.redirect_stdout(io.StringIO()):
            first = split.run_split(self.book, offset=1, max_pages=2)
        self.assertGreater(first, 2)
        root = paths.split_root(self.book)
        stale_extra_folder = root / "99"
        stale_extra_folder.mkdir(exist_ok=True)
        (stale_extra_folder / "999-stale.pdf").write_bytes(b"stale")
        plan = self.plan()
        for item in plan["items"]:
            item["split"] = item["title"] == "Old"
            item["override"] = item["title"] == "Old"
        split_plan.save_plan(self.book, plan)
        # Simulated write error mid-split leaves existing output untouched and cleans staging dirs.
        with patch.object(split.fitz.Document, "save", side_effect=RuntimeError("disk full")):
            with self.assertRaises(RuntimeError), contextlib.redirect_stdout(io.StringIO()):
                split.run_split(self.book, offset=1)
        self.assertTrue((stale_extra_folder / "999-stale.pdf").is_file())
        self.assertFalse(any(p.name.startswith(".") for p in root.parent.iterdir()))
        # Successful resplit replaces old output atomically with zero stale files/folders.
        with contextlib.redirect_stdout(io.StringIO()):
            second = split.run_split(self.book, offset=1, max_pages=100)
        self.assertEqual(second, 2)
        self.assertFalse(stale_extra_folder.exists())
        self.assertEqual(sorted(p.name for p in root.rglob("*.pdf")), ["000-系列_规划测试.pdf", "001-Old.pdf"])
        self.assertFalse(any(p.name.startswith(".") for p in root.parent.iterdir()))


if __name__ == "__main__":
    unittest.main()
