import hashlib
import json
import threading
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from urllib.parse import urlencode
import fitz
from tocgen import catalog, library, library_api, paths, split, split_plan, toc


class SyntheticBase(unittest.TestCase):
    def setUp(self):
        self.old = paths.data_dir()
        self.tmp = tempfile.TemporaryDirectory()
        paths.set_data_dir(self.tmp.name)
        self.enterContext(patch.dict('os.environ', TOCGEN_OCR_VL_DIR=str(Path(self.tmp.name) / 'ocr')))
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(paths.set_data_dir, self.old)
        library._PAGE_CACHE.clear()
        library._DETAIL_CACHE.clear()
        library._REGISTRY_CACHE.clear()
        self.key = '圆锥曲线框架'
        self.make_book(self.key)

    def make_book(self, key):
        pdf = paths.books_todo() / f'{key}.pdf'
        pdf.parent.mkdir(parents=True, exist_ok=True)
        with fitz.open() as doc:
            for _ in range(3):
                page = doc.new_page(width=100, height=100)
                page.draw_rect(page.rect, fill=(0, 0, 0))
            doc.save(pdf)
        toc.save(paths.toc_parsed_path(key), [
            dict(level=1, title='圆锥曲线', page=1),
            dict(level=2, title='定点', page=1),
            dict(level=4, title='齐次化极点极线', page=1),
            dict(level=2, title='定值', page=2),
            dict(level=2, title='双切线', page=2),
            dict(level=2, title='调和点列', page=2),
            dict(level=4, title='阿波罗尼斯圆', page=3)])
        paths.boundary_overlap_path(key).write_text('2|定值\n', encoding='utf-8')
        paths.boundary_mask_path(key).write_text('2|定值|0.2\n2|双切线|0.5\n2|调和点列|0.8\n', encoding='utf-8')


