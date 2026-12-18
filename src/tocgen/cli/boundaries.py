"""toc-boundaries —— 渲染相邻两节的边界页，供 Claude 看图判读。

    toc-boundaries render "书名" [--level 3] [--offset N] [--top-frac 0.45]
        渲染边界页顶部 → 判读 fresh / shared → boundary_overlap.txt（每行 `印刷页|标题`）
    toc-boundaries grid "书名" [--level 3] [--offset N]
        渲染 shared 边界整页 + 10% 网格 → 判读「新章节起始线」→ boundary_mask.txt
        （每行 `印刷页|标题|0.62`），拆分时两侧互补盖白，保证内容只出现一份
    toc-boundaries auto-mask ["书名" | --all] [--force] [--no-preview]
        复用版面缓存 / 预计算 OCR / Paddle 批推理，生成选择性遮罩及审计预览
    toc-boundaries review ["书名" | --book "书名"] [--port 8765] [--no-open]
        启动离线交互审核台；修改只写遮罩与审核状态，不会自动重拆

重切：toc-split / toc-split-all 会自动读这两个 sidecar。详见 boundary.py。
"""

import argparse
from pathlib import Path
import sys
import subprocess

from .. import paths, registry
from ..boundary import render_boundaries, render_boundary_grid


def main() -> None:
    parser = argparse.ArgumentParser(description="渲染拆分边界页供判读或启动遮罩审核台", allow_abbrev=False)
    parser.add_argument("command", choices=["render", "grid", "auto-mask", "review"],
                        help="render：边界页顶部 montage（判 fresh/shared）；"
                             "grid：shared 边界整页 10%% 网格；auto-mask：自动选择性遮罩；review：本地审核台")
    parser.add_argument("book_name", nargs="?",
                        help="书名或书路径，如 薛金星教材全解-人教B/必修第一册；"
                             "唯一命中时可只写片段（必修第一册）")
    parser.add_argument("--level", type=int, choices=[1, 2, 3], default=3,
                        help="拆分最大层级（须与拆分时一致，默认 3）")
    parser.add_argument("--offset", type=int, default=None,
                        help="页码偏移量（不指定则从 books_config.xlsx 读取）")
    parser.add_argument("--top-frac", type=float, default=0.45,
                        help="render：渲染每个边界页顶部的比例（默认 0.45）")
    parser.add_argument("--cols", type=int, default=2, help="montage 列数（默认 2）")
    parser.add_argument("--per-montage", type=int, default=None,
                        help="每张 montage 的格子数（render 默认 6，grid 默认 4）")
    parser.add_argument("--dpi", type=int, default=72, help="grid：整页渲染 DPI（默认 72）")
    parser.add_argument("--all-boundaries", action="store_true",
                        help="grid：渲染全部边界（缺省只渲染 boundary_overlap.txt 里的 shared）")
    parser.add_argument("--data-dir", type=Path, default=None, help="数据根目录")
    parser.add_argument("--all", action="store_true", help="auto-mask：处理所有有 shared 边界的书")
    parser.add_argument("--force", action="store_true", help="auto-mask：刷新本地版面缓存（仍优先复用预计算 OCR）")
    parser.add_argument("--no-preview", action="store_true", help="auto-mask：不生成四宫格预览")
    parser.add_argument("--book", help="review：预选书名（也可使用位置参数）")
    parser.add_argument("--host", default="127.0.0.1", help="review：监听地址")
    parser.add_argument("--port", type=int, default=8765, help="review：监听端口")
    parser.add_argument("--no-open", action="store_true", help="review：不自动打开浏览器")
    args = parser.parse_args()
    if args.command != "auto-mask" and (args.all or args.force or args.no_preview):
        parser.error("--all / --force / --no-preview 仅适用于 auto-mask")
    if args.command != "review" and any(
            a.split("=", 1)[0] in {"--host", "--port", "--no-open", "--book"}
            for a in sys.argv[1:]):
        parser.error("--host / --port / --no-open / --book 仅适用于 review")
    if args.data_dir is not None:
        paths.set_data_dir(args.data_dir)

    if args.command == "review":
        if args.book and args.book_name:
            parser.error("--book 和 book_name 不能同时提供")
        from ..mask_review import serve
        try:
            initial = args.book or args.book_name
            serve(host=args.host, port=args.port, open_browser=not args.no_open,
                  book=paths.resolve_book(initial) if initial else None,
                  level=args.level, offset=args.offset)
        except (OSError, ValueError, LookupError) as e:
            sys.exit(f"错误：{e}")
        return

    if args.command == "auto-mask":
        if bool(args.book_name) == args.all:
            parser.error("auto-mask 必须提供 book_name 或 --all，且两者不能同时提供")
        from ..mask_auto import auto_mask_books
        try:
            # 同页多个起点也要遮罩，即使没有跨页 overlap 记录。
            books = paths.iter_work_books() if args.all else [paths.resolve_book(args.book_name)]
            reports = auto_mask_books(books, level=args.level, offset=args.offset,
                                      force=args.force, preview=not args.no_preview,
                                      skip_missing=args.all)
            if args.all:
                reports = [report for report in reports if report["shared"]]
            for report in reports:
                print(f"{report['book']}：shared={report['shared']}，生成={report['generated']}，"
                      f"low_confidence={report['low_confidence']}")
                for item in report["items"]:
                    if item["low_confidence"]:
                        print(f"  需复核 PDF {item['pdf_page']} | {item['title']} | {', '.join(item['reasons'])}")
                if report["previews"]:
                    print(f"  预览：{Path(report['previews'][0]).parent}")
                if report.get("report"):
                    print(f"  报告：{report['report']}")
            if not reports:
                print("没有生成遮罩报告（无 shared 边界或书籍已跳过）。")
        except (OSError, ValueError, LookupError, subprocess.SubprocessError) as e:
            sys.exit(f"错误：{e}")
        return
    if not args.book_name:
        parser.error(f"{args.command} 必须提供 book_name")
    try:
        book = paths.resolve_book(args.book_name)
    except LookupError as e:
        sys.exit(f"错误：{e}")

    offset = args.offset
    if offset is None:
        state = registry.load().get(paths.book_key(book), {})
        offset = state.get("offset", 0) or 0

    try:
        if args.command == "render":
            render_boundaries(book, offset=offset, level=args.level,
                              top_frac=args.top_frac, cols=args.cols,
                              per_montage=args.per_montage or 6)
        else:
            render_boundary_grid(book, offset=offset, level=args.level,
                                 cols=args.cols, per_montage=args.per_montage or 4,
                                 dpi=args.dpi, only_shared=not args.all_boundaries)
    except (FileNotFoundError, ValueError) as e:
        sys.exit(f"错误：{e}")


if __name__ == "__main__":
    main()
