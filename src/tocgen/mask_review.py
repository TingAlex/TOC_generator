"""Offline boundary-mask reviewer. No OCR/model imports and no PDF writes.

All application operations share a lock: sidecar updates cannot interleave and
PyMuPDF is never used concurrently by the HTTP worker threads.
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
import threading
from urllib.parse import parse_qs, urlencode, urlsplit
import webbrowser

import fitz

from . import boundary, paths, registry, split, toc

HTML_PATH = Path(__file__).with_name("web") / "mask_review.html"
GEOMETRY_KEYS = ("mode", "cut", "body_top", "body_bottom", "body_left", "body_right",
                 "gutter", "left_body", "right_body", "submode", "splits", "col_mode",
                 "start_col", "col_cuts", "rects", "legacy_cut")


def _json_file(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                         dir=path.parent, delete=False) as stream:
            name = stream.name
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if name and os.path.exists(name):
            os.unlink(name)


def _number(value, *, minimum=0.0, maximum=1.0) -> float:
    if isinstance(value, bool):
        raise ValueError("坐标必须是有限数字")
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("坐标必须是有限数字")
    if not minimum <= value <= maximum:
        raise ValueError(f"坐标须在 {minimum} 到 {maximum} 之间")
    return round(value, 4)


def geometry(data: dict) -> tuple[dict, split.MaskSpec]:
    """Validate the serialized precision and use mask_auto's spread conventions."""
    if data.get("mode") == "portrait":
        cut, top, bottom = (_number(data[k]) for k in ("cut", "body_top", "body_bottom"))
        left, right = (_number(data.get(k, default))
                       for k, default in (("body_left", 0.0), ("body_right", 1.0)))
        spec = split.MaskSpec.band(cut, top, bottom, left, right)
        result = dict(mode="portrait", cut=cut, body_top=top, body_bottom=bottom,
                      body_left=left, body_right=right)
    elif data.get("mode") == "columns":
        left = _number(data.get("body_left", 0.0))
        right = _number(data.get("body_right", 1.0))
        top, bottom = (_number(data[k]) for k in ("body_top", "body_bottom"))
        if not (left < right and top < bottom):
            raise ValueError("分栏正文范围非法")
        raw_splits = data["splits"]
        if not isinstance(raw_splits, list) or len(raw_splits) not in (1, 2):
            raise ValueError("分栏须有一或两条分栏线")
        splits = list(map(_number, raw_splits))
        edges = [left, *splits, right]
        if (any(not left + .04 < s < right - .04 for s in splits)
                or any(round(b - a, 4) < .08 for a, b in zip(edges, edges[1:]))):
            raise ValueError("分栏线须递增且每栏宽度至少为 0.08")
        bounds = list(zip(edges, edges[1:]))
        col_mode = data.get("col_mode", "flow")
        result = dict(mode="columns", col_mode=col_mode, body_left=left, body_right=right,
                      body_top=top, body_bottom=bottom, splits=splits)
        if col_mode == "flow":
            raw_start = data["start_col"]
            start = int(raw_start)
            if isinstance(raw_start, bool) or start != raw_start or not 0 <= start < len(bounds):
                raise ValueError("新节起始栏非法")
            cut = _number(data["cut"], minimum=top, maximum=bottom)
            cuts = [bottom if k < start else top if k > start else cut
                    for k in range(len(bounds))]
            result.update(start_col=start, cut=cut)
        elif col_mode == "stepped":
            raw_cuts = data["col_cuts"]
            if not isinstance(raw_cuts, list) or len(raw_cuts) != len(bounds):
                raise ValueError("每栏须有一条切线")
            cuts = [_number(c, minimum=top, maximum=bottom) for c in raw_cuts]
            result["col_cuts"] = cuts
        else:
            raise ValueError("未知分栏模式")
        last, first = [], []
        for k, ((cx0, cx1), cut) in enumerate(zip(bounds, cuts)):
            x0 = round(cx0 + (.002 if k > 0 else 0), 4)
            x1 = round(cx1 - (.002 if k < len(bounds) - 1 else 0), 4)
            if cut < bottom:
                last.append((x0, cut, x1, bottom))
            if cut > top:
                first.append((x0, top, x1, cut))
        if not last and not first:
            raise ValueError("分栏遮罩不可全部为空")
        spec = split.MaskSpec(tuple(last), tuple(first))
    elif data.get("mode") == "spread":
        gutter = _number(data["gutter"], minimum=0.2, maximum=0.8)
        lt, lb = map(_number, data["left_body"])
        rt, rb = map(_number, data["right_body"])
        if not (0.2 <= gutter <= 0.8 and 0 <= lt < lb <= 1 and 0 <= rt < rb <= 1):
            raise ValueError("双页正文范围或中缝坐标非法")
        mode = data["submode"]
        left = (0.005, lt, round(gutter - 0.004, 4), lb)
        right = (round(gutter + 0.004, 4), rt, 0.995, rb)
        cut = None
        if mode == "right_half":
            spec = split.MaskSpec((right,), (left,))
        elif mode == "left_half":
            # Existing auto reports also contain this valid top-left start.
            spec = split.MaskSpec((left, right), ())
        elif mode in {"mid_left", "mid_right"}:
            cut = _number(data["cut"])
            if mode == "mid_left":
                if not lt < cut < lb:
                    raise ValueError("左页切线须在正文上下沿之间")
                spec = split.MaskSpec(((left[0], cut, left[2], lb), right),
                                      ((left[0], lt, left[2], cut),))
            else:
                if not rt < cut < rb:
                    raise ValueError("右页切线须在正文上下沿之间")
                spec = split.MaskSpec(((right[0], cut, right[2], rb),),
                                      (left, (right[0], rt, right[2], cut)))
        else:
            raise ValueError("未知双页起始模式")
        result = dict(mode="spread", gutter=gutter, left_body=[lt, lb],
                      right_body=[rt, rb], submode=mode, cut=cut)
    else:
        raise ValueError("未知遮罩模式")
    result["rects"] = {"pdf1_last": [list(r) for r in spec.pdf1_last],
                       "pdf2_first": [list(r) for r in spec.pdf2_first]}
    return result, spec


