"""OCR-atom + per-series/per-book rule card + gpt-6-luna logical chunking engine."""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import math
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections import defaultdict
from pathlib import Path

from . import expert_db, library, ocr_batch, paths, split

RULES_PATH = Path(__file__).with_name('chunk_rules.json')
CODEX_FALLBACK = Path(
    r'C:\Program Files\WindowsApps\OpenAI.Codex_26.1215.4371.0_x64__2p2nqsd0c76g0\app\resources\codex.exe'
)
DEFAULT_MODEL = 'gpt-6-luna'
DEFAULT_EFFORT = 'low'
_DB_WRITE_LOCK = threading.Lock()

CHUNK_TYPES = [
    'chapter_intro',
    'section_header',
    'concept_explain',
    'concept_theorem',
    'concept_framework',
    'method_summary',
    'method_note',
    'pitfall_warning',
    'inline_demo',
    'worked_example',
    'variant_problem',
    'exercise',
    'noise',
]

PART_ROLES = ['stem', 'figure', 'analysis', 'solution', 'comment', 'side_note', 'body']
LAYOUT_MODES = {'single', 'main_plus_margin', 'two_col'}

CHUNK_SCHEMA = {
    'type': 'object',
    'properties': {
        'chunks': {
            'type': 'array',
            'items': {
                'type': 'object',
                'properties': {
                    'chunk_type': {'type': 'string', 'enum': CHUNK_TYPES},
                    'label': {'type': 'string'},
                    'title': {'type': 'string'},
                    'atom_ids': {'type': 'array', 'items': {'type': 'integer'}},
                    'parts': {
                        'type': 'array',
                        'items': {
                            'type': 'object',
                            'properties': {
                                'role': {'type': 'string', 'enum': PART_ROLES},
                                'atom_ids': {'type': 'array', 'items': {'type': 'integer'}},
                            },
                            'required': ['role', 'atom_ids'],
                            'additionalProperties': False,
                        },
                    },
                },
                'required': ['chunk_type', 'label', 'title', 'atom_ids', 'parts'],
                'additionalProperties': False,
            },
        }
    },
    'required': ['chunks'],
    'additionalProperties': False,
}


# ---------------------------------------------------------------------------
# Rule card loading / overrides
# ---------------------------------------------------------------------------

def _overrides_path() -> Path:
    return paths.data_dir() / 'chunk_rules_overrides.json'


def load_rule_cards() -> dict:
    return json.loads(RULES_PATH.read_text(encoding='utf-8'))


def _load_overrides() -> dict:
    p = _overrides_path()
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def rule_for_book(book_key: str) -> dict:
    cfg = load_rule_cards()
    matched = dict(cfg.get('default_rule') or {})
    for s in cfg.get('series') or []:
        pats = s.get('book_key_patterns') or []
        if any(pat and pat in book_key for pat in pats):
            matched = dict(s)
            break
    matched.setdefault('family', 'default')
    matched.setdefault('layout_mode', 'single')
    matched.setdefault('rule_text', '')
    matched['has_override'] = False
    ov = _load_overrides().get(book_key)
    if isinstance(ov, dict):
        for k in ('layout_mode', 'rule_text', 'intra_atom_split_re'):
            if k in ov and ov[k] is not None:
                matched[k] = ov[k]
        matched['has_override'] = True
    return matched


