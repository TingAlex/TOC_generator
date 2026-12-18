"""
拆分边界分析：找出「相邻两节」的边界页，渲染其顶部供 Claude 看图判读 fresh / shared。

背景：拆分时第 N 节取 `[起页, 下一节起页-1]`，下一节起页那一**整页**归 PDF2。若下一节在该页
**中间**才开始，则该页顶部是第 N 节的结尾——没进 PDF1 → PDF1 不完整。判读规则：

  · 边界页（= 下一节首页）顶部是「新节标题横幅」→ **fresh**：上一节在上一页就结束了，PDF1 已完整。
  · 顶部是「上一节正文 / 习题残留」→ **shared**：需把这页并入 PDF1（split.py 据 sidecar 把前一节 +1 页）。

本模块只负责「找边界 + 渲染顶部裁剪 / 整页网格 + 拼 montage + 打印清单」；判读由 Claude
看图完成，结果写入 `books-work/{书}/boundary_overlap.txt`（每行 `印刷页|标题`，列出 shared
边界）。v1.5 起另可用 `grid` 渲染整页 10% 网格，供判读「新章节起始线」并写入
`boundary_mask.txt`（每行 `印刷页|标题|0.62`），拆分时对边界页两侧互补盖白。
拼图仅用 pymupdf（不引入 Pillow）。
"""

import fitz  # pymupdf

from . import paths

_LABEL_H = 20  # montage 每格顶部标签条高度（px，1pt≈1px 渲染）


def compute_boundaries(filtered: list[dict], offset: int, total_pages: int, *,
                       skip_same_page_parent: bool = True) -> list[dict]:
    """找出相邻条目之间页码递增的边界，与 split._section_ranges 同步。

    返回按文档顺序、按 `(印刷页, 标题)` 去重的列表：
    `[{page, title, level, pdf_page, prev_title}]`。
    `prev_title` 为文档中紧邻其上的条目标题（= 物理上紧接的 PDF1），仅作清单可读性提示。
    skip_same_page_parent 与拆分 API 一致；同页条目没有溢出边界，两种模式结果相同。
    """
    seen: set[tuple[int, str]] = set()
    out: list[dict] = []
    for i in range(len(filtered) - 1):
        e, nxt = filtered[i], filtered[i + 1]
        if nxt["page"] <= e["page"]:
            continue
        key = (nxt["page"], nxt["title"])
        pdf_page = nxt["page"] + offset
        if key not in seen and 1 <= pdf_page <= total_pages:
            seen.add(key)
            out.append({
                "page": nxt["page"], "title": nxt["title"], "level": nxt["level"],
                "pdf_page": pdf_page, "prev_title": e["title"],
            })
    return out


def _emitted_entries(filtered: list[dict], *, skip_same_page_parent: bool = True) -> list[tuple]:
    """Sections in split order, with the heading of each skipped parent shell.

    A parent belongs to its first emitted child, not to later siblings on the
    same page (whose own headings must remain independent mask anchors).
    """
    parents = {}
    emitted = []
    for i, entry in enumerate(filtered):
        if (i < len(filtered) - 1 and filtered[i + 1]["page"] == entry["page"]
                and skip_same_page_parent and entry["level"] < filtered[i + 1]["level"]):
            parents.setdefault(entry["page"], entry["title"])
            continue
        emitted.append((entry, parents.pop(entry["page"], None)))
    return emitted


def compute_mask_boundaries(filtered: list[dict], offset: int, total_pages: int,
                            overlap: set[tuple[int, str]], *,
                            skip_same_page_parent: bool = True) -> list[dict]:
    """Shared transitions between emitted sections, including same-page starts."""
    emitted = _emitted_entries(filtered, skip_same_page_parent=skip_same_page_parent)
    seen, out = set(), []
    for (prev, _), (curr, parent) in zip(emitted, emitted[1:]):
        page, title = curr["page"], curr["title"]
        pdf_page = page + offset
        if not 1 <= pdf_page <= total_pages or page < prev["page"]:
            continue
        same_page = page == prev["page"]
        if not same_page:
            if (page, title) not in overlap:
                aliases = ([parent] if parent is not None else []) + list(curr.get("alias_titles", ()))
                alias = next((alt for alt in aliases if (page, alt) in overlap), None)
                if alias is None:
                    continue
                title = alias
        key = (page, title)
        if key in seen:
            continue
        seen.add(key)
        out.append(dict(page=page, title=title, section_title=curr["title"],
                        heading_title=curr.get("heading_title") or parent or curr["title"], level=curr["level"],
                        pdf_page=pdf_page, prev_title=prev["title"], same_page=same_page))
    return out


