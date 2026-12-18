"""Selective boundary masks from cached layout boxes and rendered ink profiles.

Layout boxes provide search windows, never final furniture cut coordinates.
The blank-band rules are retained from demo_ocr_selective_mask / paddle_enhance.
No Paddle dependency is imported in this process.
"""

from __future__ import annotations

import difflib
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import tempfile
import unicodedata

import fitz

from . import boundary, paths, registry, split_plan, toc
from .split import MaskSpec, _mask_boundary_page, load_boundary_mask, load_boundary_overlap

BLANK_MIN_FRAC = 0.006
FURNITURE_SAFE_FRAC = 0.008
INK_ROW_MIN = 2
LAYOUT_MIN_SCORE = 0.25
TITLE_LABELS = {"paragraph_title", "doc_title"}
FURNITURE = {"header", "footer", "number", "aside_text"}


def _norm(value: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", value).casefold() if c.isalnum())


class _Ink:
    """One RGB render per boundary, with cached row and column profiles."""

    def __init__(self, page: fitz.Page):
        self.pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False, colorspace=fitz.csRGB)
        self.samples = self.pix.samples
        self.profiles: dict[tuple[float, float], list[int]] = {}
        self.column_profiles: dict[tuple, list[int]] = {}

    def columns(self, top: float, bottom: float, threshold: int = 170) -> list[int]:
        key = (top, bottom, threshold)
        if key not in self.column_profiles:
            w, h, n = self.pix.width, self.pix.height, self.pix.n
            counts = [0] * w
            for y in range(max(0, int(top * h)), min(h, int(bottom * h))):
                row = self.samples[y * w * n:(y + 1) * w * n]
                for x, (r, g, b) in enumerate(zip(row[0::n], row[1::n], row[2::n])):
                    counts[x] += int(min(r, g, b) < threshold)
            self.column_profiles[key] = counts
        return self.column_profiles[key]

    def rows(self, x_range: tuple[float, float]) -> list[int]:
        if x_range not in self.profiles:
            w, h, n = self.pix.width, self.pix.height, self.pix.n
            x0, x1 = (int(w * f) for f in x_range)
            rows = []
            for y in range(h):
                s = self.samples[(y * w + x0) * n:(y * w + x1) * n]
                rows.append(sum(1 for r, g, b in zip(s[0::n], s[1::n], s[2::n])
                                if r < 170 or g < 170 or b < 170))
            self.profiles[x_range] = rows
        return self.profiles[x_range]


def _blank_runs(rows: list[int], h: int, y0f: float, y1f: float,
                min_ink: int = INK_ROW_MIN, min_width: float = BLANK_MIN_FRAC) -> list[tuple]:
    y0, y1 = max(0, int(h * y0f)), min(h, int(h * y1f))
    runs, start = [], None
    for y in range(y0, y1):
        if rows[y] > min_ink:
            if start is not None:
                runs.append((start, y - 1))
                start = None
        elif start is None:
            start = y
    if start is not None:
        runs.append((start, y1 - 1))
    return [(a / h, b / h) for a, b in runs if (b - a + 1) / h >= min_width]


def find_cut_pixel(page: fitz.Page, x_range=(0.06, 0.94), *, _ink=None) -> dict:
    ink = _ink or _Ink(page)
    runs = _blank_runs(ink.rows(x_range), ink.pix.height, 0.20, 0.80, min_width=0)
    if not runs:
        return {"cut": 0.5, "method": "pixel_midpoint", "fallback": True}
    band = max(runs, key=lambda r: (r[1] - r[0], -abs(sum(r) / 2 - 0.5)))
    return {"cut": sum(band) / 2, "band": band, "method": "pixel_blank_band"}


def find_cut_anchor(page: fitz.Page, title_top: float, x_range=(0.08, 0.92), *, _ink=None) -> dict:
    ink = _ink or _Ink(page)
    h = ink.pix.height
    runs = _blank_runs(ink.rows(x_range), h, max(0, title_top - 0.11), title_top,
                       min_width=0)
    min_ink = INK_ROW_MIN
    if not runs:
        # Thin screenshot frame lines can occupy a few pixels on every row.
        # Relax only in the short title window, never across the whole page.
        min_ink = 8
        runs = _blank_runs(ink.rows(x_range), h, max(0, title_top - 0.06), title_top,
                           min_ink=min_ink, min_width=0)
    if not runs:
        result = find_cut_pixel(page, x_range, _ink=ink)
        result["fallback"] = True
        return result
    adjacent = [r for r in runs if r[1] >= title_top - 4 / h]
    band = adjacent[-1] if adjacent else max(runs, key=lambda r: r[1] - r[0])
    if band[1] - band[0] + 1 / h < BLANK_MIN_FRAC:
        band = max(runs, key=lambda r: r[1] - r[0])
    return {"cut": sum(band) / 2, "band": band, "method": "title_blank_band", "min_ink": min_ink}


