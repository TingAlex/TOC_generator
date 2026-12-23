import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import fitz

from tocgen import catalog, expert_db, library, library_api, logical_chunker, ocr_batch, paths, toc


class LogicalChunkerTests(unittest.TestCase):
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
        library._UNIT_IMAGE_CACHE.clear()

    def make_pdf_and_toc(self, key, pages, toc_entries, *, overlap=None, mask=None):
        pdf = paths.books_todo() / f'{key}.pdf'
        pdf.parent.mkdir(parents=True, exist_ok=True)
        with fitz.open() as doc:
            for _ in range(pages):
                doc.new_page(width=200, height=280)
            doc.save(pdf)
        toc.save(paths.toc_parsed_path(key), toc_entries)
        if overlap:
            paths.boundary_overlap_path(key).write_text(overlap, encoding='utf-8')
        if mask:
            paths.boundary_mask_path(key).write_text(mask, encoding='utf-8')

    def write_page_ocr(self, key, page, items, ocr_lines=None, width=1000, height=1000):
        pages_dir = self.ocr_dir / 'books' / ocr_batch.book_slug(key) / 'pages'
        pages_dir.mkdir(parents=True, exist_ok=True)
        payload = dict(
            book_key=key, page=page, dpi=150, width=width, height=height,
            model='PP-StructureV3', elapsed_sec=1.0,
            parsing_res_list=items,
            ocr_lines=ocr_lines or [],
            md_text='\n'.join(str(i.get('block_content', '')) for i in items),
            updated_at='2026-12-20T21:00:00+08:00',
        )
        (pages_dir / f'p{page:04d}.json').write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')

    def test_atomizer_mask_filter_and_intra_atom_split(self):
        key = '2027数学真题分类全刷2000/2000题答案'
        self.make_pdf_and_toc(
            key, 2,
            [dict(level=2, title='1.1 集合', page=1), dict(level=2, title='1.2 逻辑', page=2)],
            overlap='2|1.2 逻辑\n',
            mask='2|1.2 逻辑|0.5\n',
        )
        self.write_page_ocr(
            key, 1,
            [dict(
                block_label='text',
                block_content='【1】A 解析：第一题\n【2】B 解析：第二题',
                block_bbox=[50, 100, 480, 400],
                block_order=1,
            )],
            ocr_lines=[
                [55, 105, 470, 160, '【1】A 解析：第一题'],
                [55, 170, 470, 220, '补充一行'],
                [55, 250, 470, 310, '【2】B 解析：第二题'],
                [55, 320, 470, 390, '收尾一行'],
            ],
        )
        self.write_page_ocr(
            key, 2,
            [
                dict(block_label='text', block_content='【3】C 上半页属于1.1', block_bbox=[50, 100, 480, 260], block_order=1),
                dict(block_label='text', block_content='【4】D 下半页属于1.2', block_bbox=[50, 680, 480, 820], block_order=2),
            ],
        )
        catalog.sync_catalog()
        _, atoms = logical_chunker.extract_block_atoms(key, '001')
        self.assertEqual(len(atoms), 3)
        self.assertIn('【1】', atoms[0]['text'])
        self.assertIn('【2】', atoms[1]['text'])
        self.assertIn('【3】', atoms[2]['text'])
        self.assertLess(atoms[0]['bbox_norm'][3], atoms[1]['bbox_norm'][1])

    def test_build_regions_splits_on_intervening_chunk(self):
        atoms = {
            0: dict(id=0, rel_page=1, pdf_page=1, label='text', bbox_norm=[0.1, 0.1, 0.9, 0.2], text='A1'),
            1: dict(id=1, rel_page=1, pdf_page=1, label='text', bbox_norm=[0.1, 0.3, 0.9, 0.45], text='B1'),
            2: dict(id=2, rel_page=1, pdf_page=1, label='figure_title', bbox_norm=[0.1, 0.5, 0.4, 0.54], text='A2'),
        }
        regs = logical_chunker.build_regions(atoms, [0, 2], layout_mode='single', other_atom_ids={1})
        self.assertEqual(len(regs), 2)
        self.assertAlmostEqual(regs[0]['bbox_norm'][3], 0.2)
        self.assertAlmostEqual(regs[1]['bbox_norm'][1], 0.5)

    def test_validate_and_repair_attaches_tiny_figure_and_header(self):
        atoms = [
            dict(id=0, rel_page=1, pdf_page=1, label='header', bbox_norm=[0.1, 0.02, 0.4, 0.05], text='第1章'),
            dict(id=1, rel_page=1, pdf_page=1, label='text', bbox_norm=[0.1, 0.1, 0.9, 0.3], text='【例1.1】如图1-4所示'),
            dict(id=2, rel_page=1, pdf_page=1, label='figure_title', bbox_norm=[0.6, 0.6, 0.7, 0.63], text='图1-4'),
        ]
        raw = [dict(chunk_type='worked_example', label='例1.1', title='测试', atom_ids=[1], parts=[dict(role='stem', atom_ids=[1])])]
        cleaned, diag = logical_chunker.validate_and_repair(raw, atoms, allow_force=False)
        self.assertFalse(diag['needs_retry'])
        self.assertEqual(sorted(diag['repaired']), [0, 2])
        all_ids = sorted(a for c in cleaned for a in c['atom_ids'])
        self.assertEqual(all_ids, [0, 1, 2])
        ex = next(c for c in cleaned if c['chunk_type'] == 'worked_example')
        self.assertEqual(ex['atom_ids'], [1, 2])
        self.assertIn('auto_repaired', ex['audit_flags'])

    def test_sliding_window_db_crud_render_and_http_api(self):
        key = '新高掌（2026版3+3）/新高掌-测试分册'
        self.make_pdf_and_toc(key, 8, [dict(level=2, title='1.1 平行', page=1)])
        for p in range(1, 9):
            self.write_page_ocr(key, p, [
                dict(block_label='text', block_content=f'【例1.{p}】第{p}页题干', block_bbox=[80, 100, 900, 320], block_order=1),
                dict(block_label='text', block_content=f'【解析】第{p}页解析', block_bbox=[80, 360, 900, 620], block_order=2),
            ])
        catalog.sync_catalog()
        expert_db.ingest_book_blocks(key)

        calls = []
        def fake_caller(*, window_atoms, **kwargs):
            calls.append([a['id'] for a in window_atoms])
            # Group each page's two atoms into one worked_example
            by_p = {}
            for a in window_atoms:
                by_p.setdefault(a['rel_page'], []).append(a['id'])
            return [
                dict(
                    chunk_type='worked_example',
                    label=f'例1.{p}',
                    title=f'第{p}题',
                    atom_ids=ids,
                    parts=[dict(role='stem', atom_ids=ids[:1]), dict(role='solution', atom_ids=ids[1:])],
                )
                for p, ids in sorted(by_p.items())
            ]

        res = logical_chunker.chunk_block(key, '001', caller=fake_caller)
        self.assertGreaterEqual(len(calls), 2)
        self.assertEqual(res['chunks'], 8)
        self.assertEqual(res['atoms'], 16)

        book_view = expert_db.chunk_review_book(key)
        self.assertEqual(book_view['summary']['chunks'], 8)
        self.assertEqual(book_view['summary']['examples'], 8)
        first = book_view['items'][0]
        second = book_view['items'][1]
        self.assertEqual(first['next_chunk_id'], second['chunk_id'])

        # Render PNG for chunk & part
        png = library.render_chunk_image(first['chunk_id'], dpi=120)
        self.assertTrue(png.startswith(b'\x89PNG'))
        stem_png = library.render_chunk_image(first['chunk_id'], dpi=120, part_role='stem')
        self.assertTrue(stem_png.startswith(b'\x89PNG'))

        # Merge first two chunks, then split back
        merged = expert_db.merge_chunks(first['chunk_id'], second['chunk_id'])
        self.assertTrue(merged['ok'])
        self.assertEqual(merged['summary']['chunks'], 7)
        self.assertEqual(len(merged['item']['atom_ids']), 4)

        split_res = expert_db.split_chunk(first['chunk_id'], merged['item']['atom_ids'][2])
        self.assertTrue(split_res['ok'])
        self.assertEqual(split_res['summary']['chunks'], 8)

        # HTTP endpoints check
        with library_api.create_server(port=0) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f'http://127.0.0.1:{server.server_port}'
                with urlopen(f'{base}/api/lib/chunks/overview') as resp:
                    ov = json.load(resp)
                    self.assertEqual(ov['totals']['chunked_blocks'], 1)
                with urlopen(f'{base}/api/lib/chunks/book?' + urlencode(dict(book=key))) as resp:
                    bk = json.load(resp)
                    self.assertEqual(bk['total'], 8)
                with urlopen(f'{base}/api/lib/chunks/overlay?' + urlencode(dict(book=key, block='001', page=1))) as resp:
                    ovl = json.load(resp)
                    self.assertEqual(len(ovl['chunks']), 1)
                with urlopen(f'{base}/api/lib/chunk-image?' + urlencode(dict(chunk=first['chunk_id'], dpi=120))) as resp:
                    self.assertEqual(resp.headers.get('Content-Type'), 'image/png')
                    self.assertTrue(resp.read().startswith(b'\x89PNG'))
                req = Request(
                    f'{base}/api/lib/chunks/update',
                    data=json.dumps(dict(chunk_id=first['chunk_id'], review_status='confirmed', review_note='OK')).encode('utf-8'),
                    headers={'Content-Type': 'application/json'},
                    method='POST',
                )
                with urlopen(req) as resp:
                    upd = json.load(resp)
                    self.assertTrue(upd['ok'])
                    self.assertEqual(upd['item']['review_status'], 'confirmed')
                # Interactive scene + region editing APIs
                with urlopen(f'{base}/api/lib/chunks/scene?' + urlencode(dict(book=key, block='001'))) as resp:
                    sc = json.load(resp)
                    self.assertEqual(len(sc['chunks']), 8)
                    self.assertEqual(len(sc['atoms']), 16)
                    cid0 = sc['chunks'][0]['chunk_id']
                req = Request(
                    f'{base}/api/lib/chunks/update-region',
                    data=json.dumps(dict(chunk_id=cid0, region_index=0, bbox_norm=[0.05, 0.08, 0.92, 0.65])).encode('utf-8'),
                    headers={'Content-Type': 'application/json'},
                    method='POST',
                )
                with urlopen(req) as resp:
                    ur = json.load(resp)
                    self.assertTrue(ur['ok'])
                    self.assertEqual(ur['item']['regions'][0]['bbox_norm'], [0.05, 0.08, 0.92, 0.65])
                req = Request(
                    f'{base}/api/lib/chunks/add-region',
                    data=json.dumps(dict(chunk_id=cid0, rel_page=2, bbox_norm=[0.1, 0.1, 0.5, 0.25])).encode('utf-8'),
                    headers={'Content-Type': 'application/json'},
                    method='POST',
                )
                with urlopen(req) as resp:
                    ar = json.load(resp)
                    self.assertEqual(len(ar['item']['regions']), 2)
                req = Request(
                    f'{base}/api/lib/chunks/delete-region',
                    data=json.dumps(dict(chunk_id=cid0, region_index=1)).encode('utf-8'),
                    headers={'Content-Type': 'application/json'},
                    method='POST',
                )
                with urlopen(req) as resp:
                    dr = json.load(resp)
                    self.assertFalse(dr['deleted'])
                    self.assertEqual(len(dr['item']['regions']), 1)
                # Manual region create + atom create (detaches from existing) + merge-many + delete
                req = Request(
                    f'{base}/api/lib/chunks/create',
                    data=json.dumps(dict(book=key, block='001', chunk_type='method_summary', label='手绘总结',
                                         manual_region=dict(rel_page=1, bbox_norm=[0.1, 0.7, 0.8, 0.9]))).encode('utf-8'),
                    headers={'Content-Type': 'application/json'},
                    method='POST',
                )
                with urlopen(req) as resp:
                    cr = json.load(resp)
                    manual_cid = cr['item']['chunk_id']
                    self.assertEqual(cr['summary']['chunks'], 9)
                req = Request(
                    f'{base}/api/lib/chunks/create',
                    data=json.dumps(dict(book=key, block='001', chunk_type='worked_example', label='重组',
                                         atom_ids=[0])).encode('utf-8'),
                    headers={'Content-Type': 'application/json'},
                    method='POST',
                )
                with urlopen(req) as resp:
                    cr2 = json.load(resp)
                    self.assertEqual(cr2['item']['atom_ids'], [0])
                    reorg_cid = cr2['item']['chunk_id']
                req = Request(
                    f'{base}/api/lib/chunks/append-atoms',
                    data=json.dumps(dict(chunk_id=reorg_cid, atom_ids=[1])).encode('utf-8'),
                    headers={'Content-Type': 'application/json'},
                    method='POST',
                )
                with urlopen(req) as resp:
                    ap = json.load(resp)
                    self.assertEqual(ap['item']['atom_ids'], [0, 1])
                req = Request(
                    f'{base}/api/lib/chunks/merge-many',
                    data=json.dumps(dict(chunk_ids=[reorg_cid, manual_cid])).encode('utf-8'),
                    headers={'Content-Type': 'application/json'},
                    method='POST',
                )
                with urlopen(req) as resp:
                    mm = json.load(resp)
                    self.assertTrue(mm['ok'])
                    self.assertEqual(len(mm['removed_chunk_ids']), 1)
                req = Request(
                    f'{base}/api/lib/chunks/delete',
                    data=json.dumps(dict(chunk_id=mm['item']['chunk_id'])).encode('utf-8'),
                    headers={'Content-Type': 'application/json'},
                    method='POST',
                )
                with urlopen(req) as resp:
                    dl = json.load(resp)
                    self.assertTrue(dl['ok'])
            finally:
                server.shutdown()
                thread.join(2)


if __name__ == '__main__':
    unittest.main()
