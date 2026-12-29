"""HTTP integration and PDF pixel tests; every book lives in a temporary root."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import contextlib
import io
import json
from pathlib import Path
import re
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import fitz

from tocgen import boundary, mask_auto as ma, mask_review as mr, paths, split, split_plan
from tocgen.cli import boundaries as cli


def band(cut=.5, top=.1, bottom=.9, left=0, right=1):
    return dict(frame_x=[left, right], vlines=[], cols=[dict(top=top, bottom=bottom)],
                hcuts=[dict(col=0, y=cut)], owners=[0, 1], patches=[])


def rect_line(page, title, spec):
    def fmt(rs):
        return ';'.join(','.join(str(v) for v in r) for r in rs) or '-'
    return f'{page}|{title}|rects|{fmt(spec.pdf1_last)}|{fmt(spec.pdf2_first)}\n'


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
        p = patch.object(mr.registry, 'load', return_value={'系列/测试.pdf': {'offset': 1}})
        p.start()
        self.addCleanup(p.stop)
        self.book = '系列/测试'
        self.make_book(self.book)
        self.export_dir = self.root / 'export'
        self.index_db = self.root / 'math_search.db'
        self.app = mr.ReviewApp(cache_size=2, export_dir=self.export_dir, index_db_path=self.index_db)
        self.server = mr.create_server(port=0, app=self.app)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .01})
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def stop_server(self):
        self.server.shutdown()
        self.thread.join(timeout=5)
        self.server.server_close()

    def make_book(self, book, source=True, report=True):
        paths.work_dir(book).mkdir(parents=True, exist_ok=True)
        paths.boundaries_dir(book).mkdir(parents=True, exist_ok=True)
        paths.toc_parsed_path(book).write_text('1|上一节|0\n2|纵向边界|1\n2|双页边界|2\n2|第三边界|3\n', encoding='utf-8')
        paths.boundary_overlap_path(book).write_text('# 共用页注释\n1|纵向边界\n# 中间注释\n2|双页边界\n3|第三边界\n999|历史条目\n', encoding='utf-8')
        if source:
            pdf = paths.books_todo() / f'{book}.pdf'
            pdf.parent.mkdir(parents=True, exist_ok=True)
            with fitz.open() as doc:
                for width, height in [(300, 500), (300, 500), (800, 500), (300, 500)]:
                    p = doc.new_page(width=width, height=height)
                    for y in (.05, .2, .45, .65, .9):
                        p.draw_rect(fitz.Rect(width*.1, height*y, width*.9, height*(y+.02)), color=None, fill=(0, 0, 0))
                doc.save(pdf)
        self.portrait = split.MaskSpec.band(.5, .1, .9)
        self.spread = split.MaskSpec(((.005, .4, .496, .9), (.504, .12, .995, .92)), ((.005, .1, .496, .4),))
        paths.boundary_mask_path(book).write_text('# 用户自定义注释\n\n1|纵向边界|.5|.1|.9\n'+rect_line(2, '双页边界', self.spread)+'3|第三边界|.6\n', encoding='utf-8')
        if report:
            items = []
            for n, title, spec in [(1, '纵向边界', self.portrait), (2, '双页边界', self.spread)]:
                items.append(dict(page=n, title=title, rects={s: getattr(spec, s) for s in ('pdf1_last', 'pdf2_first')}, low_confidence=n==1, reasons=['near_top'] if n==1 else []))
            self.write_json('mask_report.json', {'items': items}, book)

    def write_json(self, name, value, book=None):
        p = paths.boundaries_dir(book or self.book) / name
        p.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')

    def read_json(self, name):
        return json.loads((paths.boundaries_dir(self.book)/name).read_text(encoding='utf-8'))

    def request(self, path, data=None, expected=200, headers=None):
        req = Request(self.base+path, data=json.dumps(data).encode() if data is not None else None,
                      headers=headers or ({'Content-Type': 'application/json'} if data is not None else {}))
        try:
            response = urlopen(req, timeout=10)
        except HTTPError as e:
            response = e
        with response:
            body = response.read()
            self.assertEqual(response.status, expected, body)
            return json.loads(body) if 'application/json' in response.headers.get('Content-Type', '') else body

    def detail(self):
        return self.request('/api/book?'+urlencode({'book': self.book}))

    def save(self, pdf_page=2, **changes):
        return self.request('/api/save-page', dict(book=self.book, pdf_page=pdf_page, **changes))

    def files(self):
        ps = [paths.boundary_mask_path(self.book), paths.boundary_overlap_path(self.book),
              paths.boundaries_dir(self.book)/'review_state.json', paths.boundaries_dir(self.book)/'review_pages.json']
        return {p: p.read_bytes() if p.exists() else None for p in ps}

    def same_page_book(self):
        paths.toc_parsed_path(self.book).write_text('2|A|1\n2|B|1\n2|C|1\n', encoding='utf-8')
        paths.boundary_overlap_path(self.book).write_text('# 无跨页边界\n', encoding='utf-8')
        g = band()
        g['hcuts'] = [dict(col=0, y=.35), dict(col=0, y=.65)]
        g['owners'] = [0, 1, 2]
        specs = mr.compile_page(g, 2)
        paths.boundary_mask_path(self.book).write_text('# 三节共页\n'+rect_line(1, 'B', specs[0])+rect_line(1, 'C', specs[1]), encoding='utf-8')
        return g, specs

    def test_empty_review_can_discover_starts_without_committing_other_pages(self):
        paths.boundary_overlap_path(self.book).write_text('', encoding='utf8')
        paths.boundary_mask_path(self.book).write_text('', encoding='utf8')
        self.write_json('review_pages.json', {'version':2,'pages':{},'book_status':'done'})
        self.assertEqual(self.app.book(self.book)['pages'], [])
        d = self.app.review_starts(self.book)
        self.assertEqual(len(d['pages']),3)
        self.assertEqual(d['status'],'not_started')
        self.app.update('save-page',dict(book=self.book,pdf_page=2,confirmed=True))
        self.assertEqual(len(mr.split.load_boundary_mask(self.book)),1)
        self.assertEqual(len(mr.split.load_boundary_overlap(self.book)),1)
        self.assertEqual(len(self.app.book(self.book)['pages']),3)

    def test_books_page_metadata_offsets_and_new_state(self):
        self.make_book('missing', source=False)
        self.make_book('no-report', report=False)
        result = self.request('/api/books')
        self.assertEqual(result['data_dir'], str(self.root))
        self.assertEqual({b['book'] for b in result['books']}, {self.book, 'no-report'})
        d = self.detail()
        self.assertEqual((d['status'], d['total_pages']), ('not_started', 4))
        a, b, c = d['pages']
        self.assertEqual((a['pdf_page'], a['printed_page'], a['sections']), (2, 1, ['上一节', '纵向边界']))
        self.assertEqual((a['page_width'], a['page_height'], a['landscape']), (300, 500, False))
        self.assertTrue(b['landscape'])
        self.assertTrue(c['low_confidence'])
        self.assertEqual(c['geometry']['cols'], [dict(top=0, bottom=1)])
        self.assertEqual(d['page_toc']['2'], ['纵向边界'])
        self.assertEqual(self.read_json('review_pages.json')['version'], 2)

    def test_compile_classic_insets_empty_side_and_persistence(self):
        self.detail()
        g = band(.62, .07, .93)
        r = self.save(geometry=g, confirmed=True)
        self.assertEqual(r['book_summary']['confirmed'], 1)
        self.assertEqual(split.load_boundary_mask(self.book)[(1, '纵向边界')], split.MaskSpec.band(.62, .07, .93))
        text = paths.boundary_mask_path(self.book).read_text(encoding='utf-8')
        self.assertTrue(text.startswith('# 用户自定义注释\n\n'))
        self.assertIn('1|纵向边界|0.6200|0.0700|0.9300', text)
        g['frame_x'] = [.08, .92]
        self.save(geometry=g)
        self.assertIn('1|纵向边界|rects|', paths.boundary_mask_path(self.book).read_text(encoding='utf-8'))
        g['owners'] = [0, 0]
        self.save(geometry=g)
        spec1 = split.load_boundary_mask(self.book)[(1, '纵向边界')]
        self.assertEqual(spec1.pdf1_last, ())
        self.assertTrue(spec1.exclude_next)
        self.assertIn('1|纵向边界|all_prev', paths.boundary_mask_path(self.book).read_text(encoding='utf-8'))
        self.assertEqual(mr.ReviewApp().book(self.book)['pages'][0]['geometry'], g)
        # On a 1-page terminal section (can_exclude_next=False), [0, 0] keeps |rects|-| without excluding B.
        self.save(pdf_page=4, geometry=g)
        spec3 = split.load_boundary_mask(self.book)[(3, '第三边界')]
        self.assertEqual(spec3.pdf1_last, ())
        self.assertFalse(spec3.exclude_next)
        self.assertIn('3|第三边界|rects|-|', paths.boundary_mask_path(self.book).read_text(encoding='utf-8'))

    def test_three_section_same_page_split_keeps_only_each_owner(self):
        g, specs = self.same_page_book()
        d = self.detail()
        self.assertEqual(len(d['pages']), 1)
        self.assertEqual(d['pages'][0]['sections'], ['A', 'B', 'C'])
        self.assertTrue(all(b['same_page'] for b in d['pages'][0]['boundaries']))
        self.save(geometry=g, confirmed=True)
        self.assertEqual(split.load_boundary_mask(self.book), {(1, 'B'): specs[0], (1, 'C'): specs[1]})
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(split.run_split(self.book, offset=1), 4)  # includes front matter
        output = sorted(p for p in paths.split_root(self.book).rglob('*.pdf') if not p.name.startswith('000-'))
        self.assertEqual(len(output), 3)
        for owner, pdf in enumerate(output):
            with fitz.open(pdf) as doc:
                # The shared page is the first page of every section.
                pix = doc[0].get_pixmap(alpha=False)
                for block, y in enumerate((.2, .45, .65)):
                    pixel = pix.pixel(round(.2*pix.width), round((y+.01)*pix.height))
                    self.assertEqual(pixel, (0, 0, 0) if owner == block else (255, 255, 255), (owner, block, pixel))
        # Same-page empty sides never remove overlap keys or the boundary.
        g['owners'] = [2, 2, 2]
        self.save(geometry=g)
        self.assertEqual(len(self.detail()['pages'][0]['boundaries']), 2)
        self.assertEqual(self.read_json('review_pages.json')['removed_keys'], [])

    def test_validation_400_leaves_all_files_unchanged(self):
        self.detail()
        good = band()
        cases = []
        for change in [dict(frame_x=[.5, .5]), dict(frame_x=[-.00001, 1]), dict(vlines=[.5], cols=good['cols']),
                       dict(vlines=[.5, .4]), dict(vlines=[.02]), dict(vlines=[.4, .4499]),
                       dict(cols=[dict(top=.7, bottom=.2)]), dict(owners=[True, 1]), dict(owners=[0, 2]),
                       dict(owners=[0]), dict(hcuts=[dict(col=True, y=.5)]), dict(hcuts=[dict(col=1, y=.5)]),
                       dict(hcuts=[dict(col=0, y=.103)]), dict(hcuts=[dict(col=0, y=.897)]),
                       dict(hcuts=[dict(col=0, y=.5), dict(col=0, y=.5059)], owners=[0, 0, 1]),
                       dict(frame_x=[0, float('nan')]), dict(frame_x=[0, float('inf')]), dict(frame_x=[False, 1])]:
            cases.append(dict(geometry={**good, **change}))
        cases += [dict(note=1), dict(confirmed=1), dict(pdf_page=True), dict(pdf_page=2.0),
                  dict(pdf_page=999), dict(book='../escape'), dict(geometry=[])]
        old = self.files()
        for change in cases:
            with self.subTest(change=change):
                self.request('/api/save-page', {'book': self.book, 'pdf_page': 2, **change}, expected=400)
                self.assertEqual(self.files(), old)
        self.request('/api/reset-page', dict(book=self.book, pdf_page=999), expected=400)
        self.request('/unknown', expected=404)
        self.request('/api/save-item', {}, expected=404)

    def test_invalid_first_save_does_not_create_migration(self):
        before = self.files()
        self.request('/api/save-page', dict(book=self.book, pdf_page=2, geometry={**band(), 'owners':[0, 5]}), expected=400)
        self.assertEqual(self.files(), before)

    def test_patch_validation_and_invalid_first_save_never_mutates_files(self):
        bad = [None, {}, [None], [dict(role='common')]]
        with self.assertRaises(ValueError):
            mr.geometry({**band(), 'patches': [dict(rect=(.1,.1,.2,.2), role='common')]}, 1)
        for rect in ([.4,.1,.2,.2], [.1,.3,.2,.2], [.1,.1,.1039,.2],
                     [.1,.1,.2,.1039], [-.1,.1,.2,.2], [.1,.1,1.01,.2],
                     [.1,.1,float('nan'),.2], [True,.1,.2,.2], [.1,.2,.3]):
            bad.append([dict(rect=rect, role='common')])
        for role in ('invalid', True, False, -1, 2, 0.0, None, [], {}):
            bad.append([dict(rect=[.1,.1,.2,.2], role=role)])
        before = self.files()  # In particular, review_pages.json does not exist yet.
        for patches in bad:
            with self.subTest(patches=patches):
                g = {**band(), 'patches': patches}
                with self.assertRaises(ValueError):
                    mr.geometry(g, 1)
                self.request('/api/save-page', dict(book=self.book, pdf_page=2, geometry=g), expected=400)
                self.assertEqual(self.files(), before)
        g = band()
        # A patch can introduce an owner that is absent from the base blocks.
        g['owners'] = [0, 0]
        g['patches'] = [dict(rect=[.123456,.2,.4,.5], role=role)
                        for role in ('common', 'none', 0, 1)]
        saved = self.save(geometry=g)['page']['geometry']
        self.assertEqual(saved, mr.geometry(g, 1))
        self.assertEqual(saved['patches'][0]['rect'][0], .1235)
        self.assertIn('|rects|', paths.boundary_mask_path(self.book).read_text(encoding='utf-8'))

    def test_legacy_geometry_without_patches_loads_and_compares_unedited(self):
        p = self.detail()['pages'][0]
        self.assertEqual(p['geometry']['patches'], [])
        self.assertEqual(p['auto_geometry']['patches'], [])
        state = self.read_json('review_pages.json')
        for saved in state['pages'].values():
            saved['geometry'].pop('patches')
        self.write_json('review_pages.json', state)
        p = self.detail()['pages'][0]
        self.assertEqual(p['geometry'], p['auto_geometry'])
        self.assertEqual(p['geometry']['patches'], [])
        self.save(note='兼容旧文件')
        self.assertFalse(self.read_json('review_state.json')['items'][0]['edited'])
        for saved in self.read_json('review_pages.json')['pages'].values():
            self.assertEqual(saved['geometry']['patches'], [])

    def test_patch_effective_owners_remove_and_restore_cross_page_overlap(self):
        g = band()
        g['patches'] = [dict(rect=[0,.1,1,.5], role=1)]
        self.assertEqual(mr.effective_owners(g, 1), {1})
        self.save(geometry=g)
        key = (1, '纵向边界')
        self.assertNotIn(key, split.load_boundary_overlap(self.book))
        self.assertEqual(self.read_json('review_pages.json')['removed_keys'], [[*key]])
        g['patches'].append(dict(rect=[.2,.2,.4,.3], role=0))
        self.assertEqual(mr.effective_owners(g, 1), {0, 1})
        self.save(geometry=g)
        self.assertIn(key, split.load_boundary_overlap(self.book))
        self.assertEqual(self.read_json('review_pages.json')['removed_keys'], [])

    def test_three_section_patch_visibility_through_run_split(self):
        g, _ = self.same_page_book()
        g['patches'] = [dict(rect=[.2,.42,.35,.49], role='common'),
                        dict(rect=[.4,.18,.5,.25], role='none'),
                        dict(rect=[.4,.42,.8,.49], role=0),
                        dict(rect=[.6,.42,.7,.49], role=2)]
        self.save(geometry=g)
        self.assertEqual(list(split.load_boundary_mask(self.book).values()), mr.compile_page(g, 2))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(split.run_split(self.book, offset=1), 4)
        output = sorted(p for p in paths.split_root(self.book).rglob('*.pdf') if not p.name.startswith('000-'))
        # The fixture has dark strips at y=.20, .45 and .65 on the shared page.
        points = [(.15,.21,{0}), (.45,.21,set()),
                  (.25,.46,{0,1,2}), (.15,.46,{1}),
                  (.45,.46,{0}), (.65,.46,{2}), (.75,.46,{0}),
                  (.15,.66,{2})]
        self.assertEqual(len(output), 3)
        for owner, pdf in enumerate(output):
            with fitz.open(pdf) as doc:
                pix = doc[0].get_pixmap(alpha=False)
                for x,y,visible in points:
                    self.assertEqual(pix.pixel(round(x*pix.width), round(y*pix.height)),
                                     (0,0,0) if owner in visible else (255,255,255),
                                     (owner,x,y,visible))

    def test_migration_truth_joined_notes_confirmed_and_removed_snapshots(self):
        g, _ = self.same_page_book()
        self.write_json('review_state.json', {'version':1, 'items':[
            dict(page=1, title='B', reviewed=True, note='第一条', geometry={'rects': {}}),
            dict(page=1, title='C', reviewed=True, note='第二条')]})
        p = self.detail()['pages'][0]
        self.assertEqual(p['geometry'], g)
        self.assertTrue(p['confirmed'])
        self.assertEqual(p['note'], '第一条\n第二条')
        # Start a separate legacy book whose last shared boundary was removed.
        self.make_book('removed')
        paths.toc_parsed_path('removed').write_text('2|Old|1\n2|New|2\n', encoding='utf-8')
        paths.boundary_overlap_path('removed').write_text('# removed\n', encoding='utf-8')
        paths.boundary_mask_path('removed').write_text('# kept\n', encoding='utf-8')
        snapshot = {'2|New': dict(page=2, title='New', reviewed=False, note='旧移除备注', geometry={})}
        self.write_json('review_state.json', {'items':[], 'removed':snapshot}, 'removed')
        p = self.request('/api/book?book=removed')['pages'][0]
        self.assertTrue(p['confirmed'])
        self.assertEqual(set(p['geometry']['owners']), {1})
        self.assertEqual(p['note'], '旧移除备注')
        state = json.loads((paths.boundaries_dir('removed')/'review_pages.json').read_text(encoding='utf-8'))
        self.assertEqual(state['removed_keys'], [[2, 'New']])
        self.request('/api/save-page', dict(book='removed', pdf_page=2, note='新备注'))
        self.assertEqual(json.loads((paths.boundaries_dir('removed')/'review_state.json').read_text(encoding='utf-8'))['removed'], snapshot)
        self.assertIn('removed', [b['book'] for b in self.request('/api/books')['books']])

    def test_partially_reviewed_page_migrates_unconfirmed(self):
        self.same_page_book()
        self.write_json('review_state.json', {'items':[dict(page=1, title='B', reviewed=True)]})
        self.assertFalse(self.detail()['pages'][0]['confirmed'])

    def test_skipped_legacy_survives_other_saves_and_note_until_geometry_edit(self):
        text = paths.boundary_mask_path(self.book).read_text(encoding='utf-8').replace('3|第三边界|.6', '# skipped: 3|第三边界')
        paths.boundary_mask_path(self.book).write_text(text, encoding='utf-8')
        self.write_json('review_state.json', {'items':[dict(page=3, title='第三边界', skipped=True, reviewed=True)]})
        p = self.detail()['pages'][2]
        self.assertEqual(p['geometry']['hcuts'], [])
        self.assertEqual(p['geometry']['owners'], [0])
        self.save(note='别页备注')
        self.save(4, note='跳过备注')
        self.assertIn('# skipped: 3|第三边界', paths.boundary_mask_path(self.book).read_text(encoding='utf-8'))
        self.save(4, geometry=p['geometry'])
        self.assertNotIn('# skipped: 3|第三边界', paths.boundary_mask_path(self.book).read_text(encoding='utf-8'))
        self.assertIn((3, '第三边界'), split.load_boundary_mask(self.book))

    def test_skipped_with_report_uses_only_auto_frame_until_reset(self):
        path=paths.boundary_mask_path(self.book)
        path.write_text(path.read_text(encoding='utf-8').replace('1|纵向边界|.5|.1|.9', '# skipped: 1|纵向边界'), encoding='utf-8')
        p=self.detail()['pages'][0]
        self.assertEqual(p['geometry']['hcuts'], [])
        self.assertEqual(p['geometry']['owners'], [0])
        self.assertEqual(p['geometry']['cols'], [dict(top=.1,bottom=.9)])
        self.assertEqual(p['auto_geometry']['hcuts'], [dict(col=0,y=.5)])
        reset=self.request('/api/reset-page',dict(book=self.book,pdf_page=2))
        self.assertEqual(reset['page']['geometry'],band())
        self.assertNotIn('# skipped: 1|纵向边界',path.read_text(encoding='utf-8'))

    def test_whole_page_next_removes_overlap_then_owner_zero_restores_in_order(self):
        self.detail()
        g=band()
        g['owners']=[1, 1]
        r=self.save(geometry=g, confirmed=True)
        key=(1, '纵向边界')
        self.assertNotIn(key, split.load_boundary_overlap(self.book))
        self.assertEqual(self.read_json('review_pages.json')['removed_keys'], [[1, '纵向边界']])
        self.assertEqual(len(self.detail()['pages']), 3)
        g['owners']=[0, 1]
        self.save(geometry=g)
        self.assertIn(key, split.load_boundary_overlap(self.book))
        self.assertEqual(self.read_json('review_pages.json')['removed_keys'], [])
        lines=paths.boundary_overlap_path(self.book).read_text(encoding='utf-8').splitlines()
        self.assertIn('# 共用页注释', lines)
        self.assertIn('# 中间注释', lines)
        self.assertEqual([int(s.split('|')[0]) for s in lines if s and not s.startswith('#')], [1, 2, 3, 999])

    def test_whole_page_prev_transitions_reload_and_can_exclude_next(self):
        d = self.detail()
        self.assertEqual([p['can_exclude_next'] for p in d['pages']], [True, True, False])
        key = (1, '纵向边界')
        # Transition cycle: 整页归 B -> 整页归 A -> 整页归 B -> reset
        g = band()
        g['owners'] = [1, 1]
        self.save(geometry=g, confirmed=True)
        self.assertNotIn(key, split.load_boundary_overlap(self.book))
        self.assertEqual(self.read_json('review_pages.json')['removed_keys'], [[1, '纵向边界']])

        g_prev = dict(frame_x=[0, 1], vlines=[], cols=[dict(top=.1, bottom=.9)], hcuts=[], owners=[0], patches=[])
        self.save(geometry=g_prev, confirmed=True)
        self.assertIn(key, split.load_boundary_overlap(self.book))
        self.assertEqual(self.read_json('review_pages.json')['removed_keys'], [])
        self.assertEqual(split.load_boundary_mask(self.book)[key], split.MaskSpec(exclude_next=True))
        self.assertIn('1|纵向边界|all_prev', paths.boundary_mask_path(self.book).read_text(encoding='utf-8'))

        # Verify cold reload from boundary_mask.txt without review_pages.json
        (paths.boundaries_dir(self.book) / 'review_pages.json').unlink()
        reloaded = mr.ReviewApp().book(self.book, migrate=False)['pages'][0]
        self.assertTrue(reloaded['can_exclude_next'])
        self.assertTrue(mr.is_all_prev(reloaded['geometry'], 1, reloaded['landscape']))

        # Switch back to 整页归 B then reset
        self.save(geometry=dict(frame_x=[0, 1], vlines=[], cols=[dict(top=.1, bottom=.9)], hcuts=[], owners=[1], patches=[]))
        self.assertNotIn(key, split.load_boundary_overlap(self.book))
        self.assertEqual(self.read_json('review_pages.json')['removed_keys'], [[1, '纵向边界']])
        self.assertFalse(split.load_boundary_mask(self.book)[key].exclude_next)

        self.request('/api/reset-page', dict(book=self.book, pdf_page=2))
        self.assertIn(key, split.load_boundary_overlap(self.book))
        self.assertEqual(self.read_json('review_pages.json')['removed_keys'], [])

        # Same-page 3-section book cannot exclude B
        self.same_page_book()
        self.assertFalse(self.detail()['pages'][0]['can_exclude_next'])

    def test_all_prev_split_cross_page_and_same_page_and_1page_guard(self):
        # Cross-page all_prev: A(p0..), B(p1, all_prev), C(p3) with offset=1 on 4-page PDF
        paths.toc_parsed_path(self.book).write_text('1|A|0\n2|B|1\n2|C|3\n', encoding='utf-8')
        paths.boundary_overlap_path(self.book).write_text('1|B\n', encoding='utf-8')
        paths.boundary_mask_path(self.book).write_text('1|B|all_prev\n', encoding='utf-8')
        with contextlib.redirect_stdout(io.StringIO()):
            count = split.run_split(self.book, offset=1)
        self.assertEqual(count, 3)
        out = sorted(paths.split_root(self.book).rglob('*.pdf'))
        self.assertEqual([p.name for p in out], ['001-A.pdf', '002-B.pdf', '003-C.pdf'])
        with fitz.open(out[0]) as d_a, fitz.open(out[1]) as d_b, fitz.open(out[2]) as d_c:
            self.assertEqual((len(d_a), len(d_b), len(d_c)), (2, 1, 1))
            # Page 2 in A must remain unmasked (dark ink strip at y=0.20 intact)
            pix = d_a[1].get_pixmap(alpha=False)
            self.assertEqual(pix.pixel(round(0.5 * pix.width), round(0.21 * pix.height)), (0, 0, 0))

        # Same-page 2-section all_prev: A(p1), B(p1, all_prev), C(p3), offset=1
        shutil.rmtree(paths.split_root(self.book))
        paths.toc_parsed_path(self.book).write_text('2|A|1\n2|B|1\n2|C|3\n', encoding='utf-8')
        paths.boundary_overlap_path(self.book).write_text('', encoding='utf-8')
        paths.boundary_mask_path(self.book).write_text('1|B|all_prev\n', encoding='utf-8')
        with contextlib.redirect_stdout(io.StringIO()):
            count2 = split.run_split(self.book, offset=1)
        self.assertEqual(count2, 4)
        out2 = sorted(paths.split_root(self.book).rglob('*.pdf'))
        with fitz.open(out2[0]) as d0, fitz.open(out2[1]) as da, fitz.open(out2[2]) as db, fitz.open(out2[3]) as dc:
            self.assertEqual((len(d0), len(da), len(db), len(dc)), (1, 1, 1, 1))

        # 1-page section with exclude_next warns and keeps the section instead of dropping it
        filtered = [dict(level=1, title='A', page=0), dict(level=2, title='B', page=1), dict(level=2, title='C', page=2)]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            ranges = split._section_ranges(filtered, offset=1, total_pages=4, overlap=set(), exclude_next={(1, 'B')})
        self.assertIn('已忽略 all_prev 移出', buf.getvalue())
        self.assertEqual(ranges, [('A', 1, 2, 1), ('B', 2, 2, 2), ('C', 3, 4, 2)])

    def test_reset_keeps_note_and_notes_endpoint_across_books(self):
        self.detail()
        self.save(geometry=band(.6), confirmed=True, note='  第一页备注  ')
        r=self.request('/api/reset-page', dict(book=self.book, pdf_page=2))
        self.assertEqual(r['page']['geometry'], r['page']['auto_geometry'])
        self.assertFalse(r['page']['confirmed'])
        self.assertEqual(r['page']['note'], '第一页备注')
        self.make_book('other')
        self.request('/api/save-page', dict(book='other', pdf_page=1, note='另一本'))
        notes=self.request('/api/notes')
        self.assertEqual(notes['total'], 2)
        self.assertEqual({n['book'] for n in notes['notes']}, {self.book, 'other'})
        self.save(note='  ')
        self.assertEqual(self.request('/api/notes')['total'], 1)

    def test_status_done_reopen_new_page_and_new_boundary_on_existing_page(self):
        self.assertEqual(self.detail()['status'], 'not_started')
        self.request('/api/book-status', dict(book=self.book, action='done'), expected=400)
        self.save(confirmed=True)
        self.assertEqual(self.detail()['status'], 'in_progress')
        for n in (3,4): self.save(n, confirmed=True)
        self.request('/api/book-status', dict(book=self.book, action='done'))
        self.assertEqual(self.detail()['status'], 'done')
        # A new same-page boundary on an already confirmed page must still be new.
        with paths.toc_parsed_path(self.book).open('a', encoding='utf-8') as f: f.write('2|新同页节|3\n')
        d=self.detail()
        self.assertEqual(d['status'], 'recheck')
        self.assertTrue(d['pages'][-1]['is_new'])
        self.request('/api/book-status', dict(book=self.book, action='done'))
        self.assertEqual(self.detail()['status'], 'done')
        self.request('/api/book-status', dict(book=self.book, action='reopen'))
        self.assertEqual(self.detail()['status'], 'in_progress')
        self.save(4, confirmed=False)
        self.request('/api/book-status', dict(book=self.book, action='done'), expected=400)

    def test_done_new_physical_page_requires_confirmation(self):
        paths.toc_parsed_path(self.book).write_text('2|Old|0\n2|纵向边界|1\n', encoding='utf-8')
        self.detail()
        self.save(confirmed=True)
        self.request('/api/book-status', dict(book=self.book, action='done'))
        with paths.toc_parsed_path(self.book).open('a', encoding='utf-8') as f: f.write('2|第三边界|3\n')
        d=self.detail()
        self.assertEqual(d['status'], 'recheck')
        self.assertTrue(d['pages'][-1]['is_new'])
        self.assertFalse(d['pages'][-1]['confirmed'])
        s=self.request('/api/books')['books'][0]
        self.assertEqual(s['new_pages'], 1)
        self.request('/api/book-status', dict(book=self.book, action='done'), expected=400)

    def test_zero_boundary_book_listed_allows_done_skips_backups_and_reports_has_plan(self):
        self.make_book('zero')
        paths.toc_parsed_path('zero').write_text('1|第一章|1\n1|第二章|2\n', encoding='utf-8')
        paths.boundary_overlap_path('zero').write_text('', encoding='utf-8')
        self.make_book('backups/2026-12-08/archived-copy')
        books_list = self.request('/api/books')['books']
        names = {b['book'] for b in books_list}
        self.assertIn('zero', names)
        self.assertNotIn('backups/2026-12-08/archived-copy', names)
        zero_summary = next(b for b in books_list if b['book'] == 'zero')
        self.assertEqual((zero_summary['pages'], zero_summary['has_plan']), (0, False))
        done = self.request('/api/book-status', dict(book='zero', action='done'))
        self.assertEqual(done['book_summary']['status'], 'done')
        plan = self.request('/api/split-plan?' + urlencode({'book': 'zero'}))
        saved = self.request('/api/split-plan', plan)
        self.assertTrue(saved['book_summary']['has_plan'])

    def test_archive_unconfirmed_and_reopen_aliases_and_notes(self):
        self.detail()
        self.save(note='归档时保留备注')
        for action in ('reopen', 'unarchive'):
            result = self.request('/api/book-status', dict(book=self.book, action='archive'))
            self.assertEqual(result['book_summary']['status'], 'archived')
            self.assertEqual(self.read_json('review_pages.json')['book_status'], 'archived')
            d = self.detail()
            self.assertTrue(any(not p['confirmed'] for p in d['pages']))
            self.assertTrue(all(not p['is_new'] for p in d['pages']))
            note = self.request('/api/notes')['notes'][0]
            self.assertEqual(note['status'], 'archived')
            self.assertEqual(note['book_status'], 'archived')
            self.assertEqual(note['note'], '归档时保留备注')
            self.request('/api/book-status', dict(book=self.book, action=action))
            self.assertEqual(self.detail()['status'], 'not_started')
            self.assertIsNone(self.read_json('review_pages.json')['book_status'])
        self.save(confirmed=True)
        self.request('/api/book-status', dict(book=self.book, action='archive'))
        self.request('/api/book-status', dict(book=self.book, action='reopen'))
        self.assertEqual(self.detail()['status'], 'in_progress')

    def test_archive_overrides_done_new_pages_without_losing_sidecars(self):
        self.detail()
        for n in (2, 3, 4):
            self.save(n, confirmed=True)
        self.request('/api/book-status', dict(book=self.book, action='done'))
        with paths.toc_parsed_path(self.book).open('a', encoding='utf-8') as stream:
            stream.write('2|新增同页节|3\n')
        self.assertEqual(self.detail()['status'], 'recheck')
        self.save(4, confirmed=False)
        self.request('/api/book-status', dict(book=self.book, action='archive'))
        detail = self.detail()
        self.assertEqual(detail['status'], 'archived')
        self.assertTrue(all(not p['is_new'] for p in detail['pages']))
        self.assertEqual(self.request('/api/books')['books'][0]['new_pages'], 0)
        for filename in ('review_pages.json', 'review_state.json'):
            self.assertTrue((paths.boundaries_dir(self.book) / filename).exists())
        self.assertIn('# 用户自定义注释', paths.boundary_mask_path(self.book).read_text(encoding='utf-8'))
        self.assertIn('# 中间注释', paths.boundary_overlap_path(self.book).read_text(encoding='utf-8'))

    def test_archive_transaction_rolls_back_on_write_failure(self):
        self.detail()
        before = self.files()
        original = mr._atomic_write
        calls = 0
        def fail_once(path, value):
            nonlocal calls
            calls += 1
            if calls == 3:
                raise OSError('injected archive failure')
            return original(path, value)
        with patch.object(mr, '_atomic_write', side_effect=fail_once):
            self.request('/api/book-status', dict(book=self.book, action='archive'), expected=500)
        self.assertEqual(self.files(), before)

    def test_compatibility_protects_confirmed_and_edited_auto_finish(self):
        self.detail()
        self.save(geometry=band(.63), note='保留', confirmed=True)
        compat=self.read_json('review_state.json')['items'][0]
        self.assertTrue(compat['reviewed'])
        self.assertTrue(compat['edited'])
        self.assertFalse(compat['skipped'])
        self.assertEqual(set(compat['geometry']), {'rects'})
        items=boundary.compute_mask_boundaries([
            dict(level=2, title='上一节', page=0), dict(level=2, title='纵向边界', page=1)], 1, 4, {(1, '纵向边界')})
        ctx=dict(book=self.book, items=items, pdf=paths.source_pdf(self.book), layouts={2:({'boxes':[]}, 'cache')})
        auto_geo=dict(mode='portrait', body_left=0, body_right=1, body_top=.1, body_bottom=.9, cut=.4, low_confidence=False)
        with patch.object(ma, 'compute_mask', return_value=(split.MaskSpec.band(.4,.1,.9), auto_geo)):
            ma._finish(ctx, False, preserve_reviewed=True)
        self.assertEqual(split.load_boundary_mask(self.book)[(1, '纵向边界')], split.MaskSpec.band(.63,.1,.9))
        # Edited but unconfirmed pages are also protected.
        self.save(geometry=band(.67), confirmed=False)
        with patch.object(ma, 'compute_mask', return_value=(split.MaskSpec.band(.4,.1,.9), auto_geo)):
            ma._finish(ctx, False, preserve_reviewed=True)
        self.assertEqual(split.load_boundary_mask(self.book)[(1, '纵向边界')], split.MaskSpec.band(.67,.1,.9))

    def test_auto_finish_done_protects_all_existing_masks_even_without_preserve(self):
        self.detail()
        for n in (2,3,4): self.save(n, confirmed=True)
        self.request('/api/book-status', dict(book=self.book, action='done'))
        self.write_json('review_state.json', {'items':[]})
        before=split.load_boundary_mask(self.book)
        items=[dict(page=1,title='纵向边界',pdf_page=2),dict(page=3,title='new',pdf_page=4)]
        ctx=dict(book=self.book, items=items,pdf=paths.source_pdf(self.book),layouts={2:({'boxes':[]},'cache'),4:({'boxes':[]},'cache')})
        geo=dict(mode='portrait',body_left=0,body_right=1,body_top=.1,body_bottom=.9,cut=.4,low_confidence=False)
        with patch.object(ma,'compute_mask',return_value=(split.MaskSpec.band(.4,.1,.9),geo)):
            ma._finish(ctx,False,preserve_reviewed=False)
        after=split.load_boundary_mask(self.book)
        for k,s in before.items(): self.assertEqual(after[k],s)
        self.assertEqual(after[(3,'new')],split.MaskSpec.band(.4,.1,.9))

    def test_concurrent_saves_preserve_both_pages(self):
        self.detail()
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda n:self.save(n,confirmed=True),[2,3]))
        self.assertEqual(sum(p['confirmed'] for p in self.detail()['pages']),2)

    def test_transaction_rolls_back_all_four_files_on_validation_or_write_failure(self):
        self.detail()
        old=self.files()
        original=mr.split.load_boundary_mask
        calls=0
        def bad(book):
            nonlocal calls
            calls+=1
            return {} if calls==3 else original(book)
        with patch.object(mr.split,'load_boundary_mask',side_effect=bad):
            self.request('/api/save-page',dict(book=self.book,pdf_page=2,geometry=band(.64),confirmed=True),expected=400)
        self.assertEqual(self.files(),old)
        real_write=mr._atomic_write
        calls=0
        def fail_once(path,text):
            nonlocal calls
            calls+=1
            if calls==4: raise OSError('injected disk failure')
            return real_write(path,text)
        with patch.object(mr,'_atomic_write',side_effect=fail_once):
            self.request('/api/save-page',dict(book=self.book,pdf_page=2,geometry=band(.64)),expected=500)
        self.assertEqual(self.files(),old)

    def test_concurrent_page_requests_share_one_render(self):
        from tocgen import library
        self.assertIs(self.app.lock, library._LOCK)
        gate = threading.Barrier(4)
        def render(_):
            gate.wait(timeout=5)
            return self.app.page_image(self.book, 1)
        with patch.object(mr.fitz, 'open', wraps=mr.fitz.open) as opened, ThreadPoolExecutor(4) as pool:
            pages = list(pool.map(render, range(4)))
        opened.assert_called_once()
        self.assertEqual(len(set(pages)), 1)

    def test_image_bytes_and_invalid_page_do_not_hit_cache(self):
        with patch.object(mr, 'IMAGE_CACHE_BYTES', 10):
            self.assertTrue(self.app.page_image(self.book, 1))
            self.assertFalse(self.app.images)
        self.app.page_image(self.book, 1)
        for page in (True, 1.0):
            with self.assertRaises(ValueError):
                self.app.page_image(self.book, page)
        with self.assertRaises(ValueError):
            mr.ReviewApp(cache_size=-1)
        with patch.object(self.app, 'book', wraps=self.app.book) as read:
            self.app.notes()
            read.assert_called_once()

    def test_rollback_skips_locked_and_unwritten_paths(self):
        paths_to_write = [self.root / str(i) for i in range(3)]
        for path in paths_to_write:
            path.write_bytes(b'old')
        real_write = mr._atomic_write
        def write(path, value):
            if path == paths_to_write[1]:
                raise PermissionError('locked')
            real_write(path, value)
        with patch.object(mr, '_atomic_write', side_effect=write) as calls:
            with self.assertRaises(PermissionError):
                mr._transaction(dict.fromkeys(paths_to_write, b'new'), lambda: None)
        self.assertEqual([c.args[0] for c in calls.call_args_list], paths_to_write[:2] + paths_to_write[:1])
        self.assertTrue(all(p.read_bytes() == b'old' for p in paths_to_write))

    def test_origin_json_security_and_image_cache(self):
        self.detail()
        self.request('/api/save-page', dict(book=self.book,pdf_page=2),expected=403,headers={'Content-Type':'application/json','Origin':'https://evil.example'})
        self.request('/api/save-page', [],expected=400)
        self.request('/api/save-page', dict(book=self.book,pdf_page=2),expected=400,headers={'Content-Type':'text/plain'})
        url='/api/page-image?'+urlencode(dict(book=self.book,page=2,dpi=144))
        png=self.request(url)
        self.assertTrue(png.startswith(b'\x89PNG\r\n\x1a\n'))
        self.assertEqual((fitz.Pixmap(png).width,fitz.Pixmap(png).height),(600,1000))
        with patch.object(mr.fitz,'open',side_effect=AssertionError('cache miss')): self.assertEqual(self.request(url),png)
        for n in (1,3): self.request('/api/page-image?'+urlencode(dict(book=self.book,page=n)))
        self.assertEqual(len(self.app.images),2)
        for params in (dict(page=0,dpi=144),dict(page=1,dpi=999)):
            self.request('/api/page-image?'+urlencode(dict(book=self.book,**params)),expected=400)

    def test_o1_book_key_and_pdf_meta_cache_skip_directory_scan(self):
        self.make_book('backups/2026-12-08/hidden')
        for bad in ('../escape', 'backups/2026-12-08/hidden', '/abs', 'trailing/', '系列//测试', 'unknown', ''):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.app._book_key(bad)
        with patch.object(paths, 'iter_work_books', side_effect=AssertionError('should not scan')):
            self.assertEqual(self.app._book_key(self.book), self.book)
            self.app.book(self.book)
        with patch.object(mr.fitz, 'open', side_effect=AssertionError('meta cache miss')):
            self.app.book(self.book)
            self.app.get_split_plan(self.book)

    def test_offline_workbench_assets_and_cache(self):
        for route in ('/', '/index.html'):
            with urlopen(self.base + route, timeout=10) as res:
                self.assertEqual(res.headers['Content-Type'], 'text/html; charset=utf-8')
                self.assertEqual(res.headers['Cache-Control'], 'no-store')
                html = res.read().decode('utf-8')
            self.assertIn('id="app"', html)
            self.assertIn('type="module"', html)
            self.assertNotRegex(html, r'https?://')
        linked = re.findall(r'(?:src|href)="\./(assets/[^"]+)"', html)
        self.assertEqual({Path(name).suffix for name in linked}, {'.js', '.css'})
        for file in mr.STATIC_DIR.rglob('*'):
            if not file.is_file() or file.suffix not in ('.js', '.css'):
                continue
            name = file.relative_to(mr.STATIC_DIR).as_posix()
            with urlopen(self.base + '/' + name, timeout=10) as res:
                self.assertEqual(res.status, 200)
                mime = 'text/javascript' if file.suffix == '.js' else 'text/css'
                self.assertEqual(res.headers['Content-Type'], mime + '; charset=utf-8')
                self.assertIn('max-age=', res.headers['Cache-Control'])
                body = res.read()
            self.assertEqual(body, file.read_bytes())
            self.assertNotRegex(body, rb'https?://')
            if file.suffix == '.js':
                subprocess.run(['node', '--check', str(file)], check=True, capture_output=True)
        for name in linked:
            self.assertTrue((mr.STATIC_DIR / name).is_file())

    def test_static_traversal_and_missing_files(self):
        for path in ('/assets/../../mask_review.py', '/assets/%2e%2e/mask_review.py',
                     '/assets/%2E%2E%2findex.html', '/assets/../index.html',
                     '/assets/%5cindex.html', '/%00index.html', '/assets/', '/assets',
                     '/assets/missing.js', '/index.html%3A%3A%24DATA', '/.tocgen.toml'):
            with self.subTest(path=path):
                self.assertIn('error', self.request(path, expected=404))
        with patch.object(mr, 'STATIC_DIR', self.root):
            for name, mime in [('favicon.svg', 'image/svg+xml'), ('config.json', 'application/json; charset=utf-8'),
                               ('app.mjs', 'text/javascript; charset=utf-8')]:
                (self.root / name).write_bytes(b'{}')
                with urlopen(self.base + '/' + name, timeout=10) as res:
                    self.assertEqual(res.headers['Content-Type'], mime)
                    self.assertEqual(res.headers['Cache-Control'], 'no-store')

    def run_typescript(self, script, cases):
        lib = Path(__file__).resolve().parents[1] / 'frontend' / 'src' / 'lib'
        source = """
