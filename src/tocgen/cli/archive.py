"""toc-archive: archive marked books or restore selected books."""
import argparse
from pathlib import Path

from .. import paths
from ..archive import archive_book, find_archived_books, restore_book


def main() -> None:
    parser = argparse.ArgumentParser(description="归档不用再拆的书籍，或恢复已归档书籍")
    parser.add_argument("--dry-run", action="store_true", help="只显示计划，不修改文件")
    targets = parser.add_mutually_exclusive_group()
    targets.add_argument("--book", nargs="+", help="指定要归档的书名（可含系列路径）")
    targets.add_argument("--restore", nargs="+", help="恢复指定书籍至 books-done / books-work")
    parser.add_argument("--data-dir", type=Path, help="数据根目录")
    args = parser.parse_args()
    if args.data_dir is not None:
        paths.set_data_dir(args.data_dir)
    books = list(dict.fromkeys(args.restore or args.book or find_archived_books()))
    operation = "恢复" if args.restore else "归档"
    print(f"数据目录：{paths.data_dir()}")
    print(f"{'[dry-run] ' if args.dry_run else ''}{operation}计划：共 {len(books)} 本")
    freed = succeeded = failed = 0
    for book in books:
        try:
            result = (restore_book if args.restore else archive_book)(book, dry_run=args.dry_run)
            freed += result["split_bytes_freed"]
            succeeded += 1
            print(f"  · {result['book']}：PDF {'移动' if result['pdf_moved'] else '无'}，"
                  f"工作目录{'移动' if result['work_moved'] else '无'}，"
                  f"删除重复源 PDF {'是' if result['todo_removed'] else '否'}，"
                  f"拆分释放 {result['split_bytes_freed'] / 1024**2:.2f} MB")
        except (OSError, ValueError) as exc:
            failed += 1
            print(f"  [失败] {book}：{exc}")
    print(f"{operation}{'预览' if args.dry_run else '完成'}：成功 {succeeded} 本，失败 {failed} 本，"
          f"{'预计' if args.dry_run else '总计'}释放 {freed / 1024**2:.2f} MB")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