def _from_spec(spec: split.MaskSpec) -> dict:
    """Recover editable guides from sidecars, including reports that are absent."""
    a, b = spec.pdf1_last, spec.pdf2_first
    if (len(a) == len(b) == 1 and abs(a[0][0] - b[0][0]) < 1e-4
            and abs(a[0][2] - b[0][2]) < 1e-4 and abs(a[0][1] - b[0][3]) < 1e-4):
        return geometry(dict(mode="portrait", cut=a[0][1], body_top=b[0][1],
                             body_bottom=a[0][3], body_left=a[0][0], body_right=a[0][2]))[0]
    # Columns have a common body band and a 0.004-wide interior gutter.
    # Reconstruct them only when regenerating the guides reproduces every rectangle.
    spans = sorted({(r[0], r[2]) for r in a + b})
    if len(spans) in (2, 3) and all(abs(spans[k + 1][0] - spans[k][1] - .004) < 1e-4
                                  for k in range(len(spans) - 1)):
        top, bottom = min(r[1] for r in a + b), max(r[3] for r in a + b)
        cuts = []
        for x0, x1 in spans:
            last = [r for r in a if r[0] == x0 and r[2] == x1]
            first = [r for r in b if r[0] == x0 and r[2] == x1]
            cuts.append(last[0][1] if last else first[0][3])
        base = dict(mode="columns", body_left=spans[0][0], body_right=spans[-1][1],
                    body_top=top, body_bottom=bottom,
                    splits=[round((l[1] + r[0]) / 2, 4) for l, r in zip(spans, spans[1:])])
        try:
            geo, recovered = geometry(dict(base, col_mode="stepped", col_cuts=cuts))
        except ValueError:
            geo, recovered = None, None
        if recovered == spec:
            for start in range(len(spans)):
                if cuts == [bottom if k < start else top if k > start else cuts[start]
                            for k in range(len(spans))]:
                    return geometry(dict(base, col_mode="flow", start_col=start, cut=cuts[start]))[0]
            return geo
    rects = a + b
    left = [r for r in rects if r[2] <= .8 and r[0] < .2]
    right = [r for r in rects if r[0] >= .2 and r[2] > .8]
    gutter = (left[0][2] + .004 if left else right[0][0] - .004 if right else .5)
    lb = [min(r[1] for r in left), max(r[3] for r in left)] if left else [.04, .94]
    rb = [min(r[1] for r in right), max(r[3] for r in right)] if right else [.04, .94]
    mode, cut = "right_half", None
    if len(a) == 2 and not b:
        mode = "left_half"
    elif len(a) == 2 and len(b) == 1:
        mode, cut = "mid_left", b[0][3]
    elif len(a) == 1 and len(b) == 2:
        mode, cut = "mid_right", a[0][1]
    result = dict(mode="spread", gutter=round(gutter, 4), left_body=lb,
                  right_body=rb, submode=mode, cut=cut)
    # Keep exact existing rectangles even for hand-written, nonstandard sidecars.
    result["rects"] = {"pdf1_last": [list(r) for r in a], "pdf2_first": [list(r) for r in b]}
    return result


