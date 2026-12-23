import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import fitz

from tocgen import catalog, expert_db, library, library_api, ocr_batch, paths, toc


class ExpertDbTests(unittest.TestCase):
    def setUp(self):
        self.old_data = paths.data_dir()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        paths.set_data_dir(root / 'data')
        self.addCleanup(paths.set_data_dir, self.old_data)
        self.ocr_dir = root / 'ocr-vl'
        self.env_patch = patch.dict(os.environ, {'TOCGEN_OCR_VL_DIR': str(self.ocr_dir)})
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        library._PAGE_CACHE.clear()
        library._DETAIL_CACHE.clear()
        library._REGISTRY_CACHE.clear()

    def make_pdf_and_toc(self, key, pages, toc_entries, *, overlap=None, mask=None):
        pdf = paths.books_todo() / f'{key}.pdf'
        pdf.parent.mkdir(parents=True, exist_ok=True)
        with fitz.open() as doc:
            for _ in range(pages):
                doc.new_page(width=200, height=200)
            doc.save(pdf)
        toc.save(paths.toc_parsed_path(key), toc_entries)
        if overlap:
            paths.boundary_overlap_path(key).write_text(overlap, encoding='utf-8')
        if mask:
            paths.boundary_mask_path(key).write_text(mask, encoding='utf-8')

    def write_page_ocr(self, key, page, items, width=1000, height=1000):
        pages_dir = self.ocr_dir / 'books' / ocr_batch.book_slug(key) / 'pages'
        pages_dir.mkdir(parents=True, exist_ok=True)
        md = '\n'.join(i['block_content'] for i in items if i.get('block_content'))
        payload = dict(
            book_key=key,
            page=page,
            dpi=150,
            width=width,
            height=height,
            model='PaddleOCR-VL-1.8',
            elapsed_sec=1.0,
            parsing_res_list=items,
            md_text=md,
            updated_at='2026-12-16T23:30:00+08:00',
        )
        (pages_dir / f'p{page:04d}.json').write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')

    def test_mask_spec_filters_boundary_bboxes_and_headers(self):
        key = '测试主书'
        self.make_pdf_and_toc(
            key,
            2,
            [dict(level=2, title='5.1 第一节', page=1), dict(level=2, title='5.2 第二节', page=2)],
            overlap='2|5.2 第二节\n',
            mask='2|5.2 第二节|0.5\n',
        )
        catalog.sync_catalog()
        self.write_page_ocr(key, 1, [dict(block_label='text', block_content='第一页内容', block_bbox=[100, 100, 900, 300], block_order=1)])
        self.write_page_ocr(
            key,
            2,
            [
                dict(block_label='header', block_content='页眉噪点', block_bbox=[100, 10, 900, 50], block_order=1),
                dict(block_label='text', block_content='上半页属于5.1\n例1 题目A\n解析 按上法。\n答案 6', block_bbox=[100, 150, 900, 350], block_order=2),
                dict(block_label='text', block_content='下半页属于5.2\n例2 题目B', block_bbox=[100, 650, 900, 850], block_order=3),
            ],
        )
        self.assertEqual(expert_db.ingest_book_blocks(key), 2)
        d1 = expert_db.get_block_expert(key, '001')
        d2 = expert_db.get_block_expert(key, '002')
        self.assertIn('上半页属于5.1', d1['ocr']['md_text'])
        self.assertNotIn('下半页属于5.2', d1['ocr']['md_text'])
        self.assertNotIn('页眉噪点', d1['ocr']['md_text'])
        self.assertIn('下半页属于5.2', d2['ocr']['md_text'])
        self.assertNotIn('上半页属于5.1', d2['ocr']['md_text'])

    def test_three_layer_qa_matching_and_relative_answer_page(self):
        q_key = '2027数学真题分类全刷2000/2027高考数学分类狂刷2000题主书'
        a_key = '2027数学真题分类全刷2000/2000题答案'
        self.make_pdf_and_toc(q_key, 2, [dict(level=2, title='11.1 计数原理、排列组合', page=1)])
        self.make_pdf_and_toc(
            a_key,
            4,
            [dict(level=2, title='10.1 其他章节', page=1), dict(level=2, title='11.1 计数原理、排列组合', page=2)],
        )
        self.write_page_ocr(q_key, 1, [dict(block_label='text', block_content='1. 第一题题干\n2. 第二题题干', block_bbox=[50, 100, 900, 400], block_order=1)])
        self.write_page_ocr(q_key, 2, [dict(block_label='text', block_content='3. 第三题题干', block_bbox=[50, 100, 900, 300], block_order=1)])
        # Answer block 002 starts at physical page 2 -> rel_page 1 is physical page 2, rel_page 3 is physical page 4.
        self.write_page_ocr(a_key, 2, [dict(block_label='text', block_content='1. 第一题【答案】A', block_bbox=[50, 100, 900, 300], block_order=1)])
        self.write_page_ocr(a_key, 3, [dict(block_label='text', block_content='2. 第二题【答案】B', block_bbox=[50, 100, 900, 300], block_order=1)])
        self.write_page_ocr(a_key, 4, [dict(block_label='text', block_content='3. 第三题【答案】C', block_bbox=[50, 100, 900, 300], block_order=1)])

        # Trailing answer book + inline solution book.
        t_key = '同书答案示例'
        self.make_pdf_and_toc(
            t_key,
            3,
            [dict(level=2, title='5.1 排列组合基础', page=1), dict(level=2, title='5.2 捆绑插空', page=2), dict(level=1, title='参考答案', page=3)],
        )
        self.write_page_ocr(t_key, 1, [dict(block_label='text', block_content='1. 基础题一', block_bbox=[50, 100, 900, 300], block_order=1)])
        self.write_page_ocr(t_key, 2, [dict(block_label='text', block_content='例1 相邻问题\n解析 将两人捆绑\n答案 144', block_bbox=[50, 100, 900, 400], block_order=1)])
        self.write_page_ocr(t_key, 3, [dict(block_label='text', block_content='5.1 排列组合基础\n1. 基础题一答案：12', block_bbox=[50, 100, 900, 400], block_order=1)])
        catalog.sync_catalog()

        for key in (q_key, a_key, t_key):
            expert_db.ingest_book_blocks(key)
        self.assertGreaterEqual(expert_db.match_block_answers(q_key), 3)
        self.assertGreaterEqual(expert_db.match_block_answers(t_key), 2)

        q_detail = expert_db.get_block_expert(q_key, '001')
        self.assertEqual([link['ans_page'] for link in q_detail['qa_links']], [1, 2, 3])
        self.assertTrue(all(link['ans_book_key'] == a_key and link['ans_block_id'] == '002' for link in q_detail['qa_links']))
        self.assertIn(q_detail['qa_links'][0]['match_method'], ('companion_book_number', 'companion_unit_exact'))
        self.assertEqual(len(q_detail['units']), 3)
        self.assertTrue(all(u['matched_answer']['ans_unit_id'] for u in q_detail['units']))

        t1 = expert_db.get_block_expert(t_key, '001')
        self.assertIn(t1['qa_links'][0]['match_method'], ('trailing_answer_block', 'trailing_unit_exact'))
        self.assertEqual(t1['qa_links'][0]['ans_block_id'], '003')
        self.assertEqual(t1['qa_links'][0]['ans_page'], 1)

        t2 = expert_db.get_block_expert(t_key, '002')
        self.assertIn(t2['qa_links'][0]['match_method'], ('inline_solution', 'inline_unit_exact'))
        self.assertEqual(t2['qa_links'][0]['ans_block_id'], '002')
        self.assertEqual(t2['qa_links'][0]['ans_page'], 1)

    def test_ocr_lines_column_split_cross_page_stitch_and_unit_image_api(self):
        q_key = '2027数学真题分类全刷2000/2027高考数学分类狂刷2000题主书'
        a_key = '2027数学真题分类全刷2000/2000题答案'
        self.make_pdf_and_toc(q_key, 1, [dict(level=2, title='11.1 计数原理、排列组合', page=1)])
        self.make_pdf_and_toc(a_key, 2, [dict(level=2, title='11.1 计数原理、排列组合', page=1)])
        # Cross-column question 【1767】 spans left-bottom -> right-top on page 1.
        self.write_page_ocr(q_key, 1, [
            dict(block_label='paragraph_title', block_content='【1767】(2012·浙江)', block_bbox=[60, 860, 460, 895], block_order=1),
            dict(block_label='text', block_content='左栏前半部分题干', block_bbox=[60, 900, 480, 960], block_order=2),
            dict(block_label='text', block_content='右栏选项 A.60 B.66', block_bbox=[520, 60, 920, 140], block_order=3),
        ])
        # Answer page 1 ends with 【1767】 bottom right; page 2 has continuation at top + 【1768】 in one tall merged block with ocr_lines.
        self.write_page_ocr(a_key, 1, [
            dict(block_label='text', block_content='【1767】D解析：前半部分在第一页右下角', block_bbox=[520, 800, 920, 950], block_order=1),
        ])
        pages_dir = self.ocr_dir / 'books' / ocr_batch.book_slug(a_key) / 'pages'
        p2_payload = dict(
            book_key=a_key, page=2, dpi=150, width=1000, height=1000,
            model='PP-StructureV3', elapsed_sec=1.0,
            parsing_res_list=[
                dict(
                    block_label='text',
                    block_content='由分类加法计数原理得66种。\n【1768】A解法1：第一步安排老师',
                    block_bbox=[60, 60, 490, 600],
                    block_order=1,
                ),
            ],
            ocr_lines=[
                [65, 65, 480, 120, '由分类加法计数原理得66种。'],
                [65, 160, 480, 220, '【1768】A解法1：第一步安排老师'],
                [65, 240, 480, 590, '共有12种方案。'],
            ],
            md_text='由分类加法计数原理得66种。\n【1768】A解法1：第一步安排老师',
            updated_at='2026-12-17T08:00:00+08:00',
        )
        (pages_dir / 'p0002.json').write_text(json.dumps(p2_payload, ensure_ascii=False), encoding='utf-8')
        catalog.sync_catalog()

        expert_db.ingest_book_blocks(q_key)
        expert_db.ingest_book_blocks(a_key)
        expert_db.match_block_answers(q_key)

        q_detail = expert_db.get_block_expert(q_key, '001')
        self.assertEqual(len(q_detail['units']), 1)
        u_q = q_detail['units'][0]
        self.assertEqual(u_q['label'], '【1767】')
        self.assertEqual(len(u_q['regions']), 2)  # Left-bottom + right-top stitched!
        ans_meta = u_q['matched_answer']
        self.assertEqual(ans_meta['match_method'], 'companion_unit_exact')
        self.assertEqual(ans_meta['ans_page'], 1)
        self.assertEqual(ans_meta['ans_end_page'], 2)
        self.assertEqual(len(ans_meta['ans_regions']), 2)
        # Ensure 【1768】 continuation did not pollute 【1767】!
        self.assertNotIn('【1768】', ans_meta['ans_snippet'])

        a_units = expert_db.list_block_units(a_key, '001', unit_kind='answer')
        self.assertEqual([u['label'] for u in a_units], ['【1767】', '【1768】'])
        self.assertAlmostEqual(a_units[1]['regions'][0]['bbox_norm'][1], 0.14, delta=0.02)

        q_png = library.render_unit_image(u_q['unit_id'], dpi=144)
        a_png = library.render_unit_image(ans_meta['ans_unit_id'], dpi=144)
        self.assertTrue(q_png.startswith(b'\x89PNG'))
        self.assertTrue(a_png.startswith(b'\x89PNG'))
        with fitz.open(stream=a_png, filetype='png') as img_doc:
            self.assertGreater(img_doc[0].rect.height, 100)

        with library_api.create_server(port=0) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f'http://127.0.0.1:{server.server_port}'
                with urlopen(f'{base}/api/lib/unit-image?' + urlencode(dict(unit=ans_meta['ans_unit_id'], dpi=144))) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(resp.headers.get('Content-Type'), 'image/png')
                    self.assertTrue(resp.read().startswith(b'\x89PNG'))
                with self.assertRaises(HTTPError) as exc:
                    urlopen(f'{base}/api/lib/unit-image?unit=missing_unit')
                self.assertEqual(exc.exception.code, 404)
                exc.exception.close()
            finally:
                server.shutdown()
                thread.join(2)

    def test_status_empty_dead_pid_cards_and_api_cors(self):
        empty = expert_db.get_ocr_status()
        self.assertTrue(empty['ok'])
        self.assertFalse(empty['running'])
        self.assertEqual(expert_db.list_expert_cards('排列组合'), dict(topic='排列组合', cards=[]))

        self.ocr_dir.mkdir(parents=True, exist_ok=True)
        (self.ocr_dir / 'status.json').write_text(json.dumps(dict(running=True, pid=999999, done_pages=5, total_pages=10)), encoding='utf-8')
        stale = expert_db.get_ocr_status()
        self.assertFalse(stale['running'])
        self.assertEqual(stale['done_pages'], 5)

        key = '2027高考必刷题数学/狂K重难点'
        self.make_pdf_and_toc(key, 1, [dict(level=2, title='重难点45 特殊元素优先与捆绑插空', page=1)])
        catalog.sync_catalog()
        expert_db.upsert_expert_card(dict(
            book_key=key,
            block_id='001',
            topic='排列组合',
            role='topic_deep',
            difficulty=3,
            reading_order_rank=2,
            core_concepts=['特殊元素优先', '捆绑法', '插空法'],
            methods=['正难则反'],
            summary='有限制条件的排列组合核心方法',
            pitfall_notes='注意平均分组除阶乘',
            typical_problems=['例1：4个小组分配3地点'],
        ))
        shelf = library.plan_topic_shelf('排列组合 计数原理 二项式定理')
        self.assertTrue(shelf['books'])
        self.assertIn('概率与统计', shelf['detected_topics'])
        self.assertTrue(shelf['books'][0]['matched_blocks'][0]['has_expert_card'])

        with library_api.create_server(port=0) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f'http://127.0.0.1:{server.server_port}'
                with urlopen(Request(f'{base}/api/lib/expert/blocks?topic=%E6%8E%92%E5%88%97%E7%BB%84%E5%90%88',
                                     headers={'Origin': 'http://127.0.0.1:8792'})) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(resp.headers.get('Access-Control-Allow-Origin'), 'http://127.0.0.1:8792')
                    payload = json.load(resp)
                    self.assertEqual(len(payload['cards']), 1)
                    self.assertEqual(len(payload['blocks']), 1)
                with urlopen(f'{base}/api/lib/ocr-status') as resp:
                    self.assertEqual(json.load(resp)['done_pages'], 5)
                with urlopen(f'{base}/api/lib/expert/block?' + urlencode(dict(book=key, block='001'))) as resp:
                    detail = json.load(resp)
                    self.assertEqual(detail['card']['topic'], '排列组合')
                with self.assertRaises(HTTPError) as exc:
                    urlopen(f'{base}/api/lib/expert/block?' + urlencode(dict(book=key, block='999')))
                self.assertEqual(exc.exception.code, 404)
                exc.exception.close()
            finally:
                server.shutdown()
                thread.join(2)

    def test_qa_review_workflow_dual_routing_collision_and_persistence(self):
        # 1. Profiled dual-routing book (新高掌主书): inline 【例1.1】 + trailing 【变式1.1.1】 + masked ocr_lines.
        xgz_key = '新高掌（2026版3+3）/新高掌-测试分册'
        self.make_pdf_and_toc(
            xgz_key,
            3,
            [
                dict(level=2, title='1.1 函数的概念', page=1),
                dict(level=2, title='1.2 函数的单调性', page=2),
                dict(level=1, title='变式题参考答案', page=3),
            ],
            overlap='2|1.2 函数的单调性\n',
            mask='2|1.2 函数的单调性|0.5\n',
        )
        # Page 1: 【例1.1】 with inline 【解析】 + 【变式1.1.1】 (needs trailing answer).
        self.write_page_ocr(xgz_key, 1, [
            dict(block_label='text', block_content='【例1.1】求函数定义域\n【解析】由题意得 x>0。', block_bbox=[60, 100, 900, 320], block_order=1),
            dict(block_label='text', block_content='【变式1.1.1】已知 f(x)=x^2，求值域。', block_bbox=[60, 360, 900, 520], block_order=2),
        ])
        # Page 2: upper half belongs to 1.1, lower half belongs to 1.2 (with ocr_lines filtered by mask).
        pages_dir = self.ocr_dir / 'books' / ocr_batch.book_slug(xgz_key) / 'pages'
        p2 = dict(
            book_key=xgz_key, page=2, dpi=150, width=1000, height=1000,
            model='PP-StructureV3', elapsed_sec=1.0,
            parsing_res_list=[
                dict(block_label='text', block_content='【变式1.1.2】上半页题目', block_bbox=[60, 120, 900, 320], block_order=1),
                dict(block_label='text', block_content='【例1.2】下半页1.2例题\n【解析】单调递增。', block_bbox=[60, 620, 900, 820], block_order=2),
            ],
            ocr_lines=[
                [60, 120, 900, 200, '【变式1.1.2】上半页题目'],
                [60, 620, 900, 700, '【例1.2】下半页1.2例题'],
                [60, 720, 900, 800, '【解析】单调递增。'],
            ],
            md_text='【变式1.1.2】上半页题目\n【例1.2】下半页1.2例题\n【解析】单调递增。',
            updated_at='2026-12-20T12:00:00+08:00',
        )
        (pages_dir / 'p0002.json').write_text(json.dumps(p2, ensure_ascii=False), encoding='utf-8')
        # Page 3: trailing answers for 【变式1.1.1】 and 【变式1.1.2】.
        self.write_page_ocr(xgz_key, 3, [
            dict(block_label='text', block_content='【变式1.1.1】解析：值域为 [0,+∞)。\n【变式1.1.2】解析：上半页答案。', block_bbox=[60, 100, 900, 600], block_order=1),
        ])
        catalog.sync_catalog()

        expert_db.ingest_book_blocks(xgz_key)
        expert_db.match_block_answers(xgz_key)

        b1_units = expert_db.list_block_units(xgz_key, '001', unit_kind='question')
        b2_units = expert_db.list_block_units(xgz_key, '002', unit_kind='question')
        self.assertEqual([u['label'] for u in b1_units], ['例1.1', '变式1.1.1', '变式1.1.2'])
        self.assertEqual([u['label'] for u in b2_units], ['例1.2'])

        # Review workflow + HTTP API + persistence across rematch_book.
        book_view = expert_db.qa_review_book(xgz_key, status='all')
        self.assertEqual(book_view['summary']['questions'], 4)
        self.assertEqual(book_view['summary']['matched'], 4)

        target_q = next(it for it in book_view['items'] if it['block_id'] == '001' and it['label'] == '变式1.1.1')
        ans_units = expert_db.list_block_units(xgz_key, '003', unit_kind='answer')
        self.assertGreaterEqual(len(ans_units), 2)
        alt_ans = next(u for u in ans_units if u['label'] == '变式1.1.2')

        # Save manual override, verify it persists across rematch_book.
        saved = expert_db.save_qa_review(target_q['unit_id'], status='manual', override_ans_unit_id=alt_ans['unit_id'], note='人工核对改绑')
        self.assertTrue(saved['ok'])
        self.assertEqual(saved['item']['review_status'], 'manual')
        self.assertEqual(saved['item']['matched_answer']['ans_unit_id'], alt_ans['unit_id'])

        rematched = expert_db.rematch_book(xgz_key)
        self.assertTrue(rematched['ok'])
        after_view = expert_db.qa_review_book(xgz_key, status='manual')
        self.assertEqual(len(after_view['items']), 1)
        self.assertEqual(after_view['items'][0]['matched_answer']['ans_unit_id'], alt_ans['unit_id'])
        self.assertEqual(after_view['items'][0]['review_note'], '人工核对改绑')

        # HTTP endpoints check.
        with library_api.create_server(port=0) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f'http://127.0.0.1:{server.server_port}'
                with urlopen(f'{base}/api/lib/qa-review/overview') as resp:
                    ov = json.load(resp)
                    self.assertEqual(ov['totals']['books'], 1)
                    self.assertEqual(ov['totals']['manual'], 1)
                with urlopen(f'{base}/api/lib/qa-review/book?' + urlencode(dict(book=xgz_key, status='all'))) as resp:
                    bk = json.load(resp)
                    self.assertEqual(bk['summary']['questions'], 4)
                with urlopen(f'{base}/api/lib/qa-review/candidates?' + urlencode(dict(unit=target_q['unit_id']))) as resp:
                    cands = json.load(resp)
                    self.assertTrue(cands['candidates'])
                req = Request(
                    f'{base}/api/lib/qa-review/save',
                    data=json.dumps(dict(unit_id=target_q['unit_id'], status='confirmed', note='HTTP确认')).encode('utf-8'),
                    headers={'Content-Type': 'application/json'},
                    method='POST',
                )
                with urlopen(req) as resp:
                    res = json.load(resp)
                    self.assertTrue(res['ok'])
                    self.assertEqual(res['item']['review_status'], 'confirmed')
            finally:
                server.shutdown()
                thread.join(2)


if __name__ == '__main__':
    unittest.main()
