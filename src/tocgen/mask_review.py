"""Offline, page-centric boundary review. Only sidecars are written; no OCR imports.

Geometry is expressed in displayed PDF coordinates and compiled to the existing
split.MaskSpec contract. All reads, PDF renders and transactions share one lock.
"""
from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import tempfile
import time
from urllib.parse import parse_qs, unquote, urlencode, urlsplit
import webbrowser

import fitz

from . import _http, boundary, paths, registry, split, split_plan, toc

IMAGE_CACHE_BYTES = 128 * 1024 * 1024
STATIC_DIR = Path(__file__).with_name("web") / "static"
HTML_PATH = STATIC_DIR / "index.html"
_STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}


def _static_file(path: str) -> Path | None:
    # Check before normalization too, including Windows drive/stream syntax.
    name = unquote(path).removeprefix("/")
    if not name or any(token in name for token in ("..", "\\", "\0", ":")):
        return None
    if any(part in ("", ".") for part in name.split("/")):
        return None
    try:
        root = STATIC_DIR.resolve()
        file = (root / name).resolve()
        if file.is_relative_to(root) and file.is_file():
            return file
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def _json_file(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}


def _atomic_write(path: Path, content: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, delete=False) as stream:
            name = stream.name
            stream.write(content.encode("utf-8") if isinstance(content, str) else content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if name and os.path.exists(name):
            os.unlink(name)


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n"


def _transaction(contents: dict, validate) -> None:
    old = {p: p.read_bytes() if p.exists() else None for p in contents}
    written = []
    try:
        for path, content in contents.items():
            _atomic_write(path, content)
            written.append(path)
        validate()
    except Exception as error:
        # 未成功替换的文件可能正被 Excel / 同步进程占用，不要再次写入。
        for path in reversed(written):
            try:
                if old[path] is None:
                    path.unlink(missing_ok=True)
                else:
                    _atomic_write(path, old[path])
            except OSError as exc:
                error.add_note(f"回滚失败：{path}：{exc}")
        raise


def _number(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("坐标必须是有限数字")
    if not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError("坐标须在 0 到 1 之间")
    return round(value, 4)


def geometry(data: dict, boundaries: int) -> dict:
    """Validate at serialized precision, before any sidecar writes."""
    if not isinstance(data, dict):
        raise ValueError("geometry 须为对象")
    frame = data["frame_x"]
    if not isinstance(frame, list) or len(frame) != 2:
        raise ValueError("frame_x 须有两个坐标")
    x0, x1 = map(_number, frame)
    if not x0 < x1:
        raise ValueError("保留区左右沿非法")
    if not all(isinstance(data[k], list) for k in ("vlines", "cols", "hcuts", "owners")):
        raise ValueError("几何列表非法")
    vs = list(map(_number, data["vlines"]))
    if (any(not x0 + .03 < v < x1 - .03 for v in vs)
            or any(round(b - a, 4) < .05 for a, b in zip(vs, vs[1:]))):
        raise ValueError("分栏线须递增、间隔至少 0.05，且位于保留区内部")
    cols = [{"top": _number(c["top"]), "bottom": _number(c["bottom"])} for c in data["cols"]]
    if len(cols) != len(vs) + 1 or any(c["top"] >= c["bottom"] for c in cols):
        raise ValueError("每栏须有合法的上下沿")
    cuts = []
    for cut in data["hcuts"]:
        c, y = cut["col"], _number(cut["y"])
        if type(c) is not int or not 0 <= c < len(cols):
            raise ValueError("切线栏号非法")
        if not cols[c]["top"] + .003 < y < cols[c]["bottom"] - .003:
            raise ValueError("切线须在正文上下沿内部")
        cuts.append(dict(col=c, y=y))
    cuts.sort(key=lambda c: (c["col"], c["y"]))
    if any(a["col"] == b["col"] and round(b["y"] - a["y"], 4) < .006
           for a, b in zip(cuts, cuts[1:])):
        raise ValueError("同栏切线间距至少为 0.006")
    owners = data["owners"]
    if len(owners) != len(cols) + len(cuts) or any(
            type(o) is not int or not 0 <= o <= boundaries for o in owners):
        raise ValueError("每个块须有合法的所属节号")
    raw_patches = data.get("patches", [])
    if not isinstance(raw_patches, list):
        raise ValueError("patches 须为列表")
    patches = []
    for patch in raw_patches:
        if not isinstance(patch, dict):
            raise ValueError("补丁须为对象")
        rect = patch.get("rect")
        if not isinstance(rect, list) or len(rect) != 4:
            raise ValueError("补丁 rect 须有四个坐标")
        px0, py0, px1, py1 = map(_number, rect)
        if (not px0 < px1 or not py0 < py1
                or round(px1 - px0, 4) < .004 or round(py1 - py0, 4) < .004):
            raise ValueError("补丁须有序且宽高至少为 0.004")
        role = patch.get("role")
        if not ((type(role) is str and role in ("common", "none"))
                or (type(role) is int and 0 <= role <= boundaries)):
            raise ValueError("补丁归属非法")
        patches.append(dict(rect=[px0, py0, px1, py1], role=role))
    return dict(frame_x=[x0, x1], vlines=vs, cols=cols, hcuts=cuts, owners=list(owners), patches=patches)


def page_blocks(geo: dict, landscape: bool) -> list[tuple[int, tuple, int]]:
    gap = .004 if landscape else .002
    edges = [geo["frame_x"][0], *geo["vlines"], geo["frame_x"][1]]
    blocks = []
    for c, col in enumerate(geo["cols"]):
        x0 = round(edges[c] + (gap if c else 0), 4)
        x1 = round(edges[c + 1] - (gap if c < len(edges) - 2 else 0), 4)
        ys = [col["top"], *sorted(h["y"] for h in geo["hcuts"] if h["col"] == c), col["bottom"]]
        for y0, y1 in zip(ys, ys[1:]):
            blocks.append((c, (x0, y0, x1, y1), geo["owners"][len(blocks)]))
    return blocks


def _cell_strips(geo, landscape):
    """Partition at every block/patch edge; later patches win, gaps stay common."""
    blocks = page_blocks(geo, landscape)
    xs = sorted({x for _, (x0, _, x1, _), _ in blocks for x in (x0, x1)}
                | {x for p in geo["patches"] for x in (p["rect"][0], p["rect"][2])})
    ys = sorted({y for _, (_, y0, _, y1), _ in blocks for y in (y0, y1)}
                | {y for p in geo["patches"] for y in (p["rect"][1], p["rect"][3])})
    for x0, x1 in zip(xs, xs[1:]):
        if round(x1 - x0, 4) < .0001:
            continue
        cells = []
        for y0, y1 in zip(ys, ys[1:]):
            if round(y1 - y0, 4) < .0001:
                continue
            mx, my = (x0 + x1) / 2, (y0 + y1) / 2
            role = "common"
            for patch in reversed(geo["patches"]):
                a, b, c, d = patch["rect"]
                if a <= mx <= c and b <= my <= d:
                    role = patch["role"]
                    break
            else:
                for _, (a, b, c, d), owner in blocks:
                    if a <= mx <= c and b <= my <= d:
                        role = owner
                        break
            cells.append(((x0, y0, x1, y1), role))
        yield cells


def _merge_cells(strips, masked):
    """Merge vertical runs first, then extend identical runs across x strips."""
    result, active = [], {}
    for cells in strips:
        runs = []
        for rect, role in cells:
            if not masked(role):
                continue
            if runs and runs[-1][3] == rect[1]:
                runs[-1] = (*runs[-1][:3], rect[3])
            else:
                runs.append(rect)
        next_active = {}
        for rect in runs:
            key = rect[1], rect[3]
            i = active.get(key)
            if i is not None and abs(result[i][2] - rect[0]) < .0001:
                result[i] = (result[i][0], rect[1], rect[2], rect[3])
            else:
                i = len(result)
                result.append(rect)
            next_active[key] = i
        active = next_active
    return tuple(result)


def effective_owners(geo: dict, boundaries: int, landscape: bool = False) -> set[int]:
    geo = geometry(geo, boundaries)
    if not geo["patches"]:
        return set(geo["owners"])
    return {role for cells in _cell_strips(geo, landscape) for _, role in cells if type(role) is int}


def is_all_prev(geo: dict, boundaries: int, landscape: bool = False) -> bool:
    """Return True when a 1-boundary page belongs exclusively to section A (0)."""
    if boundaries != 1:
        return False
    geo = geometry(geo, boundaries)
    if not geo["patches"]:
        return set(geo["owners"]) == {0}
    blocks = page_blocks(geo, landscape)
    xs = sorted({x for _, (x0, _, x1, _), _ in blocks for x in (x0, x1)}
                | {x for p in geo["patches"] for x in (p["rect"][0], p["rect"][2])})
    ys = sorted({y for _, (_, y0, _, y1), _ in blocks for y in (y0, y1)}
                | {y for p in geo["patches"] for y in (p["rect"][1], p["rect"][3])})
    roles = set()
    for x0, x1 in zip(xs, xs[1:]):
        if round(x1 - x0, 4) < .0001:
            continue
        for y0, y1 in zip(ys, ys[1:]):
            if round(y1 - y0, 4) < .0001:
                continue
            mx, my = (x0 + x1) / 2, (y0 + y1) / 2
            for patch in reversed(geo["patches"]):
                a, b, c, d = patch["rect"]
                if a <= mx <= c and b <= my <= d:
                    roles.add(patch["role"])
                    break
            else:
                for _, (a, b, c, d), owner in blocks:
                    if a <= mx <= c and b <= my <= d:
                        roles.add(owner)
                        break
    return roles == {0}


def compile_page(geo: dict, boundaries: int, landscape: bool = False) -> list[split.MaskSpec]:
    geo = geometry(geo, boundaries)
    if geo["patches"]:
        strips = list(_cell_strips(geo, landscape))
        return [split.MaskSpec(
            _merge_cells(strips, lambda role: role == "none" or (type(role) is int and role > j)),
            _merge_cells(strips, lambda role: role == "none" or (type(role) is int and role <= j)),
        ) for j in range(boundaries)]
    blocks = page_blocks(geo, landscape)

    def rectangles(j, last):
        result, previous_col = [], None
        for c, rect, owner in blocks:
            if (owner > j) != last:
                continue
            if result and previous_col == c and result[-1][3] == rect[1]:
                result[-1] = (*result[-1][:3], rect[3])
            else:
                result.append(rect)
            previous_col = c
        return tuple(result)

    return [split.MaskSpec(rectangles(j, True), rectangles(j, False)) for j in range(boundaries)]


def _default_page(landscape, auto_frame=None):
    if auto_frame and "frame_x" in auto_frame:
        result = deepcopy(auto_frame)
        result["hcuts"] = []
        result["owners"] = [0] * len(result["cols"])
        result["patches"] = []
        return geometry(result, 0)
    frame = auto_frame or {}
    top, bottom = frame.get("body_top", .04), frame.get("body_bottom", .94)
    return geometry(dict(frame_x=[frame.get("body_left", 0), frame.get("body_right", 1)],
                vlines=[.5] if landscape else [],
                cols=[dict(top=top, bottom=bottom) for _ in range(2 if landscape else 1)],
                hcuts=[], owners=[0] * (2 if landscape else 1)), 0)


def page_from_specs(specs: list[split.MaskSpec], landscape: bool, auto_frame=None) -> dict:
    """Recover columns and all horizontal edges; infer owners from nested masks.

    Rectangle x extents form column groups. Interior gutters are kept, just as
    in the splitter. Sampling every cell handles several boundaries on one page.
    """
    rects = [r for spec in specs for r in (*spec.pdf1_last, *spec.pdf2_first)]
    if not rects:
        return geometry(_default_page(landscape, auto_frame), len(specs))
    groups = []
    for r in sorted(rects):
        if groups and r[0] < max(v[2] for v in groups[-1]) - .0001:
            groups[-1].append(r)
        else:
            groups.append([r])
    spans = [(min(r[0] for r in rs), max(r[2] for r in rs)) for rs in groups]
    while len(groups) > 1:
        frame_lo, frame_hi = spans[0][0], spans[-1][1]
        vlines = [round((a[1] + b[0]) / 2, 4) for a, b in zip(spans, spans[1:])]
        bad = next((i for i, v in enumerate(vlines)
                    if not frame_lo + .03 < v < frame_hi - .03
                    or (i > 0 and round(v - vlines[i - 1], 4) < .05)), None)
        if bad is None:
            break
        merge_idx = max(0, bad - 1) if (bad > 0 and round(vlines[bad] - vlines[bad - 1], 4) < .05) else bad
        if vlines[bad] >= frame_hi - .03:
            merge_idx = len(groups) - 2
        groups[merge_idx].extend(groups.pop(merge_idx + 1))
        spans = [(min(r[0] for r in rs), max(r[2] for r in rs)) for rs in groups]
    result = dict(frame_x=[spans[0][0], spans[-1][1]],
                  vlines=[round((a[1] + b[0]) / 2, 4) for a, b in zip(spans, spans[1:])],
                  cols=[], hcuts=[], owners=[])
    for c, rs in enumerate(groups):
        top, bottom = round(min(r[1] for r in rs), 4), round(max(r[3] for r in rs), 4)
        result["cols"].append(dict(top=top, bottom=bottom))
        raw_ys = sorted({round(y, 4) for r in rs for y in (r[1], r[3])
                         if top + .003 < round(y, 4) < bottom - .003})
        interior = []
        for y in raw_ys:
            if not interior or round(y - interior[-1], 4) >= .006:
                interior.append(y)
        ys = [top, *interior, bottom]
        seg_owners = []
        x = sum(spans[c]) / 2
        for y0, y1 in zip(ys, ys[1:]):
            y = (y0 + y1) / 2
            seg_owners.append(sum(any(a <= x <= b and t <= y <= z for a, t, b, z in s.pdf1_last)
                                  for s in specs))
        kept_cuts, kept_owners = [], [seg_owners[0]]
        for cut_y, owner in zip(interior, seg_owners[1:]):
            if owner == kept_owners[-1]:
                continue
            kept_cuts.append(dict(col=c, y=cut_y))
            kept_owners.append(owner)
        result["hcuts"].extend(kept_cuts)
        result["owners"].extend(kept_owners)
    return geometry(result, len(specs))


def _report_spec(item: dict | None) -> split.MaskSpec | None:
    if not item:
        return None
    if item.get("exclude_next"):
        return split.MaskSpec(exclude_next=True)
    if "rects" in item:
        return split.MaskSpec(*(tuple(tuple(round(v, 4) for v in r) for r in item["rects"][s])
                                for s in ("pdf1_last", "pdf2_first")))
    # Older reports predate explicit rectangles. Reproduce their band/spread.
    if item.get("mode") == "portrait":
        return split.MaskSpec.band(item["cut"], item["body_top"], item["body_bottom"],
                                   item.get("body_left", 0), item.get("body_right", 1))
    if item.get("mode") == "spread":
        g = item.get("gutter", .5)
        lt, lb = item.get("left_body", [.04, .94])
        rt, rb = item.get("right_body", [.04, .94])
        left, right = (.005, lt, round(g-.004, 4), lb), (round(g+.004, 4), rt, .995, rb)
        mode, cut = item.get("submode", item.get("method")), item.get("cut", .5)
        if mode == "left_half":
            return split.MaskSpec((left, right), ())
        if mode == "mid_left":
            return split.MaskSpec(((left[0], cut, left[2], lb), right), ((left[0], lt, left[2], cut),))
        if mode == "mid_right":
            return split.MaskSpec(((right[0], cut, right[2], rb),), (left, (right[0], rt, right[2], cut)))
        return split.MaskSpec((right,), (left,))
    return None


def _line_key(raw):
    line = raw.strip().removeprefix("# skipped:").strip()
    if not line or line.startswith("#"):
        return None
    p, sep, t = line.partition("|")
    try:
        return (int(p), t.split("|")[0].strip()) if sep else None
    except ValueError:
        return None


class ReviewApp:
    def __init__(self, *, level=3, offset=None, cache_size=240, export_dir=None, index_db_path=None):
        self.level, self.offset = level, offset
        self.lock = split_plan.DATA_LOCK
        self.export_dir = export_dir
        self.index_db_path = index_db_path
        if type(cache_size) is not int or cache_size < 0:
            raise ValueError("缓存页数须为非负整数")
        self.cache_size = cache_size
        self.images = OrderedDict()
        self._pdf_meta = OrderedDict()
        self._registry_cache = None

    def _book_key(self, book):
        if not isinstance(book, str) or not book or "\\" in book or book.startswith("/") or book.endswith("/"):
            raise ValueError("未知书名")
        if paths.checked_stem(book) != book:
            raise ValueError("未知书名")
        rel = Path(book)
        if not rel.parts or rel.parts[0].lower() == "backups" or any(p in ("", ".", "..") for p in rel.parts):
            raise ValueError("未知书名")
        work_root = paths.books_work().resolve()
        toc_file = (work_root / rel / "toc_parsed.txt").resolve()
        try:
            actual_rel = toc_file.parent.relative_to(work_root).as_posix()
        except ValueError:
            raise ValueError("未知书名") from None
        if actual_rel != book or not toc_file.is_file():
            raise ValueError("未知书名")
        paths.source_pdf(book)
        return book

    def _offset(self, book):
        if self.offset is not None:
            return self.offset
        reg_path = paths.books_config_path()
        try:
            st = reg_path.stat()
            stat_key = (st.st_mtime_ns, st.st_size)
        except OSError:
            stat_key = None
        cache_key = (id(registry.load), str(reg_path), stat_key)
        if not self._registry_cache or self._registry_cache[0] != cache_key:
            self._registry_cache = (cache_key, registry.load())
        return self._registry_cache[1].get(paths.book_key(book), {}).get("offset", 0) or 0

    def _get_pdf_meta(self, source: Path) -> tuple[int, list[tuple[float, float] | None]]:
        stat = source.stat()
        key = (str(source.resolve()), stat.st_mtime_ns, stat.st_size)
        if key in self._pdf_meta:
            self._pdf_meta.move_to_end(key)
            return self._pdf_meta[key]
        with fitz.open(source) as doc:
            sizes = [None] * len(doc)
        meta = (len(sizes), sizes)
        self._pdf_meta[key] = meta
        while len(self._pdf_meta) > 128:
            self._pdf_meta.popitem(last=False)
        return meta

    @staticmethod
    def summary(detail):
        pages = detail["pages"]
        return dict(book=detail["book"], status=detail["status"], pages=len(pages),
                    confirmed=sum(p["confirmed"] for p in pages),
                    noted=sum(bool(p["note"]) for p in pages), new_pages=sum(p["is_new"] for p in pages),
                    has_plan=paths.split_plan_path(detail["book"]).exists())

    def review_starts(self, book):
        with self.lock:
            detail = self.book(book, migrate=False)
            if detail["pages"] or detail["status"] == "archived":
                raise ValueError("仅用于没有待审边界的未归档书籍")
            f = paths.boundaries_dir(book) / "review_pages.json"
            state = _json_file(f)
            state.update(review_all_starts=True, book_status=None, version=2)
            _atomic_write(f, _json(state))
            return self.book(book)

    def quick_books(self):
        # Existing review snapshots avoid opening every PDF on the home screen.
        books = []
        for key in paths.iter_work_books():
            try:
                state = _json_file(paths.boundaries_dir(key) / "review_pages.json")
                if not state or state.get("review_all_starts") or not paths.source_pdf(key).is_file():
                    books.append(self.summary(self.book(key, migrate=False)))
                    continue
                pages = list(state.get("pages", {}).values())
                confirmed = sum(bool(p.get("confirmed")) for p in pages)
                status = state.get("book_status") or ("in_progress" if confirmed else "not_started")
                # Historical pages survive TOC edits. Only live boundaries require review.
                if status == "done" and (confirmed < len(pages) or
                        len({v[0] for v in state.get("done_keys", [])}) != len(pages)):
                    books.append(self.summary(self.book(key, migrate=False)))
                    continue
                books.append(dict(book=key, status=status, pages=len(pages), confirmed=confirmed,
                    noted=sum(bool(p.get("note")) for p in pages), new_pages=0,
                    has_plan=paths.split_plan_path(key).exists()))
            except FileNotFoundError:
                continue
        return dict(data_dir=str(paths.data_dir()), books=books)

    def books(self):
        with self.lock:
            books = []
            for book in paths.iter_work_books():
                try:
                    detail = self.book(book)
                except FileNotFoundError:
                    continue
                books.append(self.summary(detail))
            return dict(data_dir=str(paths.data_dir()), books=books)

    def book(self, book, *, migrate=True):
        with self.lock:
            book = self._book_key(book)
            folder = paths.boundaries_dir(book)
            state_path = folder / "review_pages.json"
            state = _json_file(state_path)
            legacy = _json_file(folder / "review_state.json")
            reviews = {(i["page"], i["title"]): i for i in legacy.get("items", [])}
            auto = {(i["page"], i["title"]): i for i in _json_file(folder / "mask_report.json").get("items", [])}
            removed = {tuple(k) for k in state.get("removed_keys", [])}
            if not state_path.exists():
                for raw in legacy.get("removed", {}):
                    key = _line_key(raw)
                    if key:
                        removed.add(key)
            masks = split.load_boundary_mask(book)
            mask_path = paths.boundary_mask_path(book)
            skipped = {_line_key(raw) for raw in mask_path.read_text(encoding="utf-8-sig").splitlines()
                       if raw.strip().startswith("# skipped:")} if mask_path.exists() else set()
            entries, from_plan = split_plan.effective_entries(book, level=self.level)
            all_entries = toc.load_file(paths.toc_parsed_path(book))
            toc.check_nondecreasing(entries)
            offset = self._offset(book)
            pages, page_toc, groups = [], {}, OrderedDict()
            total, sizes = self._get_pdf_meta(paths.source_pdf(book))
            overlap_now = split.load_boundary_overlap(book)
            candidates = overlap_now | removed
            if state.get("review_all_starts"):
                candidates.update((e["page"], e["title"]) for e in entries)
            items = boundary.compute_mask_boundaries(entries, offset, total,
                                                     candidates,
                                                     skip_same_page_parent=not from_plan)
            extend_prev = overlap_now | {k for k, s in masks.items() if s.exclude_next}
            emitted = boundary._emitted_entries(entries, skip_same_page_parent=not from_plan)
            section_ends = {}
            for idx, (e, _) in enumerate(emitted):
                if idx == 0:
                    continue
                if idx == len(emitted) - 1:
                    end_pr = total - offset
                else:
                    nxt, nxt_parent = emitted[idx + 1]
                    if nxt["page"] == e["page"]:
                        end_pr = e["page"]
                    else:
                        end_pr = nxt["page"] if split._matches_boundary(nxt, nxt_parent, extend_prev) else nxt["page"] - 1
                prev_e, _ = emitted[idx - 1]
                section_ends[(e["page"], e["title"], prev_e["title"])] = min(end_pr + offset, total)
            for e in all_entries:
                if 1 <= e["page"] + offset <= total:
                    page_toc.setdefault(str(e["page"] + offset), []).append(e["title"])
            done_keys = {tuple(k) for k in state.get("done_keys", [])}
            for item in items:
                groups.setdefault(item["pdf_page"], []).append(item)
            missing = [n for n in groups if sizes[n-1] is None]
            if missing:
                with fitz.open(paths.source_pdf(book)) as doc:
                    for n in missing:
                        rect = doc[n-1].rect
                        sizes[n-1] = (rect.width, rect.height)
            for pdf_page, bs in groups.items():
                pw, ph = sizes[pdf_page - 1]
                landscape = pw > ph * 1.15
                keys = [(b["page"], b["title"]) for b in bs]
                reports = [auto.get(k) for k in keys]
                specs = [_report_spec(a) or split.MaskSpec() for a in reports]
                auto_geo = page_from_specs(specs, landscape, next((a for a in reports if a), None))
                current = []
                for n, key in enumerate(keys):
                    snapshot = legacy.get("removed", {}).get(f"{key[0]}|{key[1]}", {})
                    if key in skipped and key not in masks:
                        current.append(split.MaskSpec())
                    else:
                        current.append(masks.get(key) or _report_spec(reports[n])
                                       or _report_spec(snapshot.get("geometry")) or split.MaskSpec())
                geo = page_from_specs(current, landscape, auto_geo)
                saved = state.get("pages", {}).get(str(pdf_page))
                notes = [reviews[k].get("note", "").strip() for k in keys if k in reviews]
                confirmed = all(reviews.get(k, {}).get("reviewed", False) for k in keys)
                if not saved and any(k in removed for k in keys):
                    geo["owners"] = [len(bs)] * len(geo["owners"])
                    confirmed = True
                    notes += [legacy.get("removed", {}).get(f"{k[0]}|{k[1]}", {}).get("note", "").strip()
                              for k in keys if k in removed]
                if saved:
                    try:
                        saved_geo = geometry(saved["geometry"], len(bs))
                    except ValueError:
                        if not from_plan:
                            raise
                        # A merged section can invalidate old owner numbers.
                        # Keep its stored review for reset; show the rebuilt
                        # geometry unconfirmed while this plan is active.
                        confirmed = False
                    else:
                        geo, confirmed = saved_geo, saved["confirmed"]
                    note = saved["note"]
                else:
                    note = "\n".join(n for n in notes if n)
                is_new = state.get("book_status") == "done" and any(k not in done_keys for k in keys)
                can_exclude_next = (
                    len(bs) == 1
                    and section_ends.get((bs[0]["page"], bs[0]["section_title"], bs[0]["prev_title"]), pdf_page) > pdf_page
                )
                pages.append(dict(pdf_page=pdf_page, printed_page=bs[0]["page"], landscape=landscape,
                    page_width=pw, page_height=ph, can_exclude_next=can_exclude_next,
                    sections=[bs[0]["prev_title"], *[b["section_title"] for b in bs]],
                    boundaries=[dict(page=b["page"], title=b["title"], same_page=b["same_page"]) for b in bs],
                    geometry=geo, auto_geometry=auto_geo, confirmed=bool(confirmed), note=note,
                    is_new=is_new, low_confidence=any(a is None or a.get("low_confidence", False) for a in reports),
                    reasons=list(dict.fromkeys(r for a in reports for r in (a.get("reasons", []) if a else ["missing_report"])))))
            unsplit_raw = []
            seen_unsplit = set(groups)
            for (prev_e, _), (curr_e, _) in zip(emitted, emitted[1:]):
                pr = curr_e["page"]
                pdf_p = pr + offset
                if pr <= prev_e["page"] or not 1 <= pdf_p <= total or pdf_p in seen_unsplit:
                    continue
                seen_unsplit.add(pdf_p)
                unsplit_raw.append((pdf_p, pr, prev_e["title"], curr_e["title"]))
            missing_unsplit = [p for p, *_ in unsplit_raw if sizes[p - 1] is None]
            if missing_unsplit:
                with fitz.open(paths.source_pdf(book)) as doc:
                    for n in missing_unsplit:
                        rect = doc[n - 1].rect
                        sizes[n - 1] = (rect.width, rect.height)
            unsplit_pages = []
            for pdf_p, pr, prev_title, curr_title in unsplit_raw:
                pw, ph = sizes[pdf_p - 1]
                landscape = pw > ph * 1.15
                ug = _default_page(landscape)
                ug["owners"] = [1] * len(ug["owners"])
                can_ex = section_ends.get((pr, curr_title, prev_title), pdf_p) > pdf_p
                unsplit_pages.append(dict(
                    pdf_page=pdf_p, printed_page=pr, landscape=landscape,
                    page_width=pw, page_height=ph, can_exclude_next=can_ex,
                    sections=[prev_title, curr_title],
                    boundaries=[dict(page=pr, title=curr_title, same_page=False)],
                    geometry=ug, auto_geometry=deepcopy(ug),
                    confirmed=False, note="", is_new=False,
                    low_confidence=False, reasons=[], unsplit=True,
                ))
            if not state_path.exists() and migrate:
                state = dict(version=2, pages={str(p["pdf_page"]): {k: deepcopy(p[k]) for k in ("geometry", "confirmed", "note")}
                                               for p in pages}, removed_keys=[list(k) for k in sorted(removed)],
                             book_status=None, done_keys=[])
                def validate():
                    if _json_file(state_path) != state:
                        raise ValueError("迁移回读校验失败")
                _transaction({state_path: _json(state)}, validate)
            status = "in_progress" if any(p["confirmed"] for p in pages) else "not_started"
            if state.get("book_status") == "done":
                status = "done" if all(p["confirmed"] and not p["is_new"] for p in pages) else "recheck"
            if state.get("book_status") == "archived":
                status = "archived"
            return dict(book=book, total_pages=total, status=status, page_toc=page_toc,
                        pages=pages, unsplit_pages=unsplit_pages)

    def get_split_plan(self, book: str) -> dict:
        with self.lock:
            book = self._book_key(book)
            plan, has_saved_plan = split_plan.load_plan(book, default_level=self.level)
            total_pages, _ = self._get_pdf_meta(paths.source_pdf(book))
            offset = self._offset(book)
            overlap = split.load_boundary_overlap(book)
            items = [dict(item, pdf_page=item["page"] + offset) for item in plan["items"]]
            return dict(book=book, offset=offset, total_pages=total_pages,
                        has_saved_plan=has_saved_plan, base_level=plan["base_level"],
                        overlap_keys=[[p, t] for p, t in sorted(overlap)], items=items)

    def save_split_plan(self, data: dict) -> dict:
        with self.lock:
            book = self._book_key(data.get("book"))
            path = paths.split_plan_path(book)
            previous = path.read_bytes() if path.exists() else None
            if data.get("action") == "reset":
                split_plan.reset_plan(book)
            else:
                split_plan.save_plan(book, data)
            try:
                # 新规划还需能重建审核页。失败时回退，且不要迁移旧审核记录。
                detail = self.book(book, migrate=False)
                plan_payload = self.get_split_plan(book)
                return dict(plan=plan_payload, book_detail=detail, book_summary=self.summary(detail))
            except Exception:
                if previous is None:
                    path.unlink(missing_ok=True)
                else:
                    _atomic_write(path, previous)
                raise

    def notes(self):
        with self.lock:
            notes = []
            for book in paths.iter_work_books():
                try:
                    detail = self.book(book)
                except FileNotFoundError:
                    continue
                notes.extend(dict(book=detail["book"], status=detail["status"],
                                  book_status=detail["status"], **p)
                             for p in detail["pages"] if p["note"])
            return dict(data_dir=str(paths.data_dir()), total=len(notes), notes=notes)

    def _persist(self, detail, state, *, touched=None):
        book = detail["book"]
        folder = paths.boundaries_dir(book)
        mask_path, overlap_path = paths.boundary_mask_path(book), paths.boundary_overlap_path(book)
        old_mask = mask_path.read_text(encoding="utf-8-sig") if mask_path.exists() else ""
        old_overlap = overlap_path.read_text(encoding="utf-8-sig") if overlap_path.exists() else ""
        legacy = _json_file(folder / "review_state.json")
        # Retain unknown/stale records and mask lines: a changed TOC is not a deletion request.
        compat = {(i["page"], i["title"]): deepcopy(i) for i in legacy.get("items", [])}
        skipped = {_line_key(s) for s in old_mask.splitlines() if s.strip().startswith("# skipped:")}
        expected = split.load_boundary_mask(book)
        overlap = split.load_boundary_overlap(book)
        removed = {tuple(k) for k in state.get("removed_keys", [])}
        replacements = {}
        order = []
        touched_set = touched if isinstance(touched, (set, frozenset)) else ({touched} if touched is not None else set())
        for p in detail["pages"]:
            geo, bs = p["geometry"], p["boundaries"]
            first = (bs[0]["page"], bs[0]["title"])
            is_touched = p["pdf_page"] in touched_set
            if state.get("review_all_starts") and first not in overlap | removed and first not in expected:
                if not is_touched and not p["confirmed"]:
                    if p["note"]:
                        state.setdefault("pages", {})[str(p["pdf_page"])] = dict(
                            geometry=deepcopy(geo), confirmed=False, note=p["note"])
                    continue
                if p["confirmed"]:
                    touched_here = True
                else:
                    touched_here = is_touched
            else:
                touched_here = is_touched
            # Only explicitly edited geometry changes sharing. Loading a legacy
            # skipped page or confirming its note must not silently change overlap.
            if touched_here and not bs[0]["same_page"]:
                if 0 not in effective_owners(geo, len(bs), p["landscape"]):
                    overlap.discard(first)
                    removed.add(first)
                else:
                    overlap.add(first)
                    removed.discard(first)
            specs = compile_page(geo, len(bs), p["landscape"])
            all_prev = (
                len(bs) == 1
                and p.get("can_exclude_next", False)
                and is_all_prev(geo, 1, p["landscape"])
            )
            for n, (b, spec) in enumerate(zip(bs, specs)):
                key = (b["page"], b["title"])
                order.append(key)
                skip = key in skipped and not is_touched
                prefix = f"{key[0]}|{key[1]}"
                if skip:
                    replacements[key] = f"# skipped: {prefix}"
                    expected.pop(key, None)
                elif all_prev:
                    spec = split.MaskSpec(exclude_next=True)
                    expected[key] = spec
                    replacements[key] = f"{prefix}|all_prev"
                else:
                    expected[key] = spec
                    classic = (not geo["patches"] and n == 0 and not geo["vlines"] and geo["frame_x"] == [0, 1]
                               and len(geo["hcuts"]) == 1 and geo["owners"] == [0, 1])
                    if classic:
                        values = [geo["hcuts"][0]["y"], geo["cols"][0]["top"], geo["cols"][0]["bottom"]]
                        suffix = "|".join(f"{v:.4f}" for v in values)
                    else:
                        def fmt(rs):
                            return ";".join(",".join(f"{v:.4f}" for v in r) for r in rs) or "-"
                        suffix = f"rects|{fmt(spec.pdf1_last)}|{fmt(spec.pdf2_first)}"
                    replacements[key] = f"{prefix}|{suffix}"
                geom_dict = {"rects": {s: [list(r) for r in getattr(spec, s)] for s in ("pdf1_last", "pdf2_first")}}
                if spec.exclude_next:
                    geom_dict["exclude_next"] = True
                compat[key] = dict(page=key[0], title=key[1], reviewed=p["confirmed"],
                    edited=geo != p["auto_geometry"], skipped=skip, note=p["note"] if n == 0 else "",
                    geometry=geom_dict)
            state.setdefault("pages", {})[str(p["pdf_page"])] = {k: deepcopy(p[k]) for k in ("geometry", "confirmed", "note")}
        # Preserve comments in place, including skipped lines until that page is edited.
        lines, seen = [], set()
        for raw in old_mask.splitlines():
            key = _line_key(raw)
            if key in replacements:
                if key not in seen:
                    lines.append(replacements[key])
                    seen.add(key)
            else:
                lines.append(raw)
        lines.extend(replacements[k] for k in order if k not in seen)
        overlap_lines = [s for s in old_overlap.splitlines() if _line_key(s) is None or _line_key(s) in overlap]
        present = {_line_key(s) for s in overlap_lines}
        for key in sorted(overlap - present):
            pos = next((n for n, s in enumerate(overlap_lines) if _line_key(s) and _line_key(s)[0] > key[0]), len(overlap_lines))
            overlap_lines.insert(pos, f"{key[0]}|{key[1]}")
        state["removed_keys"] = [list(k) for k in sorted(removed)]
        legacy.update(version=1, items=list(compat.values()))
        legacy.setdefault("removed", {})
        contents = {mask_path: "\n".join(lines) + "\n", overlap_path: "\n".join(overlap_lines) + "\n",
                    folder / "review_pages.json": _json(state), folder / "review_state.json": _json(legacy)}
        def validate():
            if split.load_boundary_mask(book) != expected or split.load_boundary_overlap(book) != overlap:
                raise ValueError("遮罩/共用文件回读校验失败，修改已撤销")
            if _json_file(folder / "review_pages.json") != state or _json_file(folder / "review_state.json") != legacy:
                raise ValueError("审核状态回读校验失败，修改已撤销")
        _transaction(contents, validate)

    def update(self, action, data):
        with self.lock:
            # Validate request-only fields before book() can perform first-load migration.
            if "note" in data and not isinstance(data["note"], str):
                raise ValueError("note 须为字符串")
            if "confirmed" in data and type(data["confirmed"]) is not bool:
                raise ValueError("confirmed 须为布尔值")
            if action != "book-status" and type(data.get("pdf_page")) is not int:
                raise ValueError("PDF 页码须为整数")
            detail = self.book(data["book"], migrate=False)
            state = _json_file(paths.boundaries_dir(data["book"]) / "review_pages.json")
            if not state:
                legacy = _json_file(paths.boundaries_dir(data["book"]) / "review_state.json")
                state = dict(version=2, pages={}, removed_keys=[list(k) for raw in legacy.get("removed", {})
                             if (k := _line_key(raw))], book_status=None, done_keys=[])
            target, touched = None, None
            if action == "book-status":
                if data["action"] == "done":
                    if not all(p["confirmed"] for p in detail["pages"]):
                        raise ValueError("须先确认所有页面")
                    state["book_status"] = "done"
                    state["done_keys"] = [[b["page"], b["title"]] for p in detail["pages"] for b in p["boundaries"]]
                elif data["action"] == "archive":
                    state["book_status"] = "archived"
                elif data["action"] in ("reopen", "unarchive"):
                    state["book_status"] = None
                else:
                    raise ValueError("未知书籍状态")
            else:
                target = next((p for p in detail["pages"] if p["pdf_page"] == data["pdf_page"]), None)
                promoted = False
                if target is None and action == "save-page":
                    target = next((p for p in detail.get("unsplit_pages", []) if p["pdf_page"] == data["pdf_page"]), None)
                    if target is not None:
                        promoted = True
                        target = deepcopy(target)
                        target.pop("unsplit", None)
                        detail["pages"].append(target)
                        detail["pages"].sort(key=lambda p: p["pdf_page"])
                if target is None:
                    raise ValueError("不是有效的审核页")
                if action == "reset-page":
                    target.update(geometry=deepcopy(target["auto_geometry"]), confirmed=False)
                    touched = target["pdf_page"]
                elif action == "save-page":
                    if "geometry" in data:
                        target["geometry"] = geometry(data["geometry"], len(target["boundaries"]))
                        touched = target["pdf_page"]
                    if "note" in data:
                        target["note"] = data["note"].strip()
                    if "confirmed" in data:
                        target["confirmed"] = data["confirmed"]
                    if promoted and touched is None:
                        touched = target["pdf_page"]
                else:
                    raise ValueError("未知操作")
            self._persist(detail, state, touched=touched)
            refreshed = self.book(data["book"])
            result = dict(
                page=next((p for p in refreshed["pages"] if target and p["pdf_page"] == target["pdf_page"]), None),
                book_summary=self.summary(refreshed),
            )
            if action == "save-page" and promoted:
                result["book_detail"] = refreshed
            return result

    def promote_starts(self, data: dict) -> dict:
        with self.lock:
            if not isinstance(data, dict):
                raise ValueError("请求体须为对象")
            book = self._book_key(data.get("book"))
            raw_pages = data.get("pdf_pages")
            if not isinstance(raw_pages, list) or not raw_pages or any(type(p) is not int for p in raw_pages):
                raise ValueError("pdf_pages 须为非空整数列表")
            detail = self.book(book, migrate=False)
            if detail["status"] == "archived":
                raise ValueError("已归档书籍不可加入待审队列")
            state = _json_file(paths.boundaries_dir(book) / "review_pages.json")
            if not state:
                legacy = _json_file(paths.boundaries_dir(book) / "review_state.json")
                state = dict(version=2, pages={}, removed_keys=[list(k) for raw in legacy.get("removed", {})
                             if (k := _line_key(raw))], book_status=None, done_keys=[])
            by_page = {p["pdf_page"]: p for p in detail.get("unsplit_pages", [])}
            added = []
            for pdf_p in dict.fromkeys(raw_pages):
                cand = by_page.get(pdf_p)
                if cand is None:
                    continue
                item = deepcopy(cand)
                item.pop("unsplit", None)
                geo = _default_page(item["landscape"])
                if item["landscape"]:
                    geo["owners"] = [0, 1]
                else:
                    geo["hcuts"] = [dict(col=0, y=0.35)]
                    geo["owners"] = [0, 1]
                item["geometry"] = geometry(geo, len(item["boundaries"]))
                item["confirmed"] = False
                detail["pages"].append(item)
                added.append(pdf_p)
            if not added:
                raise ValueError("所选页面均已在审核队列中或不是有效未拆分起点")
            detail["pages"].sort(key=lambda p: p["pdf_page"])
            self._persist(detail, state, touched=set(added))
            refreshed = self.book(book)
            return dict(promoted=added, book_detail=refreshed, book_summary=self.summary(refreshed))

    def sync_library(self, data: dict) -> dict:
        from . import library_export
        if not isinstance(data, dict):
            raise ValueError("请求体须为对象")
        scope = data.get("scope") or ("book" if data.get("book") else "all")
        if scope not in ("book", "all"):
            raise ValueError("同步范围须为 book 或 all")
        dry_run = bool(data.get("dry_run", False))
        prune = bool(data.get("prune", True))
        books = None
        if scope == "book":
            books = [self._book_key(data.get("book"))]
        kwargs = dict(books=books, prune=prune, dry_run=dry_run, skip_if_unchanged=True, fast_index=True)
        if self.export_dir is not None:
            kwargs["output_dir"] = self.export_dir
        if self.index_db_path is not None:
            kwargs["index_db_path"] = self.index_db_path
        started = time.monotonic()
        try:
            result = library_export.export_library(**kwargs)
        except LookupError as exc:
            raise ValueError("该书已归档或不在活跃书目中，无法同步到 OneDrive 教辅库") from exc
        result["scope"] = scope
        result["elapsed_ms"] = round((time.monotonic() - started) * 1000)
        return result

    def page_image(self, book: str, page: int, dpi: int = 144, top: float = 1.0) -> bytes:
        with self.lock:
            self._book_key(book)
            if type(page) is not int or page < 1:
                raise ValueError("PDF 页码越界")
            if type(dpi) is not int or not 36 <= dpi <= 200:
                raise ValueError("DPI 须在 36 到 200 之间")
            if isinstance(top, bool) or not isinstance(top, (int, float)) or not math.isfinite(top) or not 0.1 <= top <= 1.0:
                raise ValueError("top 须在 0.1 到 1.0 之间")
            top = round(float(top), 2)
            source = paths.source_pdf(book)
            stat = source.stat()
            key = (str(source.resolve()), stat.st_mtime_ns, stat.st_size, page, dpi, top)
            if key in self.images:
                self.images.move_to_end(key)
                return self.images[key]
            with fitz.open(source) as doc:
                if not 1 <= page <= len(doc):
                    raise ValueError("PDF 页码越界")
                pdf_page = doc[page - 1]
                clip = None
                if top < 1.0:
                    r = pdf_page.rect
                    clip = fitz.Rect(r.x0, r.y0, r.x1, r.y0 + r.height * top)
                result = pdf_page.get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72),
                                             clip=clip, alpha=False).tobytes("png")
            self.images[key] = result
            self.images.move_to_end(key)
            while len(self.images) > self.cache_size or sum(map(len, self.images.values())) > IMAGE_CACHE_BYTES:
                self.images.popitem(last=False)
            return result