import {readFileSync} from 'node:fs';
const cases = JSON.parse(readFileSync(0, 'utf8'));
""" + script
        result = subprocess.run(['node', '--input-type=module', '-e', source], cwd=lib,
                                input=json.dumps(cases), capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_typescript_splits_and_section_ranges(self):
        rng = random.Random(20261208)
        cases, expected = [], []
        for i in range(36):
            raw = [dict(level=rng.randint(1, 6), title=f'第{j}节', page=j//4,
                        override=rng.choice([None, None, True, False])) for j in range(24)]
            raw[0]['override'] = True
            if not i:
                for j in range(1, 4):
                    raw[j].update(level=j, override=None)
            keys = {(e['page'], e['title']) for e in rng.sample(raw, 6)}
            offset = rng.randint(1, 5)
            for base in range(1, 5):
                for skip in (False, True):
                    items = split_plan.recompute_splits(raw, base, skip_same_page_parent=skip)
                    # Use the production alias logic, including folded same-page children.
                    with patch.object(paths, 'split_plan_path', return_value=self.root), \
                            patch.object(split_plan, 'load_plan', return_value=({'items': items}, True)):
                        effective, _ = split_plan.effective_entries(self.book)
                    ranges = split._section_ranges(effective, offset, 17, keys, skip_same_page_parent=False)
                    expected.append([items, [list(row) for row in ranges]])
                    cases.append(dict(items=raw, offset=offset, total_pages=17, base_level=base,
                                      skip=skip, overlap_keys=sorted(keys)))
        actual = self.run_typescript("""
