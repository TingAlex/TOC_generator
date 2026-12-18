"""Synthetic layout, PDF and cache tests; never requires Paddle or real books."""

import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

import fitz

from tocgen import mask_auto as ma, paddle_worker, paths, split
from tocgen.cli import boundaries as cli


def box(label, x0, y0, x1, y1, **extra):
    return dict(label=label, score=0.99, bbox=[x0, y0, x1, y1], **extra)


def ink_box(page, b):
    r = page.rect
    x0, y0, x1, y1 = b["bbox"]
    page.draw_rect(fitz.Rect(x0 * r.width, y0 * r.height, x1 * r.width, y1 * r.height)
                   * page.derotation_matrix, color=None, fill=(0, 0, 0))


def portrait(doc, furniture=True):
    page = doc.new_page(width=300, height=500)
    boxes = [box("text", .1, .14, .9, .17), box("text", .1, .34, .9, .38),
             box("paragraph_title", .1, .52, .9, .55), box("text", .1, .74, .9, .78),
             box("header", .1, .04, .9, .065), box("number", .46, .94, .54, .96)]
    for b in boxes:
        ink_box(page, b)
    return page, boxes if furniture else [b for b in boxes if b["label"] not in ma.FURNITURE]


def spread(doc, start="right_half", headers=False):
    page = doc.new_page(width=800, height=500)
    boxes = []
    for x0, x1 in ((.04, .46), (.54, .96)):
        boxes += [box("text", x0, .12, x1, .15), box("text", x0, .76, x1, .80),
                  box("footer", x0, .94, x1, .96)]
        if headers:
            boxes.append(box("header", x0, .04, x1, .06))
    if start == "mid_left":
        boxes.append(box("paragraph_title", .04, .5, .46, .54, text="New section"))
    elif start == "mid_right":
        boxes.append(box("paragraph_title", .54, .5, .96, .54, text="New section"))
    else:
        # A top-of-half heading is not evidence for a mid-left start.
        boxes += [box("paragraph_title", .54, .08, .96, .10, text="New section"),
                  box("paragraph_title", .04, .08, .46, .10)]
    for b in boxes:
        ink_box(page, b)
    return page, boxes


def pixel(page, x, y):
    p = page.get_pixmap(alpha=False)
    return p.pixel(int(p.width * x), int(p.height * y))[:3]


def columns(doc, n=2, start_col=1, at_top=False, rules=True):
    page = doc.new_page(width=300, height=500)
    boxes = [box("header", .1, .04, .9, .065), box("footer", .1, .94, .9, .96)]
    for k in range(n):
        x0, x1 = k / n + .06, (k + 1) / n - .05
        for y in (.14, .34, .74):
            if k == start_col and at_top and y == .14:
                boxes.append(box("paragraph_title", x0, y, x1, y + .03, text="New section"))
            else:
                boxes.append(box("text", x0, y, x1, y + .03))
        if k == start_col and not at_top:
            boxes.append(box("paragraph_title", x0, .52, x1, .55, text="New section"))
    for b in boxes:
        ink_box(page, b)
    if rules:
        for k in range(1, n):
            ink_box(page, box("rule", k / n - .0005, .1, k / n + .0005, .9))
    return page, boxes