def _body_band(ink: _Ink, boxes: list[dict], x_range: tuple,
               *, landscape: bool = False) -> tuple[float, float, list[str]]:
    rows, h = ink.rows(x_range), ink.pix.height
    headers = [b["bbox"] for b in boxes if b["label"] == "header" and b["bbox"][1] < 0.18]
    footers = [b["bbox"] for b in boxes if b["label"] in {"footer", "number"}
               and b["bbox"][1] > 0.82]
    content = [b["bbox"] for b in boxes if b["label"] not in FURNITURE]
    reasons = []
    if headers:
        hb = max(b[3] for b in headers)
        candidates = [r for r in _blank_runs(rows, h, max(0.005, hb - 0.03), 0.30)
                      if r[0] >= hb - 0.006]
        if candidates:
            a, b = candidates[0]
            top = min(max((a + b) / 2, hb + FURNITURE_SAFE_FRAC), b - 0.002)
        else:
            top = hb + FURNITURE_SAFE_FRAC
            reasons.append("header_band_fallback")
    else:
        # Use the blank immediately before the first content, including the
        # actual ink start: OCR boxes can be a little tighter than the glyphs.
        starts = [b[1] for b in content if b[1] < 0.30]
        ink_start = next((y / h for y in range(int(h * 0.015), h)
                          if rows[y] > INK_ROW_MIN), 0.04)
        first = min(starts) if starts else ink_start
        if landscape:
            # Headerless teacher spreads can have an unboxed first body line.
            # Use its ink as well, rather than leaving that line above the mask.
            first = min(first, ink_start)
        candidates = _blank_runs(rows, h, 0.005, min(first, 0.30))
        clean = first > 0.03 and bool(candidates)
        top = sum(candidates[-1]) / 2 if candidates else max(0, min(0.04, first - 0.008))
        if not landscape or not clean:
            reasons.append("no_header_box")
    if footers:
        ft = min(b[1] for b in footers)
        candidates = [r for r in _blank_runs(rows, h, 0.70, min(0.995, ft + 0.03))
                      if r[1] <= ft + 0.004]
        if candidates:
            a, b = candidates[-1]
            bottom = max(min((a + b) / 2, ft - FURNITURE_SAFE_FRAC + 0.001), a + 0.002)
        else:
            bottom = ft - FURNITURE_SAFE_FRAC
            reasons.append("footer_band_fallback")
    else:
        reasons.append("no_footer_box")
        # Treat an isolated bottom ink band as possible unlabelled furniture.
        # A final content box reaching the bottom is instead included in full.
        bottom_content = [b for b in content if b[3] > 0.88]
        runs = _blank_runs(rows, h, 0.88, 0.995)
        separating = [r for r in runs if r[1] < 0.98
                      and any(n > INK_ROW_MIN for n in rows[int((r[1] + 0.002) * h):int(0.995 * h)])]
        if bottom_content:
            end = max(b[3] for b in bottom_content)
            after = [r for r in runs if r[0] >= end - 0.002]
            bottom = sum(after[0]) / 2 if after else min(0.995, end + 0.008)
        else:
            bottom = sum(separating[-1]) / 2 if separating else 0.94
    return top, bottom, reasons


def _edge_image(b: dict) -> bool:
    x0, _, x1, _ = b["bbox"]
    return b["label"] == "image" and (x1 < 0.09 or x0 > 0.91 or x1 - x0 < 0.04)


def _body_x_bounds(ink: _Ink, boxes: list[dict], top: float,
                   bottom: float) -> tuple[float, float]:
    """Inset only when marginal furniture or a separated vertical strip exists."""
    content = [b for b in boxes if b["label"] not in FURNITURE and not _edge_image(b)
               and b["bbox"][3] >= max(0, top - 0.02)
               and b["bbox"][1] <= min(1, bottom + 0.02)]
    if not content:
        return 0.0, 1.0
    min_x, max_x = min(b["bbox"][0] for b in content), max(b["bbox"][2] for b in content)
    furniture = [b["bbox"] for b in boxes if b["label"] in {"aside_text", "number"}
                 and b["bbox"][3] > 0.12 and b["bbox"][1] < 0.92]
    profile = ink.columns(0.15, 0.85, 238)
    w, h = ink.pix.width, ink.pix.height
    rows = max(1, int(.85 * h) - int(.15 * h))

    def strip(a, b, left):
        a, b = max(0, int(a * w)), min(w, int(b * w))
        dense = [x for x in range(a, b) if profile[x] / rows >= .35]
        if not dense:
            return None
        edge = max(dense) + 1 if left else min(dense)
        gap = profile[edge:int(min_x * w)] if left else profile[int(max_x * w):edge]
        if not gap or sum(v / rows < .05 for v in gap) / len(gap) < .8:
            return None
        return edge / w

    left_strip = strip(.005, max(.01, min_x - .006), True)
    right_strip = strip(min(.99, max_x + .006), .995, False)
    left_furniture = any(b[2] < min(.14, min_x + .01) for b in furniture)
    right_furniture = any(b[0] > max(.86, max_x - .01) for b in furniture)
    # Some scans label a faint frame as an image rather than marginal text.
    left_image = any(_edge_image(b) and b["bbox"][2] < min_x - .002 for b in boxes)
    right_image = any(_edge_image(b) and b["bbox"][0] > max_x + .006 for b in boxes)
    left, right = 0.0, 1.0
    if min_x >= .022 and (left_furniture or left_strip is not None or left_image):
        left = round(max(.02, min(min_x - .002, max((left_strip or 0) + .004, min_x - .008))), 4)
    if max_x <= .978 and (right_furniture or right_strip is not None or right_image):
        right = round(min(.98, max(max_x + .002, min((right_strip or 1) - .004, max_x + .008))), 4)
    return left, right