def make_handler(app: ReviewApp):
    from .library_api import LibraryService
    library_service = LibraryService()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def respond(self, status: int, body: bytes, content_type: str, *, cached=False):
            _http.send_bytes(self, status, body, content_type, cached=cached)

        def json_response(self, status, value):
            self.respond(status, json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8"),
                         "application/json; charset=utf-8")

        def do_GET(self):
            if urlsplit(self.path).path.startswith('/api/lib/'):
                return library_service.handle(self)
            try:
                url = urlsplit(self.path)
                query = parse_qs(url.query)
                if url.path in ("/", "/index.html") and _static_file("/index.html"):
                    self.respond(200, HTML_PATH.read_bytes(), _STATIC_TYPES[".html"], cached=False)
                elif url.path == "/api/books":
                    self.json_response(200, app.quick_books() if query.get("quick")==["1"] else app.books())
                elif url.path == "/api/notes":
                    self.json_response(200, app.notes())
                elif url.path == "/api/book":
                    self.json_response(200, app.book(query["book"][0]))
                elif url.path == "/api/split-plan":
                    self.json_response(200, app.get_split_plan(query["book"][0]))
                elif url.path == "/api/page-image":
                    self.respond(200, app.page_image(query["book"][0], int(query["page"][0]),
                                                    int(query.get("dpi", ["144"])[0]),
                                                    float(query.get("top", ["1"])[0])),
                                 "image/png", cached=True)
                elif not url.path.startswith("/api/") and (file := _static_file(url.path)):
                    mime = _STATIC_TYPES.get(file.suffix.lower(), "application/octet-stream")
                    self.respond(200, file.read_bytes(), mime, cached=url.path.startswith("/assets/"))
                else:
                    self.json_response(404, dict(error="未找到接口或资源"))
            except FileNotFoundError as e:
                self.json_response(404, dict(error=str(e)))
            except (ValueError, KeyError, TypeError, IndexError, OverflowError) as e:
                self.json_response(400, dict(error=str(e)))
            except Exception as e:
                self.json_response(500, dict(error=str(e)))

        def do_POST(self):
            if urlsplit(self.path).path.startswith('/api/lib/'):
                return library_service.handle(self)
            try:
                # Local browser requests must come from this server, not another site.
                origin = self.headers.get("Origin")
                if origin and origin != "http://" + self.headers.get("Host", ""):
                    self.json_response(403, dict(error="不接受跨站写入"))
                    return
                action = urlsplit(self.path).path.removeprefix("/api/")
                if action not in {"save-page", "reset-page", "book-status", "split-plan", "review-starts", "promote-starts", "sync-library"}:
                    self.json_response(404, dict(error="未找到接口"))
                    return
                data = _http.read_json(self)
                if data is None:
                    return
                if action == "review-starts":
                    payload = app.review_starts(data["book"])
                elif action == "promote-starts":
                    payload = app.promote_starts(data)
                elif action == "split-plan":
                    payload = app.save_split_plan(data)
                elif action == "sync-library":
                    payload = app.sync_library(data)
                else:
                    payload = app.update(action, data)
                self.json_response(200, payload)
            except FileNotFoundError as e:
                self.json_response(404, dict(error=str(e)))
            except (ValueError, KeyError, TypeError, IndexError, OverflowError) as e:
                self.json_response(400, dict(error=str(e)))
            except Exception as e:
                self.json_response(500, dict(error=str(e)))

        def do_OPTIONS(self):
            if urlsplit(self.path).path.startswith('/api/lib/'):
                return library_service.handle(self)
            self.json_response(404, dict(error='未找到接口'))

    return Handler


def create_server(host="127.0.0.1", port=8765, *, app=None) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), make_handler(app or ReviewApp()))


def serve(*, host="127.0.0.1", port=8765, open_browser=True, book=None, level=3, offset=None):
    with create_server(host, port, app=ReviewApp(level=level, offset=offset)) as server:
        display_host = "127.0.0.1" if host == "0.0.0.0" else host
        url = f"http://{display_host}:{server.server_port}/"
        if book:
            url += "?" + urlencode({"book": book})
        print(f"边界遮罩审核台：{url}\n数据目录：{paths.data_dir()}\n按 Ctrl+C 停止；不会自动重拆 PDF。")
        if open_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