class GeometryTests(unittest.TestCase):
    def test_borderless_portrait_keeps_full_width(self):
        with fitz.open() as doc:
            page, boxes = portrait(doc)
            _, geo = ma.compute_mask(page, "New section", boxes)
            self.assertEqual((geo["body_left"], geo["body_right"]), (0, 1))

    def test_side_furniture_and_edge_tint_preserve_borders(self):
        for kind in ("aside_text", "number", "tint", "image"):
            with self.subTest(kind=kind), fitz.open() as doc:
                page, boxes = portrait(doc)
                _, clean = ma.compute_mask(page, "New section", boxes)
                for x0, x1 in ((.02, .045), (.955, .98)):
                    decoration = box(kind, x0, .02, x1, .98)
                    if kind == "tint":
                        page.draw_rect(fitz.Rect(x0 * 300, 10, x1 * 300, 490), color=None, fill=(.88, .9, .92))
                    else:
                        boxes.append(decoration)
                        ink_box(page, decoration)
                spec, geo = ma.compute_mask(page, "New section", boxes)
                self.assertAlmostEqual(geo["body_left"], .092, places=3)
                self.assertAlmostEqual(geo["body_right"], .908, places=3)
                self.assertEqual(geo["body_top"], clean["body_top"])
                self.assertEqual(geo["body_bottom"], clean["body_bottom"])
                self.assertNotIn("header_band_fallback", geo["reasons"])
                split._mask_boundary_page(page, spec, "pdf2_first")
                self.assertEqual(pixel(page, .5, .15), (255, 255, 255))
                for x in (.03, .97):
                    self.assertNotEqual(pixel(page, x, .15), (255, 255, 255))

    def test_body_x_bounds_empty_and_one_sided_margin_noise(self):
        with fitz.open() as doc:
            page = doc.new_page(width=300, height=500)
            self.assertEqual(ma._body_x_bounds(ma._Ink(page), [], .06, .94), (0, 1))
            boxes = [box("text", .1, .2, .9, .8), box("image", .97, .3, .98, .85)]
            ink_box(page, boxes[0])
            ink_box(page, boxes[1])
            left, right = ma._body_x_bounds(ma._Ink(page), boxes, .06, .94)
            self.assertEqual(left, 0)
            self.assertLess(right, .95)

    def test_two_and_three_column_flow_top_and_middle_starts(self):
        for n in (2, 3):
            for start_col in range(n):
                for at_top in (True, False):
                    with self.subTest(n=n, start_col=start_col, at_top=at_top), fitz.open() as doc:
                        page, boxes = columns(doc, n, start_col, at_top)
                        spec, geo = ma.compute_mask(page, "New section", boxes)
                        self.assertEqual(geo["mode"], "columns")
                        self.assertEqual(geo["col_mode"], "flow")
                        self.assertEqual(geo["start_col"], start_col)
                        self.assertEqual(geo["method"], "layout_text_title")
                        self.assertEqual(len(geo["splits"]), n - 1)
                        for j, s in enumerate(geo["splits"], 1):
                            self.assertAlmostEqual(s, j / n, delta=.003)
                            for rect in (*spec.pdf1_last, *spec.pdf2_first):
                                self.assertTrue(rect[2] <= s - .0019 or rect[0] >= s + .0019)
                        if at_top:
                            self.assertEqual(geo["cut"], geo["body_top"])
                            self.assertEqual(len(spec.pdf2_first), start_col)
                        else:
                            self.assertLess(.38, geo["cut"])
                            self.assertLess(geo["cut"], .52)
                            self.assertEqual(len(spec.pdf2_first), start_col + 1)
                        for side in ("pdf1_last", "pdf2_first"):
                            with fitz.open() as copy:
                                copy.insert_pdf(doc)
                                split._mask_boundary_page(copy[0], spec, side)
                                for j in range(1, n):
                                    self.assertNotEqual(pixel(copy[0], j / n, .45), (255, 255, 255))
                                for k in range(n):
                                    x = (k + .5) / n
                                    for y in (.15, .75):
                                        removed_from_last = k > start_col or (k == start_col and (at_top or y > geo["cut"]))
                                        self.assertEqual(pixel(copy[0], x, y) == (255, 255, 255),
                                                         removed_from_last if side == "pdf1_last" else not removed_from_last)

    def test_column_gutters_without_rules_and_spanning_text_rejection(self):
        with fitz.open() as doc:
            page, boxes = columns(doc, 3, 2, rules=False)
            _, geo = ma.compute_mask(page, "New section", boxes)
            self.assertEqual(geo["mode"], "columns")
            self.assertEqual(geo["start_col"], 2)
            for y in (.2, .3, .4, .6):
                b = box("text", .06, y, .95, y + .03)
                boxes.append(b)
                ink_box(page, b)
            self.assertEqual(ma._detect_columns(ma._Ink(page), boxes, 0, 1, .1, .9), [])

    def test_columns_preserve_outer_sidebars_and_inner_rules_together(self):
        with fitz.open() as doc:
            page, boxes = columns(doc, 3, 2, at_top=True)
            for x0, x1 in ((.01, .03), (.98, .99)):
                b = box("aside_text", x0, .02, x1, .98)
                boxes.append(b)
                ink_box(page, b)
            spec, geo = ma.compute_mask(page, "New section", boxes)
            self.assertEqual(geo["mode"], "columns")
            self.assertEqual(geo["start_col"], 2)
            self.assertGreater(geo["body_left"], 0)
            self.assertLess(geo["body_right"], 1)
            split._mask_boundary_page(page, spec, "pdf2_first")
            for x in (.02, .985, 1 / 3, 2 / 3):
                self.assertNotEqual(pixel(page, x, .45), (255, 255, 255))
            self.assertEqual(pixel(page, .2, .15), (255, 255, 255))
            self.assertNotEqual(pixel(page, .8, .15), (255, 255, 255))

    def test_parent_heading_is_matched_before_child_heading(self):
        for n in (1, 2):
            with self.subTest(columns=n), fitz.open() as doc:
                page, boxes = portrait(doc) if n == 1 else columns(doc, n)
                boxes[2 if n == 1 else -1]["text"] = "4.2.1 Child topic"
                parent = box("paragraph_title", .1, .42, .4 if n == 2 else .9, .45,
                             text="4.2 Parent heading")
                boxes.append(parent)
                ink_box(page, parent)
                _, geo = ma.compute_mask(page, "4.2.1 Child topic", boxes, heading_title="4.2 Parent heading")
                self.assertEqual(geo["method"], "layout_text_title")
                self.assertLess(geo["cut"], .42)
                if n == 2:
                    self.assertEqual(geo["start_col"], 0)

    def test_portrait_invalid_cut_is_repaired_and_flagged(self):
        cases = [(.09, .1, .94, "cut_near_body_top"),
                 (.008, .1, .94, "clamped_cut"),
                 (.001, .1, .94, "clamped_cut"),
                 (.94, .1, .94, "clamped_cut"),
                 (.99, .1, .94, "clamped_cut"),
                 (.006, .001, .009, "clamped_cut"),
                 (.10001, .100001, .10002, "clamped_cut")]
        for y, top, bottom, reason in cases:
            with self.subTest(y=y, top=top, bottom=bottom), fitz.open() as doc:
                page, boxes = portrait(doc)
                with patch.object(ma, "_body_band", return_value=(top, bottom, [])), \
                        patch.object(ma, "_match_title", return_value=boxes[2]), \
                        patch.object(ma, "find_cut_anchor", return_value={"cut": y}), \
                        patch.object(ma, "find_cut_pixel", return_value={"cut": .99999}):
                    _, geo = ma.compute_mask(page, "New section", boxes)
                self.assertTrue(geo["low_confidence"])
                self.assertIn(reason, geo["reasons"])
                self.assertTrue(0 <= geo["body_top"] < geo["cut"] < geo["body_bottom"] <= 1)
                if reason == "cut_near_body_top":
                    self.assertEqual(geo["body_top"], round(y - .004, 4))

    def test_shared_blank_band_repair_is_also_flagged(self):
        with fitz.open() as doc:
            page, boxes = portrait(doc)
            with patch.object(ma, "_body_band", return_value=(.12, .94, [])), \
                    patch.object(ma, "find_cut_anchor", return_value={"cut": .11, "band": (.10,.14)}):
                _, geo = ma.compute_mask(page, "New section", boxes)
            self.assertEqual(geo["body_top"], .106)
            self.assertIn("cut_near_body_top", geo["reasons"])
            self.assertTrue(geo["low_confidence"])

    def test_portrait_selective_geometry_and_furniture(self):
        with fitz.open() as doc:
            page, boxes = portrait(doc)
            spec, geo = ma.compute_mask(page, "New section", boxes)
            self.assertEqual(geo["mode"], "portrait")
            self.assertEqual(geo["method"], "layout_title")
            self.assertFalse(geo["low_confidence"])
            self.assertLess(.065, geo["body_top"])
            self.assertLess(geo["body_top"], .14)
            self.assertLess(.38, geo["cut"])
            self.assertLess(geo["cut"], .52)
            self.assertLess(.78, geo["body_bottom"])
            self.assertLess(geo["body_bottom"], .94)
            split._mask_boundary_page(page, spec, "pdf2_first")
            self.assertEqual(pixel(page, .5, .15), (255, 255, 255))
            self.assertNotEqual(pixel(page, .5, .05), (255, 255, 255))
            self.assertNotEqual(pixel(page, .5, .95), (255, 255, 255))
            self.assertNotEqual(pixel(page, .5, .75), (255, 255, 255))

    def test_structure_title_matching_has_priority(self):
        with fitz.open() as doc:
            page, boxes = portrait(doc)
            blocks = [box("paragraph_title", .1, .74, .9, .78, text="New section")]
            _, geo = ma.compute_mask(page, "New section", boxes, blocks)
            self.assertEqual(geo["method"], "structure_title")
            self.assertGreater(geo["cut"], .60)

    def test_embedded_text_title_matching_and_rotation(self):
        for rotation in (0, 180):
            with self.subTest(rotation=rotation), fitz.open() as doc:
                page = doc.new_page(width=300, height=500)
                page.insert_text((30, 250), "New section", fontsize=14)
                page.set_rotation(rotation)
                _, geo = ma.compute_mask(page, "New section", [])
                self.assertEqual(geo["method"], "embedded_title")
                self.assertLess(.35, geo["cut"])
                self.assertLess(geo["cut"], .60)

    def test_structure_running_title_does_not_hide_embedded_body_heading(self):
        with fitz.open() as doc:
            page, boxes = portrait(doc)
            page.insert_text((30, 240), "New section", fontsize=12)
            running = [box("paragraph_title", .1, .04, .9, .065, text="New section")]
            _, geo = ma.compute_mask(page, "New section", boxes, running)
            self.assertEqual(geo["method"], "embedded_title")

    def test_multiline_embedded_chinese_heading_anchors_above_first_line(self):
        with fitz.open() as doc:
            page, boxes = portrait(doc)
            page.insert_text((30, 235), "信息技术应用", fontsize=12, fontname="china-s")
            page.insert_text((30, 255), "探究指数函数的性质", fontsize=12, fontname="china-s")
            want = "信息技术应用 探究指数函数的性质"
            hit = ma._match_title(ma._text_titles(page), want)
            self.assertEqual(ma._norm(hit["text"]), ma._norm(want))
            self.assertLess(hit["bbox"][1], .47)
            _, geo = ma.compute_mask(page, want, boxes)
            self.assertEqual(geo["method"], "embedded_title")
            self.assertLess(.30, geo["cut"])
            self.assertLess(geo["cut"], hit["bbox"][1])

    def test_partial_title_match_prefers_longest_fragment_and_accepts_doc_title(self):
        blocks = [box("paragraph_title", .1, .2, .9, .23, text="信息技术应用"),
                  box("doc_title", .1, .3, .9, .33, text="探究指数函数的性质")]
        self.assertIs(ma._match_title(blocks, "信息技术应用 探究指数函数的性质"), blocks[1])
        self.assertIsNone(ma._match_title([box("paragraph_title", .1, .2, .9, .23, text="应用")],
                                         "信息技术应用 探究指数函数的性质"))

    def test_portrait_recognized_layout_title_precedes_positional_heuristic(self):
        with fitz.open() as doc:
            page, boxes = portrait(doc)
            boxes.append(box("doc_title", .1, .74, .9, .78, text="New section"))
            _, geo = ma.compute_mask(page, "New section", boxes)
            self.assertEqual(geo["method"], "layout_text_title")
            self.assertGreater(geo["cut"], .60)

    def test_portrait_embedded_title_precedes_recognized_layout_title(self):
        with fitz.open() as doc:
            page, boxes = portrait(doc)
            page.insert_text((30, 240), "New section", fontsize=12)
            boxes.append(box("doc_title", .1, .74, .9, .78, text="New section"))
            _, geo = ma.compute_mask(page, "New section", boxes)
            self.assertEqual(geo["method"], "embedded_title")
            self.assertLess(geo["cut"], .50)

    def test_portrait_missing_furniture_and_pixel_fallback_are_flagged(self):
        with fitz.open() as doc:
            page, boxes = portrait(doc, furniture=False)
            boxes = [b for b in boxes if b["label"] != "paragraph_title"]
            _, geo = ma.compute_mask(page, "Unknown", boxes)
            self.assertTrue(geo["low_confidence"])
            self.assertEqual(set(geo["reasons"]), {"no_header_box", "no_footer_box", "pixel_fallback"})
            self.assertLess(geo["body_top"], .14)
            self.assertLess(geo["body_bottom"], .94)

    def test_header_decoration_outside_box_is_preserved(self):
        with fitz.open() as doc:
            page, boxes = portrait(doc)
            ink_box(page, box("decoration", .04, .067, .96, .074))
            spec, geo = ma.compute_mask(page, "New section", boxes)
            self.assertGreater(geo["body_top"], .074)
            split._mask_boundary_page(page, spec, "pdf2_first")
            self.assertNotEqual(pixel(page, .5, .07), (255, 255, 255))

    def test_heading_immediately_after_header_keeps_strict_body_cut_order(self):
        with fitz.open() as doc:
            page = doc.new_page(width=300, height=500)
            boxes = [box("header", .1, .04, .9, .065),
                     box("paragraph_title", .1, .10, .9, .13),
                     box("text", .1, .74, .9, .78), box("footer", .1, .94, .9, .96)]
            for b in boxes:
                ink_box(page, b)
            _, geo = ma.compute_mask(page, "New section", boxes)
            self.assertLess(.065, geo["body_top"])
            self.assertLess(geo["body_top"], geo["cut"])
            self.assertLess(geo["cut"], .10)

    def test_spread_right_half_start_no_header_is_high_confidence(self):
        with fitz.open() as doc:
            page, boxes = spread(doc)
            spec, geo = ma.compute_mask(page, "New section", boxes)
            self.assertEqual(geo["method"], "right_half")
            self.assertFalse(geo["low_confidence"])
            self.assertAlmostEqual(geo["gutter"], .5, delta=.01)
            self.assertEqual(len(spec.pdf1_last), 1)
            self.assertEqual(len(spec.pdf2_first), 1)
            self.assertGreater(spec.pdf1_last[0][0], .49)
            self.assertLess(spec.pdf2_first[0][2], .51)
            self.assertLess(spec.pdf1_last[0][1], .08)
            split._mask_boundary_page(page, spec, "pdf1_last")
            self.assertEqual(pixel(page, .7, .085), (255, 255, 255))
            self.assertNotEqual(pixel(page, .2, .13), (255, 255, 255))
            self.assertNotEqual(pixel(page, .7, .95), (255, 255, 255))

    def test_spread_mid_left_start(self):
        with fitz.open() as doc:
            page, boxes = spread(doc, "mid_left", headers=True)
            spec, geo = ma.compute_mask(page, "New section", boxes)
            self.assertEqual(geo["method"], "mid_left")
            self.assertFalse(geo["low_confidence"])
            self.assertEqual(len(spec.pdf1_last), 2)
            self.assertEqual(len(spec.pdf2_first), 1)
            self.assertLess(.39, geo["cut"])
            self.assertLess(geo["cut"], .5)
            split._mask_boundary_page(page, spec, "pdf1_last")
            self.assertEqual(pixel(page, .2, .52), (255, 255, 255))
            self.assertEqual(pixel(page, .7, .13), (255, 255, 255))
            self.assertNotEqual(pixel(page, .2, .13), (255, 255, 255))
            self.assertNotEqual(pixel(page, .7, .95), (255, 255, 255))

    def test_spread_mid_right_start(self):
        with fitz.open() as doc:
            page, boxes = spread(doc, "mid_right")
            spec, geo = ma.compute_mask(page, "New section", boxes)
            self.assertEqual(geo["method"], "mid_right")
            self.assertFalse(geo["low_confidence"])
            self.assertEqual(len(spec.pdf1_last), 1)
            self.assertEqual(len(spec.pdf2_first), 2)
            split._mask_boundary_page(page, spec, "pdf2_first")
            self.assertEqual(pixel(page, .2, .13), (255, 255, 255))
            self.assertEqual(pixel(page, .7, .13), (255, 255, 255))
            self.assertNotEqual(pixel(page, .7, .52), (255, 255, 255))
            self.assertNotEqual(pixel(page, .7, .95), (255, 255, 255))

    def test_spread_missing_footer_is_flagged_for_both_halves(self):
        with fitz.open() as doc:
            page, boxes = spread(doc)
            _, geo = ma.compute_mask(page, "New", [b for b in boxes if b["label"] != "footer"])
            self.assertIn("left:no_footer_box", geo["reasons"])
            self.assertIn("right:no_footer_box", geo["reasons"])
            self.assertTrue(geo["low_confidence"])

    def test_headerless_spread_includes_unboxed_first_body_ink(self):
        with fitz.open() as doc:
            page, boxes = spread(doc)
            boxes = [b for b in boxes if b["label"] != "paragraph_title"]
            spec, geo = ma.compute_mask(page, "New", boxes)
            self.assertLess(geo["left_body"][0], .08)
            self.assertLess(geo["right_body"][0], .08)
            self.assertNotIn("left:no_header_box", geo["reasons"])
            self.assertNotIn("right:no_header_box", geo["reasons"])
            split._mask_boundary_page(page, spec, "pdf1_last")
            self.assertEqual(pixel(page, .7, .085), (255, 255, 255))

    def test_spread_matching_right_title_overrides_unrelated_mid_left_heading(self):
        for label in ("paragraph_title", "doc_title"):
            with self.subTest(label=label), fitz.open() as doc:
                page, boxes = spread(doc)
                boxes[-2].update(label=label, text="第一章 集合与常用逻辑用语")
                unrelated = box("paragraph_title", .04, .5, .46, .54, text="第三章 函数")
                boxes.append(unrelated)
                ink_box(page, unrelated)
                spec, geo = ma.compute_mask(page, "第一章 集合与常用逻辑用语", boxes)
                self.assertEqual(geo["method"], "right_half")
                self.assertFalse(geo["low_confidence"])
                split._mask_boundary_page(page, spec, "pdf1_last")
                self.assertNotEqual(pixel(page, .2, .52), (255, 255, 255))
                self.assertEqual(pixel(page, .7, .085), (255, 255, 255))

    def test_spread_matching_interior_right_title_overrides_unrelated_left_heading(self):
        with fitz.open() as doc:
            page, boxes = spread(doc)
            # Keep the unlabelled top title ink as old-section content.
            boxes[-2]["text"] = "一、课标要求与说明"
            for b in (box("paragraph_title", .04, .5, .46, .54, text="(2) 全称量词与存在量词"),
                      box("paragraph_title", .54, .266, .96, .30, text="二、课时安排建议")):
                boxes.append(b)
                ink_box(page, b)
            spec, geo = ma.compute_mask(page, "二、课时安排建议", boxes)
            self.assertEqual(geo["method"], "mid_right")
            self.assertFalse(geo["low_confidence"])
            self.assertLess(geo["cut"], .266)
            self.assertGreater(geo["cut"], .15)
            self.assertEqual(len(spec.pdf2_first), 2)

    def test_spread_matched_right_title_without_content_above_is_right_half(self):
        with fitz.open() as doc:
            page, boxes = spread(doc)
            title = box("doc_title", .54, .266, .96, .30, text="Target title")
            boxes.append(title)
            ink_box(page, title)
            boxes = [b for b in boxes if not (b["label"] == "text" and b["bbox"][0] > .5 and b["bbox"][1] < .266)]
            _, geo = ma.compute_mask(page, "Target title", boxes)
            self.assertEqual(geo["method"], "right_half")
            self.assertNotIn("title_not_matched", geo["reasons"])

    def test_spread_matched_right_title_uses_five_percent_content_threshold(self):
        with fitz.open() as doc:
            page, boxes = spread(doc)
            for b in (box("text", .54, .085, .96, .095),
                      box("doc_title", .54, .116, .96, .13, text="Target title")):
                boxes.append(b)
                ink_box(page, b)
            _, geo = ma.compute_mask(page, "Target title", boxes)
            gap = .116 - geo["right_body"][0]
            self.assertGreater(gap, .05)
            self.assertLess(gap, .08)
            self.assertEqual(geo["method"], "mid_right")
            self.assertLess(geo["cut"], .116)

    def test_spread_matched_left_top_title_has_no_degenerate_cut(self):
        with fitz.open() as doc:
            page, boxes = spread(doc)
            boxes[-1]["text"] = "Target title"
            spec, geo = ma.compute_mask(page, "Target title", boxes)
            self.assertEqual(geo["method"], "left_half")
            self.assertEqual(len(spec.pdf1_last), 2)
            self.assertEqual(spec.pdf2_first, ())
            self.assertNotIn("cut", geo)

    def test_unmatched_spread_title_flags_positional_fallback(self):
        with fitz.open() as doc:
            page, boxes = spread(doc, "mid_left")
            _, geo = ma.compute_mask(page, "Completely different heading", boxes)
            self.assertEqual(geo["method"], "mid_left")
            self.assertIn("title_not_matched", geo["reasons"])
            self.assertTrue(geo["low_confidence"])

    def test_spread_cut_scan_insets_exclude_textbook_side_frames(self):
        for mode, edge in (("mid_left", .035), ("mid_right", .965)):
            with self.subTest(mode=mode), fitz.open() as doc:
                page, boxes = spread(doc, mode)
                ink_box(page, box("frame", edge, .20, edge + .002, .84))
                ink_box(page, box("frame", .475 if mode == "mid_left" else .525,
                                  .20, .477 if mode == "mid_left" else .527, .84))
                _, geo = ma.compute_mask(page, "New section", boxes)
                self.assertEqual(geo["method"], mode)
                self.assertNotIn("pixel_fallback", geo["reasons"])
                self.assertGreater(geo["cut"], .39)
                self.assertLess(geo["cut"], .50)

    def test_cut_anchor_relaxes_thin_ink_once_and_stays_near_title(self):
        with fitz.open() as doc:
            page = doc.new_page(width=300, height=500)
            ink_box(page, box("frame", .20, .20, .207, .80))
            ink_box(page, box("paragraph_title", .1, .5, .9, .54))
            with patch.object(ma, "find_cut_pixel", wraps=ma.find_cut_pixel) as fallback:
                cut = ma.find_cut_anchor(page, .50)
            fallback.assert_not_called()
            self.assertEqual(cut["min_ink"], 8)
            self.assertGreaterEqual(cut["cut"], .44)
            self.assertLess(cut["cut"], .50)

    def test_cut_anchor_uses_pixel_fallback_only_after_both_thresholds_fail(self):
        with fitz.open() as doc:
            page = doc.new_page(width=300, height=500)
            ink_box(page, box("solid", .1, .2, .9, .8))
            with patch.object(ma, "find_cut_pixel", wraps=ma.find_cut_pixel) as fallback:
                cut = ma.find_cut_anchor(page, .50)
            fallback.assert_called_once()
            self.assertTrue(cut["fallback"])

    def test_scanner_edge_specks_do_not_set_headerless_body_top_to_zero(self):
        with fitz.open() as doc:
            page, boxes = spread(doc)
            _, clean = ma.compute_mask(page, "New section", boxes)
            ink_box(page, box("speck", .2, 0, .21, .002))
            ink_box(page, box("speck", .7, .006, .71, .008))
            _, speckled = ma.compute_mask(page, "New section", boxes)
            for half in ("left_body", "right_body"):
                self.assertGreater(speckled[half][0], .015)
                self.assertLess(speckled[half][0], .08)
            self.assertEqual(speckled["left_body"], clean["left_body"])
            self.assertNotIn("left:no_header_box", speckled["reasons"])
            self.assertNotIn("right:no_header_box", speckled["reasons"])


class AutoMaskTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name, value in (("BOOKS_TODO", self.root / "todo"), ("BOOKS_DONE", self.root / "done"),
                            ("BOOKS_WORK", self.root / "work")):
            p = patch.object(paths, name, value)
            p.start()
            self.addCleanup(p.stop)
        # 即使某个回归导致缓存意外未命中，也不能启动本机配置的 OCR 进程。
        worker = patch.object(paths, "paddle_python", return_value=None)
        worker.start()
        self.addCleanup(worker.stop)
        p = patch.object(paths, "ocr_root", return_value=None)
        p.start()
        self.addCleanup(p.stop)

    def make_book(self, book="Series/book", cache=True, landscape=None):
        paths.work_dir(book).mkdir(parents=True, exist_ok=True)
        paths.toc_parsed_path(book).write_text("1|Old|1\n2|New section|2\n3|Too deep|3\n", encoding="utf-8")
        paths.boundary_overlap_path(book).write_text("2|New section\n3|Too deep\n", encoding="utf-8")
        pdf = paths.BOOKS_TODO / f"{book}.pdf"
        pdf.parent.mkdir(parents=True, exist_ok=True)
        with fitz.open() as doc:
            doc.new_page(width=300, height=500)
            if landscape:
                _, boxes = spread(doc, landscape)
            else:
                _, boxes = portrait(doc)
            doc.new_page(width=300, height=500)
            doc.save(pdf)
        payload = {"pdf_page": 2, "width": 600, "height": 1000,
                   "model": "PP-DocLayout_plus-L", "boxes": boxes}
        if cache:
            ma._write_json(paths.boundaries_dir(book) / "layout" / "p0002.json", payload)
        return payload

    def test_same_page_boundaries_use_one_layout_and_distinct_title_anchors(self):
        book = "same-page"
        self.make_book(book)
        paths.toc_parsed_path(book).write_text("1|Old|1\n1|First|2\n1|Second|2\n1|Third|2\n", encoding="utf-8")
        paths.boundary_overlap_path(book).write_text("", encoding="utf-8")
        cache = paths.boundaries_dir(book) / "layout" / "p0002.json"
        payload = ma._read_json(cache)
        payload["boxes"] = [box("header", .1, .04, .9, .065), box("footer", .1, .94, .9, .96),
                            box("paragraph_title", .1, .25, .9, .28, text="Second"),
                            box("paragraph_title", .1, .65, .9, .68, text="Third")]
        ma._write_json(cache, payload)
        with patch.object(ma.subprocess, "run") as gpu:
            result = ma.auto_mask_book(book, level=1, offset=0, preview=False)
        gpu.assert_not_called()
        self.assertEqual(result["shared"], 2)
        self.assertEqual([i["title"] for i in result["items"]], ["Second", "Third"])
        self.assertTrue(all(i["same_page"] for i in result["items"]))
        masks = split.load_boundary_mask(book)
        self.assertEqual(set(masks), {(2, "Second"), (2, "Third")})
        self.assertLess(masks[2, "Second"].pdf1_last[0][1], masks[2, "Third"].pdf1_last[0][1])

    def test_skipped_parent_heading_is_passed_to_geometry(self):
        book = "parent"
        self.make_book(book)
        paths.toc_parsed_path(book).write_text("1|Old|1\n1|Parent|2\n2|Child|2\n", encoding="utf-8")
        paths.boundary_overlap_path(book).write_text("2|Parent\n", encoding="utf-8")
        cache = paths.boundaries_dir(book) / "layout" / "p0002.json"
        payload = ma._read_json(cache)
        payload["boxes"][2]["text"] = "Child"
        ma._write_json(cache, payload)
        with patch.object(ma, "compute_mask", wraps=ma.compute_mask) as compute:
            report = ma.auto_mask_book(book, offset=0, preview=False)
        self.assertEqual(compute.call_args.args[1], "Child")
        self.assertEqual(compute.call_args.kwargs["heading_title"], "Parent")
        self.assertEqual(report["items"][0]["section_title"], "Child")
        self.assertEqual(report["items"][0]["method"], "layout_text_title")
        self.assertEqual(set(split.load_boundary_mask(book)), {(2, "Parent")})

    def test_columns_and_inset_portraits_serialize_rects_and_preview(self):
        for mode in ("columns2", "columns3", "border"):
            with self.subTest(mode=mode):
                book = mode
                self.make_book(book)
                with fitz.open() as doc:
                    doc.new_page(width=300, height=500)
                    if mode.startswith("columns"):
                        _, boxes = columns(doc, int(mode[-1]), start_col=int(mode[-1]) - 1, at_top=True)
                    else:
                        page, boxes = portrait(doc)
                        boxes.append(box("aside_text", .02, .2, .05, .8))
                        ink_box(page, boxes[-1])
                    doc.new_page(width=300, height=500)
                    doc.save(paths.source_pdf(book))
                ma._write_json(paths.boundaries_dir(book) / "layout" / "p0002.json", {"boxes": boxes})
                report = ma.auto_mask_book(book, level=2, offset=0)
                self.assertIn("|rects|", paths.boundary_mask_path(book).read_text(encoding="utf-8"))
                item = report["items"][0]
                self.assertEqual(item["mode"], "columns" if mode.startswith("columns") else "portrait")
                spec = split.load_boundary_mask(book)[2, "New section"]
                self.assertEqual([list(r) for r in spec.pdf1_last], [list(r) for r in item["rects"]["pdf1_last"]])
                self.assertTrue(Path(report["previews"][0]).is_file())

    def test_preserve_reviewed_edited_skipped_while_refreshing_auto_report(self):
        book = "reviewed"
        self.make_book(book)
        titles = ["Reviewed", "Edited", "Skipped", "Unreviewed"]
        paths.toc_parsed_path(book).write_text("1|Old|1\n" + "".join(f"1|{t}|2\n" for t in titles), encoding="utf-8")
        paths.boundary_overlap_path(book).write_text("2|Reviewed\n", encoding="utf-8")
        reviewed = "2|Reviewed|0.2100|0.1000|0.9000"
        edited = "2|Edited|rects|0.1,0.6,0.9,0.9|0.1,0.1,0.9,0.6"
        skipped = "# skipped: 2|Skipped"
        original = f"{ma._MASK_HEADER}\n# Keep my custom note\n{reviewed}\n{edited}\n{skipped}\n2|Unreviewed|0.2\n"
        paths.boundary_mask_path(book).write_text(original, encoding="utf-8")
        ma._write_json(paths.boundaries_dir(book) / "review_state.json", {"items": [
            dict(page=2, title=t, **{flag: True})
            for t, flag in zip(titles, ("reviewed", "edited", "skipped"))]})
        result = ma.auto_mask_book(book, level=1, offset=0, preview=False)
        text = paths.boundary_mask_path(book).read_text(encoding="utf-8")
        for line in (reviewed, edited, skipped, "# Keep my custom note"):
            self.assertIn(line + "\n", text)
        masks = split.load_boundary_mask(book)
        self.assertEqual(masks[2, "Reviewed"], split.MaskSpec.band(.21, .1, .9))
        self.assertNotIn((2, "Skipped"), masks)
        self.assertNotEqual(masks[2, "Unreviewed"], split.MaskSpec.band(.2))
        saved = ma._read_json(paths.boundaries_dir(book) / "mask_report.json")
        self.assertEqual(len(saved["items"]), 4)
        for item in saved["items"]:
            self.assertEqual(item["cut"], result["items"][0]["cut"])
            self.assertGreater(item["cut"], .3)
        ma.auto_mask_book(book, level=1, offset=0, preview=False, preserve_reviewed=False)
        refreshed = split.load_boundary_mask(book)
        self.assertEqual(len(refreshed), 4)
        self.assertNotEqual(refreshed[2, "Reviewed"], masks[2, "Reviewed"])

    def test_atomic_mask_write_failure_keeps_previous_file(self):
        book = "atomic"
        self.make_book(book)
        path = paths.boundary_mask_path(book)
        original = "# Original\n2|New section|0.2\n"
        path.write_text(original, encoding="utf-8")
        before = set(path.parent.iterdir())
        with patch.object(ma.os, "replace", side_effect=OSError("replace failed")):
            with self.assertRaisesRegex(OSError, "replace failed"):
                ma.auto_mask_book(book, level=2, offset=0, preview=False)
        self.assertEqual(path.read_text(encoding="utf-8"), original)
        self.assertEqual(set(path.parent.iterdir()), before)

    def test_skipped_comment_without_review_state_survives_regeneration(self):
        book = "skipped"
        self.make_book(book)
        paths.boundary_mask_path(book).write_text("# My note\n# skipped: 2|New section\n", encoding="utf-8")
        result = ma.auto_mask_book(book, level=2, offset=0, preview=False)
        self.assertEqual(result["generated"], 1)
        self.assertEqual(split.load_boundary_mask(book), {})
        self.assertIn("# My note\n# skipped: 2|New section\n",
                      paths.boundary_mask_path(book).read_text(encoding="utf-8"))

    def test_cache_reuse_and_five_column_output_with_previews(self):
        book = "Series/book"
        self.make_book(book)
        with patch.object(ma.subprocess, "run") as gpu:
            result = ma.auto_mask_book(book, level=2, offset=0)
            again = ma.auto_mask_book(book, level=2, offset=0, preview=False)
        gpu.assert_not_called()
        self.assertEqual(result["shared"], 1)
        self.assertEqual(again["items"][0]["bbox_source"], "cache")
        self.assertEqual(result["low_confidence"], 0)
        self.assertEqual(len(result["previews"]), 1)
        pix = fitz.Pixmap(result["previews"][0])
        self.assertGreater(pix.width, 900)
        self.assertGreater(pix.height, 1300)
        line = paths.boundary_mask_path(book).read_text(encoding="utf-8").splitlines()[1]
        self.assertEqual(len(line.split("|")), 5)
        self.assertEqual(set(split.load_boundary_mask(book)), {(2, "New section")})
        saved = ma._read_json(paths.boundaries_dir(book) / "mask_report.json")
        self.assertEqual(saved["items"][0]["prev_title"], "Old")

    def test_multiple_books_skip_missing_source_but_single_book_raises(self):
        self.make_book("missing")
        paths.source_pdf("missing").unlink()
        self.make_book("valid")
        with contextlib.redirect_stdout(io.StringIO()) as output:
            reports = ma.auto_mask_books(["missing", "valid"], level=2, offset=0, preview=False)
        self.assertIn("警告：跳过 missing（", output.getvalue())
        self.assertEqual([r["book"] for r in reports], ["valid"])
        self.assertIn((2, "New section"), split.load_boundary_mask("valid"))
        with self.assertRaises(FileNotFoundError):
            ma.auto_mask_book("missing", level=2, offset=0, preview=False)

    def test_cli_all_skips_missing_even_when_only_one_book(self):
        self.make_book("missing")
        paths.source_pdf("missing").unlink()
        with patch.object(sys, "argv", ["toc-boundaries", "auto-mask", "--all"]), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            cli.main()
        self.assertIn("警告：跳过 missing（", output.getvalue())

    def test_batch_skips_source_disappearing_during_finish(self):
        self.make_book("a")
        self.make_book("b")
        original = ma._finish
        def finish(ctx, preview, **kwargs):
            if ctx["book"] == "a":
                raise FileNotFoundError("source disappeared")
            return original(ctx, preview, **kwargs)
        with patch.object(ma, "_finish", side_effect=finish), contextlib.redirect_stdout(io.StringIO()):
            reports = ma.auto_mask_books(["a", "b"], level=2, offset=0, preview=False)
        self.assertEqual([r["book"] for r in reports], ["b"])

    def test_spread_output_round_trips_for_all_start_modes(self):
        for mode in ("right_half", "mid_left", "mid_right"):
            with self.subTest(mode=mode):
                book = f"spreads/{mode}"
                self.make_book(book, landscape=mode)
                result = ma.auto_mask_book(book, level=2, offset=0, preview=True)
                self.assertEqual(result["items"][0]["method"], mode)
                self.assertEqual(len(split.load_boundary_mask(book)), 1)
                self.assertIn("|rects|", paths.boundary_mask_path(book).read_text(encoding="utf-8"))

    def test_empty_overlap_creates_no_mask_and_needs_no_pdf_or_gpu(self):
        book = "empty"
        paths.work_dir(book).mkdir(parents=True)
        paths.boundary_overlap_path(book).write_text("# no shared\n", encoding="utf-8")
        with patch.object(ma.subprocess, "run") as gpu:
            result = ma.auto_mask_book(book)
        gpu.assert_not_called()
        self.assertEqual(result["shared"], 0)
        self.assertFalse(paths.boundary_mask_path(book).exists())
        self.assertFalse(paths.boundaries_dir(book).exists())

    def test_registry_offset_filters_exact_shared_boundaries(self):
        book = "offset"
        self.make_book(book)
        paths.toc_parsed_path(book).write_text("1|Old|0\n2|New section|1\n", encoding="utf-8")
        paths.boundary_overlap_path(book).write_text("1|New section\n", encoding="utf-8")
        with patch.object(ma.registry, "load", return_value={"offset.pdf": {"offset": 1}}):
            report = ma.auto_mask_book(book, level=2, preview=False)
        self.assertEqual(report["items"][0]["pdf_page"], 2)
        self.assertEqual(report["items"][0]["page"], 1)

    def test_precomputed_layout_and_structure_are_normalized_and_cached(self):
        book = "Series/book"
        payload = self.make_book(book, cache=False)
        root = self.root / "ocr"
        run = root / "layout-run"
        ma._write_json(root / "layout-plus-batch-20261027" / "validation.json", {
            "jobs": [{"name": "ＢＯＯＫ.pdf", "id": "abc", "run": str(run)}]})
        ma._write_json(run / "predictions" / "p0002" / "raw-layout.json", {"res": {
            "boxes": [{"label": b["label"], "score": b["score"],
                       "coordinate": [v * scale for v, scale in zip(b["bbox"], (900, 1500, 900, 1500))]}
                      for b in payload["boxes"]]}})
        ma._write_json(root / "direct-ocr-20261024" / "runs" / "abc" / "predictions" /
                       "PP-StructureV3-formula-gpu_0" / "p0002" / "raw-struct.json", {"res": {
                           "width": 900, "height": 1500, "parsing_res_list": [{
                               "block_label": "paragraph_title", "block_content": "New section",
                               "block_bbox": [90, 780, 810, 825]}]}})
        with patch.object(paths, "ocr_root", return_value=root), patch.object(ma.subprocess, "run") as gpu:
            report = ma.auto_mask_book(book, level=2, offset=0, preview=False)
            reused = ma.auto_mask_book(book, level=2, offset=0, preview=False)
        gpu.assert_not_called()
        self.assertEqual(report["items"][0]["method"], "structure_title")
        self.assertEqual(report["items"][0]["bbox_source"], "precomputed")
        self.assertEqual(reused["items"][0]["method"], "structure_title")
        cached = ma._read_json(paths.boundaries_dir(book) / "layout" / "p0002.json")
        self.assertEqual(cached["boxes"], payload["boxes"])

    def test_uncached_books_use_one_worker_batch_and_force_refreshes(self):
        books = ["b1", "b2"]
        payloads = [self.make_book(b, cache=False) for b in books]
        def fake_worker(command, **kwargs):
            self.assertEqual(Path(command[1]).name, "paddle_worker.py")
            jobs = json.loads(Path(command[2]).read_text(encoding="utf-8"))
            self.assertEqual(len(jobs), 2)
            for job, payload in zip(jobs, payloads):
                ma._write_json(Path(job["out_json"]), payload)
        with patch.object(paths, "paddle_python", return_value="gpu-python"), \
                patch.object(ma.subprocess, "run", side_effect=fake_worker) as gpu:
            reports = ma.auto_mask_books(books, level=2, offset=0, preview=False)
            self.assertEqual(gpu.call_count, 1)
            ma.auto_mask_books(books, level=2, offset=0, preview=False)
            self.assertEqual(gpu.call_count, 1)
            ma.auto_mask_books(books, level=2, offset=0, preview=False, force=True)
            self.assertEqual(gpu.call_count, 2)
        self.assertTrue(all(r["items"][0]["bbox_source"] == "paddle_worker" for r in reports))

    def test_missing_worker_config_fails_before_mask_is_written(self):
        self.make_book("missing", cache=False)
        with patch.object(paths, "paddle_python", return_value=None):
            with self.assertRaisesRegex(ValueError, "paddle_python"):
                ma.auto_mask_book("missing", level=2, offset=0, preview=False)
        self.assertFalse(paths.boundary_mask_path("missing").exists())

    def test_cli_all_includes_same_page_only_book(self):
        book = "同页"
        self.make_book(book)
        paths.toc_parsed_path(book).write_text("1|Old|2\n1|New section|2\n", encoding="utf-8-sig")
        paths.boundary_overlap_path(book).unlink()
        with patch.object(sys, "argv", ["toc-boundaries", "auto-mask", "--all", "--offset", "0", "--no-preview"]), \
                patch.object(ma, "_worker_batch") as gpu, contextlib.redirect_stdout(io.StringIO()):
            cli.main()
        gpu.assert_not_called()
        self.assertEqual(set(split.load_boundary_mask(book)), {(2, 'New section')})

    def test_source_change_and_misplaced_layout_are_not_cache_hits(self):
        payload = self.make_book("缓存")
        path = paths.boundaries_dir("缓存") / "layout" / "p0002.json"
        for change in (dict(source_revision=['old', 1, 1]), dict(pdf_page=3)):
            ma._write_json(path, {**payload, **change})
            ctx = ma._prepare("缓存", 2, 0, False)
            self.assertEqual([j['page'] for j in ctx['jobs']], [2])

    def test_cli_all_filters_empty_books_and_preserves_render_grid_dispatch(self):
        self.make_book("cached")
        paths.boundary_overlap_path("cached").write_text("2|New section\n", encoding="utf-8")
        paths.work_dir("empty").mkdir()
        paths.toc_parsed_path("empty").write_text("1|Old|1\n", encoding="utf-8")
        with patch.object(sys, "argv", ["toc-boundaries", "auto-mask", "--all", "--level", "2", "--offset", "0", "--no-preview"]), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            cli.main()
        self.assertIn("shared=1", output.getvalue())
        self.assertNotIn("empty", output.getvalue())
        for command, target in (("render", "render_boundaries"), ("grid", "render_boundary_grid")):
            with patch.object(sys, "argv", ["toc-boundaries", command, "cached", "--offset", "0"]), \
                    patch.object(cli, target) as dispatch:
                cli.main()
            dispatch.assert_called_once()
            self.assertEqual(dispatch.call_args.kwargs["per_montage"], 6 if command == "render" else 4)

    def test_cli_requires_exactly_one_target(self):
        for args in ([], ["a", "--all"]):
            with self.subTest(args=args), patch.object(sys, "argv", ["toc-boundaries", "auto-mask", *args]), \
                    contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    cli.main()
                self.assertEqual(error.exception.code, 2)


