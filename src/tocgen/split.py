"""
按目录拆分 PDF：依 toc_parsed.txt 把整本切成「章/节/小节」子 PDF，
再以**文件**为单位贪心装进编号子文件夹（01/、02/…），每个文件夹总页数**硬上限** max_pages。

页码转换：PDF页码 = 印刷页码 + offset。

边界白色遮盖：shared 边界页会同时出现在 PDF1 末页与 PDF2 首页。
`boundary_mask.txt` 支持旧切线、选择性正文带和双页矩形；两侧互补遮罩，
选择性格式同时保留两份副本的页眉、页脚、页码与中心书脊。

装箱策略（详见 ARCHITECTURE.md）：
  1. 先把每个章节切成输出文件（含前言页；单章超 max_pages_per_file 时切为 _1/_2/… 多份，
     每份 ≤ max_pages_per_file）。
  2. 再按文件顺序贪心装箱：当前文件夹放不下下一个文件就另起新文件夹。
  只要 max_pages_per_file ≤ max_pages（典型 20 ≤ 100），每个文件夹必然 ≤ max_pages——
  优先保证「文件夹（= OneNote 分区 = 同步单元）大小」这一硬约束；代价是一章的多个 _N
  文件可能落到不同文件夹（这对“按大小同步”的场景是可接受且更安全的）。
"""

import math
import sys
from dataclasses import dataclass

import fitz  # pymupdf

from . import boundary, paths, toc as toc_mod, registry
from .pdf import sanitize_filename


def _sp(s: str) -> None:
    """容错打印（控制台编码不支持的字符不致崩溃）。"""
    enc = getattr(sys.stdout, "encoding", "utf-8") or "utf-8"
    try:
        print(s)
    except UnicodeEncodeError:
        print(s.encode(enc, errors="replace").decode(enc))


def load_boundary_overlap(book: str) -> set[tuple[int, str]]:
    """读边界重叠 sidecar `boundary_overlap.txt` → `{(印刷页, 标题)}`。

    每行 `印刷页|标题`（# 开头或空行忽略）。文件不存在 → 空集（向后兼容，行为同现状）。
    """
    path = paths.boundary_overlap_path(book)
    if not path.exists():
        return set()
    overlap: set[tuple[int, str]] = set()
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        page_str, _, title = line.partition("|")
        try:
            overlap.add((int(page_str.strip()), title.strip()))
        except ValueError:
            print(f"  警告：boundary_overlap.txt 行无法解析，已跳过：{line!r}")
    return overlap


MaskRect = tuple[float, float, float, float]


@dataclass(frozen=True)
class MaskSpec:
    """Normalized rectangles in the displayed (rotated) page coordinates."""

    pdf1_last: tuple[MaskRect, ...] = ()
    pdf2_first: tuple[MaskRect, ...] = ()

    def __post_init__(self) -> None:
        for rect in (*self.pdf1_last, *self.pdf2_first):
            if len(rect) != 4 or not all(math.isfinite(v) for v in rect):
                raise ValueError("invalid mask rectangle")
            x0, y0, x1, y1 = rect
            if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
                raise ValueError("mask rectangles must be ordered and normalized")

    @classmethod
    def band(cls, cut: float, top: float = 0.0, bottom: float = 1.0,
             left: float = 0.0, right: float = 1.0) -> "MaskSpec":
        if not 0 <= left < right <= 1:
            raise ValueError("expected 0 <= body_left < body_right <= 1")
        if not 0 <= top < cut < bottom <= 1:
            raise ValueError("expected 0 <= body_top < cut < body_bottom <= 1")
        return cls(((left, cut, right, bottom),), ((left, top, right, cut),))


