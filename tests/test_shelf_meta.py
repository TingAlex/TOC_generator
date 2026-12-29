"""Tests for shelf_meta star markers and main/companion book grouping."""
import tempfile
import unittest
from pathlib import Path

import fitz

from tocgen import catalog, library, paths, shelf_meta, toc
from tocgen.library_api import LibraryService


class ShelfMetaTests(unittest.TestCase):
    def setUp(self):
        self.old_data = paths.data_dir()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        paths.set_data_dir(self.root)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(paths.set_data_dir, self.old_data)

    def _make_book(self, book_key: str, pages: int = 2):
        pdf_path = paths.books_todo() / f'{book_key}.pdf'
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        with fitz.open() as doc:
            for i in range(pages):
                p = doc.new_page(width=595, height=842)
                p.insert_text((60, 100), f'{book_key} p{i + 1}')
            doc.save(pdf_path)
        toc.save(paths.toc_parsed_path(book_key), [dict(level=1, title='圆锥曲线', page=1)])

    def test_shelf_meta_infers_companions_and_preserves_catalog_contract(self):
        main_2000 = '2027数学真题分类全刷2000/2027高考数学分类狂刷2000题主书'
        ans_2000 = '2027数学真题分类全刷2000/2000题答案'
        xgz_main = '新高掌（2026版3+3）/新高掌-解析几何'
        xgz_i = '新高掌（2026版3+3）/新高掌i练习-解析几何'
        bst_main = '2027高考必刷题数学/主书'
        bst_k = '2027高考必刷题数学/狂K重难点'
        for k in (main_2000, ans_2000, xgz_main, xgz_i, bst_main, bst_k):
            self._make_book(k)
        catalog.sync_catalog()

        svc = LibraryService()
        res = svc.post('/api/lib/shelf-meta', dict(book=main_2000, starred=True))
        self.assertTrue(res['ok'])
        self.assertTrue(res['starred'])
        cat_data = catalog.load_catalog()
        self.assertEqual(
            set(cat_data['books'][main_2000].keys()),
            {'title', 'series', 'topics', 'role', 'difficulty', 'reading_mode', 'summary', 'manual'},
        )

        listed = library.list_books()['books']
        by_key = {b['book_key']: b for b in listed}
        self.assertTrue(by_key[main_2000]['starred'])
        self.assertEqual(by_key[ans_2000]['parent_book_key'], main_2000)
        self.assertEqual(by_key[ans_2000]['companion_kind'], 'answer')
        self.assertEqual([c['book_key'] for c in by_key[main_2000]['companions']], [ans_2000])
        self.assertEqual(by_key[xgz_i]['parent_book_key'], xgz_main)
        self.assertEqual(by_key[xgz_i]['companion_kind'], 'practice')
        self.assertEqual(by_key[bst_k]['parent_book_key'], bst_main)
        self.assertEqual(by_key[bst_k]['companion_kind'], 'supplement')

        meta_api = svc.get('/api/lib/shelf-meta', {})
        self.assertTrue(meta_api['books'][main_2000]['starred'])

        shelf_meta.update_shelf_meta(ans_2000, parent_book_key=None)
        eff = shelf_meta.resolve_effective_meta(list(by_key.keys()))
        self.assertIsNone(eff[ans_2000]['parent_book_key'])
        with self.assertRaises(ValueError):
            shelf_meta.update_shelf_meta(main_2000, parent_book_key=main_2000)


if __name__ == '__main__':
    unittest.main()