import {recomputePlanSplits, computePlanCards} from './splitPlan.ts';
console.log(JSON.stringify(cases.map(p=>{
  const items=recomputePlanSplits(p.items,p.base_level,p.skip);
  const ranges=computePlanCards({...p,items}).filter(c=>!c.frontmatter).map(c=>{
    const e=items[c.splitIndex];
    return [e.title,c.startPage+p.offset,c.endPage+p.offset,e.level];
  });
  return [items,ranges];
})));
""", cases)
        self.assertEqual(len(actual), len(expected))
        for i, result in enumerate(actual):
            self.assertEqual(result, expected[i], i)

    def test_typescript_multilayer_rectangles(self):
        rng = random.Random(20261216)
        cases, expected = [], []
        for i in range(100):
            n = 1 + i % 3
            landscape = bool(i % 2)
            cols = 1 + rng.randrange(3)
            geo = dict(frame_x=[.03125, .96875], vlines=[j/cols for j in range(1, cols)],
                       cols=[dict(top=.09375, bottom=.92) for _ in range(cols)],
                       hcuts=[dict(col=c, y=y) for c in range(cols) for y in (.65555, .3)],
                       owners=[rng.randint(0, n) for _ in range(cols*3)], patches=[])
            for _ in range(i % 9):
                x, y = rng.random()*.8, rng.random()*.8
                geo['patches'].append(dict(rect=[x, y, rng.uniform(x+.01, 1), rng.uniform(y+.01, 1)],
                                            role=rng.choice(['none', 'common', *range(n+1)])))
            cases.append([geo, n, landscape])
            specs = mr.compile_page(geo, n, landscape)
            expected.append([{key: [list(r) for r in getattr(spec, key)]
                              for key in ('pdf1_last', 'pdf2_first')} for spec in specs])
        actual = self.run_typescript("""