def _detect_columns(ink: _Ink, boxes: list[dict], left: float, right: float,
                    top: float, bottom: float) -> list[float]:
    """Validate box populations before refining near-equal columns with ink."""
    content = [b for b in boxes if b["label"] not in FURNITURE and not _edge_image(b)
               and top - .01 <= b["bbox"][1] and b["bbox"][3] <= bottom + .01
               and left <= b["bbox"][0] and b["bbox"][2] <= right]
    if len(content) < 6 or bottom - top <= .08:
        return []
    w = ink.pix.width
    profile = None

    def crosses(b, s):
        return b["bbox"][0] < s - .015 and b["bbox"][2] > s + .015

    for n_cols in (3, 2):
        if median(b["bbox"][2] - b["bbox"][0] for b in content) >= (right - left) / n_cols + .06:
            continue
        splits = []
        for j in range(1, n_cols):
            exp = left + j / n_cols * (right - left)
            candidates = [x / w for x in range(max(1, int((exp - .075) * w)),
                                               min(w, int((exp + .075) * w) + 1))]
            s = min(candidates, key=lambda x: (sum(crosses(b, x) for b in content), abs(x - exp)))
            if sum(crosses(b, s) for b in content) > max(1, int(.06 * len(content))):
                break
            before = [b["bbox"][2] for b in content
                      if exp - .08 <= b["bbox"][2] <= s + .015 and b["bbox"][0] < s]
            after = [b["bbox"][0] for b in content
                     if s - .015 <= b["bbox"][0] <= exp + .08 and b["bbox"][2] > s]
            a = max([exp - .075, *before])
            b = min([exp + .075, *after])
            if b - a < .006:
                break
            if profile is None:
                profile = ink.columns(top + .04, bottom - .04)
            # A thin rule inside an otherwise blank gutter is its divider.
            ia, ib = max(0, int(a * w) + 1), min(w, int(b * w))
            lowest = min(profile[ia:ib], default=0)
            # Allow sparse scan specks while retaining a genuinely low-ink gap.
            threshold = max(2, lowest + int((bottom - top - .08) * ink.pix.height * .005))
            active = [x for x in range(ia, ib) if profile[x] > threshold]
            if (active and (active[-1] - active[0] + 1) / w < .006
                    and a + .003 < active[0] / w and active[-1] / w < b - .003):
                s = (active[0] + active[-1] + 1) / (2 * w)
            else:
                runs = _blank_runs(profile, w, a, b, min_ink=threshold, min_width=.003)
                if not runs:
                    break
                s = sum(max(runs, key=lambda r: (r[1] - r[0], -abs(sum(r) / 2 - exp)))) / 2
            splits.append(s)
        if len(splits) != n_cols - 1:
            continue
        crossing = [(b, s) for b in content for s in splits if crosses(b, s)]
        if (len(crossing) > max(1, int(.08 * len(content)))
                or sum(b["label"] not in {"table", "figure", "image"} for b, _ in crossing) > 1):
            continue
        populations = [[] for _ in range(n_cols)]
        for b in content:
            if any(crosses(b, s) for s in splits):
                continue
            center = (b["bbox"][0] + b["bbox"][2]) / 2
            populations[sum(center > s for s in splits)].append(b["bbox"])
        populated = sum(len(bs) >= (3 if n_cols == 3 else 2)
                        and max(b[3] for b in bs) - min(b[1] for b in bs) >= .25
                        for bs in populations if bs)
        if populated >= 2:
            return [round(s, 4) for s in splits]
    return []


def _text_titles(page: fitz.Page) -> list[dict]:
    out = []
    r = page.rect
    for block in page.get_text("dict").get("blocks", []):
        for line in block.get("lines", []):
            text = "".join(s.get("text", "") for s in line.get("spans", []))
            bb = fitz.Rect(line["bbox"]) * page.rotation_matrix
            if text.strip() and 0.08 <= bb.y0 / r.height <= 0.92:
                out.append({"label": "paragraph_title", "text": text,
                            "bbox": [bb.x0 / r.width, bb.y0 / r.height,
                                     bb.x1 / r.width, bb.y1 / r.height]})
    # Keep individual lines as well as adjacent, horizontally aligned groups.
    # The merged bbox starts at the first heading line, so a multi-line match
    # cannot leave its introductory line in the preceding section's PDF.
    lines = sorted(out, key=lambda b: (b["bbox"][1], b["bbox"][0]))
    for first in lines:
        merged = dict(first, bbox=list(first["bbox"]))
        tail = first
        for _ in range(3):
            x0, y0, x1, y1 = tail["bbox"]
            adjacent = [b for b in lines if b["bbox"][1] > y0
                        and -0.005 <= b["bbox"][1] - y1 < 0.025
                        and (abs(b["bbox"][0] - x0) < 0.03
                             or min(x1, b["bbox"][2]) - max(x0, b["bbox"][0])
                             > 0.25 * min(x1 - x0, b["bbox"][2] - b["bbox"][0]))]
            if not adjacent:
                break
            tail = min(adjacent, key=lambda b: (b["bbox"][1], abs(b["bbox"][0] - x0)))
            a, b = merged["bbox"], tail["bbox"]
            merged = {"label": "paragraph_title", "text": merged["text"] + "\n" + tail["text"],
                      "bbox": [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]}
            out.append(merged)
    return out