def load_boundary_mask(book: str) -> dict[tuple[int, str], MaskSpec]:
    """Read legacy cuts, selective body bands, or explicit per-side rectangles."""
    path = paths.boundary_mask_path(book)
    if not path.exists():
        return {}
    masks: dict[tuple[int, str], MaskSpec] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("|")
        try:
            if len(parts) not in (3, 5):
                raise ValueError("expected 3 or 5 columns")
            page = int(parts[0].strip())
            if parts[2].strip() == "rects" and len(parts) == 5:
                def parse_rects(value: str) -> tuple[MaskRect, ...]:
                    if value.strip() == "-":
                        return ()
                    return tuple(tuple(map(float, r.split(","))) for r in value.split(";"))
                spec = MaskSpec(parse_rects(parts[3]), parse_rects(parts[4]))
            elif len(parts) == 3:
                spec = MaskSpec.band(float(parts[2]))
            else:
                spec = MaskSpec.band(float(parts[2]), float(parts[3]), float(parts[4]))
        except ValueError:
            print(f"  警告：boundary_mask.txt 行格式/坐标非法，已跳过：{line!r}")
            continue
        masks[(page, parts[1].strip())] = spec
    return masks


def _mask_boundary_page(page: fitz.Page, spec: MaskSpec | float, side: str) -> None:
    """Overlay the requested side's rectangles, padding only outer page edges."""
    if not isinstance(spec, MaskSpec):
        spec = MaskSpec.band(spec)
    if side not in ("pdf1_last", "pdf2_first"):
        raise ValueError(f"unknown mask side: {side}")
    r = page.rect
    # 页面左右/外侧各多盖 2pt：矩形边缘正好压在页边界时，抗锯齿会让最外
    # 半像素残留底色（实测为页右缘一条 1px 浅灰线）。切线一侧不加 padding，
    # 保证遮盖线严格落在 frac 上。
    pad = 2.0
    for x0, y0, x1, y1 in getattr(spec, side):
        shown = fitz.Rect(r.x0 + r.width * x0 - (pad if x0 <= 0.005 else 0),
                          r.y0 + r.height * y0 - (pad if y0 <= 0.005 else 0),
                          r.x0 + r.width * x1 + (pad if x1 >= 0.995 else 0),
                          r.y0 + r.height * y1 + (pad if y1 >= 0.995 else 0))
        target = shown * page.derotation_matrix
        page.draw_rect(target, color=None, fill=(1, 1, 1), width=0, overlay=True)


def _section_ranges(filtered: list[dict], offset: int, total_pages: int,
                    overlap: set[tuple[int, str]] | None = None, *,
                    skip_same_page_parent: bool = True) -> list[tuple]:
    """算出每个条目的 PDF 页面范围 → [(title, pdf_start, pdf_end, level)]。

    overlap：`{(印刷页, 标题)}` 集合，标记「首页被上一节内容占顶」的边界条目（下一节）。
    命中时把**前一节**的结尾页 +1，使其完整包含残留页（与下一节首页重叠一页）。详见 boundary.py。
    """
    overlap = overlap or set()
    sections = []
    emitted = boundary._emitted_entries(filtered, skip_same_page_parent=skip_same_page_parent)
    for i, (e, _) in enumerate(emitted):
        lv, title, start = e["level"], e["title"], e["page"]
        if i == len(emitted) - 1:
            end = total_pages - offset
        else:
            nxt, parent = emitted[i + 1]
            if nxt["page"] == start:
                end = start
            else:
                shared = ((nxt["page"], nxt["title"]) in overlap
                          or (parent is not None and (nxt["page"], parent) in overlap))
                end = nxt["page"] if shared else nxt["page"] - 1
        pdf_start = start + offset
        if pdf_start > total_pages:
            print(f"  警告：「{title}」PDF页码 {pdf_start} 超出总页数 {total_pages}，已跳过")
            continue
        pdf_end = min(end + offset, total_pages)
        if pdf_start < 1 or pdf_end < pdf_start:
            continue
        sections.append((title, pdf_start, pdf_end, lv))
    return sections


