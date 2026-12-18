"""Move inactive books out of the pipeline, retaining PDFs and review sidecars."""
from __future__ import annotations

from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import stat

from . import paths, split_plan
from .bookconfig import read_books_config, save_workbook


_book_stem = paths.checked_stem
_within = paths.within


def find_archived_books() -> list[str]:
    result = []
    for book in paths.iter_work_books():
        state = paths.boundaries_dir(book) / "review_pages.json"
        if state.exists() and json.loads(state.read_text(encoding="utf-8-sig")).get("book_status") == "archived":
            result.append(book)
    return result


def _prune_empty_parents(path: Path, stop_at: Path) -> None:
    path, stop_at = path.absolute(), stop_at.absolute()
    while path != stop_at:
        _within(path, stop_at)
        try:
            path.rmdir()
        except FileNotFoundError:
            pass
        except OSError:
            break  # A nonempty directory (or one we cannot remove) is retained.
        path = path.parent


def _tree_size(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def _rmtree_writable(path: Path) -> int:
    size = _tree_size(path)

    def retry(func, name, exc):
        if not isinstance(exc, PermissionError):
            raise exc
        os.chmod(name, stat.S_IWRITE)
        func(name)

    shutil.rmtree(path, onexc=retry)
    return size


def _update_excel_archived(book: str, archived: bool) -> bool:
    config = paths.books_config_path()
    if not config.exists():
        return False
    wb, _books, col_idx = read_books_config()
    try:
        ws = wb.active
        name_col = col_idx.get("书名", 1)
        row_no = next((row for row in range(3, ws.max_row + 1)
                       if ws.cell(row, name_col).value is not None
                       and paths.stem(str(ws.cell(row, name_col).value)) == paths.stem(book)), None)
        if row_no is None:
            return False
        column = col_idx.get("已归档")
        if column is None:
            column = max(col_idx.values(), default=0) + 1
            ws.cell(1, column, "已归档")
            ws.cell(2, column, "已归档（不拆，已移入 books-archive）")
        ws.cell(row_no, column, bool(archived))
        if archived and "拆分完成" in col_idx:
            # 拆分产物随归档清除，恢复后应允许重新拆分。
            ws.cell(row_no, col_idx["拆分完成"], False)
        save_workbook(wb, config)
        return True
    finally:
        wb.close()


def _move(source: Path, target: Path, rollback: ExitStack) -> None:
    """数据根内同卷改名。遇到文件锁时不回退到复制后递归删除。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    source.rename(target)
    rollback.callback(target.rename, source)


def _check_work_tree(folder: Path) -> None:
    if folder.is_dir() and any(p.parent != folder for p in folder.rglob("toc_parsed.txt")):
        raise ValueError(f"工作目录包含其他书籍，拒绝整体移动：{folder}")


def _summary(book: str, dry_run: bool) -> dict:
    return dict(book=book, dry_run=dry_run, pdf_moved=None, todo_removed=False,
                split_removed=False, split_bytes_freed=0, work_moved=False, excel_updated=False)


def _check_conflict(source: Path, target: Path) -> None:
    if source.exists() and target.exists():
        raise ValueError(f"目标已存在，无法移动 {source} → {target}")


def archive_book(book: str, *, dry_run: bool = False) -> dict:
    book = _book_stem(book)
    done_pdf, todo_pdf = paths.done_pdf(book), paths.books_todo() / f"{book}.pdf"
    dst_pdf = paths.archive_pdf(book)
    split_dir, wdir, dst_work = paths.split_root(book), paths.work_dir(book), paths.archive_work(book)
    for path, root in ((done_pdf, paths.books_done()), (todo_pdf, paths.books_todo()),
                       (split_dir, paths.books_done()), (wdir, paths.books_work()),
                       (dst_pdf, paths.books_archive()), (dst_work, paths.books_archive())):
        _within(path, root)
    source_pdf = done_pdf if done_pdf.exists() else todo_pdf
    # Check both destinations before deleting duplicates or split outputs.
    _check_conflict(source_pdf, dst_pdf)
    _check_conflict(wdir, dst_work)
    _check_work_tree(wdir)
    result = _summary(book, dry_run)
    if source_pdf.is_file():
        result["pdf_moved"] = str(dst_pdf)
        result["todo_removed"] = done_pdf.is_file() and todo_pdf.is_file()
    result["work_moved"] = wdir.is_dir()
    result["split_removed"] = split_dir.is_dir()
    if not result["pdf_moved"] and not paths.toc_parsed_path(book).is_file():
        raise FileNotFoundError(f"找不到要归档的书籍：{book}")
    if dry_run:
        if result["split_removed"]:
            result["split_bytes_freed"] = _tree_size(split_dir)
        return result

    # 所有可撤销的步骤成功后才允许清理重复源与拆分产物。
    with ExitStack() as rollback:
        if result["pdf_moved"]:
            _move(source_pdf, dst_pdf, rollback)
        if result["work_moved"]:
            _move(wdir, dst_work, rollback)
        result["excel_updated"] = _update_excel_archived(book, True)
        rollback.pop_all()
    if result["split_removed"]:
        result["split_bytes_freed"] = _rmtree_writable(split_dir)
    if result["todo_removed"]:
        todo_pdf.unlink()
    for path, root in ((done_pdf.parent, paths.books_done()), (split_dir.parent, paths.books_done()),
                       (todo_pdf.parent, paths.books_todo()), (wdir.parent, paths.books_work())):
        _prune_empty_parents(path, root)
    return result


def restore_book(book: str, *, dry_run: bool = False) -> dict:
    book = _book_stem(book)
    src_pdf, src_work = paths.archive_pdf(book), paths.archive_work(book)
    dst_pdf, dst_work = paths.done_pdf(book), paths.work_dir(book)
    for path, root in ((src_pdf, paths.books_archive()), (src_work, paths.books_archive()),
                       (dst_pdf, paths.books_done()), (dst_work, paths.books_work())):
        _within(path, root)
    _check_conflict(src_pdf, dst_pdf)
    _check_conflict(src_work, dst_work)
    _check_work_tree(src_work)
    if not src_pdf.is_file() and not src_work.is_dir():
        raise FileNotFoundError(f"找不到要恢复的归档：{book}")
    state = src_work / "boundaries" / "review_pages.json"
    updated = None
    if src_work.is_dir() and state.exists():
        _within(state, src_work)
        original = state.read_bytes()
        updated = json.loads(original.decode("utf-8-sig"))
        if not isinstance(updated, dict):
            raise ValueError("归档审核状态须为 JSON 对象")
        updated["book_status"] = None
    result = _summary(book, dry_run)
    if src_pdf.is_file():
        result["pdf_moved"] = str(dst_pdf)
    result["work_moved"] = src_work.is_dir()
    if dry_run:
        return result
    with ExitStack() as rollback:
        if result["pdf_moved"]:
            _move(src_pdf, dst_pdf, rollback)
        if result["work_moved"]:
            _move(src_work, dst_work, rollback)
        if updated is not None:
            dest = dst_work / "boundaries" / "review_pages.json"
            _within(dest, dst_work)
            content = json.dumps(updated, ensure_ascii=False, indent=2) + "\n"
            split_plan._atomic_write(dest, content.encode("utf-8"))
            rollback.callback(split_plan._atomic_write, dest, original)
        result["excel_updated"] = _update_excel_archived(book, False)
        rollback.pop_all()
    for parent in (src_pdf.parent, src_work.parent):
        _prune_empty_parents(parent, paths.books_archive())
    return result
