"""Command line chapter library export."""
import argparse
import time
from pathlib import Path
from .. import paths
from ..library_export import DEFAULT_LIBRARY_DIR, DEFAULT_INDEX_DB, export_library


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=DEFAULT_LIBRARY_DIR)
    parser.add_argument('--index-db',type=Path,default=DEFAULT_INDEX_DB)
    parser.add_argument('--book',action='append')
    parser.add_argument('--workers',type=int,default=4)
    for flag in ('prune','dry-run','index-only'):
        parser.add_argument('--'+flag,action='store_true')
    parser.add_argument('--data-dir',type=Path)
    args = parser.parse_args(argv)
    if args.data_dir is not None:
        paths.set_data_dir(args.data_dir)
    started = time.monotonic()
    try:
        result = export_library(args.output,args.index_db,books=args.book,workers=args.workers,prune=args.prune,dry_run=args.dry_run,index_only=args.index_only)
    except (OSError,ValueError,LookupError) as exc:
        print(f'Export failed: {exc}')
        return 1
    print(f"{result['book_count']} books, {result['block_count']} blocks: {result['written']} written, {result['skipped']} skipped, {result['pruned']} pruned ({time.monotonic()-started:.2f}s)")
    for error in result['errors']:
        print(f"{error['book_key']}: {error['error']}")
    return int(bool(result['errors']))


if __name__ == '__main__':
    raise SystemExit(main())