def _top_crop(doc: fitz.Document, pdf_page: int, top_frac: float, dpi: int) -> fitz.Pixmap:
    """渲染某页（1-based）顶部 top_frac 的裁剪为 Pixmap。"""
    page = doc[pdf_page - 1]
    r = page.rect
    clip = fitz.Rect(r.x0, r.y0, r.x1, r.y0 + r.height * top_frac)
    return page.get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72), clip=clip, alpha=False)


def _build_montage(cells: list[tuple[fitz.Pixmap, str]], cols: int) -> fitz.Pixmap:
    """把 [(裁剪, 标签)] 拼成一张 montage（grid），返回渲染好的 Pixmap。标签用 ASCII（避免 CJK 字体）。"""
    cw = max(c.width for c, _ in cells)
    ch = max(c.height for c, _ in cells)
    cell_w, cell_h = cw, ch + _LABEL_H
    rows = (len(cells) + cols - 1) // cols
    with fitz.open() as doc:
        page = doc.new_page(width=cell_w * cols, height=cell_h * rows)
        for k, (pix, label) in enumerate(cells):
            col, row = k % cols, k // cols
            x0, y0 = col * cell_w, row * cell_h
            page.insert_text((x0 + 4, y0 + 14), label, fontsize=11, fontname="helv", color=(0.6, 0, 0))
            img_rect = fitz.Rect(x0, y0 + _LABEL_H, x0 + pix.width, y0 + _LABEL_H + pix.height)
            page.insert_image(img_rect, pixmap=pix)
        out = page.get_pixmap(matrix=fitz.Matrix(1, 1), alpha=False)
    return out


def render_boundaries(book: str, *, offset: int, level: int = 3,
                      top_frac: float = 0.45, cols: int = 2, per_montage: int = 6,
                      dpi: int = 110) -> list[dict]:
    """渲染该书所有边界页顶部 → books-work/{书}/boundaries/montage_NN.png，并打印清单。

    返回 compute_boundaries 的结果（含每条对应的格子序号），供调用方/人工核对。
    """
    from . import toc as toc_mod  # 局部导入避免循环

    book = paths.checked_stem(book)
    toc_path = paths.toc_parsed_path(book)
    pdf_path = paths.source_pdf(book)
    if not toc_path.exists():
        raise FileNotFoundError(f"找不到 TOC 文件：{toc_path}")

    entries = toc_mod.load_file(toc_path)
    filtered = [e for e in entries if e["level"] <= level]
    if not filtered:
        raise ValueError(f"toc_parsed.txt 中没有第 {level} 层及以上条目")

    if cols < 1 or per_montage < 1 or dpi < 1:
        raise ValueError("列数、每张拼图的格数和 DPI 须为正数")
    if not 0 < top_frac <= 1:
        raise ValueError("裁剪比例须大于 0 且不超过 1")
    with fitz.open(str(pdf_path)) as doc:
        total_pages = len(doc)
        boundaries = compute_boundaries(filtered, offset, total_pages)
        if not boundaries:
            print("没有需判读的边界。")
            return []

        out_dir = paths.boundaries_dir(book)
        out_dir.mkdir(parents=True, exist_ok=True)
        # 清掉旧 montage，避免与本次清单错位
        for old in out_dir.glob("montage_*.png"):
            old.unlink()

        print(f"源 PDF：{pdf_path.name}，共 {total_pages} 页；offset={offset}，level={level}")
        print(f"待判读边界：{len(boundaries)} 个（渲染各边界页顶部 {int(top_frac * 100)}%）\n")
        print("序号 | 印刷页 | 下一节（PDF2 首页，待判 fresh/shared） | ← 上一节（PDF1）")
        print("-" * 78)
        for i, b in enumerate(boundaries):
            b["cell"] = i + 1
            print(f"  {i + 1:>2} | {b['page']:>4} | {b['title']}  | {b['prev_title']}")

        # 每次只保留一张拼图的原始像素，避免大书整批常驻内存。
        for n_mon, s in enumerate(range(0, len(boundaries), per_montage), 1):
            cells = [(_top_crop(doc, b["pdf_page"], top_frac, dpi),
                      f"[{b['cell']}] p{b['page']} (PDF {b['pdf_page']})")
                     for b in boundaries[s:s + per_montage]]
            montage = _build_montage(cells, cols)
            fp = out_dir / f"montage_{n_mon:02d}.png"
            montage.save(str(fp))
            print(f"\n  montage_{n_mon:02d}.png  ← 序号 {s + 1}–{s + len(cells)}  ({montage.width}x{montage.height})")
            del cells, montage
    print(f"\n输出至：{out_dir}")
    print("判读后把 shared 边界写入 boundary_overlap.txt（每行 `印刷页|标题`），再重切。")
    return boundaries


