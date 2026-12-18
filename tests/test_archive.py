"""Physical archive and batch integrations use only temporary data roots."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

import openpyxl

from tocgen import archive, bookconfig, mask_auto, paths
from tocgen.cli import archive as archive_cli, split_all


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        names = ('_DATA_DIR', 'BOOKS_TODO', 'BOOKS_DONE', 'BOOKS_WORK', 'BOOKS_ARCHIVE',
                 'BOOKS_CONFIG_PATH', 'SPLIT_CONFIG_PATH')
        previous = patch.multiple(paths, **{name: getattr(paths, name) for name in names})
        previous.start()
        self.addCleanup(previous.stop)
        paths.set_data_dir(self.root)
        for root in (paths.books_todo(), paths.books_done(), paths.books_work()):
            root.mkdir()
        self.book = '系列/子系列/测试'

    def write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value if isinstance(value, bytes) else value.encode('utf-8'))

    def make_book(self, book=None, status='archived', done=True, todo=True, split=True):
        book = book or self.book
        self.write(paths.toc_parsed_path(book), '1|第一节|1\n')
        if status is not None:
            self.write(paths.boundaries_dir(book) / 'review_pages.json',
                       json.dumps(dict(book_status=status, pages={}, note='保留'), ensure_ascii=False))
        self.write(paths.boundaries_dir(book) / 'review_state.json', '{"items": []}')
        self.write(paths.boundary_mask_path(book), '# 原有遮罩\n')
        self.write(paths.boundary_overlap_path(book), '# 原有边界\n')
        if done:
            self.write(paths.done_pdf(book), b'bookmarked PDF')
        if todo:
            self.write(paths.books_todo() / f'{book}.pdf', b'original PDF')
        if split:
            self.write(paths.split_root(book) / '01/one.pdf', b'1234567')
            self.write(paths.split_root(book) / '02/two.pdf', b'12345')

    def config(self, books=None):
        with redirect_stdout(io.StringIO()):
            bookconfig.init_books_config(books or [self.book + '.pdf'])

    def snapshot(self):
        return {p.relative_to(self.root).as_posix(): p.read_bytes() if p.is_file() else None
                for p in self.root.rglob('*')}

    def archived_cell(self):
        wb, rows, columns = bookconfig.read_books_config()
        try:
            self.assertEqual(wb.active.cell(2, columns['已归档']).value, '已归档（不拆，已移入 books-archive）')
            return rows[0]['已归档']
        finally:
            wb.close()

    def test_find_archived_books_only(self):
        for book, status in [('a', 'archived'), ('系列/b', 'archived'), ('c', 'done'),
                             ('d', 'in_progress'), ('e', None)]:
            self.make_book(book, status)
        self.assertEqual(archive.find_archived_books(), ['a', '系列/b'])

    def test_dry_run_leaves_every_file_and_directory_untouched(self):
        self.make_book()
        self.config()
        before = self.snapshot()
        result = archive.archive_book(self.book + '.pdf', dry_run=True)
        self.assertEqual(result, dict(book=self.book, dry_run=True,
                         pdf_moved=str(paths.archive_pdf(self.book)), todo_removed=True,
                         split_removed=True, split_bytes_freed=12, work_moved=True, excel_updated=False))
        self.assertEqual(self.snapshot(), before)

    def test_archive_moves_preserves_sidecars_prunes_and_updates_excel(self):
        self.make_book()
        self.config()
        sidecars = {p.relative_to(paths.work_dir(self.book)): p.read_bytes()
                    for p in paths.work_dir(self.book).rglob('*') if p.is_file()}
        result = archive.archive_book(self.book)
        self.assertEqual(paths.archive_pdf(self.book).read_bytes(), b'bookmarked PDF')
        self.assertEqual(result['split_bytes_freed'], 12)
        for key in ('todo_removed', 'split_removed', 'work_moved', 'excel_updated'):
            self.assertTrue(result[key])
        for relative, content in sidecars.items():
            self.assertEqual((paths.archive_work(self.book) / relative).read_bytes(), content)
        for root in (paths.books_done(), paths.books_todo(), paths.books_work()):
            self.assertTrue(root.is_dir())
            self.assertFalse((root / '系列').exists())
        self.assertIs(self.archived_cell(), True)

    def test_restore_dry_run_then_moves_back_clears_status_and_excel(self):
        self.make_book()
        self.config()
        archive.archive_book(self.book)
        before = self.snapshot()
        result = archive.restore_book(self.book, dry_run=True)
        self.assertEqual(result['pdf_moved'], str(paths.done_pdf(self.book)))
        self.assertTrue(result['work_moved'])
        self.assertEqual(self.snapshot(), before)
        result = archive.restore_book(self.book)
        self.assertTrue(result['excel_updated'])
        self.assertEqual(paths.done_pdf(self.book).read_bytes(), b'bookmarked PDF')
        state = json.loads((paths.boundaries_dir(self.book) / 'review_pages.json').read_text(encoding='utf-8'))
        self.assertIsNone(state['book_status'])
        self.assertEqual(state['note'], '保留')
        self.assertTrue(paths.boundary_mask_path(self.book).exists())
        self.assertTrue(paths.boundary_overlap_path(self.book).exists())
        self.assertFalse(paths.split_root(self.book).exists())
        self.assertTrue(paths.books_archive().is_dir())
        self.assertEqual(list(paths.books_archive().iterdir()), [])
        self.assertIs(self.archived_cell(), False)

    def test_todo_fallback_missing_state_and_no_excel_creation(self):
        self.make_book(status=None, done=False, split=False)
        result = archive.archive_book(self.book)
        self.assertFalse(result['todo_removed'])
        self.assertFalse(result['excel_updated'])
        self.assertEqual(paths.archive_pdf(self.book).read_bytes(), b'original PDF')
        self.assertFalse((paths.archive_work(self.book) / 'boundaries/review_pages.json').exists())
        archive.restore_book(self.book)
        self.assertFalse(paths.books_config_path().exists())
        self.assertFalse((paths.boundaries_dir(self.book) / 'review_pages.json').exists())

    def test_excel_no_matching_row_does_not_change_workbook(self):
        self.config(['other'])
        before = paths.books_config_path().read_bytes()
        self.assertFalse(archive._update_excel_archived(self.book, True))
        self.assertEqual(paths.books_config_path().read_bytes(), before)

    def test_excel_lock_rolls_back_moves_and_keeps_original_bytes(self):
        self.make_book()
        self.config()
        def files():
            return {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        before = files()
        with patch.object(archive, '_update_excel_archived', side_effect=PermissionError('Excel')):
            with self.assertRaises(PermissionError):
                archive.archive_book(self.book)
        self.assertEqual(files(), before)
        archive.archive_book(self.book)
        before = files()
        with patch.object(archive, '_update_excel_archived', side_effect=PermissionError('Excel')):
            with self.assertRaises(PermissionError):
                archive.restore_book(self.book)
        self.assertEqual(files(), before)

    def test_wrong_target_does_not_change_active_book_or_move_series(self):
        self.make_book(status='done')
        before = self.snapshot()
        with self.assertRaises(FileNotFoundError):
            archive.restore_book(self.book)
        with self.assertRaises(ValueError):
            archive.archive_book('系列')
        self.assertEqual(self.snapshot(), before)

    def test_restore_requires_resplitting_after_output_cleanup(self):
        self.make_book()
        self.config()
        wb, _, cols = bookconfig.read_books_config()
        wb.active.cell(3, cols['拆分完成'], True)
        wb.save(paths.books_config_path())
        wb.close()
        archive.archive_book(self.book)
        archive.restore_book(self.book)
        wb, books, _ = bookconfig.read_books_config()
        self.addCleanup(wb.close)
        self.assertIs(books[0]['拆分完成'], False)

    def test_archive_conflicts_fail_before_removing_any_sources(self):
        self.make_book()
        for destination in (paths.archive_pdf(self.book), paths.archive_work(self.book)):
            with self.subTest(destination=destination):
                if destination == paths.archive_pdf(self.book):
                    self.write(destination, b'existing PDF')
                else:
                    destination.mkdir(parents=True)
                before = self.snapshot()
                for dry in (True, False):
                    with self.assertRaisesRegex(ValueError, '目标已存在'):
                        archive.archive_book(self.book, dry_run=dry)
                    self.assertEqual(self.snapshot(), before)
                if destination.is_file():
                    destination.unlink()

    def test_restore_conflicts_fail_before_moving_either_source(self):
        self.make_book()
        archive.archive_book(self.book)
        paths.work_dir(self.book).mkdir(parents=True)
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, '目标已存在'):
            archive.restore_book(self.book)
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(paths.archive_pdf(self.book).exists())

    def test_unsafe_names_and_pruning_outside_root_rejected(self):
        before = self.snapshot()
        for name in ('', ' ', '.pdf', '.', '..', '../escape', 'a/../b', 'a\\..\\b',
                     '/absolute', '\\absolute', 'C:/absolute', 'C:relative', '//server/share'):
            for operation in (archive.archive_book, archive.restore_book):
                with self.subTest(name=name, operation=operation.__name__):
                    with self.assertRaises(ValueError):
                        operation(name)
        with self.assertRaises(ValueError):
            archive._prune_empty_parents(self.root.parent, self.root)
        self.assertEqual(self.snapshot(), before)

    def test_readonly_split_files_removed_and_retry_clears_attribute(self):
        directory = self.root / 'readonly'
        file = directory / 'file.pdf'
        self.write(file, b'1234')
        os.chmod(file, stat.S_IREAD)
        self.assertEqual(archive._rmtree_writable(directory), 4)
        self.assertFalse(directory.exists())
        self.write(file, b'1234')
        def simulated_rmtree(path, *, onexc):
            def retry(name):
                self.assertTrue(Path(name).stat().st_mode & stat.S_IWRITE)
            os.chmod(file, stat.S_IREAD)
            onexc(retry, file, PermissionError('read only'))
        with patch.object(archive.shutil, 'rmtree', side_effect=simulated_rmtree):
            self.assertEqual(archive._rmtree_writable(directory), 4)

    def test_split_all_skips_both_archive_sources_and_reports_counts(self):
        self.make_book('review-archived')
        self.config(['review-archived', 'excel-archived', 'completed', 'active'])
        archive._update_excel_archived('excel-archived', True)
        wb, _, cols = bookconfig.read_books_config()
        wb.active.cell(5, cols['拆分完成'], True)
        wb.save(paths.books_config_path())
        wb.close()
        with patch.object(sys, 'argv', ['toc-split-all']), \
                patch.object(split_all, 'run_split') as run, redirect_stdout(io.StringIO()) as output:
            split_all.main()
        self.assertEqual(run.call_count, 1)
        self.assertEqual(run.call_args.args[0], 'active')
        self.assertIn('已完成 1 本，已归档跳过 2 本，待处理 1 本', output.getvalue())

    def test_mask_batch_skips_archived_without_touching_sidecars_or_gpu(self):
        self.make_book('a')
        self.make_book('b')
        before = self.snapshot()
        with patch.object(mask_auto, '_prepare', side_effect=AssertionError('prepared archived book')), \
                patch.object(mask_auto, '_worker_batch') as gpu, redirect_stdout(io.StringIO()) as output:
            self.assertEqual(mask_auto.auto_mask_books(['a', 'b'], force=True), [])
            self.assertEqual(mask_auto.auto_mask_books(['a'], skip_missing=True), [])
        gpu.assert_not_called()
        self.assertIn('警告：跳过 a（已归档）', output.getvalue())
        self.assertIn('警告：跳过 b（已归档）', output.getvalue())
        self.assertEqual(self.snapshot(), before)

    def test_cli_default_dry_run_explicit_book_and_restore(self):
        self.make_book()
        before = self.snapshot()
        with patch.object(sys, 'argv', ['toc-archive', '--dry-run', '--data-dir', str(self.root)]), \
                redirect_stdout(io.StringIO()) as output:
            archive_cli.main()
        self.assertIn('归档计划：共 1 本', output.getvalue())
        self.assertIn('预计释放', output.getvalue())
        self.assertEqual(self.snapshot(), before)
        with patch.object(sys, 'argv', ['toc-archive', '--book', self.book]), redirect_stdout(io.StringIO()):
            archive_cli.main()
        self.assertTrue(paths.archive_pdf(self.book).exists())
        with patch.object(sys, 'argv', ['toc-archive', '--restore', self.book]), \
                redirect_stdout(io.StringIO()) as output:
            archive_cli.main()
        self.assertIn('恢复完成：成功 1 本，失败 0 本', output.getvalue())
        self.assertTrue(paths.done_pdf(self.book).exists())
        self.assertIsNone(json.loads((paths.boundaries_dir(self.book) / 'review_pages.json')
                                    .read_text(encoding='utf-8'))['book_status'])


if __name__ == '__main__':
    unittest.main()