import {compilePage} from './geometry.ts';
console.log(JSON.stringify(cases.map(args=>compilePage(...args))));
""", cases)
        self.assertEqual(len(actual), len(expected))
        for i, result in enumerate(actual):
            self.assertEqual(result, expected[i], i)

    def test_cli_review_dispatch_and_no_paddle_in_review_import(self):
        with patch.object(sys,'argv',['toc-boundaries','review',self.book,'--no-open']),patch.object(mr,'serve') as serve:
            cli.main()
        self.assertEqual(serve.call_args.kwargs['book'],self.book)
        self.assertFalse(serve.call_args.kwargs['open_browser'])
        code='import sys; import tocgen.mask_review, tocgen.library_api, tocgen.library; assert not any(n.startswith(("paddle", "tocgen.mask_auto")) for n in sys.modules)'
        r=subprocess.run([sys.executable,'-c',code],capture_output=True,text=True)
        self.assertEqual(r.returncode,0,r.stderr)

    def test_sync_library_endpoint(self):
        with patch.dict('os.environ', TOCGEN_OCR_VL_DIR=str(self.root / 'ocr')):
            preview = self.request('/api/sync-library', dict(book=self.book, scope='book', dry_run=True))
            self.assertEqual(preview['scope'], 'book')
            self.assertTrue(preview['dry_run'])
            self.assertEqual(preview['written'], 4)
            self.assertFalse(self.export_dir.exists())

            first = self.request('/api/sync-library', dict(book=self.book, scope='book', dry_run=False))
            self.assertEqual(first['written'], 4)
            self.assertFalse(first['unchanged'])
            self.assertTrue((self.export_dir / '_manifest.json').is_file())
            self.assertTrue(self.index_db.is_file())

            again = self.request('/api/sync-library', dict(book=self.book, scope='book', dry_run=False))
            self.assertEqual(again['written'], 0)
            self.assertTrue(again['unchanged'])

            # Adjust one boundary mask and verify only the 2 affected PDFs are rewritten.
            self.detail()
            self.save(pdf_page=2, geometry=band(.62, .07, .93), confirmed=True)
            diff = self.request('/api/sync-library', dict(book=self.book, scope='book', dry_run=True))
            self.assertEqual(diff['written'], 2)
            self.assertEqual(diff['skipped'], 2)
            synced = self.request('/api/sync-library', dict(book=self.book, scope='book', dry_run=False))
            self.assertEqual(synced['written'], 2)
            self.assertEqual(synced['index_stats']['fast_updated'], 2)

            # Archived book returns 400; invalid scope returns 400.
            self.request('/api/book-status', dict(book=self.book, action='archive'))
            self.request('/api/sync-library', dict(book=self.book, scope='book', dry_run=True), expected=400)
            self.request('/api/sync-library', dict(scope='invalid'), expected=400)

    def test_unsplit_starts_thumbnail_and_promote_flows(self):
        # Remove one boundary from overlap so it appears as an unsplit start.
        paths.boundary_overlap_path(self.book).write_text('1|纵向边界\n', encoding='utf-8')
        d = self.detail()
        self.assertEqual([p['pdf_page'] for p in d['pages']], [2])
        self.assertEqual([p['pdf_page'] for p in d['unsplit_pages']], [3, 4])
        self.assertTrue(all(p['unsplit'] for p in d['unsplit_pages']))
        self.assertEqual(d['unsplit_pages'][0]['geometry']['owners'], [1, 1])  # landscape p3
        self.assertEqual(d['unsplit_pages'][1]['geometry']['owners'], [1])     # portrait p4

        # Top-crop thumbnail endpoint returns a shorter PNG than full-page render.
        full = self.request('/api/page-image?' + urlencode({'book': self.book, 'page': 4, 'dpi': 72}))
        crop = self.request('/api/page-image?' + urlencode({'book': self.book, 'page': 4, 'dpi': 72, 'top': '0.45'}))
        with fitz.open(stream=full, filetype='png') as df, fitz.open(stream=crop, filetype='png') as dc:
            self.assertLess(dc[0].rect.height, df[0].rect.height * 0.55)
        self.request('/api/page-image?' + urlencode({'book': self.book, 'page': 4, 'dpi': 72, 'top': '0.05'}), expected=400)

        # Direct save-page on an unsplit start promotes it into overlap + pages.
        res = self.save(pdf_page=4, geometry=band(.3, .05, .95), confirmed=True)
        self.assertIn('book_detail', res)
        self.assertIn((3, '第三边界'), split.load_boundary_overlap(self.book))
        self.assertEqual([p['pdf_page'] for p in res['book_detail']['unsplit_pages']], [3])

        # Batch promote-starts promotes remaining unsplit page (p3) into pending review.
        promoted = self.request('/api/promote-starts', dict(book=self.book, pdf_pages=[3]))
        self.assertEqual(promoted['promoted'], [3])
        self.assertEqual(promoted['book_detail']['unsplit_pages'], [])
        self.assertIn((2, '双页边界'), split.load_boundary_overlap(self.book))
        p3 = next(p for p in promoted['book_detail']['pages'] if p['pdf_page'] == 3)
        self.assertFalse(p3['confirmed'])
        self.assertEqual(p3['geometry']['owners'], [0, 1])

class GeometryTests(unittest.TestCase):
    def test_is_all_prev_variants(self):
        self.assertTrue(mr.is_all_prev(dict(frame_x=[0, 1], vlines=[], cols=[dict(top=.1, bottom=.9)], hcuts=[], owners=[0], patches=[]), 1))
        self.assertTrue(mr.is_all_prev(dict(frame_x=[0, 1], vlines=[.5], cols=[dict(top=.1, bottom=.9)]*2, hcuts=[], owners=[0, 0], patches=[]), 1, landscape=True))
        self.assertTrue(mr.is_all_prev(dict(frame_x=[0, 1], vlines=[.5], cols=[dict(top=.1, bottom=.9)]*2, hcuts=[], owners=[0, 1], patches=[dict(rect=[.5, .1, 1, .9], role=0)]), 1, landscape=True))
        self.assertFalse(mr.is_all_prev(dict(frame_x=[0, 1], vlines=[], cols=[dict(top=.1, bottom=.9)], hcuts=[], owners=[0], patches=[dict(rect=[.2, .2, .4, .4], role='common')]), 1))
        self.assertFalse(mr.is_all_prev(dict(frame_x=[0, 1], vlines=[], cols=[dict(top=.1, bottom=.9)], hcuts=[], owners=[0], patches=[dict(rect=[0, .1, 1, .9], role='none')]), 1))
        self.assertFalse(mr.is_all_prev(dict(frame_x=[0, 1], vlines=[], cols=[dict(top=.1, bottom=.9)], hcuts=[], owners=[0], patches=[dict(rect=[0, .1, 1, .3], role='none')]), 1))
        self.assertFalse(mr.is_all_prev(dict(frame_x=[0, 1], vlines=[], cols=[dict(top=.1, bottom=.9)], hcuts=[], owners=[0], patches=[]), 2))

    def test_patch_grid_vertical_then_horizontal_merge_exact(self):
        g = band()
        g['patches'] = [dict(rect=[.2,.6,.8,.8],role='common')]
        self.assertEqual(mr.compile_page(g,1), [split.MaskSpec(
            ((0,.5,.2,.9),(.2,.5,.8,.6),(.2,.8,.8,.9),(.8,.5,1,.9)),
            ((0,.1,1,.5),))])
        # A completely overridden base owner must disappear, including all its grid cells.
        g['patches'] = [dict(rect=[0,.1,1,.9],role='none')]
        self.assertEqual(mr.effective_owners(g,1),set())
        self.assertEqual(mr.compile_page(g,1), [split.MaskSpec(((0,.1,1,.9),),((0,.1,1,.9),))])
        g['patches'][-1]['role'] = 'common'
        self.assertEqual(mr.effective_owners(g,1),set())
        self.assertEqual(mr.compile_page(g,1),[split.MaskSpec()])

    def test_patch_cells_keep_gaps_and_margins_unless_overridden(self):
        g = dict(frame_x=[.1,.9],vlines=[.5],cols=[dict(top=.1,bottom=.9)]*2,
                 hcuts=[],owners=[0,2],patches=[
                     dict(rect=[.05,.05,.95,.95],role='common'),
                     dict(rect=[.3,.2,.7,.8],role=1),
                     dict(rect=[.45,.3,.55,.7],role='none'),
                     dict(rect=[.48,.4,.52,.6],role=0)])
        for landscape in (False,True):
            specs = mr.compile_page(g,2,landscape)
            def covered(rects,x,y):
                return any(a<x<c and b<y<d for a,b,c,d in rects)
            # Independent section visibility samples cover layered overrides and gutters.
            for x,y,role in ((.02,.02,'common'),(.08,.08,'common'),(.2,.15,'common'),
                             (.4,.25,1),(.46,.35,'none'),(.49,.45,0),(.8,.8,'common')):
                for j,spec in enumerate(specs):
                    self.assertEqual(covered(spec.pdf1_last,x,y),role=='none' or (type(role) is int and role>j))
                    self.assertEqual(covered(spec.pdf2_first,x,y),role=='none' or (type(role) is int and role<=j))
        g['patches']=[dict(rect=[.2,.2,.3,.3],role='none')]
        for landscape in (False,True):
            for spec in mr.compile_page(g,2,landscape):
                for side in (spec.pdf1_last,spec.pdf2_first):
                    self.assertFalse(covered(side,.5,.5))  # Unpatched center gutter.
                    self.assertFalse(covered(side,.05,.5))  # Unpatched side margin.

    def test_patch_minimum_serialized_size_and_default_normalization(self):
        g = band()
        g['patches']=[dict(rect=[.1,.1,.104,.104],role=0)]
        self.assertEqual(mr.geometry(g,1)['patches'],g['patches'])
        for landscape in (False,True):
            self.assertEqual(mr._default_page(landscape)['patches'],[])
            self.assertEqual(mr.page_from_specs([split.MaskSpec()],landscape)['patches'],[])
        # Auto-frame defaults must not accidentally inherit a previous manual patch.
        self.assertEqual(mr._default_page(False,g)['patches'],[])

    def assert_roundtrip(self,specs,landscape=False):
        geo=mr.page_from_specs(specs,landscape)
        actual=mr.compile_page(geo,len(specs),landscape)
        for a,b in zip(actual,specs):
            for side in ('pdf1_last','pdf2_first'):
                ar,br=getattr(a,side),getattr(b,side)
                self.assertEqual(len(ar),len(br),(geo,side,ar,br))
                for x,y in zip(ar,br):
                    for u,v in zip(x,y):self.assertAlmostEqual(u,v,places=4)

    def test_all_legacy_shapes_exact_roundtrip(self):
        for spec in (split.MaskSpec.band(.5,.1,.9),split.MaskSpec.band(.5,.1,.9,.08,.92)):
            self.assert_roundtrip([spec])
        l,r=(.005,.08,.496,.88),(.504,.1,.995,.9)
        modes=[split.MaskSpec((r,),(l,)),split.MaskSpec((l,r),()),
               split.MaskSpec(((.005,.42,.496,.88),r),((.005,.08,.496,.42),)),
               split.MaskSpec(((.504,.42,.995,.9),),(l,(.504,.1,.995,.42)))]
        for spec in modes:self.assert_roundtrip([spec],True)
        for splits in ([.5],[.33,.67]):
            for cuts in ([.1]* (len(splits)+1),[.9]* (len(splits)+1),[.35+i*.17 for i in range(len(splits)+1)]):
                edges=[.06,*splits,.94]
                last,first=[],[]
                for k,cut in enumerate(cuts):
                    x0=round(edges[k]+(.002 if k else 0),4)
                    x1=round(edges[k+1]-(.002 if k<len(splits) else 0),4)
                    if cut<.9:last.append((x0,cut,x1,.9))
                    if cut>.1:first.append((x0,.1,x1,cut))
                self.assert_roundtrip([split.MaskSpec(tuple(last),tuple(first))])
            for start in range(len(splits)+1):
                for cut in (.1,.45):
                    g=dict(frame_x=[.06,.94],vlines=splits,cols=[dict(top=.1,bottom=.9) for _ in range(len(splits)+1)],
                           hcuts=[] if cut==.1 else [dict(col=start,y=cut)],owners=[])
                    for k in range(len(splits)+1):g['owners']+=([0,1] if k==start and cut>.1 else [int(k>=start)])
                    self.assert_roundtrip(mr.compile_page(g,1))
        g=band();g['hcuts']=[dict(col=0,y=.3),dict(col=0,y=.7)];g['owners']=[0,1,2]
        self.assert_roundtrip(mr.compile_page(g,2))

    def test_merge_vertical_membership_and_manual_nonmonotone_owners(self):
        g=band();g['hcuts']=[dict(col=0,y=.3),dict(col=0,y=.5),dict(col=0,y=.7)];g['owners']=[0,1,2,2]
        specs=mr.compile_page(g,2)
        self.assertEqual(specs[0],split.MaskSpec(((0,.3,1,.9),),((0,.1,1,.3),)))
        self.assertEqual(specs[1],split.MaskSpec(((0,.5,1,.9),),((0,.1,1,.5),)))
        g['owners']=[2,0,1,2]
        self.assertEqual(len(mr.compile_page(g,2)),2)

    def test_empty_specs_default_or_auto_frame(self):
        for landscape in (False,True):
            g=mr.page_from_specs([split.MaskSpec()],landscape)
            self.assertEqual(g['vlines'],[.5] if landscape else [])
            self.assertEqual(g['hcuts'],[])
            self.assertEqual(g['owners'],[0,0] if landscape else [0])
        auto=band(.5,.08,.91,.04,.95)
        g=mr.page_from_specs([split.MaskSpec()],False,auto)
        self.assertEqual(g['frame_x'],[.04,.95])
        self.assertEqual(g['hcuts'],[])
        self.assertEqual(g['cols'],[dict(top=.08,bottom=.91)])

    def test_page_from_specs_tolerates_tight_and_near_edge_legacy_cuts(self):
        sliver = split.MaskSpec(
            ((.5112, .0229, 1.0, .9211),),
            ((.0, .0208, .5072, .9211), (.5112, .0208, 1.0, .0229)),
        )
        g1 = mr.page_from_specs([sliver], False)
        self.assertEqual(g1['vlines'], [.5092])
        self.assertEqual(g1['hcuts'], [])
        self.assertEqual(g1['owners'], [0, 1])

        specs = [
            split.MaskSpec(((.0, .0784, 1.0, .9337),), ((.0, .0526, 1.0, .0784),)),
            split.MaskSpec(((.0, .4136, 1.0, .9337),), ((.0, .0526, 1.0, .4136),)),
            split.MaskSpec(((.0, .4139, 1.0, .9337),), ((.0, .0526, 1.0, .4139),)),
        ]
        g2 = mr.page_from_specs(specs, False)
        self.assertEqual(len(g2['hcuts']), 2)
        self.assertEqual([h['y'] for h in g2['hcuts']], [.0784, .4136])
        self.assertEqual(g2['owners'], [0, 1, 3])


if __name__=='__main__':unittest.main()
