"""v1.5 边界白色遮盖回归测试。

全部在临时目录里造一本极小的合成书，不触碰任何真实书目的 books-done/_拆分 输出。
覆盖：
  · load_boundary_mask 的解析与非法行容错
  · _mask_boundary_page 在 0/90/180/270 度旋转页上的坐标正确性
  · run_split 时 shared 边界页在 PDF1 末页 / PDF2 首页被互补盖白
  · 没有 boundary_mask.txt 时行为与旧版一致（向后兼容）
"""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

import fitz  # pymupdf

from tocgen import paths, split

BG = (0.10, 0.30, 0.90)   # 合成书每页的纯色背景（深蓝）
WHITE = (255, 255, 255)


def _sample(page: fitz.Page, fx: float = 0.5, fy: float = 0.25) -> tuple[int, int, int]:
    """渲染整页（1x），取相对坐标处像素的 RGB。"""
    pix = page.get_pixmap(matrix=fitz.Matrix(1, 1), alpha=False)
    x = min(int(pix.width * fx), pix.width - 1)
    y = min(int(pix.height * fy), pix.height - 1)
    i = (y * pix.width + x) * pix.n
    return tuple(pix.samples[i:i + 3])


class BoundaryMaskTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.todo, self.done, self.work = (
            root / "books-todo", root / "books-done", root / "books-work")

        # 把 paths 的三个根指向临时目录；work_dir/split_root/source_pdf 都在调用时读常量
        old = (paths.BOOKS_TODO, paths.BOOKS_DONE, paths.BOOKS_WORK)
        self.addCleanup(lambda: setattr(paths, "BOOKS_TODO", old[0]))
        self.addCleanup(lambda: setattr(paths, "BOOKS_DONE", old[1]))
        self.addCleanup(lambda: setattr(paths, "BOOKS_WORK", old[2]))
        paths.BOOKS_TODO, paths.BOOKS_DONE, paths.BOOKS_WORK = self.todo, self.done, self.work

        self.book = "masktest/book"
        self.work_dir = self.work / self.book
        self.work_dir.mkdir(parents=True)
        (self.todo / self.book).parent.mkdir(parents=True, exist_ok=True)

        doc = fitz.open()
        for _ in range(6):
            p = doc.new_page(width=200, height=400)
            p.draw_rect(p.rect, color=None, fill=BG, overlay=True)
        doc.save(str(self.todo / f"{self.book}.pdf"))
        doc.close()

        # 目录：Ch1 从印刷页 1 起，Ch2 从印刷页 4 起；offset=0 → PDF 页同号
        (self.work_dir / "toc_parsed.txt").write_text(
            "1|Ch1|1\n1|Ch2|4\n", encoding="utf-8")
        # Ch2 首页被 Ch1 占顶 → shared，Ch1 延伸到 PDF 第 4 页（与 Ch2 重叠一页）
        (self.work_dir / "boundary_overlap.txt").write_text(
            "4|Ch2\n", encoding="utf-8")

    def output_files(self) -> dict[str, Path]:
        root = self.done / f"{self.book}_拆分"
        return {p.name: p for p in root.rglob("*.pdf")}

    def test_band_insets_validate_and_preserve_side_borders(self):
        spec = split.MaskSpec.band(.5, .1, .9, left=.12, right=.88)
        self.assertEqual(spec, split.MaskSpec(((.12, .5, .88, .9),), ((.12, .1, .88, .5),)))
        for left, right in ((-.1, 1), (0, 1.1), (.5, .5), (.6, .4), (float("nan"), 1)):
            with self.subTest(left=left, right=right), self.assertRaises(ValueError):
                split.MaskSpec.band(.5, left=left, right=right)
        with fitz.open() as doc:
            p = doc.new_page(width=200, height=400)
            p.draw_rect(p.rect, color=None, fill=BG)
            split._mask_boundary_page(p, spec, "pdf2_first")
            self.assertEqual(_sample(p, .5, .25), WHITE)
            self.assertNotEqual(_sample(p, .05, .25), WHITE)
            self.assertNotEqual(_sample(p, .95, .25), WHITE)

    def test_three_sections_share_one_page_with_independent_masks(self):
        for sliced in (None, 1):
            with self.subTest(max_pages_per_file=sliced):
                paths.toc_parsed_path(self.book).write_text("1|First|1\n1|Middle|1\n1|Last|1\n", encoding="utf-8")
                paths.boundary_overlap_path(self.book).write_text("", encoding="utf-8")
                paths.boundary_mask_path(self.book).write_text("1|Middle|0.3\n1|Last|0.7\n", encoding="utf-8")
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    split.run_split(self.book, offset=0, max_pages_per_file=sliced)
                self.assertNotIn("不是 shared 边界", output.getvalue())
                files = self.output_files()
                last = "003-Last.pdf" if sliced is None else "003-Last_1.pdf"
                for name, white in (("001-First.pdf", (False, True, True)),
                                    ("002-Middle.pdf", (True, False, True)),
                                    (last, (True, True, False))):
                    with fitz.open(files[name]) as doc:
                        self.assertEqual(tuple(_sample(doc[0], fy=y) == WHITE for y in (.15, .5, .85)), white)
                if sliced:
                    with fitz.open(files["003-Last_2.pdf"]) as doc:
                        self.assertNotEqual(_sample(doc[0], fy=.15), WHITE)

    def test_skipped_parent_mask_targets_first_child_and_previous_section(self):
        paths.toc_parsed_path(self.book).write_text("1|Ch1|1\n1|Parent|4\n2|Child|4\n", encoding="utf-8")
        paths.boundary_overlap_path(self.book).write_text("4|Parent\n", encoding="utf-8")
        paths.boundary_mask_path(self.book).write_text("4|Parent|0.5\n1|Invalid|0.2\n", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as output:
            split.run_split(self.book, offset=0)
        self.assertEqual(output.getvalue().count("不是 shared 边界"), 1)
        with fitz.open(self.output_files()["001-Ch1.pdf"]) as doc:
            self.assertEqual(len(doc), 4)
            self.assertEqual(_sample(doc[-1], fy=.75), WHITE)
        with fitz.open(self.output_files()["002-Child.pdf"]) as doc:
            self.assertEqual(_sample(doc[0], fy=.25), WHITE)

    def test_load_boundary_mask_parses_and_skips_bad_lines(self) -> None:
        (self.work_dir / "boundary_mask.txt").write_text(
            "# 注释行\n"
            "\n"
            "4|Ch2|0.62\n"
            "5|无 y 比例\n"
            "abc|Ch2|0.5\n"
            "6|Ch3|not-a-number\n"
            "7|Ch4|0\n"
            "8|Ch5|1\n"
            "9|Ch6|1.5\n",
            encoding="utf-8")
        self.assertEqual(split.load_boundary_mask(self.book), {(4, "Ch2"): split.MaskSpec.band(0.62)})

    def test_load_selective_rects_and_invalid_geometry(self):
        (self.work_dir / "boundary_mask.txt").write_text(
            "4|Ch2|0.5|0.10|0.90\n"
            "5|Spread|rects|0.504,0.1,0.995,0.9|0.005,0.1,0.496,0.9;0.504,0.1,0.995,0.4\n"
            "6|EmptySide|rects|-|0,0,0.5,1\n"
            "7|Bad|0.5|0.5|0.9\n8|Bad|0.5|0.2|0.4\n"
            "9|Bad|rects|0,0,1.1,1|-\n10|Bad|rects|0.5,0,0.1,1|-\n"
            "11|Bad|rects|0,0,1|-\n12|Bad|rects|nan,0,1,1|-\n"
            "13|Bad|0.5|0.1|1.1\n14|Bad|0.5|0.1|0.9|extra\n"
            "15|Bad|nan\n16|Bad|rects|0,0,1,inf|-\n", encoding="utf-8")
        masks = split.load_boundary_mask(self.book)
        self.assertEqual(set(masks), {(4, "Ch2"), (5, "Spread"), (6, "EmptySide")})
        self.assertEqual(masks[4, "Ch2"], split.MaskSpec.band(0.5, 0.1, 0.9))
        self.assertEqual(len(masks[5, "Spread"].pdf2_first), 2)
        self.assertEqual(masks[6, "EmptySide"].pdf1_last, ())

    def test_selective_furniture_and_interior_edges_survive_all_rotations(self):
        for rot in (0, 90, 180, 270):
            for side in ("pdf1_last", "pdf2_first"):
                with self.subTest(rotation=rot, side=side), fitz.open() as doc:
                    p = doc.new_page(width=400, height=600)
                    p.set_rotation(rot)
                    p.draw_rect(p.rect * p.derotation_matrix, color=None, fill=BG)
                    split._mask_boundary_page(p, split.MaskSpec.band(0.5, 0.1, 0.9), side)
                    for y in (0.05, 0.095, 0.905, 0.95):
                        self.assertNotEqual(_sample(p, fy=y), WHITE, "furniture/interior edge clipped")
                    self.assertEqual(_sample(p, fy=0.75 if side == "pdf1_last" else 0.25), WHITE)
                    self.assertNotEqual(_sample(p, fy=0.25 if side == "pdf1_last" else 0.75), WHITE)

    def test_spread_rects_preserve_gutter_and_furniture_all_rotations(self):
        spec = split.MaskSpec(((0.504, 0.4, 0.995, 0.9),),
                              ((0.005, 0.1, 0.496, 0.9), (0.504, 0.1, 0.995, 0.4)))
        for rot in (0, 90, 180, 270):
            for side in ("pdf1_last", "pdf2_first"):
                with self.subTest(rotation=rot, side=side), fitz.open() as doc:
                    p = doc.new_page(width=800, height=500)
                    p.set_rotation(rot)
                    p.draw_rect(p.rect * p.derotation_matrix, color=None, fill=BG)
                    split._mask_boundary_page(p, spec, side)
                    for x in (0.25, 0.75):
                        for y in (0.05, 0.095, 0.905, 0.95):
                            self.assertNotEqual(_sample(p, x, y), WHITE)
                    self.assertNotEqual(_sample(p, 0.5, 0.5), WHITE)
                    self.assertEqual(_sample(p, 0.75, 0.65) == WHITE, side == "pdf1_last")
                    self.assertEqual(_sample(p, 0.25, 0.5) == WHITE, side == "pdf2_first")
                    self.assertEqual(_sample(p, 0.75, 0.25) == WHITE, side == "pdf2_first")

    def test_empty_rect_side_does_not_change_page(self):
        with fitz.open() as doc:
            p = doc.new_page(width=200, height=400)
            p.draw_rect(p.rect, color=None, fill=BG)
            before = p.get_pixmap().samples
            split._mask_boundary_page(p, split.MaskSpec(), "pdf1_last")
            self.assertEqual(p.get_pixmap().samples, before)

    def test_load_boundary_mask_missing_file_is_empty(self) -> None:
        self.assertEqual(split.load_boundary_mask(self.book), {})

    def test_mask_rect_respects_page_rotation(self) -> None:
        # (side, 上半是否盖白, 下半是否盖白)
        cases = [("pdf1_last", False, True), ("pdf2_first", True, False)]
        for rot in (0, 90, 180, 270):
            for side, top_white, bottom_white in cases:
                with self.subTest(rot=rot, side=side):
                    doc = fitz.open()
                    p = doc.new_page(width=200, height=400)
                    p.set_rotation(rot)
                    # 背景也画在未旋转坐标系里，否则 270° 时底色会落到页外（测的不是遮盖）
                    p.draw_rect(p.rect * p.derotation_matrix,
                                color=None, fill=BG, overlay=True)
                    split._mask_boundary_page(p, 0.5, side)
                    top, bottom = _sample(p, fy=0.25), _sample(p, fy=0.75)
                    self.assertEqual(top == WHITE, top_white, f"top={top}")
                    self.assertEqual(bottom == WHITE, bottom_white, f"bottom={bottom}")
                    doc.close()

    def test_run_split_masks_both_sides_complementarily(self) -> None:
        (self.work_dir / "boundary_mask.txt").write_text(
            "4|Ch2|0.5\n", encoding="utf-8")
        n = split.run_split(self.book, level=1, max_pages=100,
                            max_pages_per_file=None, offset=0)
        self.assertEqual(n, 2)
        files = self.output_files()
        self.assertEqual(set(files), {"001-Ch1.pdf", "002-Ch2.pdf"})

        # PDF1 末页（= 边界页）：上半保留旧内容、下半（新章节）被盖白
        d1 = fitz.open(str(files["001-Ch1.pdf"]))
        self.assertEqual(len(d1), 4)
        self.assertNotEqual(_sample(d1[3], fy=0.25), WHITE)
        self.assertEqual(_sample(d1[3], fy=0.75), WHITE)
        # 非边界页不受影响
        self.assertNotEqual(_sample(d1[0], fy=0.75), WHITE)
        d1.close()

        # PDF2 首页（= 同一边界页）：上半（旧节残留）被盖白、下半保留新章节
        d2 = fitz.open(str(files["002-Ch2.pdf"]))
        self.assertEqual(len(d2), 3)
        self.assertEqual(_sample(d2[0], fy=0.25), WHITE)
        self.assertNotEqual(_sample(d2[0], fy=0.75), WHITE)
        d2.close()

    def test_run_split_without_mask_is_backward_compatible(self) -> None:
        n = split.run_split(self.book, level=1, max_pages=100,
                            max_pages_per_file=None, offset=0)
        self.assertEqual(n, 2)
        files = self.output_files()
        d1 = fitz.open(str(files["001-Ch1.pdf"]))
        d2 = fitz.open(str(files["002-Ch2.pdf"]))
        self.assertNotEqual(_sample(d1[3], fy=0.75), WHITE)
        self.assertNotEqual(_sample(d2[0], fy=0.25), WHITE)
        d1.close()
        d2.close()

    def test_one_page_last_section_keeps_its_new_body(self):
        (self.work_dir / "toc_parsed.txt").write_text("1|Ch1|1\n1|Ch2|6\n", encoding="utf-8")
        (self.work_dir / "boundary_overlap.txt").write_text("6|Ch2\n", encoding="utf-8")
        (self.work_dir / "boundary_mask.txt").write_text("6|Ch2|0.5|0.1|0.9\n", encoding="utf-8")
        split.run_split(self.book, offset=0)
        with fitz.open(self.output_files()["002-Ch2.pdf"]) as doc:
            self.assertEqual(len(doc), 1)
            self.assertEqual(_sample(doc[0], fy=0.25), WHITE)
            self.assertNotEqual(_sample(doc[0], fy=0.75), WHITE)

    def test_one_page_previous_section_keeps_its_old_body(self):
        (self.work_dir / "toc_parsed.txt").write_text("1|Ch1|1\n1|Ch2|2\n", encoding="utf-8")
        (self.work_dir / "boundary_overlap.txt").write_text("2|Ch2\n", encoding="utf-8")
        (self.work_dir / "boundary_mask.txt").write_text("2|Ch2|0.5|0.1|0.9\n", encoding="utf-8")
        split.run_split(self.book, offset=0, max_pages_per_file=1)
        with fitz.open(self.output_files()["001-Ch1_2.pdf"]) as doc:
            self.assertEqual(_sample(doc[0], fy=0.75), WHITE)
            self.assertNotEqual(_sample(doc[0], fy=0.25), WHITE)

    def test_run_split_custom_out_root_leaves_default_dir_untouched(self):
        custom_dir = Path(self.tmp.name) / "usb_drive" / "custom_split"
        n = split.run_split(self.book, level=1, offset=0, out_root=custom_dir)
        self.assertEqual(n, 2)
        self.assertFalse(paths.split_root(self.book).exists())
        files = {p.name for p in custom_dir.rglob("*.pdf")}
        self.assertEqual(files, {"001-Ch1.pdf", "002-Ch2.pdf"})


if __name__ == "__main__":
    unittest.main()