def _grid_cell(doc: fitz.Document, pdf_page: int, dpi: int = 72,
               step: float = 0.1) -> fitz.Pixmap:
    """整页渲染 + 每 10% 一条红色水平参考线（线旁标百分比），供人工读出起始线 y 比例。"""
    page = doc[pdf_page - 1]
    pix = page.get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72), alpha=False)
    with fitz.open() as tmp:
        canvas = tmp.new_page(width=pix.width, height=pix.height)
        canvas.insert_image(canvas.rect, pixmap=pix)
        for i in range(1, 10):
            y = pix.height * i * step
            canvas.draw_line(fitz.Point(0, y), fitz.Point(pix.width, y),
                             color=(1, 0, 0), width=1, overlay=True)
            canvas.insert_text((6, y - 4), f"{int(round(i * step * 100))}%",
                               fontsize=10, fontname="helv", color=(1, 0, 0), overlay=True)
        out = canvas.get_pixmap(matrix=fitz.Matrix(1, 1), alpha=False)
    return out


def render_boundary_grid(book: str, *, offset: int, level: int = 3,
                         cols: int = 2, per_montage: int = 4,
                         dpi: int = 72, only_shared: bool = True) -> list[dict]:
    """渲染 shared 边界页的整页 10% 网格 → books-work/{书}/boundaries/mask_grid_NN.png。

    打印的清单每行就是 `boundary_mask.txt` 的前两列，看图补上第三列 y 比例即可。
    缺省只渲染 boundary_overlap.txt 已标为 shared 的边界；`only_shared=False` 则渲染全部。
    """
    from . import toc as toc_mod, split as split_mod  # 局部导入避免循环

    book = paths.checked_stem(book)
    toc_path = paths.toc_parsed_path(book)
    pdf_path = paths.source_pdf(book)
    if not toc_path.exists():
        raise FileNotFoundError(f"找不到 TOC 文件：{toc_path}")

    entries = toc_mod.load_file(toc_path)
    filtered = [e for e in entries if e["level"] <= level]
    if not filtered:
        raise ValueError(f"toc_parsed.txt 中没有第 {level} 层及以上条目")

    if cols < 1 or per_montage < 1 or dpi < 1:
        raise ValueError("列数、每张拼图的格数和 DPI 须为正数")
    with fitz.open(str(pdf_path)) as doc:
        total_pages = len(doc)
        boundaries = compute_boundaries(filtered, offset, total_pages)
        if only_shared:
            overlap = split_mod.load_boundary_overlap(book)
            boundaries = [b for b in boundaries if (b["page"], b["title"]) in overlap]
        if not boundaries:
            print("没有需判读起始线的边界（boundary_overlap.txt 为空？）。")
            return []

        out_dir = paths.boundaries_dir(book)
        out_dir.mkdir(parents=True, exist_ok=True)
        for old in out_dir.glob("mask_grid_*.png"):
            old.unlink()

        print(f"待定线边界：{len(boundaries)} 个（整页 10% 网格；红线标注 10%…90%）\n")
        print("序号 | 印刷页 | 下一节（PDF2 首页） | ← 上一节（PDF1）")
        print("-" * 78)
        for i, b in enumerate(boundaries):
            b["cell"] = i + 1
            print(f"  {i + 1:>2} | {b['page']:>4} | {b['title']}  | {b['prev_title']}")

        # 每次只保留一张拼图的原始像素，避免大书整批常驻内存。
        for n_mon, s in enumerate(range(0, len(boundaries), per_montage), 1):
            cells = [(_grid_cell(doc, b["pdf_page"], dpi),
                      f"[{b['cell']}] p{b['page']} (PDF {b['pdf_page']})")
                     for b in boundaries[s:s + per_montage]]
            montage = _build_montage(cells, cols)
            fp = out_dir / f"mask_grid_{n_mon:02d}.png"
            montage.save(str(fp))
            print(f"\n  mask_grid_{n_mon:02d}.png  ← 序号 {s + 1}–{s + len(cells)}  "
                  f"({montage.width}x{montage.height})")
            del cells, montage
    print(f"\n输出至：{out_dir}")
    print("看图定出「新章节从几条红线处开始」，写 boundary_mask.txt：")
    print("  每行 `印刷页|标题|0.62`（y 比例，0<y<1；照抄上表前两列）")
    print("  再用 toc-split / toc-split-all 重切：PDF1 末页盖白该线以下、PDF2 首页盖白该线以上。")
    return boundaries