def _book_boundaries(entries, offset, total_pages, overlap):
    return boundary.compute_mask_boundaries(entries, offset, total_pages, overlap)


class ReviewApp:
    def __init__(self, *, level: int = 3, offset: int | None = None, cache_size: int = 120):
        self.level, self.offset = level, offset
        self.lock = threading.RLock()
        self.cache_size = cache_size
        self.images: OrderedDict[tuple, bytes] = OrderedDict()

    def _book_key(self, book: str) -> str:
        # Only exact discovered keys; never turn an HTTP path into an arbitrary path.
        if book not in paths.iter_work_books():
            raise ValueError("未知书名或没有 shared 边界")
        paths.source_pdf(book)
        if not split.load_boundary_overlap(book):
            state = _json_file(paths.boundaries_dir(book) / "review_state.json")
            entries = [e for e in toc.load_file(paths.toc_parsed_path(book)) if e["level"] <= self.level]
            offset = self._offset(book)
            with fitz.open(paths.source_pdf(book)) as doc:
                boundaries = _book_boundaries(entries, offset, len(doc), set())
            if not boundaries and not state.get("removed"):
                raise ValueError("未知书名或没有 shared 边界")
        return book

    def _offset(self, book):
        return (self.offset if self.offset is not None else
                registry.load().get(paths.book_key(book), {}).get("offset", 0) or 0)

    @staticmethod
    def summary(book: str, items: list[dict]) -> dict:
        return dict(book=book, total=len(items),
                    low_confidence=sum(bool(i["low_confidence"]) for i in items),
                    reviewed=sum(bool(i["reviewed"]) for i in items),
                    edited=sum(bool(i["edited"]) for i in items),
                    skipped=sum(bool(i["skipped"]) for i in items),
                    noted=sum(bool(i["note"]) for i in items),
                    has_mask=paths.boundary_mask_path(book).exists(),
                    missing_report=not (paths.boundaries_dir(book) / "mask_report.json").exists())

    def books(self) -> dict:
        with self.lock:
            books = []
            for book in paths.iter_work_books():
                try:
                    detail = self.book(book)
                except (FileNotFoundError, ValueError):
                    continue
                if not detail["items"] and not split.load_boundary_overlap(book):
                    continue
                books.append(detail["summary"])
            return dict(data_dir=str(paths.data_dir()), books=books)

    def book(self, book: str) -> dict:
        with self.lock:
            book = self._book_key(book)
            report = _json_file(paths.boundaries_dir(book) / "mask_report.json")
            automatic = {(i["page"], i["title"]): i for i in report.get("items", [])}
            state = _json_file(paths.boundaries_dir(book) / "review_state.json")
            reviews = {(i["page"], i["title"]): i for i in state.get("items", [])}
            masks = split.load_boundary_mask(book)
            legacy, skipped = set(), set()
            mask_path = paths.boundary_mask_path(book)
            if mask_path.exists():
                for raw in mask_path.read_text(encoding="utf-8").splitlines():
                    parts = raw.strip().split("|")
                    if raw.startswith("# skipped: "):
                        p, t = raw[len("# skipped: "):].split("|", 1)
                        skipped.add((int(p), t))
                    elif len(parts) == 3 and not raw.lstrip().startswith("#"):
                        try:
                            legacy.add((int(parts[0]), parts[1].strip()))
                        except ValueError:
                            pass
            offset = self._offset(book)
            entries = [e for e in toc.load_file(paths.toc_parsed_path(book)) if e["level"] <= self.level]
            toc.check_nondecreasing(entries)
            overlap = split.load_boundary_overlap(book)
            items = []
            with fitz.open(paths.source_pdf(book)) as doc:
                total_pages = len(doc)
                page_toc = {}
                for entry in entries:
                    pdf_page = entry["page"] + offset
                    if 1 <= pdf_page <= total_pages:
                        page_toc.setdefault(str(pdf_page), []).append(entry["title"])
                for boundary_item in _book_boundaries(entries, offset, total_pages, overlap):
                    key = (boundary_item["page"], boundary_item["title"])
                    page = doc[boundary_item["pdf_page"] - 1]
                    auto = automatic.get(key)
                    default = dict(mode="portrait", cut=.5, body_top=.04, body_bottom=.94)
                    if page.rect.width > page.rect.height * 1.15:
                        default = dict(mode="spread", gutter=.5, left_body=[.04, .94],
                                       right_body=[.04, .94], submode="right_half", cut=None)
                    initial = None
                    if auto:
                        raw_geo = {k: auto[k] for k in GEOMETRY_KEYS if k in auto}
                        if raw_geo.get("mode") == "portrait":
                            raw_geo.setdefault("body_left", 0.0)
                            raw_geo.setdefault("body_right", 1.0)
                        if raw_geo.get("mode") == "spread":
                            raw_geo["submode"] = auto.get("submode", auto.get("method", "right_half"))
                        initial = geometry(raw_geo)[0]
                        # Reset uses the exact report rectangles, not edited sidecars.
                        if "rects" in auto:
                            initial["rects"] = deepcopy(auto["rects"])
                    current = deepcopy(initial) if initial else geometry(default)[0]
                    review = reviews.get(key, {})
                    note = review.get("note", "").strip()
                    if review.get("geometry"):
                        current = deepcopy(review["geometry"])
                    if current.get("mode") == "portrait":
                        current.setdefault("body_left", 0.0)
                        current.setdefault("body_right", 1.0)
                    if key in masks:
                        spec = masks[key]
                        expected = current.get("rects")
                        actual = {"pdf1_last": [list(r) for r in spec.pdf1_last],
                                  "pdf2_first": [list(r) for r in spec.pdf2_first]}
                        if expected != actual:
                            current = _from_spec(spec)
                    if key in legacy:
                        current["legacy_cut"] = current["cut"]
                    items.append({**boundary_item, **current,
                                  "same_page": bool(boundary_item.get("same_page", False)),
                                  "page_width": page.rect.width, "page_height": page.rect.height,
                                  "low_confidence": bool(auto.get("low_confidence", False)) if auto else True,
                                  "reasons": auto.get("reasons", []) if auto else ["missing_report"],
                                  "method": auto.get("method", "manual_default") if auto else "manual_default",
                                  "bbox_source": auto.get("bbox_source", "") if auto else "",
                                  "auto": initial,
                                  "note": note, "has_note": bool(note),
                                  "reviewed": bool(review.get("reviewed", False)),
                                  "edited": bool(review.get("edited", initial is not None
                                                            and current["rects"] != initial["rects"])),
                                  "skipped": bool(review.get("skipped", False) or key in skipped)})
            return dict(book=book, total_pages=total_pages, items=items, page_toc=page_toc,
                        summary=self.summary(book, items))

    def notes(self) -> dict:
        """Collect notes using the same shared-boundary merge as the reviewer."""
        with self.lock:
            notes = []
            fields = ("page", "pdf_page", "title", "prev_title", "note",
                      "low_confidence", "skipped", "reviewed", "edited")
            for book in paths.iter_work_books():
                try:
                    detail = self.book(book)
                except (FileNotFoundError, ValueError):
                    continue
                notes.extend(dict(book=book, **{k: i[k] for k in fields})
                             for i in detail["items"] if i["has_note"])
            return dict(data_dir=str(paths.data_dir()), total=len(notes), notes=notes)

    def page_image(self, book: str, page: int, dpi: int = 144) -> bytes:
        with self.lock:
            self._book_key(book)
            if not 36 <= dpi <= 200:
                raise ValueError("DPI 须在 36 到 200 之间")
            source = paths.source_pdf(book)
            stat = source.stat()
            key = (str(source.resolve()), stat.st_mtime_ns, stat.st_size, page, dpi)
            if key in self.images:
                self.images.move_to_end(key)
                return self.images[key]
            with fitz.open(source) as doc:
                if not 1 <= page <= len(doc):
                    raise ValueError("PDF 页码越界")
                result = doc[page - 1].get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72),
                                                 alpha=False).tobytes("png")
            self.images[key] = result
            while len(self.images) > self.cache_size:
                self.images.popitem(last=False)
            return result

    def _persist(self, book: str, items: list[dict], *, removed=None) -> None:
        mask_path = paths.boundary_mask_path(book)
        old_mask = mask_path.read_text(encoding="utf-8", newline="") if mask_path.exists() else None
        comments = [s for s in (old_mask or "").splitlines()
                    if (not s.strip() or s.lstrip().startswith("#"))
                    and not s.lstrip().startswith("# skipped:")]
        lines = comments or ["# 印刷页|标题|切线|正文上沿|正文下沿 或 印刷页|标题|rects|PDF1矩形|PDF2矩形"]
        expected = {}
        for item in items:
            prefix = f"{item['page']}|{item['title']}"
            if item["skipped"]:
                lines.append(f"# skipped: {prefix}")
                continue
            rects = item["rects"]
            spec = split.MaskSpec(*(tuple(tuple(_number(v) for v in r) for r in rects[s])
                                    for s in ("pdf1_last", "pdf2_first")))
            full_width = (item["mode"] == "portrait" and item.get("body_left", 0.0) <= .0001
                          and item.get("body_right", 1.0) >= .9999)
            if full_width:
                # The compact format implies full width; canonicalize the same
                # tolerance used by mask_auto before checking the serialized mask.
                spec = split.MaskSpec.band(item["cut"], item["body_top"], item["body_bottom"])
                item.update(body_left=0.0, body_right=1.0)
            item["rects"] = {"pdf1_last": [list(r) for r in spec.pdf1_last],
                             "pdf2_first": [list(r) for r in spec.pdf2_first]}
            expected[(item["page"], item["title"])] = spec
            if full_width:
                line = "|".join(f"{item[k]:.4f}" for k in ("cut", "body_top", "body_bottom"))
            else:
                def fmt(rs):
                    return ";".join(",".join(f"{v:.4f}" for v in r) for r in rs) or "-"
                line = f"rects|{fmt(spec.pdf1_last)}|{fmt(spec.pdf2_first)}"
            lines.append(f"{prefix}|{line}")
        state = {"version": 1, "items": [dict(page=i["page"], title=i["title"],
                 geometry={k: i[k] for k in GEOMETRY_KEYS if k in i and k != "legacy_cut"},
                 reviewed=i["reviewed"], edited=i["edited"], skipped=i["skipped"],
                 note=i["note"].strip()) for i in items]}
        state_path = paths.boundaries_dir(book) / "review_state.json"
        state["removed"] = (_json_file(state_path).get("removed", {}) if removed is None else removed)
        try:
            _atomic_write(mask_path, "\n".join(lines) + "\n")
            if split.load_boundary_mask(book) != expected:
                raise ValueError("遮罩文件回读校验失败，修改已撤销")
            _atomic_write(state_path, json.dumps(state, ensure_ascii=False, indent=2) + "\n")
        except Exception:
            if old_mask is None:
                mask_path.unlink(missing_ok=True)
            else:
                _atomic_write(mask_path, old_mask)
            raise

    def update(self, action: str, data: dict) -> dict:
        with self.lock:
            book = data["book"]
            if action in {"remove-boundary", "restore-boundary"}:
                if isinstance(data["page"], bool) or not isinstance(data["page"], int):
                    raise ValueError("印刷页须为整数")
                if not isinstance(data["title"], str):
                    raise ValueError("标题须为字符串")
                return self._change_boundary(action, book, data["page"], data["title"])
            details = self.book(book)
            items = details["items"]
            target = None
            if action == "mark-book-reviewed":
                for item in items:
                    item["reviewed"] = True
            else:
                if isinstance(data["page"], bool) or not isinstance(data["page"], int):
                    raise ValueError("印刷页须为整数")
                target = next((i for i in items if (i["page"], i["title"]) ==
                               (data["page"], data["title"])), None)
                if target is None:
                    raise ValueError("不是有效的 shared 边界")
                if action == "reset-item":
                    if target["auto"] is None:
                        raise ValueError("缺少自动报告，无法重置")
                    target.update(deepcopy(target["auto"]))
                    target.update(reviewed=False, edited=False, skipped=False)
                elif action == "save-item":
                    if "note" in data:
                        if not isinstance(data["note"], str):
                            raise ValueError("note 须为字符串")
                        target["note"] = data["note"].strip()
                        target["has_note"] = bool(target["note"])
                    for flag in ("skipped", "reviewed"):
                        if flag in data and not isinstance(data[flag], bool):
                            raise ValueError(f"{flag} 须为布尔值")
                    skipped = data.get("skipped", False)
                    # A skip can be saved without geometry; retain its last valid guides.
                    if not skipped:
                        geo, _ = geometry(data)
                        target.update(geo)
                        target.pop("legacy_cut", None)
                    target.update(skipped=skipped, reviewed=data.get("reviewed", True))
                    auto = target["auto"]
                    target["edited"] = (target["edited"] if skipped else
                                        auto is None or target["rects"] != auto["rects"])
                else:
                    raise ValueError("未知操作")
            self._persist(book, items)
            return dict(item=target, summary=self.summary(book, items))

    def _change_boundary(self, action, book, page, title):
        """Rewrite sidecars together under update's lock, rolling back on any failure."""
        if book not in paths.iter_work_books():
            raise ValueError("未知书名")
        paths.source_pdf(book)
        overlap_path = paths.boundary_overlap_path(book)
        state_path = paths.boundaries_dir(book) / "review_state.json"
        mask_path = paths.boundary_mask_path(book)
        state = _json_file(state_path)
        removed = deepcopy(state.get("removed", {}))
        key = f"{page}|{title}"
        old = {p: p.read_text(encoding="utf-8", newline="") if p.exists() else None
               for p in (overlap_path, mask_path, state_path)}
        lines = (old[overlap_path] or "").splitlines(keepends=True)

        def line_key(raw):
            if not raw.strip() or raw.lstrip().startswith("#"):
                return None
            p, sep, t = raw.strip().partition("|")
            try:
                return (int(p), t.strip()) if sep else None
            except ValueError:
                return None

        if action == "remove-boundary":
            details = self.book(book)
            target = next((i for i in details["items"] if (i["page"], i["title"]) == (page, title)), None)
            if target is None:
                raise ValueError("不是有效的 shared 边界")
            if target["same_page"]:
                raise ValueError("同页多节无法取消共用，请使用跳过(S)")
            removed[key] = dict(page=page, title=title, note=target["note"],
                                reviewed=target["reviewed"], edited=target["edited"],
                                skipped=target["skipped"],
                                geometry={k: deepcopy(target[k]) for k in GEOMETRY_KEYS if k in target})
            lines = [raw for raw in lines if line_key(raw) != (page, title)]
            items = [i for i in details["items"] if i is not target]
        else:
            # Restore also works after removing a book's final shared boundary.
            if not paths.toc_parsed_path(book).exists():
                raise ValueError("缺少目录文件")
            if (page, title) not in {line_key(raw) for raw in lines}:
                position = next((n for n, raw in enumerate(lines)
                                 if line_key(raw) is not None and line_key(raw)[0] > page), len(lines))
                if position and not lines[position - 1].endswith(("\n", "\r")):
                    lines[position - 1] += "\n"
                lines.insert(position, key + "\n")
        try:
            _atomic_write(overlap_path, "".join(lines))
            if action == "restore-boundary":
                items = self.book(book)["items"]
                target = next((i for i in items if (i["page"], i["title"]) == (page, title)), None)
                if target is None:
                    raise ValueError("不是有效的 shared 边界")
                snapshot = removed.pop(key, None)
                if snapshot:
                    target.update(deepcopy(snapshot["geometry"]))
                    target.update({k: snapshot[k] for k in ("note", "reviewed", "edited", "skipped")})
                    target["has_note"] = bool(target["note"])
            self._persist(book, items, removed=removed)
            refreshed = self.book(book)
        except Exception:
            for path, content in old.items():
                if content is None:
                    path.unlink(missing_ok=True)
                else:
                    _atomic_write(path, content)
            raise
        if action == "remove-boundary":
            return dict(removed=dict(page=page, title=title), item=None,
                        summary=refreshed["summary"], items=refreshed["items"], can_restore=True)
        target = next(i for i in refreshed["items"] if (i["page"], i["title"]) == (page, title))
        return dict(item=target, summary=refreshed["summary"], items=refreshed["items"])


