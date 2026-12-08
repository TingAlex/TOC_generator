"""HTTP integration tests use generated PDFs in an isolated temporary data root."""

import contextlib
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import fitz

from tocgen import mask_review as mr, paths, split
from tocgen.cli import boundaries as cli


class ReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name, value in (("_DATA_DIR", self.root), ("BOOKS_TODO", self.root / "todo"),
                            ("BOOKS_DONE", self.root / "done"), ("BOOKS_WORK", self.root / "work")):
            p = patch.object(paths, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(mr.registry, "load", return_value={"系列/测试.pdf": {"offset": 1}})
        p.start()
        self.addCleanup(p.stop)
        self.book = "系列/测试"
        self.make_book(self.book)
        self.app = mr.ReviewApp(cache_size=2)
        self.server = mr.create_server(port=0, app=self.app)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .01})
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def stop_server(self):
        self.server.shutdown()
        self.thread.join(timeout=5)
        self.server.server_close()

    def make_book(self, book, report=True, source=True):
        work = paths.work_dir(book)
        work.mkdir(parents=True, exist_ok=True)
        paths.toc_parsed_path(book).write_text("1|上一节|0\n2|纵向边界|1\n2|双页边界|2\n2|第三边界|3\n", encoding="utf-8")
        paths.boundary_overlap_path(book).write_text("1|纵向边界\n2|双页边界\n3|第三边界\n999|无效边界\n", encoding="utf-8")
        if source:
            pdf = paths.books_todo() / f"{book}.pdf"
            pdf.parent.mkdir(parents=True, exist_ok=True)
            with fitz.open() as doc:
                for width, height in [(300, 500), (300, 500), (800, 500), (300, 500)]:
                    page = doc.new_page(width=width, height=height)
                    for y in (.05, .2, .45, .65, .9):
                        page.draw_rect(fitz.Rect(width*.1, height*y, width*.9, height*(y+.02)),
                                       color=None, fill=(0, 0, 0))
                doc.save(pdf)
        portrait, _ = mr.geometry(dict(mode="portrait", cut=.5, body_top=.1, body_bottom=.9))
        spread, _ = mr.geometry(dict(mode="spread", gutter=.5, left_body=[.1,.9],
                                    right_body=[.12,.92], submode="mid_left", cut=.4))
        self.auto = [dict(page=1, title="纵向边界", **portrait, method="layout_title",
                          low_confidence=True, reasons=["cut_near_body_top"], bbox_source="cache"),
                     dict(page=2, title="双页边界", **spread, method="mid_left",
                          low_confidence=False, reasons=[], bbox_source="precomputed")]
        # Legacy third item intentionally has no report entry.
        paths.boundary_mask_path(book).write_text("# 用户自定义注释\n\n1|纵向边界|.5|.1|.9\n"
             "2|双页边界|rects|.005,.4,.496,.9;.504,.12,.995,.92|.005,.1,.496,.4\n"
             "3|第三边界|.6\n", encoding="utf-8")
        if report:
            path = paths.boundaries_dir(book) / "mask_report.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"items": self.auto}, ensure_ascii=False), encoding="utf-8")

    def request(self, path, data=None, expected=200):
        request = Request(self.base+path, data=json.dumps(data).encode() if data is not None else None,
                          headers={"Content-Type": "application/json"} if data is not None else {})
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as e:
            response = e
        with response:
            self.assertEqual(response.status, expected, response.read() if response.status != expected else "")
            body = response.read()
            return json.loads(body) if "application/json" in response.headers.get("Content-Type", "") else body

    def detail(self):
        return self.request("/api/book?"+urlencode({"book": self.book}))

    def save(self, item, **changes):
        return self.request("/api/save-item", {**item, "book": self.book, **changes})

    def test_books_and_book_merge_offset_report_masks_and_review_state(self):
        self.make_book("missing", source=False)
        self.make_book("no-report", report=False)
        result = self.request("/api/books")
        self.assertEqual(result["data_dir"], str(self.root))
        self.assertEqual({b["book"] for b in result["books"]}, {self.book, "no-report"})
        self.assertTrue(next(b for b in result["books"] if b["book"] == "no-report")["missing_report"])
        detail = self.detail()
        self.assertEqual(detail["summary"]["total"], 3)
        self.assertEqual(detail["summary"]["low_confidence"], 2)
        a, b, c = detail["items"]
        self.assertEqual((a["page"], a["pdf_page"], a["prev_title"]), (1,2,"上一节"))
        self.assertEqual((a["page_width"], a["page_height"]), (300,500))
        self.assertEqual((b["mode"], b["submode"]), ("spread","mid_left"))
        self.assertEqual(c["legacy_cut"], .6)
        self.assertEqual((c["body_top"], c["body_bottom"]), (0,1))
        self.assertIsNone(c["auto"])
        self.assertEqual(a["auto"]["cut"], .5)
        result = self.save(a, cut=.55555, reviewed=True)
        self.assertEqual(result["item"]["cut"], .5555)
        self.assertEqual(result["item"]["auto"]["cut"], .5)
        self.assertTrue(result["item"]["edited"])
        self.assertEqual(result["summary"]["reviewed"], 1)
        reloaded = mr.ReviewApp().book(self.book)["items"][0]
        self.assertTrue(reloaded["reviewed"])
        self.assertEqual(reloaded["cut"], .5555)

    def test_root_is_offline_html_and_page_image_is_cached_valid_png(self):
        html = self.request("/").decode("utf-8")
        self.assertIn("边界遮罩审核台", html)
        self.assertNotIn("cdn.", html)
        for fragment in ('id="note"', 'id="adjacentModal"', '<footer id="footer"',
                         'id="submodeSelect"', 'data-filter="noted"', 'id="layoutMode"',
                         'id="removeSplit"', 'id="adjRangeTabs"', 'id="undoRemove"',
                         'strip-spacer', 'root.scrollLeft = sel.offsetLeft'):
            self.assertIn(fragment, html)
        for stale in ('$("dataDir")', '$("bookTitle")', '$("metadata")', '$("modes")'):
            self.assertNotIn(stale, html)
        url = "/api/page-image?"+urlencode({"book":self.book,"page":2,"dpi":144})
        with urlopen(self.base+url) as response:
            self.assertEqual(response.headers["Content-Type"], "image/png")
            self.assertEqual(response.headers["Cache-Control"], "max-age=300")
            png = response.read()
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual((fitz.Pixmap(png).width,fitz.Pixmap(png).height),(600,1000))
        with patch.object(mr.fitz, "open", side_effect=AssertionError("cache miss")):
            self.assertEqual(self.request(url), png)
        for p in (1,3):
            self.request("/api/page-image?"+urlencode({"book":self.book,"page":p}))
        self.assertEqual(len(self.app.images), 2)

    def test_portrait_save_round_trips_preserves_comments_and_reset_snapshot(self):
        a = self.detail()["items"][0]
        updated = self.save(a, cut=.62, body_top=.07, body_bottom=.93)["item"]
        masks = split.load_boundary_mask(self.book)
        self.assertEqual(masks[(1,"纵向边界")], split.MaskSpec.band(.62,.07,.93))
        text = paths.boundary_mask_path(self.book).read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# 用户自定义注释\n\n"))
        self.assertIn("1|纵向边界|0.6200|0.0700|0.9300", text)
        self.assertEqual(updated["auto"]["cut"], .5)
        self.assertTrue(updated["edited"])
        reset = self.request("/api/reset-item", dict(book=self.book,page=1,title="纵向边界"))
        self.assertEqual(reset["item"]["cut"], .5)
        self.assertFalse(any(reset["item"][k] for k in ("edited","skipped","reviewed")))
        self.assertEqual(split.load_boundary_mask(self.book)[(1,"纵向边界")], split.MaskSpec.band(.5,.1,.9))

    def test_spread_all_submodes_exact_rects_round_trip_and_reset(self):
        for submode in ("right_half","mid_left","mid_right","left_half"):
            with self.subTest(submode=submode):
                b = self.detail()["items"][1]
                result = self.save(b, submode=submode, gutter=.55, left_body=[.08,.88],
                                   right_body=[.1,.9], cut=.42)["item"]
                left, right = (.005,.08,.546,.88), (.554,.1,.995,.9)
                expected = {"right_half": ((right,), (left,)),
                            "mid_left": (((.005,.42,.546,.88),right), ((.005,.08,.546,.42),)),
                            "mid_right": (((.554,.42,.995,.9),), (left,(.554,.1,.995,.42))),
                            "left_half": ((left,right), ())}[submode]
                self.assertEqual(split.load_boundary_mask(self.book)[(2,"双页边界")], split.MaskSpec(*expected))
                self.assertEqual(result["rects"]["pdf1_last"], [list(r) for r in expected[0]])
                self.assertIn("2|双页边界|rects|", paths.boundary_mask_path(self.book).read_text(encoding="utf-8"))
        reset = self.request("/api/reset-item", dict(book=self.book,page=2,title="双页边界"))
        self.assertEqual(reset["item"]["submode"], "mid_left")
        self.assertEqual(reset["item"]["gutter"], .5)
        self.assertFalse(reset["item"]["edited"])

    def test_skip_mark_book_and_unskip(self):
        a = self.detail()["items"][0]
        result = self.save(a, skipped=True, reviewed=False)
        self.assertEqual(result["summary"]["skipped"], 1)
        self.assertNotIn((1,"纵向边界"), split.load_boundary_mask(self.book))
        self.assertIn("# skipped: 1|纵向边界", paths.boundary_mask_path(self.book).read_text(encoding="utf-8"))
        self.assertTrue(self.detail()["items"][0]["skipped"])
        marked = self.request("/api/mark-book-reviewed", {"book":self.book})
        self.assertEqual(marked["summary"]["reviewed"], 3)
        self.assertTrue(all(i["reviewed"] for i in self.detail()["items"]))
        self.save(self.detail()["items"][0], skipped=False)
        self.assertIn((1,"纵向边界"), split.load_boundary_mask(self.book))
        self.assertNotIn("# skipped:", paths.boundary_mask_path(self.book).read_text(encoding="utf-8"))

    def test_invalid_geometry_and_keys_return_400_without_writes(self):
        a,b,_ = self.detail()["items"]
        old = paths.boundary_mask_path(self.book).read_bytes()
        cases = [dict(a, cut=.1), dict(a, body_top=-.01), dict(a, body_top=-.00001), dict(a, cut=.90001),
                 dict(a, cut=float("nan")), dict(a, cut=float("inf")),
                 dict(a, cut=.10001), dict(a,page=999), dict(a,page=1.0),
                 dict(a,title="不是边界"),dict(a,book="../escape"),dict(a,mode="other"),
                 dict(a,reviewed="false"), dict(b,gutter=.81),dict(b,gutter=.19999),dict(b,left_body=[.8,.2]),
                 dict(b,right_body=[-.1,.9]),dict(b,cut=.1),dict(b,submode="mid_right",cut=.92)]
        for case in cases:
            with self.subTest(case=case):
                self.request("/api/save-item", {"book":self.book,**case}, expected=400)
                self.assertEqual(paths.boundary_mask_path(self.book).read_bytes(),old)
        self.request("/api/reset-item",dict(book=self.book,page=3,title="第三边界"),expected=400)
        self.request("/api/page-image?"+urlencode({"book":self.book,"page":0}),expected=400)
        self.request("/api/page-image?"+urlencode({"book":self.book,"page":2,"dpi":999}),expected=400)
        self.request("/api/book?book=../escape",expected=400)
        self.request("/unknown",expected=404)

    def test_concurrent_item_saves_do_not_lose_other_items(self):
        a,b,_ = self.detail()["items"]
        def save_item(item):
            return self.save(item, reviewed=True)
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(save_item,[a,b]))
        self.assertEqual(self.detail()["summary"]["reviewed"], 2)

    def test_failed_round_trip_rolls_back_mask(self):
        old = paths.boundary_mask_path(self.book).read_bytes()
        a = self.detail()["items"][0]
        original = mr.split.load_boundary_mask
        calls = 0
        def bad_round_trip(book):
            nonlocal calls
            calls += 1
            return original(book) if calls == 1 else {}
        with patch.object(mr.split,"load_boundary_mask",side_effect=bad_round_trip):
            self.request("/api/save-item",dict(a,book=self.book,cut=.65),expected=400)
        self.assertEqual(paths.boundary_mask_path(self.book).read_bytes(),old)

    def test_skip_can_save_without_geometry_and_reset_restores_it(self):
        result = self.request("/api/save-item", dict(book=self.book,page=1,title="纵向边界",
                                                    skipped=True,reviewed=False))
        self.assertTrue(result["item"]["skipped"])
        self.assertNotIn((1,"纵向边界"), split.load_boundary_mask(self.book))
        reset = self.request("/api/reset-item", dict(book=self.book,page=1,title="纵向边界"))
        self.assertFalse(reset["item"]["skipped"])
        self.assertEqual(reset["item"]["cut"], .5)
        self.assertIn((1,"纵向边界"), split.load_boundary_mask(self.book))

    def test_cli_review_options_and_restrictions(self):
        for extra in ([self.book], ["--book",self.book]):
            with patch.object(sys,"argv",["toc-boundaries","review",*extra,"--host","127.0.0.1","--port","9001","--no-open"]), \
                    patch.object(mr,"serve") as serve:
                cli.main()
            self.assertEqual(serve.call_args.kwargs["book"], self.book)
            self.assertEqual(serve.call_args.kwargs["port"],9001)
            self.assertFalse(serve.call_args.kwargs["open_browser"])
        for command,extra in [("review",["--all"]),("review",["--force"]),
                              ("review",["--no-preview"]),("grid",["--port=8765"]),
                              ("auto-mask",["--no-open"]),("render",["--host","127.0.0.1"])]:
            with self.subTest(command=command,extra=extra), \
                    patch.object(sys,"argv",["toc-boundaries",command,self.book,*extra]), \
                    contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as raised:
                    cli.main()
                self.assertEqual(raised.exception.code, 2)

    def test_notes_persist_preserve_on_reset_and_aggregate_endpoint(self):
        detail = self.detail()
        self.assertEqual(detail["total_pages"], 4)
        self.assertEqual(detail["summary"]["noted"], 0)
        a = detail["items"][0]
        self.assertEqual(a["note"], "")
        self.assertFalse(a["has_note"])

        saved = self.save(a, note="  这里到底要不要拆分？  ")
        self.assertEqual(saved["item"]["note"], "这里到底要不要拆分？")
        self.assertTrue(saved["item"]["has_note"])
        self.assertEqual(saved["summary"]["noted"], 1)
        self.assertEqual(split.load_boundary_mask(self.book)[(1, "纵向边界")], split.MaskSpec.band(.5, .1, .9))

        saved_again = self.request("/api/save-item", {
            "book": self.book, "page": 1, "title": "纵向边界",
            "mode": "portrait", "cut": .58, "body_top": .1, "body_bottom": .9,
        })
        self.assertEqual(saved_again["item"]["note"], "这里到底要不要拆分？")
        self.assertTrue(saved_again["item"]["has_note"])

        reset = self.request("/api/reset-item", dict(book=self.book, page=1, title="纵向边界"))
        self.assertEqual(reset["item"]["cut"], .5)
        self.assertFalse(reset["item"]["reviewed"])
        self.assertFalse(reset["item"]["edited"])
        self.assertEqual(reset["item"]["note"], "这里到底要不要拆分？")
        self.assertTrue(reset["item"]["has_note"])

        second_book = "系列/第二本"
        self.make_book(second_book)
        b2 = self.request("/api/book?" + urlencode({"book": second_book}))["items"][0]
        self.request("/api/save-item", {**b2, "book": second_book, "note": "第二本备注"})

        notes = self.request("/api/notes")
        self.assertEqual(notes["data_dir"], str(self.root))
        self.assertEqual(notes["total"], 2)
        by_book = {n["book"]: n for n in notes["notes"]}
        self.assertEqual(set(by_book), {self.book, second_book})
        self.assertEqual(by_book[self.book]["note"], "这里到底要不要拆分？")
        self.assertEqual((by_book[self.book]["page"], by_book[self.book]["pdf_page"],
                          by_book[self.book]["title"], by_book[self.book]["prev_title"]),
                         (1, 2, "纵向边界", "上一节"))
        self.assertEqual(by_book[second_book]["note"], "第二本备注")

        cleared = self.save(reset["item"], note="   ")
        self.assertEqual(cleared["item"]["note"], "")
        self.assertFalse(cleared["item"]["has_note"])
        self.assertEqual(cleared["summary"]["noted"], 0)

    def test_invalid_note_type_returns_400(self):
        a = self.detail()["items"][0]
        old = paths.boundary_mask_path(self.book).read_bytes()
        self.request("/api/save-item", {**a, "book": self.book, "note": 123}, expected=400)
        self.assertEqual(paths.boundary_mask_path(self.book).read_bytes(), old)

    def test_portrait_side_bounds_and_old_report_defaults(self):
        report = paths.boundaries_dir(self.book) / "mask_report.json"
        payload = json.loads(report.read_text(encoding="utf-8"))
        for k in ("body_left", "body_right"):
            payload["items"][0].pop(k, None)
        report.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        a = self.detail()["items"][0]
        self.assertEqual((a["body_left"], a["body_right"]), (0, 1))
        self.assertFalse(a["edited"])
        self.assertEqual((a["auto"]["body_left"], a["auto"]["body_right"]), (0, 1))
        saved = self.save(a, body_left=.08, body_right=.92, cut=.62)["item"]
        expected = split.MaskSpec.band(.62, .1, .9, .08, .92)
        self.assertEqual(split.load_boundary_mask(self.book)[(1, a["title"])], expected)
        self.assertIn("1|纵向边界|rects|", paths.boundary_mask_path(self.book).read_text(encoding="utf-8"))
        self.assertEqual(saved["rects"], mr._from_spec(expected)["rects"])
        # Recover the inset guides even without a report or review state.
        (paths.boundaries_dir(self.book) / "review_state.json").unlink()
        report.unlink()
        restored = self.detail()["items"][0]
        self.assertEqual((restored["mode"], restored["body_left"], restored["body_right"]), ("portrait", .08, .92))
        self.save(restored, body_left=0., body_right=1.)
        self.assertIn("1|纵向边界|0.6200|0.1000|0.9000", paths.boundary_mask_path(self.book).read_text(encoding="utf-8"))
        edge = self.save(self.detail()["items"][0], body_left=.0001, body_right=.9999)["item"]
        self.assertEqual((edge["body_left"], edge["body_right"]), (0, 1))
        self.assertEqual(split.load_boundary_mask(self.book)[(1, a["title"])], split.MaskSpec.band(.62,.1,.9))

    def test_columns_exact_rectangles_round_trip_with_and_without_state(self):
        cases = [
            (dict(splits=[.5], col_mode="flow", start_col=0, cut=.4),
             (((.08,.4,.498,.9),(.502,.1,.92,.9)), ((.08,.1,.498,.4),))),
            (dict(splits=[.5], col_mode="flow", start_col=1, cut=.1),
             (((.502,.1,.92,.9),), ((.08,.1,.498,.9),))),
            (dict(splits=[.35,.65], col_mode="flow", start_col=1, cut=.4),
             (((.352,.4,.648,.9),(.652,.1,.92,.9)), ((.08,.1,.348,.9),(.352,.1,.648,.4)))),
            (dict(splits=[.35,.65], col_mode="flow", start_col=2, cut=.1),
             (((.652,.1,.92,.9),), ((.08,.1,.348,.9),(.352,.1,.648,.9)))),
            (dict(splits=[.5], col_mode="stepped", col_cuts=[.3,.7]),
             (((.08,.3,.498,.9),(.502,.7,.92,.9)), ((.08,.1,.498,.3),(.502,.1,.92,.7)))),
            (dict(splits=[.5], col_mode="stepped", col_cuts=[.1,.9]),
             (((.08,.1,.498,.9),), ((.502,.1,.92,.9),))),
            (dict(splits=[.5], col_mode="flow", start_col=1, cut=.9),
             ((), ((.08,.1,.498,.9),(.502,.1,.92,.9)))),
        ]
        for geo, rectangles in cases:
            with self.subTest(geo=geo):
                a = self.detail()["items"][0]
                saved = self.save(a, mode="columns", body_left=.08, body_right=.92,
                                  body_top=.1, body_bottom=.9, **geo)["item"]
                expected = split.MaskSpec(*rectangles)
                self.assertEqual(split.load_boundary_mask(self.book)[(1, a["title"])], expected)
                self.assertEqual(saved["mode"], "columns")
                self.assertEqual(self.detail()["items"][0]["rects"], saved["rects"])
                recovered = mr._from_spec(expected)
                self.assertEqual(recovered["mode"], "columns")
                self.assertEqual(mr.geometry(recovered)[1], expected)
                (paths.boundaries_dir(self.book) / "review_state.json").unlink()
                self.assertEqual(self.detail()["items"][0]["rects"], saved["rects"])

    def test_invalid_side_bounds_and_columns_do_not_write(self):
        a = self.detail()["items"][0]
        columns = dict(a, mode="columns", col_mode="flow", splits=[.5], start_col=0)
        cases = [dict(a, body_left=.95, body_right=.9), dict(a, body_left=True),
                 dict(a, body_right=float("nan")), dict(a, body_right=1.001),
                 dict(columns, splits=[]), dict(columns, splits=[.3,.5,.7]),
                 dict(columns, splits=".5"), dict(columns, splits=[.6,.4]),
                 dict(columns, splits=[.5,.55]), dict(columns, splits=[.04]),
                 dict(columns, splits=[True]), dict(columns, splits=[float("inf")]),
                 dict(columns, start_col=True), dict(columns, start_col=1.5),
                 dict(columns, start_col=2), dict(columns, cut=.91),
                 dict(columns, body_top=.9), dict(columns, col_mode="other"),
                 dict(columns, col_mode="stepped", col_cuts=[.4]),
                 dict(columns, col_mode="stepped", col_cuts=[.4,False]),
                 dict(columns, col_mode="stepped", col_cuts=[.4,.95])]
        mask = paths.boundary_mask_path(self.book).read_bytes()
        for case in cases:
            with self.subTest(case=case):
                self.request("/api/save-item", dict(case, book=self.book), expected=400)
                self.assertEqual(paths.boundary_mask_path(self.book).read_bytes(), mask)

    def test_columns_auto_report_and_nonstandard_rects_recovery(self):
        geo, spec = mr.geometry(dict(mode="columns", body_top=.1, body_bottom=.9,
                                   body_left=.08, body_right=.92, splits=[.5],
                                   start_col=1, cut=.1))
        report = paths.boundaries_dir(self.book) / "mask_report.json"
        report.write_text(json.dumps({"items": [dict(page=1, title="纵向边界", **geo)]}), encoding="utf-8")
        paths.boundary_mask_path(self.book).write_text(
            "1|纵向边界|rects|.502,.1,.92,.9|.08,.1,.498,.9\n", encoding="utf-8")
        a = self.detail()["items"][0]
        self.assertEqual((a["mode"], a["col_mode"], a["start_col"], a["cut"]), ("columns", "flow", 1, .1))
        self.assertFalse(a["edited"])
        self.assertEqual(mr.geometry(a)[1], spec)
        # A hand-written narrow mask must keep its rectangles rather than fail
        # the editor's minimum column-width validation during guide recovery.
        unusual = split.MaskSpec(((.1,.2,.15,.9),), ((.154,.1,.9,.8),))
        recovered = mr._from_spec(unusual)
        self.assertEqual(recovered["rects"], {"pdf1_last": [list(r) for r in unusual.pdf1_last],
                                             "pdf2_first": [list(r) for r in unusual.pdf2_first]})

    def make_same_page_book(self, book="same-page"):
        self.make_book(book, report=False)
        paths.toc_parsed_path(book).write_text(
            "1|父标题|1\n2|第一节|1\n2|第二节|1\n2|第三节|1\n2|新页节首|2\n4|深层不显示|2\n2|越界节首|99\n", encoding="utf-8")
        paths.boundary_overlap_path(book).unlink()
        paths.boundary_mask_path(book).unlink()
        return book

    def test_same_page_only_book_page_toc_notes_and_remove_rejection(self):
        book = self.make_same_page_book()
        self.make_book("no-boundaries")
        paths.boundary_overlap_path("no-boundaries").unlink()
        books = self.request("/api/books")["books"]
        self.assertIn(book, [b["book"] for b in books])
        self.assertNotIn("no-boundaries", [b["book"] for b in books])
        detail = self.request("/api/book?" + urlencode({"book": book}))
        self.assertEqual([i["title"] for i in detail["items"]], ["第二节", "第三节"])
        self.assertTrue(all(i["same_page"] for i in detail["items"]))
        self.assertEqual(detail["page_toc"], {"1": ["父标题", "第一节", "第二节", "第三节"], "2": ["新页节首"]})
        self.assertEqual(self.detail()["page_toc"], {"1": ["上一节"], "2": ["纵向边界"], "3": ["双页边界"], "4": ["第三边界"]})
        target = detail["items"][0]
        self.request("/api/save-item", dict(target, book=book, note="同页备注"))
        notes = self.request("/api/notes")["notes"]
        self.assertEqual(next(n["note"] for n in notes if n["book"] == book), "同页备注")
        old = paths.boundary_mask_path(book).read_bytes()
        error = self.request("/api/remove-boundary", dict(book=book, page=1, title=target["title"]), expected=400)
        self.assertIn("同页多节", error["error"])
        self.assertEqual(paths.boundary_mask_path(book).read_bytes(), old)
        self.assertFalse(paths.boundary_overlap_path(book).exists())

    def test_remove_restore_preserves_comments_geometry_and_review_state(self):
        a = self.save(self.detail()["items"][0], body_left=.08, body_right=.92,
                      cut=.63, note="保留备注", reviewed=True)["item"]
        path = paths.boundary_overlap_path(self.book)
        original = "# 前置注释\r\n\r\n1|纵向边界\r\n# 中间注释\r\n2|双页边界\r\n1|纵向边界\r\n3|第三边界\r\n999|无效边界\r\n"
        path.write_bytes(original.encode("utf-8"))
        key = dict(book=self.book, page=a["page"], title=a["title"])
        result = self.request("/api/remove-boundary", key)
        self.assertEqual(result["removed"], {"page":1, "title":a["title"]})
        self.assertTrue(result["can_restore"])
        self.assertIsNone(result["item"])
        self.assertEqual(result["summary"]["total"], 2)
        self.assertEqual(path.read_bytes().decode("utf-8"), original.replace("1|纵向边界\r\n", ""))
        self.assertNotIn((1,a["title"]), split.load_boundary_mask(self.book))
        state_path = paths.boundaries_dir(self.book) / "review_state.json"
        snapshot = json.loads(state_path.read_text(encoding="utf-8"))["removed"]["1|纵向边界"]
        self.assertEqual(snapshot["geometry"]["rects"], a["rects"])
        # Subsequent save/reset/mark operations must not erase undo history.
        self.save(result["items"][0], note="其他条目")
        self.request("/api/reset-item", dict(book=self.book, page=2, title="双页边界"))
        self.request("/api/mark-book-reviewed", dict(book=self.book))
        self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["removed"]["1|纵向边界"], snapshot)
        restored = self.request("/api/restore-boundary", key)
        self.assertEqual(restored["summary"]["total"], 3)
        for field in ("note", "reviewed", "edited", "skipped", "rects"):
            self.assertEqual(restored["item"][field], a[field])
        self.assertIn((1,a["title"]), split.load_boundary_overlap(self.book))
        self.assertEqual(split.load_boundary_mask(self.book)[(1,a["title"])], split.MaskSpec.band(.63,.1,.9,.08,.92))
        self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["removed"], {})
        self.assertTrue(path.read_bytes().startswith("# 前置注释\r\n\r\n# 中间注释\r\n".encode("utf-8")))
        self.assertEqual([int(s.split("|")[0]) for s in path.read_text(encoding="utf-8").splitlines() if s and not s.startswith("#")], [1,2,3,999])

    def test_remove_final_boundary_empty_mask_and_restore_skipped_snapshot(self):
        paths.toc_parsed_path(self.book).write_text("1|上一节|0\n2|纵向边界|1\n", encoding="utf-8")
        paths.boundary_overlap_path(self.book).write_text("# 保留\n1|纵向边界\n", encoding="utf-8")
        a = self.save(self.detail()["items"][0], cut=.6, note="最后一条", reviewed=True)["item"]
        a = self.save(a, skipped=True)["item"]
        key = dict(book=self.book, page=1, title=a["title"])
        removed = self.request("/api/remove-boundary", key)
        self.assertEqual(removed["items"], [])
        self.assertEqual(removed["summary"]["total"], 0)
        self.assertEqual(split.load_boundary_mask(self.book), {})
        self.assertEqual(paths.boundary_overlap_path(self.book).read_text(encoding="utf-8"), "# 保留\n")
        self.assertEqual(self.detail()["items"], [])
        self.assertNotIn(self.book, [b["book"] for b in self.request("/api/books")["books"]])
        result = self.request("/api/restore-boundary", key)
        self.assertEqual(result["item"]["note"], "最后一条")
        self.assertTrue(result["item"]["skipped"])
        self.assertTrue(result["item"]["edited"])
        self.assertTrue(result["item"]["reviewed"])
        self.assertEqual(result["item"]["cut"], .6)

    def test_restore_without_snapshot_and_repeated_restore(self):
        key = dict(book=self.book, page=1, title="纵向边界")
        paths.boundary_overlap_path(self.book).write_text("# 空文件\n", encoding="utf-8")
        restored = self.request("/api/restore-boundary", key)
        self.assertEqual(restored["item"]["cut"], .5)
        self.request("/api/restore-boundary", key)
        self.assertEqual(paths.boundary_overlap_path(self.book).read_text(encoding="utf-8").count("1|纵向边界"), 1)
        for change in (dict(page=True), dict(page=1.0), dict(title=123), dict(book="../escape"), dict(title="不存在")):
            self.request("/api/restore-boundary", {**key, **change}, expected=400)

    def test_boundary_mutation_failure_rolls_back_all_sidecars(self):
        files = [paths.boundary_overlap_path(self.book), paths.boundary_mask_path(self.book)]
        before = {p: p.read_bytes() for p in files}
        with patch.object(self.app, "_persist", side_effect=ValueError("simulated write failure")):
            self.request("/api/remove-boundary", dict(book=self.book, page=1, title="纵向边界"), expected=400)
        for p in files:
            self.assertEqual(p.read_bytes(), before[p])
        self.assertFalse((paths.boundaries_dir(self.book) / "review_state.json").exists())


if __name__ == "__main__":
    unittest.main()