def save_book_rule_override(book_key: str, patch: dict) -> dict:
    p = _overrides_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    ov = _load_overrides()
    cur = dict(ov.get(book_key) or {})
    if 'layout_mode' in patch and patch['layout_mode']:
        lm = str(patch['layout_mode']).strip()
        if lm not in LAYOUT_MODES:
            raise ValueError(f'不支持的版面模式：{lm}')
        cur['layout_mode'] = lm
    if 'rule_text' in patch and patch['rule_text'] is not None:
        cur['rule_text'] = str(patch['rule_text']).strip()
    if 'intra_atom_split_re' in patch:
        cur['intra_atom_split_re'] = str(patch['intra_atom_split_re'] or '').strip()
    ov[book_key] = cur
    tmp = p.with_suffix('.tmp')
    tmp.write_text(json.dumps(ov, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(p)
    return rule_for_book(book_key)


# ---------------------------------------------------------------------------
# Atomizer (boundary-mask aware + optional ocr_lines intra-atom splitting)
# ---------------------------------------------------------------------------

def _clamp01(v: float) -> float:
    return max(0.0, min(1.0, float(v)))


def _norm_bbox(bb, w: float, h: float) -> list[float]:
    return [
        round(_clamp01(bb[0] / w), 4),
        round(_clamp01(bb[1] / h), 4),
        round(_clamp01(bb[2] / w), 4),
        round(_clamp01(bb[3] / h), 4),
    ]


def _maybe_split_item_with_ocr_lines(item, ocr_lines, w: float, h: float, split_rx):
    """Split a text layout item containing >=2 question markers using ocr_lines bboxes."""
    if item.get('block_label') != 'text' or not ocr_lines or not split_rx:
        return None
    content = str(item.get('block_content') or '').strip()
    if len(split_rx.findall(content)) < 2:
        return None
    bb = item.get('block_bbox') or [0, 0, 0, 0]
    bx0, by0, bx1, by1 = bb
    inside = []
    for ln in ocr_lines:
        if not isinstance(ln, (list, tuple)) or len(ln) < 5:
            continue
        lx0, ly0, lx1, ly1, txt = float(ln[0]), float(ln[1]), float(ln[2]), float(ln[3]), str(ln[4]).strip()
        if not txt:
            continue
        cx, cy = (lx0 + lx1) / 2.0, (ly0 + ly1) / 2.0
        if (bx0 - 12) <= cx <= (bx1 + 12) and (by0 - 12) <= cy <= (by1 + 12):
            inside.append((lx0, ly0, lx1, ly1, txt))
    if len(inside) < 2:
        return None
    inside.sort(key=lambda r: (r[1], r[0]))
    groups = []
    for ln in inside:
        if split_rx.match(ln[4]) and groups:
            groups.append([ln])
        elif not groups:
            groups.append([ln])
        else:
            groups[-1].append(ln)
    if len(groups) < 2:
        return None
    out = []
    for grp in groups:
        gx0 = min(r[0] for r in grp)
        gy0 = min(r[1] for r in grp)
        gx1 = max(r[2] for r in grp)
        gy1 = max(r[3] for r in grp)
        gtxt = '\n'.join(r[4] for r in grp).strip()
        out.append(dict(label='text', bbox_norm=_norm_bbox([gx0, gy0, gx1, gy1], w, h), text=gtxt, md_text=gtxt))
    return out


def extract_block_atoms(book_key: str, block_id: str, *, book_rule: dict | None = None, ocr_dir=None):
    """Extract ordered OCR atoms for (book_key, block_id) honoring user boundary masks."""
    blocks, _toc, masks = library._layout(book_key)
    b = next((x for x in blocks if x['block_id'] == block_id), None)
    if b is None:
        raise FileNotFoundError(f'章节块不存在：{book_key} [{block_id}]')
    rule = book_rule or rule_for_book(book_key)
    split_pat = (rule.get('intra_atom_split_re') or '').strip()
    split_rx = re.compile(split_pat, re.M) if split_pat else None

    slug = ocr_batch.book_slug(book_key)
    ocr_root = Path(ocr_dir) if ocr_dir is not None else paths.ocr_vl_dir()
    pages_dir = ocr_root / 'books' / slug / 'pages'

    atoms = []
    for p in range(b['pdf_start'], b['pdf_end'] + 1):
        rel = p - b['pdf_start'] + 1
        jf = pages_dir / f'p{p:04d}.json'
        if not jf.is_file():
            continue
        try:
            data = json.loads(jf.read_text(encoding='utf-8'))
            items = list(data.get('parsing_res_list') or [])
        except (OSError, ValueError, TypeError):
            continue
        rects = []
        for side, active, attr in [('start', rel == 1, 'pdf2_first'), ('end', rel == b['page_count'], 'pdf1_last')]:
            spec = masks.get((b['seq'] - 1, side)) if active else None
            if spec is not None:
                if not isinstance(spec, split.MaskSpec):
                    spec = split.MaskSpec.band(float(spec))
                rects.extend(getattr(spec, attr))
        w = float(data.get('width') or 1)
        h = float(data.get('height') or 1)
        ocr_lines = data.get('ocr_lines') or []
        items.sort(key=lambda i: (
            i.get('block_order') is None,
            i.get('block_order') if i.get('block_order') is not None else 9999,
            (i.get('block_bbox') or [0, 0])[1],
            (i.get('block_bbox') or [0, 0])[0],
        ))
        for it in items:
            bb = it.get('block_bbox')
            if not bb or len(bb) != 4:
                continue
            cx = (bb[0] + bb[2]) / (2.0 * w)
            cy = (bb[1] + bb[3]) / (2.0 * h)
            if rects and any(x0 <= cx <= x1 and y0 <= cy <= y1 for x0, y0, x1, y1 in rects):
                continue
            sub_atoms = _maybe_split_item_with_ocr_lines(it, ocr_lines, w, h, split_rx)
            if sub_atoms:
                for sa in sub_atoms:
                    atoms.append(dict(
                        id=len(atoms),
                        rel_page=rel,
                        pdf_page=p,
                        label=sa['label'],
                        bbox_norm=sa['bbox_norm'],
                        text=sa['text'],
                        md_text=sa['md_text'],
                    ))
                continue
            lbl = str(it.get('block_label') or 'text')
            raw_txt = str(it.get('block_content') or '').strip()
            disp_txt = '[配图]' if lbl == 'image' else (('[表格] ' + raw_txt) if lbl == 'table' else raw_txt)
            atoms.append(dict(
                id=len(atoms),
                rel_page=rel,
                pdf_page=p,
                label=lbl,
                bbox_norm=_norm_bbox(bb, w, h),
                text=disp_txt,
                md_text=raw_txt,
            ))
    return b, atoms


# ---------------------------------------------------------------------------
# Region builder (splits vertical bands if another chunk lies in between)
# ---------------------------------------------------------------------------

def _col_bucket(bbox_norm: list[float], layout_mode: str) -> int:
    x0, _, x1, _ = bbox_norm
    width = x1 - x0
    cx = (x0 + x1) / 2.0
    if layout_mode == 'two_col':
        if width > 0.62:
            return 2  # full-width spanning band
        return 0 if cx < 0.5 else 1
    return 0


def _union_bbox(bboxes: list[list[float]]) -> list[float]:
    return [
        round(min(b[0] for b in bboxes), 4),
        round(min(b[1] for b in bboxes), 4),
        round(max(b[2] for b in bboxes), 4),
        round(max(b[3] for b in bboxes), 4),
    ]


def build_regions(
    atoms_by_id: dict[int, dict],
    atom_ids: list[int],
    *,
    layout_mode: str = 'single',
    other_atom_ids: set[int] | None = None,
) -> list[dict]:
    """Compute crisp page/column crop regions without swallowing intervening chunks."""
    picked = [atoms_by_id[aid] for aid in atom_ids if aid in atoms_by_id and atoms_by_id[aid].get('bbox_norm')]
    if not picked:
        return []
    by_page_col: dict[tuple[int, int], list[dict]] = defaultdict(list)
    for a in picked:
        col = _col_bucket(a['bbox_norm'], layout_mode)
        by_page_col[(int(a['rel_page']), col)].append(a)

    # Pre-index other non-noise atoms per (page, col) for intervening check
    other_by_pc: dict[tuple[int, int], list[dict]] = defaultdict(list)
    if other_atom_ids:
        for oid in other_atom_ids:
            oa = atoms_by_id.get(oid)
            if not oa or not oa.get('bbox_norm'):
                continue
            ocol = _col_bucket(oa['bbox_norm'], layout_mode)
            other_by_pc[(int(oa['rel_page']), ocol)].append(oa)

    regions = []
    for (rel_page, col) in sorted(by_page_col.keys()):
        grp = sorted(by_page_col[(rel_page, col)], key=lambda a: (a['bbox_norm'][1], a['bbox_norm'][0]))
        pdf_page = int(grp[0]['pdf_page'])
        others = other_by_pc.get((rel_page, col), [])
        # Also consider full-width blockers in two_col mode
        if layout_mode == 'two_col' and col in (0, 1):
            others = others + other_by_pc.get((rel_page, 2), [])

        bands: list[list[dict]] = [[grp[0]]]
        for cur in grp[1:]:
            prev_band = bands[-1]
            prev_y1 = max(x['bbox_norm'][3] for x in prev_band)
            cur_y0 = cur['bbox_norm'][1]
            cur_y1 = cur['bbox_norm'][3]
            split_here = False
            if cur_y0 > prev_y1 - 0.005 and others:
                for oa in others:
                    oy0, oy1 = oa['bbox_norm'][1], oa['bbox_norm'][3]
                    ocy = (oy0 + oy1) / 2.0
                    # Check vertical strict separation + horizontal overlap with same main zone
                    if (prev_y1 - 0.003) < ocy < (cur_y0 + 0.003):
                        if layout_mode == 'main_plus_margin':
                            ox0, ox1 = oa['bbox_norm'][0], oa['bbox_norm'][2]
                            # Ignore thin margin notes when checking whether a main-column chunk intervenes
                            if (ox1 - ox0) < 0.25 and (ox0 >= 0.65 or ox1 <= 0.25):
                                continue
                        split_here = True
                        break
            if not split_here and (cur_y0 - prev_y1) > 0.22 and cur_y1 > prev_y1:
                # Large empty gap usually indicates separate area (e.g. drifted figure)
                split_here = True
            if split_here:
                bands.append([cur])
            else:
                prev_band.append(cur)

        for band in bands:
            regions.append(dict(
                rel_page=rel_page,
                pdf_page=pdf_page,
                col=col,
                bbox_norm=_union_bbox([a['bbox_norm'] for a in band]),
            ))
    return regions


def rebuild_chunk_from_atoms(
    atoms_by_id: dict[int, dict],
    atom_ids: list[int],
    *,
    parts: list[dict] | None = None,
    chunk_type: str = 'concept_explain',
    label: str = '',
    title: str = '',
    layout_mode: str = 'single',
    other_atom_ids: set[int] | None = None,
) -> dict:
    """Rebuild chunk text, page span, parts, and regions deterministically from atoms."""
    clean_ids = sorted({int(aid) for aid in atom_ids if int(aid) in atoms_by_id})
    id_set = set(clean_ids)
    # Reconcile parts to exact clean_ids
    rebuilt_parts = []
    assigned = set()
    for p in parts or []:
        role = p.get('role') if p.get('role') in PART_ROLES else 'body'
        pids = [int(x) for x in (p.get('atom_ids') or []) if int(x) in id_set and int(x) not in assigned]
        if pids:
            assigned.update(pids)
            rebuilt_parts.append(dict(
                role=role,
                atom_ids=pids,
                regions=build_regions(atoms_by_id, pids, layout_mode=layout_mode, other_atom_ids=other_atom_ids),
            ))
    leftover = [aid for aid in clean_ids if aid not in assigned]
    if leftover:
        rebuilt_parts.append(dict(
            role='body',
            atom_ids=leftover,
            regions=build_regions(atoms_by_id, leftover, layout_mode=layout_mode, other_atom_ids=other_atom_ids),
        ))

    ordered_atoms = [atoms_by_id[aid] for aid in clean_ids]
    start_page = min((a['rel_page'] for a in ordered_atoms), default=1)
    end_page = max((a['rel_page'] for a in ordered_atoms), default=start_page)
    plain_lines = [a['text'] for a in ordered_atoms if a.get('text')]
    md_lines = [a['md_text'] for a in ordered_atoms if a.get('md_text')]
    regions = build_regions(atoms_by_id, clean_ids, layout_mode=layout_mode, other_atom_ids=other_atom_ids)
    return dict(
        chunk_type=chunk_type if chunk_type in CHUNK_TYPES else 'concept_explain',
        label=(label or '').strip(),
        title=(title or '').strip(),
        start_page=int(start_page),
        end_page=int(end_page),
        atom_ids=clean_ids,
        parts=rebuilt_parts,
        regions=regions,
        plain_text='\n'.join(plain_lines),
        md_text='\n\n'.join(md_lines),
    )


# ---------------------------------------------------------------------------
# Codex gpt-6-luna caller
# ---------------------------------------------------------------------------

def _resolve_codex_bin() -> str:
    found = shutil.which('codex')
    if found:
        return found
    if CODEX_FALLBACK.is_file():
        return str(CODEX_FALLBACK)
    raise RuntimeError('未找到 codex CLI，请确认已安装 OpenAI Codex CLI')


def _format_atom_line(a: dict) -> str:
    txt = (a.get('text') or '').replace('\n', ' ⏎ ')
    if len(txt) > 155:
        txt = txt[:110] + ' … ' + txt[-40:]
    x0, y0, x1, y1 = a['bbox_norm']
    return f"[{a['id']}] p{a['rel_page']} {a['label']} ({x0:.2f},{y0:.2f}-{x1:.2f},{y1:.2f}) | {txt}"


def call_luna_window(
    *,
    book_key: str,
    block_id: str,
    block_title: str,
    rule_text: str,
    window_atoms: list[dict],
    prev_tail_summary: str = '',
    repair_hint: str = '',
    model: str = DEFAULT_MODEL,
    reasoning_effort: str = DEFAULT_EFFORT,
    timeout: int = 180,
) -> list[dict]:
    """Call codex exec (gpt-6-luna) with strict JSON Schema output."""
    if not window_atoms:
        return []
    codex_bin = _resolve_codex_bin()
    min_id, max_id = window_atoms[0]['id'], window_atoms[-1]['id']
    atom_lines = '\n'.join(_format_atom_line(a) for a in window_atoms)

    ctx_block = f"\n上一窗口末尾未闭合组块参考：{prev_tail_summary}\n" if prev_tail_summary else ''
    hint_block = f"\n【校验纠错提示，务必修复】{repair_hint}\n" if repair_hint else ''

    prompt = (
        f"你是高中数学教辅版面逻辑组块切分专家。\n"
        f"当前书目：{book_key}\n"
        f"当前章节块：[{block_id}] {block_title}\n"
        f"本书规则卡：{rule_text}\n"
        f"{ctx_block}{hint_block}\n"
        f"任务：将下方按阅读顺序编号的 OCR 版面原子 [{min_id}..{max_id}]（共 {len(window_atoms)} 个）切分为完整的逻辑组块（chunks）。\n"
        f"严格要求：\n"
        f"1. 覆盖完整且不重叠：上述列表中每一个原子编号都必须且只能出现一次（页眉/页码/水印放入 chunk_type='noise' 的组块中，绝不要丢弃编号）。\n"
        f"2. 逻辑完整：一道例题（题干+配图+分析+解答+评注）合并为一个 worked_example 组块，并用 parts 标注内部角色（stem/figure/analysis/solution/comment）；侧栏批注挂入所依附的组块并在 parts 中标为 side_note。\n"
        f"3. 严禁吞并：题目/示例结束后一旦出现新知识点标题、新方法总结、下一题号，必须立即切开。\n"
        f"4. 只输出符合 JSON Schema 的纯 JSON，不要额外解释。\n\n"
        f"OCR 版面原子序列：\n{atom_lines}"
    )

    with tempfile.TemporaryDirectory() as td:
        schema_path = Path(td) / 'schema.json'
        out_path = Path(td) / 'out.json'
        schema_path.write_text(json.dumps(CHUNK_SCHEMA, ensure_ascii=False), encoding='utf-8')
        proc = subprocess.run(
            [
                codex_bin, 'exec',
                '-m', model,
                '-c', f'model_reasoning_effort={reasoning_effort}',
                '--ignore-user-config',
                '--ephemeral',
                '--skip-git-repo-check',
                '-s', 'read-only',
                '--output-schema', str(schema_path),
                '-o', str(out_path),
                '-',
            ],
            input=prompt,
            text=True,
            encoding='utf-8',
            capture_output=True,
            timeout=timeout,
        )
        if proc.returncode != 0 or not out_path.is_file():
            err_tail = (proc.stderr or proc.stdout or '')[-500:]
            raise RuntimeError(f'codex exec 失败 (rc={proc.returncode}): {err_tail}')
        raw = out_path.read_text(encoding='utf-8').strip()
        parsed = json.loads(raw)
        return list(parsed.get('chunks') or [])


# ---------------------------------------------------------------------------
# Deterministic validator & spatial auto-repair
# ---------------------------------------------------------------------------

_FIG_REF_RE = re.compile(r'图\s*\d+(?:[-—]\d+)*')


def _atom_center(a: dict) -> tuple[float, float]:
    b = a['bbox_norm']
    return (b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0


def _pick_parent_chunk(orphan: dict, chunks: list[dict], atoms_by_id: dict[int, dict]) -> int | None:
    """Find best chunk index for a tiny orphan atom on the same page."""
    if not chunks:
        return None
    olbl = orphan.get('label') or ''
    otxt = (orphan.get('text') or '').strip()
    if olbl in ('header', 'footer', 'header_image', 'footer_image', 'number'):
        for i, ch in enumerate(chunks):
            if ch['chunk_type'] == 'noise' and any(atoms_by_id[a]['rel_page'] == orphan['rel_page'] for a in ch['atom_ids']):
                return i
        return None  # caller creates a noise chunk

    # Try explicit figure reference match (e.g. "图1-4")
    if olbl in ('figure_title', 'image') or _FIG_REF_RE.search(otxt):
        refs = _FIG_REF_RE.findall(otxt)
        if refs:
            for ref in refs:
                norm_ref = re.sub(r'\s+', '', ref)
                for i, ch in enumerate(chunks):
                    if ch['chunk_type'] == 'noise':
                        continue
                    for aid in ch['atom_ids']:
                        if norm_ref in re.sub(r'\s+', '', atoms_by_id[aid].get('text') or ''):
                            return i

    ox, oy = _atom_center(orphan)
    best_idx, best_dist = None, 1e9
    for i, ch in enumerate(chunks):
        if ch['chunk_type'] == 'noise':
            continue
        same_page = [atoms_by_id[aid] for aid in ch['atom_ids'] if atoms_by_id[aid]['rel_page'] == orphan['rel_page']]
        if not same_page:
            continue
        for pa in same_page:
            px, py = _atom_center(pa)
            d = math.hypot(ox - px, oy - py)
            if d < best_dist:
                best_dist = d
                best_idx = i
    if best_idx is not None:
        return best_idx
    # Fallback: closest chunk in window
    for i, ch in enumerate(chunks):
        if ch['chunk_type'] != 'noise':
            return i
    return 0


def _is_tiny_atom(a: dict) -> bool:
    lbl = a.get('label') or ''
    if lbl in ('figure_title', 'header', 'footer', 'header_image', 'footer_image', 'number', 'vision_footnote'):
        return True
    return len((a.get('text') or '').strip()) <= 16


def validate_and_repair(
    raw_chunks: list[dict],
    window_atoms: list[dict],
    *,
    allow_force: bool = True,
) -> tuple[list[dict], dict]:
    """Validate coverage/uniqueness; repair tiny orphans or report diagnostics for retry."""
    atoms_by_id = {a['id']: a for a in window_atoms}
    valid_ids = set(atoms_by_id.keys())
    seen: set[int] = set()
    dups: list[int] = []
    cleaned: list[dict] = []

    for rc in raw_chunks:
        ctype = rc.get('chunk_type') if rc.get('chunk_type') in CHUNK_TYPES else 'concept_explain'
        aids = []
        for x in rc.get('atom_ids') or []:
            try:
                aid = int(x)
            except (TypeError, ValueError):
                continue
            if aid not in valid_ids:
                continue
            if aid in seen:
                dups.append(aid)
                continue
            seen.add(aid)
            aids.append(aid)
        if not aids:
            continue
        aid_set = set(aids)
        parts = []
        for p in rc.get('parts') or []:
            role = p.get('role') if p.get('role') in PART_ROLES else 'body'
            pids = [int(x) for x in (p.get('atom_ids') or []) if isinstance(x, int) and x in aid_set]
            if pids:
                parts.append(dict(role=role, atom_ids=pids))
        cleaned.append(dict(
            chunk_type=ctype,
            label=str(rc.get('label') or '').strip(),
            title=str(rc.get('title') or '').strip(),
            atom_ids=aids,
            parts=parts,
            audit_flags=[],
        ))

    missing = sorted(valid_ids - seen)
    all_tiny = all(_is_tiny_atom(atoms_by_id[m]) for m in missing)
    needs_retry = (len(missing) > 3 or (missing and not all_tiny)) and not allow_force
    diag = dict(missing=missing, dups=sorted(set(dups)), repaired=[], forced=[], needs_retry=needs_retry)

    if needs_retry:
        return cleaned, diag

    # Auto-repair small orphans (or force-repair after retry)
    if missing:
        for mid in missing:
            oa = atoms_by_id[mid]
            pidx = _pick_parent_chunk(oa, cleaned, atoms_by_id)
            if pidx is None:
                cleaned.append(dict(
                    chunk_type='noise',
                    label='页眉页码',
                    title='',
                    atom_ids=[mid],
                    parts=[dict(role='body', atom_ids=[mid])],
                    audit_flags=['auto_repaired' if allow_force is False or _is_tiny_atom(oa) else 'needs_review'],
                ))
            else:
                ch = cleaned[pidx]
                ch['atom_ids'] = sorted(set(ch['atom_ids']) | {mid})
                role = 'figure' if oa.get('label') in ('image', 'figure_title') else 'body'
                ch['parts'].append(dict(role=role, atom_ids=[mid]))
                flag = 'auto_repaired' if (len(missing) <= 3 and _is_tiny_atom(oa)) else 'needs_review'
                if flag not in ch['audit_flags']:
                    ch['audit_flags'].append(flag)
            if len(missing) <= 3 and _is_tiny_atom(oa):
                diag['repaired'].append(mid)
            else:
                diag['forced'].append(mid)

    cleaned.sort(key=lambda c: min(c['atom_ids']))
    return cleaned, diag


# ---------------------------------------------------------------------------
# Sliding-window block chunker
# ---------------------------------------------------------------------------

def _pick_window(atoms: list[dict], start_idx: int, *, max_pages: int = 5, max_atoms: int = 150) -> list[dict]:
    if start_idx >= len(atoms):
        return []
    first_page = atoms[start_idx]['rel_page']
    win = []
    for a in atoms[start_idx:]:
        if win and (a['rel_page'] - first_page >= max_pages or len(win) >= max_atoms):
            break
        win.append(a)
    return win


def chunk_block(
    book_key: str,
    block_id: str,
    *,
    model: str = DEFAULT_MODEL,
    reasoning_effort: str = DEFAULT_EFFORT,
    ocr_dir=None,
    caller=None,
) -> dict:
    """Run logical chunking for a single (book_key, block_id) and persist to SQLite."""
    t0 = time.time()
    rule = rule_for_book(book_key)
    layout_mode = rule.get('layout_mode') or 'single'
    blk, atoms = extract_block_atoms(book_key, block_id, book_rule=rule, ocr_dir=ocr_dir)
    if not atoms:
        with _DB_WRITE_LOCK:
            expert_db.save_block_chunks(book_key, block_id, [], [], model=model, ocr_dir=ocr_dir)
        return dict(book_key=book_key, block_id=block_id, title=blk['title'], chunks=0, atoms=0, needs_review=0, elapsed=round(time.time() - t0, 1))

    atoms_by_id = {a['id']: a for a in atoms}
    call_fn = caller or call_luna_window
    id_to_pos = {a['id']: i for i, a in enumerate(atoms)}

    committed: list[dict] = []
    cursor = 0
    prev_tail = ''
    retries_used = 0
    guard_steps = 0

    while cursor < len(atoms) and guard_steps < 200:
        guard_steps += 1
        win = _pick_window(atoms, cursor, max_pages=6 if cursor == 0 and blk['page_count'] <= 6 else 5, max_atoms=160 if cursor == 0 and blk['page_count'] <= 6 else 145)
        if not win:
            break
        is_final = (id_to_pos[win[-1]['id']] == len(atoms) - 1)
        win_last_page = win[-1]['rel_page']

        raw = call_fn(
            book_key=book_key,
            block_id=block_id,
            block_title=blk['title'],
            rule_text=rule.get('rule_text') or '',
            window_atoms=win,
            prev_tail_summary=prev_tail,
            model=model,
            reasoning_effort=reasoning_effort,
        )
        cleaned, diag = validate_and_repair(raw, win, allow_force=False)
        if diag['needs_retry']:
            retries_used += 1
            hint = f"上次结果漏掉了原子 {diag['missing']}，重复分配了 {diag['dups']}。请确保 [{win[0]['id']}..{win[-1]['id']}] 中每个编号精确出现一次！"
            raw2 = call_fn(
                book_key=book_key,
                block_id=block_id,
                block_title=blk['title'],
                rule_text=rule.get('rule_text') or '',
                window_atoms=win,
                prev_tail_summary=prev_tail,
                repair_hint=hint,
                model=model,
                reasoning_effort=reasoning_effort,
            )
            cleaned, diag = validate_and_repair(raw2, win, allow_force=True)

        if is_final:
            committed.extend(cleaned)
            break

        # Commit only chunks strictly ending before the last page of this window
        keep, carry = [], []
        for ch in cleaned:
            max_p = max(atoms_by_id[aid]['rel_page'] for aid in ch['atom_ids'])
            if max_p < win_last_page and not carry:
                keep.append(ch)
            else:
                carry.append(ch)

        if not keep:
            # Monotonic fallback: commit all except the final chunk (or all if only 1)
            if len(cleaned) >= 2:
                keep, carry = cleaned[:-1], cleaned[-1:]
            else:
                keep, carry = cleaned, []

        committed.extend(keep)
        if carry:
            first_carry_atom = min(carry[0]['atom_ids'])
            next_cursor = id_to_pos[first_carry_atom]
            prev_tail = f"{carry[0]['chunk_type']} {carry[0]['label']} {carry[0]['title']} (始于 p{atoms_by_id[first_carry_atom]['rel_page']})"
        else:
            next_cursor = id_to_pos[win[-1]['id']] + 1
            prev_tail = ''

        if next_cursor <= cursor:
            next_cursor = id_to_pos[win[-1]['id']] + 1
        cursor = next_cursor

    # Deduplicate across committed windows just in case
    final_raw = []
    seen_global: set[int] = set()
    for ch in committed:
        aids = [a for a in ch['atom_ids'] if a not in seen_global]
        if not aids:
            continue
        seen_global.update(aids)
        ch['atom_ids'] = aids
        final_raw.append(ch)

    # Catch any atom missed globally
    missing_global = sorted(set(atoms_by_id.keys()) - seen_global)
    if missing_global:
        for mid in missing_global:
            oa = atoms_by_id[mid]
            pidx = _pick_parent_chunk(oa, final_raw, atoms_by_id)
            if pidx is None:
                final_raw.append(dict(
                    chunk_type='noise', label='页眉页码', title='',
                    atom_ids=[mid], parts=[dict(role='body', atom_ids=[mid])],
                    audit_flags=['needs_review'],
                ))
            else:
                final_raw[pidx]['atom_ids'].append(mid)
                final_raw[pidx]['parts'].append(dict(role='body', atom_ids=[mid]))
                if 'needs_review' not in final_raw[pidx]['audit_flags']:
                    final_raw[pidx]['audit_flags'].append('needs_review')
        final_raw.sort(key=lambda c: min(c['atom_ids']))

    # Rebuild exact regions/text with awareness of all other non-noise chunks
    non_noise_sets = [set(c['atom_ids']) if c['chunk_type'] != 'noise' else set() for c in final_raw]
    all_non_noise = set().union(*non_noise_sets) if non_noise_sets else set()
    built_chunks = []
    for seq, ch in enumerate(final_raw, 1):
        others = all_non_noise - non_noise_sets[seq - 1]
        rebuilt = rebuild_chunk_from_atoms(
            atoms_by_id,
            ch['atom_ids'],
            parts=ch.get('parts'),
            chunk_type=ch['chunk_type'],
            label=ch['label'],
            title=ch['title'],
            layout_mode=layout_mode,
            other_atom_ids=others,
        )
        rebuilt['audit_flags'] = list(ch.get('audit_flags') or [])
        rebuilt['chunk_id'] = 'chk_' + hashlib.md5(f'{book_key}|{block_id}|{seq}'.encode('utf-8')).hexdigest()[:12]
        rebuilt['model'] = model
        built_chunks.append(rebuilt)

    with _DB_WRITE_LOCK:
        expert_db.save_block_chunks(book_key, block_id, atoms, built_chunks, model=model, ocr_dir=ocr_dir)

    nr = sum(1 for c in built_chunks if 'needs_review' in c['audit_flags'])
    return dict(
        book_key=book_key,
        block_id=block_id,
        title=blk['title'],
        atoms=len(atoms),
        chunks=len(built_chunks),
        needs_review=nr,
        retries=retries_used,
        elapsed=round(time.time() - t0, 1),
    )


def chunk_book(
    book_key: str,
    *,
    block_ids: list[str] | None = None,
    force: bool = False,
    workers: int = 6,
    model: str = DEFAULT_MODEL,
    ocr_dir=None,
    progress_cb=None,
) -> list[dict]:
    """Chunk all (or selected) blocks of a book in parallel."""
    with expert_db.connect(ocr_dir) as conn:
        all_bids = [
            r['block_id']
            for r in conn.execute(
                'SELECT block_id FROM blocks_ocr WHERE book_key=? ORDER BY block_id',
                (book_key,),
            )
        ]
        done_bids = {
            r['block_id']
            for r in conn.execute(
                'SELECT DISTINCT block_id FROM logical_chunks WHERE book_key=?',
                (book_key,),
            )
        }
    targets = [bid for bid in (block_ids or all_bids) if bid in all_bids]
    if not force:
        targets = [bid for bid in targets if bid not in done_bids]
    if not targets:
        return []

    results = []
    total = len(targets)
    if workers <= 1 or total == 1:
        for idx, bid in enumerate(targets, 1):
            res = chunk_block(book_key, bid, model=model, ocr_dir=ocr_dir)
            results.append(res)
            if progress_cb:
                progress_cb(idx, total, res)
        return results

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        fut_map = {ex.submit(chunk_block, book_key, bid, model=model, ocr_dir=ocr_dir): bid for bid in targets}
        for idx, fut in enumerate(concurrent.futures.as_completed(fut_map), 1):
            bid = fut_map[fut]
            try:
                res = fut.result()
            except Exception as exc:
                res = dict(book_key=book_key, block_id=bid, error=str(exc), chunks=0, atoms=0, needs_review=0, elapsed=0.0)
            results.append(res)
            if progress_cb:
                progress_cb(idx, total, res)
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description='Run gpt-6-luna logical chunking on selected books.')
    parser.add_argument('--books', nargs='+', required=True, help='One or more book_key strings')
    parser.add_argument('--workers', type=int, default=6)
    parser.add_argument('--force', action='store_true')
    parser.add_argument('--model', default=DEFAULT_MODEL)
    args = parser.parse_args(argv)

    t_start = time.time()
    grand_blocks = grand_chunks = grand_nr = grand_err = 0
    for bk in args.books:
        print(f'\n=== CHUNKING BOOK: {bk} (workers={args.workers}, force={args.force}) ===', flush=True)
        def _cb(done, total, res):
            if res.get('error'):
                print(f'  [{done:03d}/{total:03d}] {res["block_id"]} ERROR: {res["error"]}', flush=True)
            else:
                print(
                    f'  [{done:03d}/{total:03d}] {res["block_id"]} {res["title"][:28]} '
                    f'-> {res["chunks"]} chunks, {res["atoms"]} atoms, nr={res["needs_review"]}, '
                    f'retry={res.get("retries",0)} ({res["elapsed"]}s)',
                    flush=True,
                )
        res_list = chunk_book(bk, force=args.force, workers=args.workers, model=args.model, progress_cb=_cb)
        grand_blocks += len(res_list)
        grand_chunks += sum(r.get('chunks', 0) for r in res_list)
        grand_nr += sum(r.get('needs_review', 0) for r in res_list)
        grand_err += sum(1 for r in res_list if r.get('error'))
        print(
            f'--- BOOK DONE: {bk} | blocks={len(res_list)} chunks={sum(r.get("chunks",0) for r in res_list)} '
            f'needs_review={sum(r.get("needs_review",0) for r in res_list)} errors={sum(1 for r in res_list if r.get("error"))} ---',
            flush=True,
        )

    print(
        f'\n=== ALL DONE in {time.time() - t_start:.1f}s | blocks={grand_blocks} chunks={grand_chunks} '
        f'needs_review={grand_nr} errors={grand_err} ===',
        flush=True,
    )
    return 1 if grand_err else 0


if __name__ == '__main__':
    raise SystemExit(main())