def make_handler(app: ReviewApp):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def respond(self, status: int, body: bytes, content_type: str, *, cached=False):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "max-age=300" if cached else "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def json_response(self, status, value):
            self.respond(status, json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8"),
                         "application/json; charset=utf-8")

        def do_GET(self):
            try:
                url = urlsplit(self.path)
                query = parse_qs(url.query)
                if url.path == "/":
                    self.respond(200, HTML_PATH.read_bytes(), "text/html; charset=utf-8")
                elif url.path == "/api/books":
                    self.json_response(200, app.books())
                elif url.path == "/api/notes":
                    self.json_response(200, app.notes())
                elif url.path == "/api/book":
                    self.json_response(200, app.book(query["book"][0]))
                elif url.path == "/api/page-image":
                    self.respond(200, app.page_image(query["book"][0], int(query["page"][0]),
                                                    int(query.get("dpi", ["144"])[0])),
                                 "image/png", cached=True)
                else:
                    self.json_response(404, dict(error="未找到接口"))
            except FileNotFoundError as e:
                self.json_response(404, dict(error=str(e)))
            except (ValueError, KeyError, TypeError, IndexError, OverflowError) as e:
                self.json_response(400, dict(error=str(e)))
            except Exception as e:
                self.json_response(500, dict(error=str(e)))

        def do_POST(self):
            try:
                # Local browser requests must come from this server, not another site.
                origin = self.headers.get("Origin")
                if origin and urlsplit(origin).netloc != self.headers.get("Host"):
                    self.json_response(403, dict(error="不接受跨站写入"))
                    return
                action = urlsplit(self.path).path.removeprefix("/api/")
                if action not in {"save-item", "reset-item", "mark-book-reviewed",
                                  "remove-boundary", "restore-boundary"}:
                    self.json_response(404, dict(error="未找到接口"))
                    return
                length = int(self.headers.get("Content-Length", 0))
                if not 0 < length <= 65536:
                    raise ValueError("JSON 请求长度非法")
                if self.headers.get_content_type() != "application/json":
                    raise ValueError("请求须使用 application/json")
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError("请求须为 JSON 对象")
                self.json_response(200, app.update(action, data))
            except FileNotFoundError as e:
                self.json_response(404, dict(error=str(e)))
            except (ValueError, KeyError, TypeError, IndexError, OverflowError) as e:
                self.json_response(400, dict(error=str(e)))
            except Exception as e:
                self.json_response(500, dict(error=str(e)))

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
