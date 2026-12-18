import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from tocgen import catalog, paths, toc


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.old = paths.data_dir()
        self.tmp = tempfile.TemporaryDirectory()
        paths.set_data_dir(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(paths.set_data_dir, self.old)

    def test_explicit_profiles(self):
        cases = {
            '2027圆锥曲线/卷一': ['解析几何', '圆锥曲线'],
            '神奇圆锥曲线统一定理新100': ['解析几何', '圆锥曲线'],
            '2027导数/卷一': ['函数与导数'],
            '×高考导数探秘': ['函数与导数'],
            '新高考数学培优50讲-函数与导数': ['函数与导数'],
            '【03】高考概率统计背后的解题逻辑': ['概率与统计'],
            '【04】数列与不等式': ['数列与不等式'],
            '【05】三角与向量': ['三角函数与解三角形', '平面向量与复数'],
            '新高掌/新高掌-三角函数与平面几何': ['三角函数与解三角形', '平面向量与复数'],
            '新高掌/新高掌-立体几何与概率统计': ['立体几何', '概率与统计'],
            '更高更妙的高中数学思想与方法': ['全科综合'],
            '2027高考必刷题/主书': ['全科综合'],
        }
        for name, topics in cases.items():
            with self.subTest(name=name):
                self.assertEqual(catalog.infer_book_profile(name)['topics'], topics)
        self.assertEqual(catalog.infer_book_profile('育甲-导数分类精讲-答案')['role'], 'answer')
        self.assertEqual(catalog.infer_book_profile('名师大招册')['reading_mode'], 'reference')

    def test_textbook_real_modules(self):
        entries = [dict(level=1, page=i+1, title=t) for i, t in enumerate(['空间向量与立体几何', '直线和圆的方程', '圆锥曲线的方程'])]
        self.assertEqual(catalog.infer_book_profile('人教A教材/选必一', entries)['topics'], ['立体几何', '解析几何', '圆锥曲线'])
        self.assertEqual(catalog.infer_book_profile('人教B教参/必修三', [dict(level=1, page=1, title='三角函数')])['topics'], ['三角函数与解三角形'])

    def test_textbook_second_level_conics(self):
        entries = [dict(level=level, title=title, page=i+1) for i, (level, title) in enumerate([
            (1, '空间向量与立体几何'), (1, '平面解析几何'),
            (2, '椭圆及其方程'), (2, '双曲线及其方程'), (2, '抛物线及其方程'),
            (2, '附录：概率软件'), (2, 'GeoGebra 统计软件'),
            (2, '探究与发现 为什么二次函数的图象是抛物线')])]
        self.assertEqual(catalog.infer_book_profile('人教B教参/选必一', entries)['topics'],
                         ['立体几何', '解析几何', '圆锥曲线'])

    def test_sync_manual_archive_dynamic(self):
        for key in ('导数', '圆锥曲线'):
            toc.save(paths.toc_parsed_path(key), [dict(level=1, title=key, page=1)])
        data = catalog.sync_catalog()
        self.assertEqual(len(data['books']), 2)
        catalog.update_book_profile('导数', dict(difficulty=5, summary='手工定位'))
        self.assertEqual(catalog.sync_catalog()['books']['导数']['summary'], '手工定位')
        p = paths.boundaries_dir('圆锥曲线') / 'review_pages.json'
        p.parent.mkdir(parents=True)
        p.write_text(json.dumps(dict(book_status='archived')), encoding='utf-8')
        self.assertEqual(list(catalog.sync_catalog()['books']), ['导数'])
        for patch_value in (dict(difficulty=True), dict(difficulty=6), dict(role='bad'), dict(topics=['bad']), dict(unknown=1)):
            with self.assertRaises(ValueError):
                catalog.update_book_profile('导数', patch_value)
        self.assertEqual(catalog.load_catalog()['books']['导数']['difficulty'], 5)
        self.assertEqual(paths.book_catalog_path().parent, paths.books_work())
        self.assertEqual(paths.block_cache_dir().parent, paths.data_dir())

    def test_atomic_rollback(self):
        p = paths.book_catalog_path()
        catalog.atomic_json(p, {'old': 1})
        original = Path.read_text
        def corrupt(path, *args, **kwargs):
            return '{}' if path == p else original(path, *args, **kwargs)
        with patch.object(Path, 'read_text', corrupt), self.assertRaises(ValueError):
            catalog.atomic_json(p, {'new': 1})
        self.assertEqual(json.loads(p.read_text(encoding='utf-8')), {'old': 1})

    def test_traversal(self):
        for key in ('../x', '/tmp', 'C:/x', 'a\\..\\b', 'a//b', 'x./book'):
            with self.assertRaises(ValueError):
                catalog.validate_key(key)