def _plan_files(sections: list[tuple], *, book: str, filtered: list[dict],
                offset: int, total_pages: int, max_pages_per_file: int | None,
                prefix_digits: int, prefix_sep: str) -> list[dict]:
    """把章节展开为有序的输出文件列表（含前言页 + 各章的 _N 切片）。

    文件保留 section_title、section_start/end 和 section_index，使切片仅在
    原章节的首末页遮盖。单文件页数 ≤ max_pages_per_file。
    """
    files: list[dict] = []

    def add_sliced(base_name: str, start: int, end: int, indent: str,
                   section_title: str = "", section_index: int | None = None) -> None:
        section = dict(section_title=section_title, section_start=start, section_end=end,
                       section_index=section_index)
        count = end - start + 1
        if not max_pages_per_file or count <= max_pages_per_file:
            files.append({"filename": f"{base_name}.pdf", "start": start, "end": end,
                          "pages": count, "indent": indent, **section})
            return
        n_parts = math.ceil(count / max_pages_per_file)
        for i in range(n_parts):
            s = start + i * max_pages_per_file
            e = min(s + max_pages_per_file - 1, end)
            files.append({"filename": f"{base_name}_{i + 1}.pdf", "start": s, "end": e,
                          "pages": e - s + 1, "indent": indent, **section})

    # 000- 前言（PDF 第1页到第一个条目之前），offset>0 时才有
    if filtered and offset > 0:
        fm_end = min(filtered[0]["page"] + offset - 1, total_pages)
        if fm_end >= 1:
            add_sliced(f"000{prefix_sep}{sanitize_filename(book)}", 1, fm_end, "")

    # 正文各条目（序号全局递增）
    for seq, (title, pdf_start, pdf_end, lv) in enumerate(sections, start=1):
        base = f"{seq:0{prefix_digits}d}{prefix_sep}{sanitize_filename(title)}"
        add_sliced(base, pdf_start, pdf_end, "  " * (lv - 1), title, seq - 1)

    return files