class LibraryTests(SyntheticBase):
    def test_precise_focus_highlights_and_weights(self):
        toc.save(paths.toc_parsed_path(self.key), [dict(level=1, title='圆锥曲线', page=1),
            dict(level=2, title='椭圆的标准方程', page=1),
            dict(level=2, title='非对称齐次化曲线系', page=2),
            dict(level=2, title='定点定值与定直线', page=3)])
        self.make_book('圆锥曲线普通方程')
        toc.save(paths.toc_parsed_path('圆锥曲线普通方程'), [dict(level=1, title='椭圆的标准方程', page=1)])
        catalog.sync_catalog()
        for query in ('圆锥曲线 定点定值', '圆锥曲线定点定值', '定点定值'):
            result = library.plan_topic_shelf(query)
            self.assertEqual([b['book_key'] for b in result['books']], [self.key])
            book = result['books'][0]
            self.assertEqual(set(book['matched_block_ids']), {'002', '003'})
            self.assertEqual(book['matched_blocks'][0]['title'], '定点定值与定直线')
            self.assertNotIn('椭圆', result['focus_terms'])
            self.assertIn('曲线系', result['focus_terms'])
        broad = library.plan_topic_shelf('圆锥曲线')
        self.assertFalse(broad['focus_terms'])
        self.assertIn('001', next(b for b in broad['books'] if b['book_key'] == self.key)['matched_block_ids'])
        self.assertIn('条件概率', library.expand_query('概率统计 条件概率')[0])

    def test_lookup_and_shelf_read_bindings_once_and_skip_broken_plan(self):
        self.make_book('圆锥曲线坏规划')
        paths.split_plan_path('圆锥曲线坏规划').write_text('{', encoding='utf-8')
        fixture = dict(book_key=self.key, block_id='002')
        with patch('tocgen.onenote_blocks.load_bindings', return_value=[fixture]) as ledger, \
                patch.object(paths, 'iter_work_books', wraps=paths.iter_work_books) as scan:
            self.assertEqual(library.book_detail(self.key)['blocks'][1]['binding'], fixture)
            ledger.assert_called_once()
            scan.assert_not_called()
            ledger.reset_mock()
            result = library.plan_topic_shelf('定值')
            scan.assert_called_once()
            ledger.assert_called_once()
            self.assertEqual(result['unavailable_books'][0]['book_key'], '圆锥曲线坏规划')
            self.assertEqual(result['books'][0]['matched_blocks'][0]['binding'], fixture)

    def test_repeated_title_with_folded_first_occurrence(self):
        plan, _ = split_plan.load_plan(self.key)
        plan['items'][1].update(split=False, override=False, title='定值')
        split_plan.save_plan(self.key, plan)
        items = library.book_detail(self.key)['toc_items']
        self.assertFalse(items[1]['is_split'])
        self.assertTrue(items[3]['is_split'])

    def test_folded_peer_not_claimed_by_unrelated_deeper_split(self):
        plan, _ = split_plan.load_plan(self.key)
        plan['items'][3].update(split=False, override=False)
        plan['items'][5].update(level=3)
        split_plan.save_plan(self.key, plan)
        detail = library.book_detail(self.key)
        self.assertEqual(detail['toc_items'][3]['block_id'], '001')
        self.assertEqual(detail['toc_items'][5]['block_id'], '003')

    def test_merged_peer_heading_search(self):
        plan, _ = split_plan.load_plan(self.key)
        plan['items'][3].update(split=False, override=False)
        split_plan.save_plan(self.key, plan)
        detail = library.book_detail(self.key)
        self.assertIn('定值', detail['blocks'][0]['sub_headings'])
        item = next(t for t in detail['toc_items'] if t['title'] == '定值')
        self.assertEqual(item['block_id'], '001')
        self.assertFalse(item['is_split'])
        catalog.sync_catalog()
        result = library.plan_topic_shelf('定值')
        self.assertIn('001', result['books'][0]['matched_block_ids'])

    def test_registry_cache_revision_and_data_root(self):
        self.make_book('圆锥曲线第二本')
        config = paths.books_config_path()
        config.write_bytes(b'first')
        with patch('tocgen.registry.load', return_value={}) as load:
            library.book_detail(self.key)
            library.book_detail('圆锥曲线第二本')
            self.assertEqual(load.call_count, 1)
            config.write_bytes(b'updated revision')
            library.book_detail(self.key)
            self.assertEqual(load.call_count, 2)
            with tempfile.TemporaryDirectory() as directory:
                paths.set_data_dir(directory)
                try:
                    library._load_registry()
                    self.assertEqual(load.call_count, 3)
                finally:
                    paths.set_data_dir(self.tmp.name)
        self.enterContext(patch.dict('os.environ', TOCGEN_OCR_VL_DIR=str(Path(self.tmp.name) / 'ocr')))

    def test_books_source_and_binding_metadata(self):
        self.make_book('圆锥曲线缺源')
        paths.source_pdf('圆锥曲线缺源').unlink()
        catalog.sync_catalog()
        with patch('tocgen.onenote_blocks.load_bindings', return_value=[dict(book_key=self.key, block_id='001')]):
            result = library_api.LibraryService().books()
        books = {b['book_key']: b for b in result['books']}
        self.assertTrue(books[self.key]['has_source_pdf'])
        self.assertEqual(books[self.key]['binding_count'], 1)
        self.assertEqual(books[self.key]['block_count'], 4)
        self.assertEqual(books[self.key]['total_pages'], 3)
        self.assertFalse(books['圆锥曲线缺源']['has_source_pdf'])
        self.assertEqual(books['圆锥曲线缺源']['binding_count'], 0)
        self.assertIn('未找到', books['圆锥曲线缺源']['unavailable_reason'])

    def test_ranges_tree_and_double_mask(self):
        detail = library.book_detail(self.key)
        blocks = detail['blocks']
        self.assertEqual([b['title'] for b in blocks], ['定点', '定值', '双切线', '调和点列'])
        self.assertEqual(blocks[0]['toc_path'], ['圆锥曲线', '定点'])
        self.assertIn('齐次化极点极线', blocks[0]['sub_headings'])
        b = blocks[2]
        self.assertEqual(b['page_count'], 1)
        self.assertTrue(b['has_start_mask'] and b['has_end_mask'])
        png = library.render_block_page(self.key, '003', 1, dpi=72)
        pix = fitz.Pixmap(png)
        self.assertEqual(pix.pixel(50, 20), (255, 255, 255))
        self.assertEqual(pix.pixel(50, 65), (0, 0, 0))
        self.assertEqual(pix.pixel(50, 90), (255, 255, 255))
        source_hash = hashlib.sha256(paths.source_pdf(self.key).read_bytes()).digest()
        out = library.export_block_pdf(self.key, '003')
        with fitz.open(out['pdf_path']) as doc:
            self.assertEqual(len(doc), 1)
            exported = doc[0].get_pixmap()
            self.assertEqual(exported.samples, pix.samples)
        self.assertEqual(source_hash, hashlib.sha256(paths.source_pdf(self.key).read_bytes()).digest())
        self.assertFalse(paths.split_root(self.key).exists())
        for page, dpi in ((0, 72), (2, 72), (1, 221)):
            with self.assertRaises(ValueError):
                library.render_block_page(self.key, '003', page, dpi=dpi)

    def test_plan_effective_entries_and_cache(self):
        plan, _ = split_plan.load_plan(self.key)
        plan['items'][2].update(split=True, override=True)
        split_plan.save_plan(self.key, plan)
        self.assertIn('齐次化极点极线', [b['title'] for b in library.book_detail(self.key)['blocks']])
        first = library.render_block_page(self.key, '003', 1, dpi=72)
        with patch.object(split, '_mask_boundary_page', side_effect=AssertionError('cache miss')):
            self.assertIs(first, library.render_block_page(self.key, '003', 1, dpi=72))
        paths.boundary_mask_path(self.key).write_text('2|定值|0.3\n', encoding='utf-8')
        self.assertNotEqual(first, library.render_block_page(self.key, '003', 1, dpi=72))
        with patch.object(library, 'PAGE_CACHE_SIZE', 1):
            library.render_block_page(self.key, '003', 1, dpi=73)
            self.assertEqual(len(library._PAGE_CACHE), 1)

    def test_shelf_filter_order_and_expansion(self):
        for name in ('人教教材', '圆锥曲线解题逻辑', '圆锥曲线必刷题', '2027圆锥曲线/拔高', '圆锥曲线统一定理新100', '纯导数', '三角函数', '圆锥曲线答案'):
            self.make_book(name)
        catalog.sync_catalog()
        r = library.plan_topic_shelf('圆锥曲线 定点定值')
        keys = [b['book_key'] for b in r['books']]
        self.assertNotIn('纯导数', keys)
        self.assertNotIn('三角函数', keys)
        self.assertNotIn('圆锥曲线答案', keys)
        self.assertEqual([b['profile']['role'] for b in r['books']], ['textbook', 'framework', 'logic', 'practice', 'topic_deep', 'handbook'])
        self.assertEqual(r['detected_topics'], ['解析几何', '圆锥曲线'])
        self.assertIn('定值', r['expanded_terms'])
        with patch.object(library, 'render_block_page', side_effect=AssertionError('must not render')):
            self.assertTrue(library.plan_topic_shelf('齐次化')['books'])
        self.assertIn('三角函数', [b['book_key'] for b in library.plan_topic_shelf('定值', topic_hint='三角函数')['books']])
        self.assertEqual(library.expand_query('隐零点')[1], ['函数与导数'])

    def test_handbook_all_matches_and_missing_source(self):
        key = '圆锥曲线统一定理新100'
        self.make_book(key)
        toc.save(paths.toc_parsed_path(key), [dict(level=2, title=f'定值技巧{i}', page=1) for i in range(25)])
        self.make_book('圆锥曲线缺失源文件')
        paths.source_pdf('圆锥曲线缺失源文件').unlink()
        catalog.sync_catalog()
        result = library.plan_topic_shelf('定值')
        handbook = next(b for b in result['books'] if b['book_key'] == key)
        self.assertEqual(len(handbook['matched_block_ids']), 25)
        self.assertIn('不必通读', handbook['reason'])
        self.assertEqual(result['unavailable_books'][0]['book_key'], '圆锥曲线缺失源文件')

    def test_offset_exclude_next_and_archived(self):
        with patch('tocgen.registry.load', return_value={paths.book_key(self.key): dict(offset=1)}):
            detail = library.book_detail(self.key)
            self.assertEqual(detail['blocks'][0]['pdf_start'], 2)
            self.assertEqual(detail['blocks'][0]['printed_start'], 1)
        paths.boundary_mask_path(self.key).write_text('2|定值|all_prev\n', encoding='utf-8')
        library._DETAIL_CACHE.clear()
        detail = library.book_detail(self.key)
        self.assertFalse(any(b['has_start_mask'] or b['has_end_mask'] for b in detail['blocks']))
        catalog.sync_catalog()
        state = paths.boundaries_dir(self.key) / 'review_pages.json'
        state.parent.mkdir(parents=True)
        state.write_text('{"book_status":"archived"}', encoding='utf-8')
        self.assertEqual(library_api.LibraryService().books()['books'], [])
        with self.assertRaises(FileNotFoundError):
            library.render_block_page(self.key, '001', 1)

    def test_review_delegation_preserves_old_origin_check(self):
        from tocgen import mask_review
        catalog.sync_catalog()
        with mask_review.create_server(port=0) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                root = f'http://127.0.0.1:{server.server_port}'
                with urlopen(Request(root+'/api/lib/books', headers={'Origin': 'http://127.0.0.1:8790'})) as response:
                    self.assertEqual(response.status, 200)
                with self.assertRaises(HTTPError) as exc:
                    urlopen(Request(root+'/api/book-status', data=b'{}', headers={'Origin': 'http://127.0.0.1:8790', 'Content-Type': 'application/json'}))
                self.assertEqual(exc.exception.code, 403)
                exc.exception.close()
                with urlopen(Request(root+'/api/lib/books', method='OPTIONS', headers={'Origin': 'http://localhost:5173'})) as response:
                    self.assertEqual(response.status, 200)
            finally:
                server.shutdown()
                thread.join(2)

    def test_http_routes_and_cors(self):
        self.make_book('缺源书')
        paths.source_pdf('缺源书').unlink()
        catalog.sync_catalog()
        with library_api.create_server(port=0) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(server.server_close)
            self.addCleanup(thread.join, 2)
            self.addCleanup(server.shutdown)
            root = f'http://127.0.0.1:{server.server_port}'
            q = urlencode(dict(book=self.key, block='003', page=1))
            def request(path, data=None, origin='http://localhost:8790', method=None):
                return urlopen(Request(root+path, data=json.dumps(data).encode() if data else None,
                    headers={'Origin': origin, 'Content-Type': 'application/json'}, method=method), timeout=5)
            for path in ('books', 'book?'+q, 'plan?'+urlencode(dict(q='定点')), 'bindings'):
                with request('/api/lib/'+path) as response:
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.headers['Access-Control-Allow-Origin'], 'http://localhost:8790')
                    if path == 'books':
                        entries = {b['book_key']: b for b in json.load(response)['books']}
                        entry = entries[self.key]
                        self.assertTrue(entry['has_source_pdf'])
                        self.assertEqual(entry['binding_count'], 0)
                        self.assertFalse(entries['缺源书']['has_source_pdf'])
                        self.assertTrue(entries['缺源书']['unavailable_reason'])
            with patch('tocgen.onenote_blocks.available', return_value=False), request('/api/lib/health') as response:
                self.assertFalse(json.load(response)['onenote_available'])
            with request('/api/lib/block-page?'+q) as response:
                self.assertEqual(response.headers['Content-Type'], 'image/png')
            for route, payload in (('catalog', dict(book=self.key, patch=dict(difficulty=4))), ('export-block', dict(book=self.key, block='003')), ('onenote/unbind', dict(book=self.key, block='blk_0123456789abcdef'))):
                with request('/api/lib/'+route, payload) as response:
                    self.assertEqual(response.status, 200)
            with request('/api/lib/books', method='OPTIONS') as response:
                self.assertIn('POST', response.headers['Access-Control-Allow-Methods'])
            for path, origin, status in (('books', 'http://evil.example', 403), ('book?book=../x', 'http://localhost:8790', 400)):
                with self.assertRaises(HTTPError) as exc:
                    request('/api/lib/'+path, origin=origin)
                self.assertEqual(exc.exception.code, status)
                exc.exception.close()
            from tocgen.onenote_blocks import OneNoteUnavailable
            with patch('tocgen.onenote_blocks.bind_and_open', side_effect=OneNoteUnavailable('桌面 OneNote 不可用', 'fallback.pdf')):
                with self.assertRaises(HTTPError) as exc:
                    request('/api/lib/onenote/bind', dict(book=self.key, block='003'))
                self.assertEqual(exc.exception.code, 503)
                self.assertEqual(json.load(exc.exception)['pdf_path'], 'fallback.pdf')
                exc.exception.close()
            with patch('tocgen.onenote_blocks.open_binding', return_value=dict(ok=True)):
                with request('/api/lib/onenote/open', dict(book=self.key, block='003')) as response:
                    self.assertTrue(json.load(response)['ok'])
            # Basket merge export & PDF download routes + traversal protection.
            with request('/api/lib/export-basket', dict(title='圆锥曲线专题讲义', items=[
                dict(book=self.key, block='001'),
                dict(book=self.key, block='003'),
            ])) as response:
                exported = json.load(response)
            self.assertEqual(exported['block_count'], 2)
            self.assertGreaterEqual(exported['total_pages'], 2)
            with urlopen(Request(root + exported['download_url'], headers={'Origin': 'http://localhost:8790'}), timeout=5) as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(response.headers['Content-Type'], 'application/pdf')
                self.assertTrue(response.read().startswith(b'%PDF'))
            with self.assertRaises(HTTPError) as exc:
                request('/api/lib/basket-pdf?file=../secret.pdf')
            self.assertEqual(exc.exception.code, 400)
            exc.exception.close()
            server.shutdown()
            thread.join(2)

    def test_export_basket_merges_masked_blocks_with_bookmarks_and_reuses_cache(self):
        self.make_book('圆锥曲线第二本')
        b1 = library.book_detail(self.key)['blocks'][2]  # 003 双切线 (masked top & bottom)
        b2 = library.book_detail('圆锥曲线第二本')['blocks'][0]  # 001 定点
        out1 = library.export_basket_pdf([
            dict(book=self.key, block=b1['block_uid']),
            dict(book='圆锥曲线第二本', block=b2['block_id']),
        ], title='定点与双切线')
        out2 = library.export_basket_pdf([
            dict(book=self.key, block=b1['block_uid']),
            dict(book='圆锥曲线第二本', block=b2['block_id']),
        ], title='定点与双切线')
        self.assertEqual(out1['pdf_path'], out2['pdf_path'])
        with fitz.open(out1['pdf_path']) as doc:
            self.assertEqual(len(doc), b1['page_count'] + b2['page_count'])
            toc_titles = [row[1] for row in doc.get_toc()]
            self.assertEqual(len(toc_titles), 2)
            self.assertIn('双切线', toc_titles[0])
            self.assertIn('定点', toc_titles[1])
            pix = doc[0].get_pixmap(dpi=72)
            self.assertEqual(pix.pixel(50, 20), (255, 255, 255))
            self.assertEqual(pix.pixel(50, 65), (0, 0, 0))
            self.assertEqual(pix.pixel(50, 90), (255, 255, 255))
        with self.assertRaises(ValueError):
            library.export_basket_pdf([])
        with self.assertRaises(ValueError):
            library.read_basket_pdf('../evil.pdf')

    def test_study_search_uses_page_text_without_chunks(self):
        from tocgen import expert_db, study
        with expert_db.connect() as conn:
            conn.execute("INSERT INTO blocks_ocr(book_key,block_id,pdf_start,md_text) VALUES(?,?,?,?)",
                         (self.key, '001', 1, '<!-- page: 1 -->知识点 切点弦'))
        self.assertEqual(study.interpret('两个切点的连线怎么求？')[0], '切点弦')
        hit = library.search_toc('切点弦', study=True)['hits'][0]
        self.assertEqual(hit['kind'], '知识讲解')
        self.assertEqual(hit['printed_page'], 1)
        self.assertIn('切点弦', hit['locations'][0]['snippet'])

    def test_walkthrough_feedback(self):
        from tocgen import study
        with self.assertRaises(ValueError):
            study.feedback({'note':'  '})
        data = {'point':{'rx':0.5}, 'note':'原页'}
        code = study.feedback(data)['code']
        self.assertEqual(json.loads((paths.ocr_vl_dir() / 'walkthrough' / (code+'.json')).read_text('utf8')), data)

    def test_search_toc_split_ranking_tokens_and_missing_pdf(self):
        # Rebuild self.key with a multi-page block containing a folded level-3 sub-heading on page 3.
        toc.save(paths.toc_parsed_path(self.key), [
            dict(level=1, title='圆锥曲线', page=1),
            dict(level=2, title='五、斜率积的三次对合', page=1),
            dict(level=3, title='2. 三次方程韦达定理与三次齐次化方程', page=3),
        ])
        paths.boundary_overlap_path(self.key).write_text('', encoding='utf-8')
        paths.boundary_mask_path(self.key).write_text('', encoding='utf-8')
        plan, _ = split_plan.load_plan(self.key)
        plan['items'][2].update(split=False, override=False)
        split_plan.save_plan(self.key, plan)
        # Add an exact-match book (should rank above split match).
        self.make_book('导数专题书')
        toc.save(paths.toc_parsed_path('导数专题书'), [
            dict(level=1, title='三次韦达专题', page=1),
        ])
        # Add a book with TOC only and no source PDF.
        toc.save(paths.toc_parsed_path('无PDF书'), [
            dict(level=1, title='三次韦达补充讲义', page=5),
        ])
        catalog.sync_catalog()

        res = library.search_toc('三次韦达')
        self.assertEqual(res['book_count'], 3)
        self.assertEqual(res['total'], 3)
        self.assertEqual(res['hits'][0]['book_key'], '导数专题书')
        self.assertEqual(res['hits'][0]['match_kind'], 'exact')
        self.assertTrue(res['hits'][0]['has_source_pdf'])
        # Missing PDF exact match appears with has_source_pdf=False and block_id=None
        missing_hit = next(h for h in res['hits'] if h['book_key'] == '无PDF书')
        self.assertFalse(missing_hit['has_source_pdf'])
        self.assertIsNone(missing_hit['block_id'])
        self.assertEqual(missing_hit['rel_page'], 1)
        # Split match on level-3 sub-heading returns exact rel_page=3 inside block 001
        split_hit = next(h for h in res['hits'] if h['book_key'] == self.key)
        self.assertEqual(split_hit['match_kind'], 'split')
        self.assertEqual(split_hit['block_id'], '001')
        self.assertEqual(split_hit['rel_page'], 3)
        self.assertEqual(split_hit['printed_page'], 3)
        self.assertEqual(split_hit['toc_path'], ['圆锥曲线', '五、斜率积的三次对合', '2. 三次方程韦达定理与三次齐次化方程'])

        # Space-separated multi-token across toc_path + title.
        tok_res = library.search_toc('斜率积 齐次化')
        self.assertEqual([h['book_key'] for h in tok_res['hits']], [self.key])
        self.assertEqual(tok_res['hits'][0]['match_kind'], 'tokens')

        # HTTP endpoint check + empty query 400.
        server = library_api.create_server(port=0)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f'http://127.0.0.1:{port}/api/lib/toc-search?' + urlencode({'q': '三次韦达'})
            with urlopen(Request(url, headers={'Origin': 'http://localhost:8790'}), timeout=5) as response:
                self.assertEqual(response.status, 200)
                payload = json.load(response)
            self.assertEqual(payload['total'], 3)
            self.assertEqual(payload['hits'][0]['book_key'], '导数专题书')
            bad_url = f'http://127.0.0.1:{port}/api/lib/toc-search?' + urlencode({'q': '   '})
            with self.assertRaises(HTTPError) as exc:
                urlopen(Request(bad_url, headers={'Origin': 'http://localhost:8790'}), timeout=5)
            self.assertEqual(exc.exception.code, 400)
            exc.exception.close()
        finally:
            server.shutdown()
            thread.join(2)
