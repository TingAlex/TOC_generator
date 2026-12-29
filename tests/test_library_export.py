import json
from contextlib import closing
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import fitz
from openpyxl import Workbook
from tocgen import paths, library, toc
from tocgen.library_export import export_library, build_block_toc, build_search_index, sanitize_block_filename
from tocgen.cli.export_library import main


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        old = paths.data_dir()
        self.addCleanup(paths.set_data_dir,old)
        self.root = Path(self.tmp.name)
        paths.set_data_dir(self.root)
        self.enterContext(patch.dict('os.environ',TOCGEN_OCR_VL_DIR=str(self.root/'ocr')))
        self.out,self.db = self.root/'export',self.root/'index.db'
        self.keys = ['系列/主书','系列/答案']
        for key in self.keys:
            pdf = paths.books_todo()/f'{key}.pdf'
            pdf.parent.mkdir(parents=True,exist_ok=True)
            with fitz.open() as doc:
                for _ in range(3):
                    page = doc.new_page(width=100,height=100)
                    page.draw_rect(page.rect,fill=(0,0,0))
                doc.save(pdf)
            toc.save(paths.toc_parsed_path(key),[
                dict(level=1,title='函数概念',page=1),
                dict(level=4,title='函数定义与性质',page=1),
                dict(level=1,title='导数方法',page=2),
                dict(level=4,title='导数计算方法',page=3)])
            paths.boundary_overlap_path(key).write_text('2|导数方法\n',encoding='utf-8')
            paths.boundary_mask_path(key).write_text('2|导数方法|0.5\n',encoding='utf-8')
        wb = Workbook()
        wb.active.append(['book','offset'])
        wb.save(paths.books_config_path())
        self.ocr = paths.ocr_db_path()
        self.ocr.parent.mkdir()
        with closing(sqlite3.connect(self.ocr)) as c, c:
            c.executescript('CREATE TABLE blocks_ocr(book_key,block_id,md_text,ocr_done_pages); CREATE TABLE expert_cards(book_key,block_id); CREATE TABLE qa_links(q_book_key,q_block_id,ans_book_key,ans_block_id); CREATE TABLE book_pairs(q_book_key,ans_book_key);')
            c.execute('INSERT INTO blocks_ocr VALUES(?,?,?,?)',(self.keys[0],'001','<!-- page: 1 --><b>函数定义与性质</b><!-- page: 2 -->典例函数计算',2))
            c.execute('INSERT INTO expert_cards VALUES(?,?)',(self.keys[0],'001'))
            c.execute('INSERT INTO qa_links VALUES(?,?,?,?)',(self.keys[0],'001',self.keys[1],'001'))
            c.execute('INSERT INTO book_pairs VALUES(?,?)',self.keys)

    def export(self,**kwargs):
        result = export_library(self.out,self.db,**kwargs)
        self.assertEqual(result['errors'],[])
        return result

    def test_export_masks_bookmarks_incremental(self):
        result = self.export()
        self.assertEqual(result['written'],4)
        manifest = json.loads((self.out/'_manifest.json').read_text(encoding='utf-8'))
        for b in manifest['blocks']:
            self.assertEqual(len(Path(b['rel_path']).parts),3)
            with fitz.open(b['pdf_path']) as doc:
                rows = doc.get_toc()
                self.assertGreater(len(rows),1)
                self.assertTrue(all(1<=r[2]<=len(doc) for r in rows))
                self.assertEqual(rows[0][0],1)
                self.assertTrue(all(b[0]<=a[0]+1 for a,b in zip(rows,rows[1:])))
                pix = doc[-1 if b['block_id']=='001' else 0].get_pixmap()
                y = 75 if b['block_id']=='001' else 25
                self.assertEqual(pix.pixel(50,y),(255,255,255))
                self.assertEqual(pix.pixel(50,100-y),(0,0,0))
        second = self.export()
        self.assertEqual(second['written'],0)
        self.assertEqual(second['skipped'],4)
        filtered = self.export(books=['主书'])
        self.assertEqual(filtered['block_count'],4)

    def test_index(self):
        self.export()
        with closing(sqlite3.connect(self.db)) as c:
            tables = {r[0] for r in c.execute('SELECT name FROM sqlite_master')}
            self.assertTrue({'meta','blocks','pages','companions','blocks_fts','pages_fts'}<=tables)
            self.assertTrue(c.execute("SELECT * FROM blocks_fts WHERE blocks_fts MATCH '函数定义'").fetchall())
            self.assertTrue(c.execute("SELECT * FROM pages_fts WHERE pages_fts MATCH '函数定义'").fetchall())
            self.assertTrue(c.execute("SELECT * FROM blocks WHERE plain_text LIKE '%函数%'").fetchall())
            self.assertTrue(c.execute("SELECT * FROM blocks_fts WHERE plain_text LIKE '%函数%'").fetchall())
            self.assertTrue(c.execute("SELECT * FROM pages_fts WHERE text LIKE '%函数%'").fetchall())
            self.assertEqual(c.execute('SELECT count(*) FROM companions').fetchone()[0],2)
            self.assertEqual(c.execute('SELECT book_key FROM companions LIMIT 1').fetchone()[0],self.keys[0])
            self.assertEqual(c.execute('SELECT has_expert_card,qa_count FROM blocks WHERE book_key=? AND block_id=?',(self.keys[0],'001')).fetchone(),(1,1))
        blocks = json.loads((self.out/'_manifest.json').read_text(encoding='utf-8'))['blocks']
        stats = build_search_index(blocks,self.db,ocr_db_path=self.root/'absent')
        self.assertEqual(stats['ocr_block_count'],0)
        self.assertEqual(stats['block_count'],4)

    def test_prune(self):
        self.export()
        manifest_path = self.out/'_manifest.json'
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        obsolete = dict(manifest['blocks'][0],block_id='999',rel_path='系列/主书/999-old.pdf')
        stale = self.out/obsolete['rel_path']
        stale.write_bytes(b'old')
        sibling = stale.with_suffix('.xopp')
        sibling.write_text('notes')
        unknown = stale.parent/'unknown.pdf'
        unknown.write_bytes(b'unknown')
        manifest['blocks'].append(obsolete)
        manifest_path.write_text(json.dumps(manifest),encoding='utf-8')
        self.assertEqual(self.export(prune=True)['pruned'],1)
        self.assertFalse(stale.exists())
        self.assertTrue(sibling.exists())
        self.assertTrue(unknown.exists())

    def test_cli_modes_and_errors(self):
        args = ['--output',str(self.out),'--index-db',str(self.db),'--data-dir',str(self.root)]
        self.assertEqual(main(args+['--dry-run']),0)
        self.assertFalse(self.out.exists())
        self.assertFalse(self.db.exists())
        self.export()
        pdf = next(self.out.rglob('*.pdf'))
        before = pdf.stat().st_mtime_ns
        self.assertEqual(main(args+['--index-only']),0)
        self.assertEqual(before,pdf.stat().st_mtime_ns)
        with self.assertRaises(LookupError):
            self.export(books=['missing'])
        with patch.object(library,'_layout',side_effect=ValueError('bad layout')):
            self.assertEqual(main(args),1)

    def test_filename_and_toc_clamp(self):
        self.assertEqual(sanitize_block_filename('001','<>'),'001-__.pdf')
        b = dict(title='root',block_uid='uid',printed_start=10,page_count=2)
        rows = build_block_toc(b,[dict(title=' child ',block_uid='uid',page=99,level=9)])
        self.assertEqual(rows,[[1,'root',1],[2,'child',2]])

    def test_changed_masks_and_failed_book_preserve_manifest(self):
        self.export()
        paths.boundary_mask_path(self.keys[0]).write_text('2|导数方法|0.6\n',encoding='utf-8')
        changed = self.export(books=['主书'])
        self.assertEqual(changed['written'],2)
        self.assertEqual(changed['block_count'],4)
        before = (self.out/'_manifest.json').read_bytes()
        result = self.export(prune=True,dry_run=True)
        self.assertEqual(result['pruned'],0)
        self.assertEqual((self.out/'_manifest.json').read_bytes(),before)
        with patch.object(library,'_layout',side_effect=ValueError('invalid plan')):
            result = export_library(self.out,self.db,prune=True)
        self.assertEqual(len(result['errors']),2)
        self.assertEqual(result['block_count'],4)
        self.assertEqual(result['pruned'],0)

    def test_atomic_retry(self):
        from tocgen import library_export
        replace = library_export.os.replace
        calls = []
        def locked_once(source,dest):
            calls.append(dest)
            if len(calls)==1:
                raise PermissionError('sync lock')
            return replace(source,dest)
        with patch.object(library_export.os,'replace',side_effect=locked_once), patch.object(library_export.time,'sleep'):
            self.export(workers=1)
        self.assertGreater(len(calls),1)

    def test_single_book_prune_fast_index_and_skip_unchanged(self):
        self.export()
        manifest_path = self.out/'_manifest.json'
        before_manifest = manifest_path.read_bytes()
        unchanged = self.export(books=['主书'],prune=True,skip_if_unchanged=True,fast_index=True)
        self.assertTrue(unchanged['unchanged'])
        self.assertEqual(unchanged['written'],0)
        self.assertEqual(unchanged['written_items'],[])
        self.assertEqual(manifest_path.read_bytes(),before_manifest)

        # Mask-only update uses fast SQLite fingerprint update without full FTS rebuild.
        paths.boundary_mask_path(self.keys[0]).write_text('2|导数方法|0.62\n',encoding='utf-8')
        preview = self.export(books=['主书'],prune=True,dry_run=True)
        self.assertEqual(preview['written'],2)
        self.assertEqual([i['block_id'] for i in preview['written_items']],['001','002'])
        self.assertEqual([i['action'] for i in preview['written_items']],['updated','updated'])
        self.assertEqual(preview['changed_books'],[self.keys[0]])

        with patch('tocgen.library_export.build_search_index',side_effect=AssertionError('should use fast_index')):
            synced = self.export(books=['主书'],prune=True,skip_if_unchanged=True,fast_index=True)
        self.assertFalse(synced['unchanged'])
        self.assertEqual(synced['written'],2)
        self.assertEqual(synced['index_stats']['fast_updated'],2)

        # Single-book prune cleans obsolete PDFs only for that book, leaving other books intact.
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        stale_a = self.out/'系列/主书/999-stale-a.pdf'
        stale_b = self.out/'系列/答案/999-stale-b.pdf'
        stale_a.write_bytes(b'old-a')
        stale_b.write_bytes(b'old-b')
        manifest['blocks'].append(dict(manifest['blocks'][0],book_key=self.keys[0],block_id='999',title='stale-a',rel_path='系列/主书/999-stale-a.pdf'))
        manifest['blocks'].append(dict(manifest['blocks'][0],book_key=self.keys[1],block_id='999',title='stale-b',rel_path='系列/答案/999-stale-b.pdf'))
        manifest_path.write_text(json.dumps(manifest),encoding='utf-8')
        pruned = self.export(books=['主书'],prune=True,fast_index=True)
        self.assertEqual(pruned['pruned'],1)
        self.assertEqual([i['rel_path'] for i in pruned['pruned_items']],['系列/主书/999-stale-a.pdf'])
        self.assertFalse(stale_a.exists())
        self.assertTrue(stale_b.exists())