def run_split(
    book_name: str,
    *,
    level: int = 3,
    max_pages: int = 100,
    max_pages_per_file: int | None = None,
    prefix_digits: int = 3,
    prefix_sep: str = "-",
    folder_digits: int = 2,
    offset: int | None = None,
    skip_same_page_parent: bool = True,
) -> int:
    """
    拆分一本书。offset 传 None 时从 books_config.xlsx 读取，找不到则 0。
    返回生成的文件数。
    """
    book = paths.stem(book_name)
    toc_path = paths.toc_parsed_path(book)
    out_root = paths.split_root(book)
    pdf_path = paths.source_pdf(book)  # 优先 books-done（带书签版）

    if not toc_path.exists():
        raise FileNotFoundError(f"找不到 TOC 文件：{toc_path}")

    if offset is None:
        state = registry.load().get(paths.book_key(book), {})
        offset = state.get("offset", 0) or 0
    print(f"页码偏移量：{offset}（印刷页码 + {offset} = PDF页码）")

    # 解析 + 过滤层级 + 校验页码不递减
    entries = toc_mod.load_file(toc_path)
    filtered = [e for e in entries if e["level"] <= level]
    if not filtered:
        raise ValueError(f"toc_parsed.txt 中没有第 {level} 层及以上条目")
    toc_mod.check_nondecreasing(filtered)

    # 边界重叠：被上一节占顶的边界条目，使前一节延伸 +1 页保完整（详见 boundary.py）
    overlap = load_boundary_overlap(book)
    if overlap:
        print(f"边界重叠：{len(overlap)} 个边界标为 shared（前一节末尾各 +1 页）")

    src = fitz.open(str(pdf_path))
    total_pages = len(src)

    masks = load_boundary_mask(book)
    boundaries = boundary.compute_mask_boundaries(
        filtered, offset, total_pages, overlap, skip_same_page_parent=skip_same_page_parent)
    same_page_keys = {(b["page"], b["title"]) for b in boundaries if b["same_page"]}
    for printed, title in masks:
        if (printed, title) not in overlap and (printed, title) not in same_page_keys:
            print(f"  警告：遮盖条目不是 shared 边界，已忽略：{printed}|{title}")
        elif not 1 <= printed + offset <= total_pages:
            print(f"  警告：遮盖条目 PDF 页码 {printed + offset} 越界，已忽略：{printed}|{title}")
    print(f"源 PDF：{pdf_path.name}，共 {total_pages} 页")
    print(f"最大拆分层级：{level}，条目数：{len(filtered)}")
    print(f"每文件夹页数上限：{max_pages}（硬上限）"
          + (f"，单文件页数上限：{max_pages_per_file}" if max_pages_per_file else "") + "\n")

    # 1) 章节页面范围 → 2) 展开为输出文件列表（每个文件 ≤ max_pages_per_file）
    sections = _section_ranges(filtered, offset, total_pages, overlap,
                               skip_same_page_parent=skip_same_page_parent)
    section_masks: dict[tuple[int, str], MaskSpec] = {}
    for b in boundaries:
        spec = masks.get((b["page"], b["title"]))
        if spec is None:
            continue
        for j in range(1, len(sections)):
            curr, prev = sections[j], sections[j - 1]
            if (curr[0] == b["section_title"] and curr[1] == b["pdf_page"]
                    and prev[0] == b["prev_title"] and prev[2] == b["pdf_page"]):
                section_masks[j, "start"] = spec
                section_masks[j - 1, "end"] = spec
    if section_masks:
        print(f"边界白色遮盖：{len(section_masks) // 2} 个 shared 边界（按两侧遮罩矩形）")
    planned = _plan_files(sections, book=book, filtered=filtered, offset=offset,
                          total_pages=total_pages, max_pages_per_file=max_pages_per_file,
                          prefix_digits=prefix_digits, prefix_sep=prefix_sep)

    # 3) 以文件为单位贪心装箱（硬上限 max_pages）并写出
    folder_idx, cumulative, total_files, total_masked = 1, 0, 0, 0
    for f in planned:
        # 放不下且当前文件夹非空 → 另起新文件夹（cumulative>0 守卫：不留空文件夹）
        if cumulative + f["pages"] > max_pages and cumulative > 0:
            folder_idx += 1
            cumulative = 0
        if f["pages"] > max_pages:
            _sp(f"  ⚠ 单文件 {f['filename']} 有 {f['pages']} 页 > 文件夹上限 {max_pages}，"
                f"将独占该文件夹并超限（可调小 --max-pages-per-file）")

        folder_name = f"{folder_idx:0{folder_digits}d}"
        out_dir = out_root / folder_name
        out_dir.mkdir(parents=True, exist_ok=True)

        out_doc = fitz.open()
        out_doc.insert_pdf(src, from_page=f["start"] - 1, to_page=f["end"] - 1)

        # shared 边界页在本文件副本上按需盖白（PDF1 末页 / PDF2 首页互补）
        masked_here = 0
        start_mask = section_masks.get((f["section_index"], "start"))
        end_mask = section_masks.get((f["section_index"], "end"))
        for idx, abs_page in enumerate(range(f["start"], f["end"] + 1)):
            applied = False
            if start_mask is not None and abs_page == f["section_start"]:
                _mask_boundary_page(out_doc[idx], start_mask, "pdf2_first")
                applied = True
            if end_mask is not None and abs_page == f["section_end"]:
                _mask_boundary_page(out_doc[idx], end_mask, "pdf1_last")
                applied = True
            masked_here += int(applied)

        out_doc.save(str(out_dir / f["filename"]))
        out_doc.close()

        _sp(f"  [{folder_name}] {f['indent']}{f['filename']}  "
            f"({f['pages']} 页，PDF第{f['start']}–{f['end']}页)"
            + (f"  [白色遮盖 {masked_here} 页]" if masked_here else ""))
        cumulative += f["pages"]
        total_files += 1
        total_masked += masked_here

    src.close()
    print(f"\n完成！共生成 {total_files} 个文件，输出至：{out_root}")
    if total_masked:
        print(f"边界白色遮盖：共处理 {total_masked} 页副本（两侧互补，内容不重复）")
    return total_files