def _match_title(blocks: list[dict], title: str) -> dict | None:
    want = _norm(title)
    hits = []
    if not want:
        return None
    for block in blocks:
        if block.get("label") not in TITLE_LABELS:
            continue
        got = _norm(block.get("text", ""))
        if not got:
            continue
        score = difflib.SequenceMatcher(None, want, got).ratio()
        if len(got) >= 4 and got in want:
            score = max(score, 0.55 + 0.45 * len(got) / len(want))
        if score >= 0.55:
            hits.append((score, len(got), block))
    return max(hits, key=lambda t: t[:2])[2] if hits else None


def _gutter(ink: _Ink) -> float:
    w, h, n = ink.pix.width, ink.pix.height, ink.pix.n
    columns = [0] * w
    for x in range(int(w * 0.46), int(w * 0.54)):
        columns[x] = sum(1 for y in range(int(h * 0.08), int(h * 0.92))
                         if min(ink.samples[(y * w + x) * n:(y * w + x) * n + 3]) < 170)
    runs = _blank_runs(columns, w, 0.46, 0.54, min_width=0.002)
    return sum(max(runs, key=lambda r: (r[1] - r[0], -abs(sum(r) / 2 - 0.5)))) / 2 if runs else 0.5


def compute_mask(page: fitz.Page, title: str, boxes: list[dict],
                 structure: list[dict] | None = None, *,
                 heading_title: str | None = None) -> tuple[MaskSpec, dict]:
    """Pure geometry entry point; boxes and structure bboxes are normalized."""
    boxes = [b for b in boxes if b.get("score", 1.0) >= LAYOUT_MIN_SCORE]
    ink = _Ink(page)
    reasons = []
    titles = [heading_title, title] if heading_title and heading_title != title else [title]
    if page.rect.width <= page.rect.height * 1.15:
        body_boxes = [b for b in boxes if not _edge_image(b)]
        top, bottom, reasons = _body_band(ink, body_boxes, (0.04, 0.96))
        left, right = _body_x_bounds(ink, boxes, top, bottom)
        if left > 0 or right < 1:
            top, bottom, reasons = _body_band(
                ink, body_boxes, (max(.04, left + .01), min(.96, right - .01)))
        splits = _detect_columns(ink, boxes, left, right, top, bottom)
        sources = [("structure_title", [b for b in structure or []
                    if (top if splits else max(top, .08)) < b["bbox"][1] < min(bottom, .92)]),
                   ("embedded_title", [b for b in _text_titles(page) if top < b["bbox"][1] < bottom]),
                   ("layout_text_title", [b for b in boxes if top < b["bbox"][1] < bottom])]
        hit, method = None, "layout_text_title"
        for want in titles:
            for method, blocks in sources:
                hit = _match_title(blocks, want)
                if hit is not None:
                    break
            if hit is not None:
                break
        if hit is None:
            candidates = [b for b in boxes if b["label"] in TITLE_LABELS
                          and 0.10 <= b["bbox"][1] <= 0.88
                          and top < b["bbox"][1] < bottom]
            interior = [b for b in candidates if b["bbox"][1] >= top + 0.02]
            hit = min(interior or candidates, key=lambda b: abs(sum(b["bbox"][1::2]) / 2 - 0.5),
                      default=None)
            method = "layout_title"
        if splits:
            bounds = list(zip([left, *splits], [*splits, right]))
            start_col = sum((hit["bbox"][0] + hit["bbox"][2]) / 2 > s for s in splits) if hit else 0
            cx0, cx1 = bounds[start_col]
            xr = (cx0 + .008, cx1 - .008)
            if hit is None:
                cut = find_cut_pixel(page, xr, _ink=ink)
                method = "pixel_fallback"
                reasons.append("pixel_fallback")
                y = cut["cut"]
            else:
                hy = hit["bbox"][1]
                content_above = any(b["label"] not in FURNITURE and not _edge_image(b)
                                    and b["bbox"][0] < xr[1] and b["bbox"][2] > xr[0]
                                    and b["bbox"][1] < hy - .004 and b["bbox"][3] > top
                                    for b in boxes)
                rows = ink.rows(xr)
                ink_above = any(v > INK_ROW_MIN for v in rows[
                    max(0, int(top * ink.pix.height)):max(0, int((hy - .004) * ink.pix.height))])
                if not content_above and not ink_above:
                    y = top
                else:
                    cut = find_cut_anchor(page, hy, xr, _ink=ink)
                    y = cut["cut"]
                    if cut.get("fallback"):
                        reasons.append("pixel_fallback")
            top, bottom = round(top, 4), round(bottom, 4)
            y = round(max(top, min(bottom, y)), 4)
            last, first = [], []
            for k, (cx0, cx1) in enumerate(bounds):
                x0 = round(cx0 + (.002 if k > 0 else 0), 4)
                x1 = round(cx1 - (.002 if k < len(bounds) - 1 else 0), 4)
                if k < start_col:
                    first.append((x0, top, x1, bottom))
                elif k > start_col:
                    last.append((x0, top, x1, bottom))
                else:
                    if y > top:
                        first.append((x0, top, x1, y))
                    if y < bottom:
                        last.append((x0, y, x1, bottom))
            spec = MaskSpec(tuple(last), tuple(first))
            geo = dict(mode="columns", col_mode="flow", method=method, body_top=top,
                       body_bottom=bottom, body_left=left, body_right=right, splits=splits,
                       start_col=start_col, cut=y, low_confidence=bool(reasons),
                       confidence="low" if reasons else "high", reasons=reasons)
            return spec, geo
        xr = (max(.08, left + .01), min(.92, right - .01))
        if hit is None:
            cut = find_cut_pixel(page, xr, _ink=ink)
            method = "pixel_fallback"
            reasons.append("pixel_fallback")
        else:
            cut = find_cut_anchor(page, hit["bbox"][1], x_range=xr, _ink=ink)
            if cut.get("fallback"):
                reasons.append("pixel_fallback")
        y = cut["cut"]
        # A heading immediately after the header can share its blank band with
        # body_top. Repair ordering and flag it for review instead of aborting.
        if y <= top and y > 0.008:
            top = max(0.0, y - 0.004)
            reasons.append("cut_near_body_top")
        if y <= 0.008 or y >= bottom:
            if bottom - top <= 0.01:
                top, bottom, y = 0.04, 0.94, 0.5
            else:
                y = max(top + 0.005, min(bottom - 0.005,
                                         find_cut_pixel(page, xr, _ink=ink)["cut"]))
            reasons.append("clamped_cut")
        # Validate the precision that will actually be written to the sidecar.
        top, y, bottom = (round(v, 4) for v in (top, y, bottom))
        if not 0 <= top < y < bottom <= 1:
            top, bottom, y = 0.04, 0.94, 0.5
            if "clamped_cut" not in reasons:
                reasons.append("clamped_cut")
        spec = MaskSpec.band(y, top, bottom, left, right)
        geo = {"mode": "portrait", "method": method, "body_top": top,
               "body_bottom": bottom, "body_left": left, "body_right": right, "cut": y}
    else:
        mid = _gutter(ink)
        halves = [[b for b in boxes if ((b["bbox"][0] + b["bbox"][2]) / 2 < mid) == left]
                  for left in (True, False)]
        xr = [(0.02, mid - 0.01), (mid + 0.01, 0.98)]
        cut_xr = [(0.08, mid - 0.05), (mid + 0.05, 0.92)]
        lt, lb, lr = _body_band(ink, halves[0], xr[0], landscape=True)
        rt, rb, rr = _body_band(ink, halves[1], xr[1], landscape=True)
        reasons = [f"left:{r}" for r in lr] + [f"right:{r}" for r in rr]
        if not (0 <= lt < lb <= 1 and 0 <= rt < rb <= 1):
            raise ValueError("invalid spread body bands")
        left_titles = [b for b in halves[0] if b["label"] in TITLE_LABELS
                       and lt + 0.08 < b["bbox"][1] < lb - 0.12]
        right_titles = [b for b in halves[1] if b["label"] in TITLE_LABELS
                        and rt <= b["bbox"][1] < rb - 0.04]
        left = (0.005, lt, mid - 0.004, lb)
        right = (mid + 0.004, rt, 0.995, rb)
        geo = {"mode": "spread", "gutter": mid, "left_body": [lt, lb], "right_body": [rt, rb]}
        hit = None
        for want in titles:
            hit = _match_title([b for b in boxes if b["label"] in TITLE_LABELS], want)
            if hit is not None:
                break
        matched = hit is not None
        if matched:
            on_left = (hit["bbox"][0] + hit["bbox"][2]) / 2 < mid
            if on_left:
                method = "mid_left" if hit["bbox"][1] > lt + 0.04 else "left_half"
            else:
                method = "right_half"
        else:
            reasons.append("title_not_matched")
            hit = (min(left_titles, key=lambda b: abs(b["bbox"][1] - 0.5)) if left_titles
                   else min(right_titles, key=lambda b: b["bbox"][1], default=None))
            method = "mid_left" if left_titles else "right_half"
        if method == "mid_left":
            cut = find_cut_anchor(page, hit["bbox"][1], cut_xr[0], _ink=ink)
            y = cut["cut"]
            spec = MaskSpec(((0.005, y, mid - 0.004, lb), right),
                            ((0.005, lt, mid - 0.004, y),))
            geo.update(method="mid_left", cut=y)
            if cut.get("fallback"):
                reasons.append("pixel_fallback")
        elif method == "left_half":
            # The new section begins at the top of the left page; there is no
            # previous-section body on this spread to remove from PDF2.
            spec = MaskSpec((left, right), ())
            geo.update(method="left_half")
        else:
            above = hit and hit["bbox"][1] - rt > (0.05 if matched else 0.08) and any(
                b["label"] in {"text", "formula", "figure"}
                and rt <= b["bbox"][1] and b["bbox"][3] <= hit["bbox"][1] - 0.005
                for b in halves[1])
            if above:
                cut = find_cut_anchor(page, hit["bbox"][1], cut_xr[1], _ink=ink)
                y = cut["cut"]
                spec = MaskSpec(((mid + 0.004, y, 0.995, rb),),
                                (left, (mid + 0.004, rt, 0.995, y)))
                geo.update(method="mid_right", cut=y)
            else:
                spec = MaskSpec((right,), (left,))
                geo.update(method="right_half")
                if hit is None:
                    reasons.append("no_right_title_box")
            if above and cut.get("fallback"):
                reasons.append("pixel_fallback")
        spec = MaskSpec(*(tuple(tuple(round(v, 4) for v in r) for r in rs)
                          for rs in (spec.pdf1_last, spec.pdf2_first)))
    geo.update(low_confidence=bool(reasons), confidence="low" if reasons else "high", reasons=reasons)
    return spec, geo


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _write_json(path: Path, payload: dict) -> None:
    _atomic_write(path, json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=2) + "\n")