class WorkerTests(unittest.TestCase):
    def test_batch_loads_model_once_renders_and_normalizes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf = root / "input.pdf"
            with fitz.open() as doc:
                doc.new_page(width=200, height=400)
                doc.new_page(width=200, height=400)
                doc.save(pdf)
            model = unittest.mock.Mock()
            model.predict.return_value = [{"boxes": [
                {"label": "bad", "score": .95, "coordinate": [40, 160]},
                {"label": "bad", "score": .95, "coordinate": [40, 160, float('nan'), 240]},
                {"label": "paragraph_title", "score": .95, "coordinate": [40, 160, 360, 240]}]}]
            ctor = unittest.mock.Mock(return_value=model)
            rec = unittest.mock.Mock()
            def recognize(crop_path):
                crop = fitz.Pixmap(crop_path)
                self.assertEqual((crop.width, crop.height), (328, 88))
                return [{"rec_text": "  New section  "}]
            rec.predict.side_effect = recognize
            rec_ctor = unittest.mock.Mock(return_value=rec)
            with patch.dict(sys.modules, {"paddleocr": types.SimpleNamespace(LayoutDetection=ctor, TextRecognition=rec_ctor)}):
                paddle_worker.run_jobs([{"pdf": str(pdf), "page": n, "out_json": str(root / f"{n}.json")}
                                        for n in (1, 2)])
            ctor.assert_called_once_with(model_name="PP-DocLayout_plus-L")
            rec_ctor.assert_called_once_with()
            self.assertEqual(model.predict.call_count, 2)
            self.assertEqual(rec.predict.call_count, 2)
            result = ma._read_json(root / "2.json")
            self.assertEqual(result["pdf_page"], 2)
            self.assertEqual((result["width"], result["height"]), (400, 800))
            self.assertEqual(result["boxes"][0]["bbox"], [.1, .2, .9, .3])
            self.assertEqual(result["boxes"][0]["text"], "New section")

    def test_title_crop_handles_edges_empty_results_and_recognition_errors(self):
        with tempfile.TemporaryDirectory() as tmp, fitz.open() as doc:
            page = doc.new_page(width=100, height=100)
            pix = page.get_pixmap(alpha=False)
            rec = unittest.mock.Mock()
            rec.predict.return_value = [{"rec_text": "Edge heading"}]
            out = Path(tmp) / "crop.png"
            self.assertEqual(paddle_worker._recognize_title(rec, pix, [0, 0, .2, .2], out), "Edge heading")
            self.assertEqual((fitz.Pixmap(out).width, fitz.Pixmap(out).height), (24, 24))
            self.assertEqual(paddle_worker._recognize_title(rec, pix, [2, 2, 3, 3], out), "")
            self.assertEqual(paddle_worker._recognize_title(rec, pix, [.2, .2, .2, .2], out), "")
            rec.predict.return_value = []
            self.assertEqual(paddle_worker._recognize_title(rec, pix, [.1, .1, .2, .2], out), "")
            rec.predict.side_effect = RuntimeError("invalid crop")
            self.assertEqual(paddle_worker._recognize_title(rec, pix, [.1, .1, .2, .2], out), "")

    def test_worker_recognizes_only_confident_titles_and_continues_after_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf = root / "input.pdf"
            with fitz.open() as doc:
                doc.new_page(width=200, height=400)
                doc.save(pdf)
            model = unittest.mock.Mock()
            model.predict.return_value = [{"boxes": [
                {"label": "paragraph_title", "score": .99, "coordinate": [40, 160, 360, 240]},
                {"label": "doc_title", "score": .25, "coordinate": [40, 260, 360, 340]},
                {"label": "doc_title", "score": .24, "coordinate": [40, 360, 360, 440]},
                {"label": "text", "score": .99, "coordinate": [40, 460, 360, 540]},
            ]}]
            rec = unittest.mock.Mock()
            rec.predict.side_effect = [RuntimeError("bad title crop"), [{"rec_text": "Target title"}]]
            module = types.SimpleNamespace(LayoutDetection=unittest.mock.Mock(return_value=model),
                                           TextRecognition=unittest.mock.Mock(return_value=rec))
            out = root / "layout.json"
            with patch.dict(sys.modules, {"paddleocr": module}):
                paddle_worker.run_jobs([{"pdf": str(pdf), "page": 1, "out_json": str(out)}])
            self.assertEqual(rec.predict.call_count, 2)
            boxes = ma._read_json(out)["boxes"]
            self.assertEqual([b.get("text") for b in boxes], ["", "Target title", "", None])


if __name__ == "__main__":
    unittest.main()
