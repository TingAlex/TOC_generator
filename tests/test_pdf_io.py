"""只用临时合成 PDF 验证关闭、写入失败与边界拼图。"""
import tempfile
import unittest
from unittest.mock import patch

import fitz

from tocgen import boundary, paths, pdf, split, toc


class PdfIOTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(paths.set_data_dir, paths.data_dir())
        paths.set_data_dir(tmp.name)
        self.source = paths.done_pdf("甲")
        self.source.parent.mkdir()
        with fitz.open() as doc:
            for _ in range(4):
                doc.new_page(width=120, height=140)
            doc.save(self.source)
        self.entries = [dict(title=f"标题{i}", page=i, level=1) for i in range(1, 5)]
        toc.save(paths.toc_parsed_path("甲"), self.entries)

    def test_same_path_bookmarks_and_lock(self):
        self.assertEqual(pdf.write_bookmarks(str(self.source), self.entries, 0, str(self.source)), 4)
        with fitz.open(self.source) as doc:
            self.assertEqual(doc.get_toc()[0], [1, '标题1', 1])
        before = self.source.read_bytes()
        with patch.object(pdf.os, 'replace', side_effect=PermissionError('locked')):
            with self.assertRaises(PermissionError):
                pdf.write_bookmarks(str(self.source), self.entries[:2], 0, str(self.source))
        self.assertEqual(self.source.read_bytes(), before)

    def test_pdf_close_on_injected_errors(self):
        opened = []
        real = fitz.open
        def track(*args, **kwargs):
            doc = real(*args, **kwargs)
            opened.append(doc)
            return doc
        with patch.object(fitz, "open", side_effect=track):
            with patch.object(fitz.Page, "get_pixmap", side_effect=RuntimeError), self.assertRaises(RuntimeError):
                pdf.render_pages_to_images(str(self.source), [1])
            with patch.object(fitz.Document, "insert_pdf", side_effect=RuntimeError), self.assertRaises(RuntimeError):
                split.run_split("甲", offset=0)
        self.assertGreaterEqual(len(opened), 3)
        self.assertTrue(all(d.is_closed for d in opened))

    def test_boundary_batches_and_preflight(self):
        for fn, kwargs in ((boundary.render_boundaries, {}),
                           (boundary.render_boundary_grid, dict(only_shared=False))):
            with self.assertRaises(ValueError):
                fn('甲', offset=0, cols=0, **kwargs)
            with patch.object(boundary, '_build_montage', wraps=boundary._build_montage) as make:
                result = fn('甲', offset=0, per_montage=2, **kwargs)
                self.assertEqual([b['cell'] for b in result], [1, 2, 3])
                self.assertEqual([len(c.args[0]) for c in make.call_args_list], [2, 1])

    def test_split_invalid_options_before_writes(self):
        for option in (dict(prefix_sep='/../../'), dict(max_pages_per_file=-1), dict(max_pages=0)):
            with self.assertRaises(ValueError):
                split.run_split("甲", offset=0, **option)
        self.assertFalse(paths.split_root("甲").exists())