def _raw(path: Path) -> dict | None:
    files = sorted(path.glob("raw-*.json"))
    return _read_json(files[0]) if files else None


def _precomputed(book: str, pdf_page: int) -> tuple[dict | None, list[dict]]:
    root = paths.ocr_root()
    if root is None:
        return None, []
    validation = root / "layout-plus-batch-20261027" / "validation.json"
    if not validation.exists():
        return None, []
    stem = Path(paths.source_pdf(book)).stem
    jobs = _read_json(validation).get("jobs", [])
    matches = [j for j in jobs if _norm(Path(str(j["name"]).replace("\\", "/")).stem) == _norm(stem)]
    if len(matches) > 1:
        raise ValueError(f"ambiguous precomputed OCR stem: {stem}")
    if not matches:
        return None, []
    job = matches[0]
    page_name = f"p{pdf_page:04d}"
    struct_dir = root / "direct-ocr-20261024" / "runs" / str(job["id"]) / "predictions" / "PP-StructureV3-formula-gpu_0" / page_name
    structure = _raw(struct_dir)
    run = Path(job["run"])
    if not run.is_absolute():
        run = root / run
    layout_dir = run / "predictions" / page_name
    layout = _raw(layout_dir)
    sr = (structure or {}).get("res", structure or {})
    lr = (layout or {}).get("res", layout or {})
    w, h = lr.get("width", sr.get("width")), lr.get("height", sr.get("height"))
    if not w or not h:
        # Layout results sometimes omit dimensions but retain the input image.
        candidates = list(layout_dir.glob("*.png"))
        if lr.get("input_path"):
            candidates.insert(0, Path(lr["input_path"]))
        for image in candidates:
            if image.is_file():
                pix = fitz.Pixmap(str(image))
                w, h = pix.width, pix.height
                break
    sw, sh = sr.get("width", w), sr.get("height", h)
    blocks = [{"label": b["block_label"], "text": str(b.get("block_content", "")),
               "bbox": [float(v) / s for v, s in zip(b["block_bbox"], (sw, sh, sw, sh))]}
              for b in sr.get("parsing_res_list", [])
              if sw and sh and b.get("block_label") == "paragraph_title"]
    if layout is None or not w or not h:
        # Raw runs can use a different DPI from this process. Guessing the
        # dimensions from a fresh 2x render would silently misplace every box.
        return None, blocks
    boxes = [{"label": b["label"], "score": float(b.get("score", 0)),
              "bbox": [max(0, min(1, float(v) / s)) for v, s in zip(b["coordinate"], (w, h, w, h))]}
             for b in lr.get("boxes", []) if "coordinate" in b and "label" in b]
    return {"pdf_page": pdf_page, "width": w, "height": h,
            "model": "PP-DocLayout_plus-L", "boxes": boxes, "structure": blocks,
            "bbox_source": str(layout_dir)}, blocks


def _worker_batch(jobs: list[dict]) -> None:
    if not jobs:
        return
    python = paths.paddle_python()
    if not python:
        raise ValueError("未配置 paddle_python；请在 .tocgen.toml 或 TOCGEN_PADDLE_PYTHON 中指定 GPU Python")
    with tempfile.TemporaryDirectory(prefix="tocgen-request-") as tmp:
        request = Path(tmp) / "jobs.json"
        request.write_text(json.dumps(jobs, ensure_ascii=False), encoding="utf-8")
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        subprocess.run([str(python), str(Path(__file__).with_name("paddle_worker.py")), str(request)],
                       check=True, env=env)


def _prepare(book: str, level: int, offset: int | None, force: bool, *,
             skip_same_page_parent: bool = True) -> dict:
    book = paths.checked_stem(book)
    overlap = load_boundary_overlap(book)
    ctx = {"book": book, "items": [], "jobs": [], "layouts": {}}
    if not overlap and not paths.toc_parsed_path(book).exists():
        return ctx
    filtered, from_plan = split_plan.effective_entries(
        book, level=level, skip_same_page_parent=skip_same_page_parent)
    effective_skip = False if from_plan else skip_same_page_parent
    if not filtered and not overlap:
        return ctx
    if not filtered:
        raise ValueError(f"toc_parsed.txt 中没有第 {level} 层及以上条目")
    toc.check_nondecreasing(filtered)
    emitted = boundary._emitted_entries(filtered, skip_same_page_parent=effective_skip)
    if not overlap and not any(a[0]["page"] == b[0]["page"] for a, b in zip(emitted, emitted[1:])):
        return ctx
    if offset is None:
        offset = registry.load().get(paths.book_key(book), {}).get("offset", 0) or 0
    pdf = paths.source_pdf(book)
    stat = pdf.stat()
    revision = [str(pdf.resolve()), stat.st_mtime_ns, stat.st_size]
    ctx.update(pdf=revision[0], offset=offset, revision=revision)
    with fitz.open(pdf) as doc:
        ctx["items"] = boundary.compute_mask_boundaries(
            filtered, offset, len(doc), overlap, skip_same_page_parent=effective_skip)
        for pnum in dict.fromkeys(b["pdf_page"] for b in ctx["items"]):
            cache = paths.boundaries_dir(book) / "layout" / f"p{pnum:04d}.json"
            if cache.exists() and not force:
                payload = _read_json(cache)
                # 旧缓存没有版本字段，保留兼容性。新记录按实际源 PDF 版本失效。
                if (payload.get("pdf_page", pnum) == pnum and payload.get("source_revision", revision) == revision
                        and isinstance(payload.get("boxes"), list)):
                    ctx["layouts"][pnum] = (payload, "cache")
                    continue
            payload, blocks = _precomputed(book, pnum)
            if payload is not None:
                payload["source_revision"] = revision
                _write_json(cache, payload)
                ctx["layouts"][pnum] = (payload, "precomputed")
            else:
                ctx["layouts"][pnum] = ({"structure": blocks}, "paddle_worker")
                ctx["jobs"].append({"pdf": str(pdf.resolve()), "page": pnum, "out_json": str(cache.resolve())})
    return ctx


def _preview(page: fitz.Page, spec: MaskSpec, geo: dict, out: Path) -> None:
    """Original/after × two sides, with cut/body/gutter guides on each panel."""
    pw, ph, gap, label = 470, 660, 16, 28
    with fitz.open() as canvas_doc:
        canvas = canvas_doc.new_page(width=2 * pw + 3 * gap, height=2 * (ph + label) + 3 * gap)
        titles = ["原图 | PDF1 末页", "原图 | PDF2 首页", "遮罩后 | PDF1 末页", "遮罩后 | PDF2 首页"]
        for i in range(4):
            with fitz.open() as copy:
                copy.insert_pdf(page.parent, from_page=page.number, to_page=page.number)
                p = copy[0]
                if i >= 2:
                    _mask_boundary_page(p, spec, "pdf1_last" if i == 2 else "pdf2_first")
                scale = min(pw / p.rect.width, ph / p.rect.height)
                pix = p.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            x = gap + (i % 2) * (pw + gap)
            y = gap + (i // 2) * (ph + label + gap)
            canvas.insert_text((x, y + 18), titles[i], fontsize=12, fontname="china-s")
            target = fitz.Rect(x + (pw - pix.width) / 2, y + label + (ph - pix.height) / 2,
                               x + (pw + pix.width) / 2, y + label + (ph + pix.height) / 2)
            canvas.insert_image(target, pixmap=pix)
            lines = []
            if geo["mode"] in {"portrait", "columns"}:
                left, right = geo.get("body_left", 0), geo.get("body_right", 1)
                lines = [(left, right, geo[k], (0, 0.6, 0) if k != "cut" else (0.9, 0, 0))
                         for k in ("body_top", "body_bottom", "cut")]
                for v in (left, right, *geo.get("splits", [])):
                    canvas.draw_line((target.x0 + v * target.width, target.y0 + geo["body_top"] * target.height),
                                     (target.x0 + v * target.width, target.y0 + geo["body_bottom"] * target.height),
                                     color=(0.1, 0.3, 0.9), dashes="[4 3] 0")
                if geo["mode"] == "columns":
                    bounds = [left, *geo["splits"], right]
                    col = geo["start_col"]
                    lines[-1] = (bounds[col], bounds[col + 1], geo["cut"], (0.9, 0, 0))
            else:
                mid = geo["gutter"]
                for a, b, band in [(0, mid, geo["left_body"]), (mid, 1, geo["right_body"])]:
                    lines.extend((a, b, v, (0, 0.6, 0)) for v in band)
                canvas.draw_line((target.x0 + mid * target.width, target.y0),
                                 (target.x0 + mid * target.width, target.y1),
                                 color=(0.1, 0.3, 0.9), dashes="[4 3] 0")
                if "cut" in geo:
                    a, b = (0, mid) if geo["method"] == "mid_left" else (mid, 1)
                    lines.append((a, b, geo["cut"], (0.9, 0, 0)))
            for a, b, v, color in lines:
                canvas.draw_line((target.x0 + a * target.width, target.y0 + v * target.height),
                                 (target.x0 + b * target.width, target.y0 + v * target.height),
                                 color=color, dashes="[4 3] 0", width=0.8)
        out.parent.mkdir(parents=True, exist_ok=True)
        canvas.get_pixmap(alpha=False).save(out)


_MASK_HEADER = "# 印刷页|标题|切线|正文上沿|正文下沿 或 印刷页|标题|rects|PDF1矩形|PDF2矩形"


def _preserved_mask_lines(book: str, *, protect_all: bool = False) -> tuple[list[str], dict[tuple[int, str], str | None]]:
    state_path = paths.boundaries_dir(book) / "review_state.json"
    reviews = _read_json(state_path).get("items", []) if state_path.exists() else []
    protected = {(i["page"], i["title"]): i for i in reviews
                 if any(i.get(flag) for flag in ("reviewed", "edited", "skipped"))}
    masks = load_boundary_mask(book)
    mask = paths.boundary_mask_path(book)
    comments, existing = [], {}
    at_top = True
    for raw in mask.read_text(encoding="utf-8-sig").splitlines() if mask.exists() else []:
        line = raw.strip()
        skipped = line.startswith("# skipped:")
        if at_top and line.startswith("# ") and not skipped and line != _MASK_HEADER:
            comments.append(raw)
        if not line or (line.startswith("#") and not skipped):
            continue
        at_top = False
        parts = (line.removeprefix("# skipped:").strip() if skipped else line).split("|")
        try:
            key = (int(parts[0]), parts[1].strip())
        except (ValueError, IndexError):
            continue
        if skipped:
            existing[key] = raw
            protected.setdefault(key, {"skipped": True})
        elif key in masks:
            existing[key] = raw
        if protect_all and key in existing:
            protected.setdefault(key, {})
    preserved = {}
    for key, review in protected.items():
        line = existing.get(key)
        if review.get("skipped") and (line is None or not line.lstrip().startswith("# skipped:")):
            line = f"# skipped: {key[0]}|{key[1]}"
        preserved[key] = line
    return comments, preserved


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                         dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _finish(ctx: dict, preview: bool, *, preserve_reviewed: bool = True) -> dict:
    book = ctx["book"]
    report = {"book": book, "shared": len(ctx["items"]), "generated": 0,
              "low_confidence": 0, "items": [], "previews": []}
    if not ctx["items"]:
        return report
    # A completed book is frozen even for an explicit non-preserving auto run.
    # New boundaries still receive automatic masks and appear for rechecking.
    pages_state = paths.boundaries_dir(book) / "review_pages.json"
    done = pages_state.exists() and _read_json(pages_state).get("book_status") == "done"
    comments, preserved = (_preserved_mask_lines(book, protect_all=done)
                           if preserve_reviewed or done else ([], {}))
    lines = [_MASK_HEADER, *comments]
    with fitz.open(ctx["pdf"]) as doc:
        for index, item in enumerate(ctx["items"], 1):
            pnum = item["pdf_page"]
            payload, source = ctx["layouts"][pnum]
            if source == "paddle_worker" and "boxes" not in payload:
                cached = _read_json(paths.boundaries_dir(book) / "layout" / f"p{pnum:04d}.json")
                cached["structure"] = payload.get("structure", [])
                cached["source_revision"] = ctx["revision"]
                payload = cached
                ctx["layouts"][pnum] = (cached, source)
                _write_json(paths.boundaries_dir(book) / "layout" / f"p{pnum:04d}.json", payload)
            spec, geo = compute_mask(doc[pnum - 1], item.get("section_title", item["title"]),
                                     payload["boxes"], payload.get("structure"),
                                     heading_title=item.get("heading_title"))
            if (geo["mode"] == "portrait" and geo["body_left"] <= .0001
                    and geo["body_right"] >= .9999):
                line = f"{geo['cut']:.4f}|{geo['body_top']:.4f}|{geo['body_bottom']:.4f}"
            else:
                def fmt(rects):
                    return ";".join(",".join(f"{v:.4f}" for v in r) for r in rects) or "-"
                line = f"rects|{fmt(spec.pdf1_last)}|{fmt(spec.pdf2_first)}"
            key = (item["page"], item["title"])
            output = preserved.pop(key) if key in preserved else f"{item['page']}|{item['title']}|{line}"
            if output is not None:
                lines.append(output)
            stats = {**item, **geo, "bbox_source": source,
                     "rects": {"pdf1_last": spec.pdf1_last, "pdf2_first": spec.pdf2_first}}
            if preview:
                out = paths.boundaries_dir(book) / "mask_preview" / f"cmp_{index:04d}.png"
                _preview(doc[pnum - 1], spec, geo, out)
                stats["preview"] = str(out)
                report["previews"].append(str(out))
            report["items"].append(stats)
            report["low_confidence"] += int(geo["low_confidence"])
    report["generated"] = len(report["items"])
    mask = paths.boundary_mask_path(book)
    lines.extend(line for line in preserved.values() if line is not None)
    _atomic_write(mask, "\n".join(lines) + "\n")
    report["mask"] = str(mask)
    report["report"] = str(paths.boundaries_dir(book) / "mask_report.json")
    _write_json(Path(report["report"]), report)
    return report


def _is_archived(book: str) -> bool:
    state = paths.boundaries_dir(book) / "review_pages.json"
    return state.exists() and _read_json(state).get("book_status") == "archived"


def auto_mask_books(books: list[str], *, level: int = 3, offset: int | None = None,
                    force: bool = False, preview: bool = True,
                    skip_missing: bool = False, preserve_reviewed: bool = True,
                    skip_same_page_parent: bool = True) -> list[dict]:
    """Share a single GPU model load across all uncached pages of all books."""
    skip_missing = skip_missing or len(books) > 1
    contexts = []
    for book in books:
        if skip_missing and _is_archived(book):
            print(f"警告：跳过 {book}（已归档）")
            continue
        try:
            contexts.append(_prepare(book, level, offset, force, skip_same_page_parent=skip_same_page_parent))
        except FileNotFoundError as e:
            if not skip_missing:
                raise
            print(f"警告：跳过 {book}（{e}）")
    jobs = [job for ctx in contexts for job in ctx["jobs"]]
    if jobs:
        _worker_batch(jobs)
    reports = []
    for ctx in contexts:
        try:
            reports.append(_finish(ctx, preview, preserve_reviewed=preserve_reviewed))
        except FileNotFoundError as e:
            if not skip_missing:
                raise
            print(f"警告：跳过 {ctx['book']}（{e}）")
    return reports


def auto_mask_book(book: str, *, level: int = 3, offset: int | None = None,
                   force: bool = False, preview: bool = True, preserve_reviewed: bool = True,
                   skip_same_page_parent: bool = True) -> dict:
    return auto_mask_books([book], level=level, offset=offset, force=force, preview=preview,
                           preserve_reviewed=preserve_reviewed,
                           skip_same_page_parent=skip_same_page_parent)[0]
