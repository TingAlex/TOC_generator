"""Local, incremental OCR knowledge store. No GPU runtime is imported here."""
import ctypes
import hashlib
import json
import os
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path

from . import paths, qa_profiles

DEFAULT_BOOK_PAIRS = [
 ('2027数学真题分类全刷2000/2027高考数学分类狂刷2000题主书', '2027数学真题分类全刷2000/2000题答案', 'companion_book', .98, '按章节编号一一对应'),
 ('育甲-导数解题技巧分类精讲/导数解题技巧分类精讲-178', '育甲-导数解题技巧分类精讲/导数解题技巧分类精讲-答案30', 'companion_book', .95, '同目录答案册'),
 *[(f'新高掌（2026版3+3）/新高掌-{topic}', f'新高掌（2026版3+3）/新高掌i练习-{topic}', 'practice_companion', .85, '主书与i练习配套') for topic in ('立体几何与概率统计', '函数与导数', '解析几何')],
]


def now():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def root(ocr_dir=None):
    return Path(ocr_dir) if ocr_dir is not None else paths.ocr_vl_dir()


def ensure_schema(conn):
    conn.executescript('''
    CREATE TABLE IF NOT EXISTS blocks_ocr(book_key TEXT, block_id TEXT, title TEXT, toc_path_json TEXT,
      pdf_start INTEGER, pdf_end INTEGER, page_count INTEGER, ocr_done_pages INTEGER, md_text TEXT,
      plain_text TEXT, char_count INTEGER, updated_at TEXT, PRIMARY KEY(book_key,block_id));
    CREATE VIRTUAL TABLE IF NOT EXISTS blocks_fts USING fts5(book_key UNINDEXED, block_id UNINDEXED, title, md_text, tokenize='unicode61');
    CREATE TABLE IF NOT EXISTS expert_cards(book_key TEXT, block_id TEXT, topic TEXT, role TEXT, difficulty INTEGER,
      reading_order_rank INTEGER, core_concepts_json TEXT, methods_json TEXT, summary TEXT, pitfall_notes TEXT,
      typical_problems_json TEXT, updated_at TEXT, PRIMARY KEY(book_key,block_id));
    CREATE TABLE IF NOT EXISTS book_pairs(q_book_key TEXT, ans_book_key TEXT, pair_type TEXT, confidence REAL,
      note TEXT, PRIMARY KEY(q_book_key,ans_book_key));
    CREATE TABLE IF NOT EXISTS qa_links(id INTEGER PRIMARY KEY AUTOINCREMENT, q_book_key TEXT, q_block_id TEXT,
      q_label TEXT, q_page INTEGER, q_snippet TEXT, ans_book_key TEXT, ans_block_id TEXT, ans_page INTEGER,
      ans_snippet TEXT, match_confidence REAL, match_method TEXT, updated_at TEXT,
      q_unit_id TEXT, ans_unit_id TEXT, q_regions_json TEXT, ans_regions_json TEXT);
    CREATE INDEX IF NOT EXISTS qa_question ON qa_links(q_book_key,q_block_id);
    CREATE TABLE IF NOT EXISTS qa_units(unit_id TEXT PRIMARY KEY, book_key TEXT NOT NULL, block_id TEXT NOT NULL,
      unit_kind TEXT NOT NULL, label TEXT NOT NULL, seq_in_block INTEGER NOT NULL,
      start_page INTEGER NOT NULL, end_page INTEGER NOT NULL, regions_json TEXT NOT NULL,
      md_text TEXT NOT NULL, plain_text TEXT NOT NULL, meta_json TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS qa_units_block ON qa_units(book_key, block_id, unit_kind, seq_in_block);
    CREATE TABLE IF NOT EXISTS qa_reviews(
      q_book_key TEXT NOT NULL,
      q_block_id TEXT NOT NULL,
      q_unit_id TEXT NOT NULL,
      q_label TEXT NOT NULL DEFAULT '',
      status TEXT NOT NULL,
      override_ans_unit_id TEXT,
      override_ans_book_key TEXT,
      override_ans_block_id TEXT,
      note TEXT NOT NULL DEFAULT '',
      updated_at TEXT NOT NULL,
      PRIMARY KEY(q_book_key, q_block_id, q_unit_id)
    );
    CREATE INDEX IF NOT EXISTS qa_reviews_book ON qa_reviews(q_book_key, status);
    CREATE TABLE IF NOT EXISTS block_atoms(
      book_key TEXT NOT NULL,
      block_id TEXT NOT NULL,
      atoms_json TEXT NOT NULL,
      atom_count INTEGER NOT NULL,
      updated_at TEXT NOT NULL,
      PRIMARY KEY(book_key, block_id)
    );
    CREATE TABLE IF NOT EXISTS logical_chunks(
      chunk_id TEXT PRIMARY KEY,
      book_key TEXT NOT NULL,
      block_id TEXT NOT NULL,
      seq_in_block INTEGER NOT NULL,
      chunk_type TEXT NOT NULL,
      label TEXT NOT NULL DEFAULT '',
      title TEXT NOT NULL DEFAULT '',
      start_page INTEGER NOT NULL,
      end_page INTEGER NOT NULL,
      atom_ids_json TEXT NOT NULL,
      parts_json TEXT NOT NULL,
      regions_json TEXT NOT NULL,
      md_text TEXT NOT NULL DEFAULT '',
      plain_text TEXT NOT NULL DEFAULT '',
      meta_json TEXT NOT NULL DEFAULT '{}',
      review_status TEXT NOT NULL DEFAULT 'auto',
      review_note TEXT NOT NULL DEFAULT '',
      audit_flags_json TEXT NOT NULL DEFAULT '[]',
      model TEXT NOT NULL DEFAULT '',
      updated_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_chunks_book_block ON logical_chunks(book_key, block_id, seq_in_block);
    CREATE INDEX IF NOT EXISTS idx_chunks_book_status ON logical_chunks(book_key, review_status);
    ''')
    existing_cols = {r[1] for r in conn.execute('PRAGMA table_info(qa_links)')}
    for col in ('q_unit_id', 'ans_unit_id', 'q_regions_json', 'ans_regions_json'):
        if col not in existing_cols:
            conn.execute(f'ALTER TABLE qa_links ADD COLUMN {col} TEXT')
    conn.executemany('INSERT OR IGNORE INTO book_pairs VALUES(?,?,?,?,?)', DEFAULT_BOOK_PAIRS)


@contextmanager
def connect(ocr_dir=None):
    db = root(ocr_dir) / 'expert_library.db'
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute('PRAGMA journal_mode=WAL')
        ensure_schema(conn)
        conn.commit()
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def _title(key):
    return key.rsplit('/', 1)[-1]


BRACKET_UNIT_RE = re.compile(r'【\s*(\d{1,5})\s*】')
GENERAL_UNIT_RE = re.compile(r'^\s*(?:(大招示例\s*\d*)|(例\s*\d+)|(变式\s*\d+(?:[-—]\d+)?)|(第\s*\d+\s*题)|(\d{1,2})[.、．](?!\d)\s*\S)')
SECTION_BREAK_RE = re.compile(
    r'^\s*(?:类型[IⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ\d一二三四五六七八九十]+|考点[一二三四五六七八九十\d]+|题型\s*[一二三四五六七八九十\d]+|'
    r'重难点\s*\d+|大招\s*\d+|第[一二三四五六七八九十\d]+[章节讲]|\d+\.\d+\s*\S|菜菜讲方法|知识图谱|必备知识|关键能力|大招解读|大招应用|练大招|博主伴学|扫码获取)'
)
INLINE_SOL_RE = re.compile(r'^\s*(?:【?(?:解析|详解|答案)】?|解法[一二12]|分析[:：])')


def _unit_id(book_key, block_id, unit_kind, seq):
    digest = hashlib.sha1(f'{book_key}::{block_id}'.encode('utf-8')).hexdigest()[:10]
    return f'u_{digest}_{unit_kind[0]}_{seq:03d}'


def _is_answer_book(book_key, title=''):
    prof = qa_profiles.profile_for_book(book_key)
    if prof and prof.get('is_answer_book'):
        return True
    if prof and prof.get('trailing_answer_block_titles') and title:
        if re.search(prof['trailing_answer_block_titles'], title):
            return True
    if title and re.search(r'参考答案|习题答案|变式题.*答案', title):
        return True
    name = _title(book_key)
    return bool(re.search(r'(?:参考)?答案(?:\s*\d+|册|解析)?$', name))


def _norm_label(raw, *, bracket_only=False):
    m = BRACKET_UNIT_RE.search(raw or '')
    if m:
        return f'【{int(m[1])}】'
    if bracket_only:
        return ''
    gm = GENERAL_UNIT_RE.match(raw or '')
    if not gm:
        return ''
    if gm.group(5):
        return gm.group(5)
    return re.sub(r'\s+', '', gm.group(0)).strip()


def _detect_unit_markers(line, *, bracket_only=False):
    if bracket_only:
        hits = []
        for m in BRACKET_UNIT_RE.finditer(line):
            hits.append((m.start(), f'【{int(m[1])}】'))
        return hits
    lbl = _norm_label(line, bracket_only=False)
    return [(0, lbl)] if lbl else []


def _cluster_visual_rows(ocr_lines, bbox):
    bx0, by0, bx1, by1 = bbox
    picked = []
    for ln in ocr_lines or []:
        if not isinstance(ln, (list, tuple)) or len(ln) < 5:
            continue
        lx0, ly0, lx1, ly1, txt = ln[0], ln[1], ln[2], ln[3], str(ln[4])
        cx, cy = (lx0 + lx1) / 2.0, (ly0 + ly1) / 2.0
        if (bx0 - 14) <= cx <= (bx1 + 14) and (by0 - 14) <= cy <= (by1 + 14):
            picked.append((lx0, ly0, lx1, ly1, cy, max(8.0, ly1 - ly0), txt))
    if not picked:
        return []
    picked.sort(key=lambda r: (r[4], r[0]))
    rows = []
    cur = [picked[0]]
    for item in picked[1:]:
        avg_cy = sum(x[4] for x in cur) / len(cur)
        min_h = min(x[5] for x in cur)
        if abs(item[4] - avg_cy) <= max(8.0, 0.45 * min(min_h, item[5])):
            cur.append(item)
        else:
            rows.append(cur)
            cur = [item]
    rows.append(cur)
    result = []
    for group in rows:
        group.sort(key=lambda x: x[0])
        result.append(dict(
            x0=min(x[0] for x in group),
            y0=min(x[1] for x in group),
            x1=max(x[2] for x in group),
            y1=max(x[3] for x in group),
            text=' '.join(x[6].strip() for x in group if x[6].strip()),
        ))
    return result


def _split_item_atoms(item, ocr_lines, width, height, *, bracket_only, inline_split):
    content = str(item.get('block_content', '') or '').strip()
    bbox = item.get('block_bbox')
    is_title = item.get('block_label') in ('paragraph_title', 'doc_title')
    if not content and not is_title:
        return []
    if not bbox or width <= 0 or height <= 0:
        return []
    bx0, by0, bx1, by1 = bbox
    rows = _cluster_visual_rows(ocr_lines, bbox)
    if rows:
        splits = []  # (row_idx, kind, label_or_none, y_top)
        for idx, row in enumerate(rows):
            txt = row['text']
            markers = _detect_unit_markers(txt, bracket_only=bracket_only)
            if markers:
                for pos, lbl in markers:
                    y_top = by0 if (idx == 0 and pos <= 3) else (row['y0'] - 2 if pos > 3 else (rows[idx - 1]['y1'] + row['y0']) / 2.0)
                    splits.append((idx, 'unit', lbl, max(float(by0), y_top)))
            elif inline_split and INLINE_SOL_RE.match(txt):
                y_top = by0 if idx == 0 else (rows[idx - 1]['y1'] + row['y0']) / 2.0
                splits.append((idx, 'inline_sol', None, max(float(by0), y_top)))
            elif SECTION_BREAK_RE.match(txt):
                y_top = by0 if idx == 0 else (rows[idx - 1]['y1'] + row['y0']) / 2.0
                splits.append((idx, 'section', None, max(float(by0), y_top)))
        if len(splits) > 1 or (len(splits) == 1 and splits[0][0] > 0):
            atoms = []
            if splits[0][0] > 0:
                end_y = splits[0][3]
                first_txt = content
                if splits[0][2]:
                    m_pos = re.search(re.escape(splits[0][2]).replace(r'【', r'【\s*').replace(r'】', r'\s*】'), content)
                    if m_pos:
                        first_txt = content[:m_pos.start()].strip()
                elif inline_split and splits[0][1] == 'inline_sol':
                    ms = INLINE_SOL_RE.search(content)
                    if ms:
                        first_txt = content[:ms.start()].strip()
                if end_y > by0 + 2:
                    atoms.append(dict(kind='cont', label=None, is_title=False, text=first_txt or ' '.join(r['text'] for r in rows[:splits[0][0]]),
                                      bbox=[bx0, by0, bx1, end_y]))
            for k, (ridx, skind, slbl, sy0) in enumerate(splits):
                if k + 1 < len(splits):
                    next_ridx, _, _, next_y = splits[k + 1]
                    sy1 = next_y if next_ridx > ridx else max(sy0 + 18.0, rows[ridx]['y1'] + 2.0)
                else:
                    next_ridx = len(rows)
                    sy1 = float(by1)
                if sy1 <= sy0 + 1:
                    sy1 = float(by1)
                slice_txt = ''
                if slbl:
                    m_cur = re.search(r'【\s*' + re.escape(slbl.strip('【】')) + r'\s*】' if bracket_only else re.escape(slbl), content)
                    if m_cur:
                        end_c = len(content)
                        if k + 1 < len(splits) and splits[k + 1][2]:
                            nxt = splits[k + 1][2]
                            m_nxt = re.search(r'【\s*' + re.escape(nxt.strip('【】')) + r'\s*】' if bracket_only else re.escape(nxt), content[m_cur.end():])
                            if m_nxt:
                                end_c = m_cur.end() + m_nxt.start()
                        slice_txt = content[m_cur.start():end_c].strip()
                if not slice_txt:
                    slice_txt = '\n'.join(r['text'] for r in rows[ridx:max(ridx + 1, next_ridx)])
                atoms.append(dict(kind=skind, label=slbl, is_title=is_title and k == 0, text=slice_txt, bbox=[bx0, sy0, bx1, sy1]))
            return atoms

    lines = [ln for ln in content.splitlines() if ln.strip()]
    if len(lines) > 1:
        hits = []
        for idx, ln in enumerate(lines):
            markers = _detect_unit_markers(ln, bracket_only=bracket_only)
            if markers:
                hits.append((idx, 'unit', markers[0][1]))
            elif inline_split and INLINE_SOL_RE.match(ln):
                hits.append((idx, 'inline_sol', None))
            elif SECTION_BREAK_RE.match(ln):
                hits.append((idx, 'section', None))
        if len(hits) > 1 or (len(hits) == 1 and hits[0][0] > 0):
            atoms = []
            n_lines = len(lines)
            if hits[0][0] > 0:
                y1 = by0 + (by1 - by0) * (hits[0][0] / n_lines)
                atoms.append(dict(kind='cont', label=None, is_title=False, text='\n'.join(lines[:hits[0][0]]), bbox=[bx0, by0, bx1, y1]))
            for k, (lidx, skind, slbl) in enumerate(hits):
                end_l = hits[k + 1][0] if k + 1 < len(hits) else n_lines
                y0 = by0 + (by1 - by0) * (lidx / n_lines)
                y1 = by0 + (by1 - by0) * (end_l / n_lines)
                atoms.append(dict(kind=skind, label=slbl, is_title=is_title and k == 0, text='\n'.join(lines[lidx:end_l]), bbox=[bx0, y0, bx1, max(y0 + 8.0, y1)]))
            return atoms

    markers = _detect_unit_markers(content, bracket_only=bracket_only)
    if markers:
        return [dict(kind='unit', label=markers[0][1], is_title=is_title, text=content, bbox=list(bbox))]
    if inline_split and INLINE_SOL_RE.match(content):
        return [dict(kind='inline_sol', label=None, is_title=False, text=content, bbox=list(bbox))]
    if (is_title or len(content) < 40) and SECTION_BREAK_RE.match(content):
        return [dict(kind='section', label=None, is_title=True, text=content, bbox=list(bbox))]
    if is_title and not markers:
        return [dict(kind='section', label=None, is_title=True, text=content, bbox=list(bbox))]
    return [dict(kind='cont', label=None, is_title=False, text=content, bbox=list(bbox))]


def _parse_unit_meta(text, unit_kind, is_inline_pair=False, section='', extra=None):
    bal = qa_profiles.extract_balanced_source_meta(text or '')
    if not bal:
        m = re.search(r'[（(](20\d\d)[·．.]([^★)）]+?)(?:[·．.](★+))?[)）]', text or '')
        bal = dict(
            year=m[1] if m else '',
            exam_source=m[2].strip('·．. ') if m else '',
            stars=len(m[3]) if m and m[3] else (text.count('★') if '★' in (text or '')[:120] else 0),
        )
    meta = dict(
        year=bal.get('year', ''),
        exam_source=bal.get('exam_source', ''),
        stars=int(bal.get('stars', 0) or 0),
        is_inline_pair=bool(is_inline_pair),
        section=section,
    )
    if extra:
        meta.update(extra)
    return meta


def _append_region(regions, rel_page, pdf_page, bbox, width, height):
    if not bbox or len(bbox) != 4 or width <= 0 or height <= 0:
        return
    x0 = max(0.0, min(1.0, bbox[0] / width))
    y0 = max(0.0, min(1.0, bbox[1] / height))
    x1 = max(0.0, min(1.0, bbox[2] / width))
    y1 = max(0.0, min(1.0, bbox[3] / height))
    if x1 <= x0 or y1 <= y0:
        return
    col = 0 if (x0 + x1) / 2.0 < 0.5 else 1
    if regions:
        last = regions[-1]
        lb = last['bbox_norm']
        x_overlap = max(0.0, min(lb[2], x1) - max(lb[0], x0))
        same_col = (last['col'] == col) or (x_overlap / max(1e-5, min(lb[2] - lb[0], x1 - x0)) >= 0.35)
        flows_down = y0 >= lb[1] - 0.04
        if last['rel_page'] == rel_page and same_col and flows_down:
            lb[0] = round(min(lb[0], x0), 4)
            lb[1] = round(min(lb[1], y0), 4)
            lb[2] = round(max(lb[2], x1), 4)
            lb[3] = round(max(lb[3], y1), 4)
            return
    regions.append(dict(rel_page=rel_page, pdf_page=pdf_page, col=col,
                        bbox_norm=[round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)]))


def _iter_profile_lines(item, ocr_lines, width, height, mid_rx):
    """Yield (text_line, bbox, is_title) preserving exact ocr_lines y-bboxes when available."""
    content = str(item.get('block_content', '') or '').strip()
    bbox = item.get('block_bbox')
    is_title = item.get('block_label') in ('paragraph_title', 'doc_title')
    if not content or not bbox or width <= 0 or height <= 0:
        return
    bx0, by0, bx1, by1 = float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])
    rows = _cluster_visual_rows(ocr_lines, bbox)
    # Build raw logical lines from block_content (clean markdown/LaTeX), mapped onto visual row y-coords when possible
    raw_lines = []
    for raw_ln in content.splitlines():
        subs = mid_rx.split(raw_ln) if mid_rx else [raw_ln]
        for s in subs:
            st = s.strip()
            if st:
                raw_lines.append(st)
    if not raw_lines:
        return
    n = len(raw_lines)
    if len(rows) >= 2 and n >= 2:
        # Anchor each raw line to closest matching visual row by prefix overlap, else proportional
        used_r = 0
        row_tops = []
        for idx, rl in enumerate(raw_lines):
            probe = re.sub(r'\s+', '', rl)[:8]
            matched_r = None
            for ri in range(used_r, len(rows)):
                rtxt = re.sub(r'\s+', '', rows[ri]['text'])
                if probe and (probe[:5] in rtxt or rtxt[:5] in probe):
                    matched_r = ri
                    break
            if matched_r is not None:
                used_r = matched_r
                y0 = by0 if idx == 0 else (rows[matched_r - 1]['y1'] + rows[matched_r]['y0']) / 2.0 if matched_r > 0 else float(rows[matched_r]['y0'])
                row_tops.append(max(by0, min(by1 - 4.0, y0)))
            else:
                row_tops.append(by0 + (by1 - by0) * (idx / n))
        for idx, rl in enumerate(raw_lines):
            y0 = row_tops[idx]
            y1 = row_tops[idx + 1] if idx + 1 < n else by1
            if y1 <= y0 + 2.0:
                y1 = min(by1, y0 + max(10.0, (by1 - by0) / n))
            yield rl, [bx0, y0, bx1, y1], (is_title and idx == 0)
    elif n == 1:
        yield raw_lines[0], [bx0, by0, bx1, by1], is_title
    else:
        for idx, rl in enumerate(raw_lines):
            y0 = by0 + (by1 - by0) * (idx / n)
            y1 = by0 + (by1 - by0) * ((idx + 1) / n)
            yield rl, [bx0, y0, bx1, max(y0 + 6.0, y1)], (is_title and idx == 0)


def _extract_block_units_profiled(book_key, b, page_records, profile):
    title = b.get('title') or ''
    toc_path = b.get('toc_path') or []
    excl_re = re.compile(profile['exclude_block_titles']) if profile.get('exclude_block_titles') else None
    trail_re = re.compile(profile['trailing_answer_block_titles']) if profile.get('trailing_answer_block_titles') else None
    is_trailing_block = bool(trail_re and trail_re.search(title))
    if excl_re and not is_trailing_block and excl_re.search(title):
        return []

    noise_res = [re.compile(p) for p in (profile.get('line_noise') or [])]
    mid_rx = re.compile(profile['midline_split_re']) if profile.get('midline_split_re') else None
    sec_break_rx = re.compile(profile['section_break_re']) if profile.get('section_break_re') else None
    macro_defs = [(d['name'], re.compile(d['pattern'])) for d in (profile.get('macro_sections') or [])]
    part_rx = re.compile(profile['appendix_part_re']) if profile.get('appendix_part_re') else None
    app_sec_rx = re.compile(profile['appendix_section_re']) if profile.get('appendix_section_re') else None
    app_key_re = profile.get('appendix_topic_key_re')
    app_part_key_re = profile.get('appendix_part_key_re') or profile.get('appendix_part_re')

    # Check if block has any bracketed units (for synthetic test fallback in zhenti_2000)
    full_txt = '\n'.join(str(i.get('block_content', '')) for _, _, _, _, kept, _ in page_records for i in kept)
    has_brackets = bool(BRACKET_UNIT_RE.search(full_txt))

    qtypes = []
    for qt in profile.get('question_types') or []:
        if qt.get('scope_title_re') and not re.search(qt['scope_title_re'], title):
            continue
        if qt.get('exclude_scope_title_re') and re.search(qt['exclude_scope_title_re'], title):
            continue
        tols = [re.compile(p) for p in (qt.get('tolerant_label_re') or [])]
        if qt.get('fallback_numeric_when_no_brackets') and not has_brackets:
            tols.append(re.compile(r'^\s*(?P<label>\d{1,3})\s*[.、．](?!\d)\s*\S'))
        qtypes.append(dict(
            qt,
            _strict=re.compile(qt['strict_label_re']),
            _tolerant=tols,
            _fallback=re.compile(qt['fallback_stem_re']) if qt.get('fallback_stem_re') else None,
            _inline_sol=re.compile(qt['inline_solution_re']) if qt.get('inline_solution_re') else None,
            _inline_sol_after=re.compile(qt['inline_solution_after_stem_re']) if qt.get('inline_solution_after_stem_re') else None,
            _subcase_excl=re.compile(qt['subcase_exclude_re']) if qt.get('subcase_exclude_re') else None,
        ))
    if not qtypes:
        return []

    block_topic_key = qa_profiles.compute_block_topic_key(title, toc_path, profile)
    cur_macro = qa_profiles.infer_initial_macro(title, toc_path, profile)
    cur_part = ''
    cur_sec_key = block_topic_key
    cur_section = ''
    sub_batch = 1
    prev_num_by_kind = {}
    last_seq_num = 0

    units = []
    active = None
    seq_counter = {'question': 0, 'answer': 0}

    # Check page-level figures
    page_has_fig = {}
    for rel_page, pdf_page, _, _, kept, _ in page_records:
        page_has_fig[rel_page] = any(it.get('block_label') in ('image', 'figure_title', 'table') for it in kept)

    def flush():
        nonlocal active
        if active is not None and active['regions'] and active['texts']:
            md_text = '\n'.join(active['texts']).strip()
            plain = re.sub(r'<!--.*?-->', '', md_text, flags=re.S).strip()
            if plain:
                kind = active['kind']
                seq_counter[kind] += 1
                seq = seq_counter[kind]
                uid = _unit_id(book_key, b['block_id'], kind, seq)
                anomalies = []
                if kind == 'question':
                    if len(plain) < 18:
                        anomalies.append('short_question')
                    elif len(plain) > 2000:
                        anomalies.append('long_question')
                    if active.get('parse_confidence') == 'tolerant':
                        anomalies.append('ocr_mangled_label')
                    elif active.get('parse_confidence') == 'fallback':
                        anomalies.append('inferred_unnumbered_stem')
                has_fig = any(page_has_fig.get(r['rel_page'], False) for r in active['regions'])
                extra = dict(
                    family=profile['family'],
                    qtype=active.get('qtype', ''),
                    answer_routing=active.get('answer_routing', 'none'),
                    topic_key=active.get('topic_key', ''),
                    sub_batch=active.get('sub_batch', 1),
                    parse_confidence=active.get('parse_confidence', 'strict'),
                    paired_q_uid=active.get('paired_q_uid', ''),
                    has_figure=has_fig,
                    anomalies=anomalies,
                )
                units.append(dict(
                    unit_id=uid,
                    book_key=book_key,
                    block_id=b['block_id'],
                    unit_kind=kind,
                    label=active['label'],
                    seq_in_block=seq,
                    start_page=active['regions'][0]['rel_page'],
                    end_page=active['regions'][-1]['rel_page'],
                    regions=active['regions'],
                    md_text=md_text,
                    plain_text=plain,
                    meta=_parse_unit_meta(plain, kind, is_inline_pair=active.get('is_inline_pair', False),
                                          section=active.get('section', ''), extra=extra),
                ))
                active['_flushed_uid'] = uid
        active = None

    for rel_page, pdf_page, width, height, kept, ocr_lines in page_records:
        for item in kept:
            if item.get('block_label') in ('image', 'figure_title'):
                # Attach figure bbox to active unit so cropped image includes the diagram!
                if active is not None and item.get('block_bbox'):
                    _append_region(active['regions'], rel_page, pdf_page, item['block_bbox'], width, height)
                continue
            for ln, lbox, is_title in _iter_profile_lines(item, ocr_lines, width, height, mid_rx):
                if any(rx.match(ln) for rx in noise_res):
                    continue

                # Macro section transitions (e.g. 一、理论储备 / 二、典例剖析 / 三、强化训练)
                macro_hit = None
                for mname, mrx in macro_defs:
                    if mrx.match(ln):
                        macro_hit = mname
                        break
                if macro_hit is not None:
                    flush()
                    cur_macro = macro_hit
                    cur_section = ln
                    last_seq_num = 0
                    continue

                # Appendix section tracking (for trailing answer blocks like 参考答案 / 附录 参考答案)
                if is_trailing_block or profile.get('is_answer_book'):
                    if part_rx and part_rx.match(ln):
                        cur_part = qa_profiles.norm_section_key(ln, app_part_key_re)
                    if app_sec_rx:
                        ms = app_sec_rx.match(ln)
                        if ms:
                            flush()
                            raw_sec = ms.group('sec') if 'sec' in ms.groupdict() else ms.group(0)
                            sk = qa_profiles.norm_section_key(raw_sec, app_key_re) if app_key_re else raw_sec
                            cur_sec_key = f'{cur_part}::{sk}' if (part_rx and cur_part) else sk
                            cur_section = raw_sec
                            sub_batch = 1
                            prev_num_by_kind.clear()
                            continue

                active_qtypes = [
                    qt for qt in qtypes
                    if qt.get('scope', 'all') in ('all', 'title') or qt.get('scope') == f'macro_section:{cur_macro}'
                ]

                # Subcase exclusion (e.g. ①当a<=0时 inside an answer)
                if any(qt['_subcase_excl'] and qt['_subcase_excl'].match(ln) for qt in active_qtypes):
                    if active is not None:
                        _append_region(active['regions'], rel_page, pdf_page, lbox, width, height)
                        active['texts'].append(ln)
                    continue

                # Check question/answer unit start
                hit_qt, hit_m, hit_conf = None, None, None
                for qt in active_qtypes:
                    m = qt['_strict'].match(ln)
                    if m:
                        hit_qt, hit_m, hit_conf = qt, m, 'strict'
                        break
                if hit_qt is None:
                    for qt in active_qtypes:
                        for rx in qt['_tolerant']:
                            m = rx.match(ln)
                            if m:
                                hit_qt, hit_m, hit_conf = qt, m, 'tolerant'
                                break
                        if hit_qt is not None:
                            break

                if hit_qt is not None:
                    flush()
                    raw_lbl = hit_m.group('label')
                    norm_mode = hit_qt['label_normalizer']
                    if hit_qt.get('fallback_numeric_when_no_brackets') and not has_brackets:
                        norm_mode = 'int'
                    lbl, num_val = qa_profiles.norm_label(raw_lbl, norm_mode)
                    if num_val is not None:
                        last_seq_num = max(last_seq_num, num_val)
                        if hit_qt.get('sub_batch_on_reset') and num_val <= prev_num_by_kind.get(hit_qt['kind'], 0):
                            sub_batch += 1
                        prev_num_by_kind[hit_qt['kind']] = num_val
                    ukind = hit_qt.get('unit_kind_override') or ('answer' if (profile.get('is_answer_book') or is_trailing_block) else 'question')
                    active = dict(
                        kind=ukind,
                        qtype=hit_qt['kind'],
                        answer_routing=hit_qt.get('answer_routing', 'none'),
                        label=lbl,
                        regions=[],
                        texts=[ln],
                        stem_after_label=ln[hit_m.end():].strip(),
                        is_inline_pair=False,
                        section=cur_section,
                        topic_key=cur_sec_key,
                        sub_batch=sub_batch if hit_qt.get('sub_batch_on_reset') else 1,
                        parse_confidence=hit_conf,
                        qt_ref=hit_qt,
                    )
                    _append_region(active['regions'], rel_page, pdf_page, lbox, width, height)
                    continue

                # Scoped fallback unnumbered stem (e.g. 导数逻辑 强化训练 dropped circled digits)
                fb_qt = next((qt for qt in active_qtypes if qt['_fallback'] and qt['_fallback'].match(ln)), None)
                if fb_qt is not None and (active is None or active['kind'] != 'question' or len(active['texts']) >= 2):
                    flush()
                    last_seq_num += 1
                    lbl = str(last_seq_num)
                    active = dict(
                        kind='question',
                        qtype=fb_qt['kind'],
                        answer_routing=fb_qt.get('answer_routing', 'none'),
                        label=lbl,
                        regions=[],
                        texts=[ln],
                        stem_after_label=ln,
                        is_inline_pair=False,
                        section=cur_section,
                        topic_key=cur_sec_key,
                        sub_batch=1,
                        parse_confidence='fallback',
                        qt_ref=fb_qt,
                    )
                    _append_region(active['regions'], rel_page, pdf_page, lbox, width, height)
                    continue

                # Inline solution start
                if active is not None and active.get('qt_ref') and active['answer_routing'] == 'inline':
                    qt = active['qt_ref']
                    sol_hit = False
                    if qt['_inline_sol'] and qt['_inline_sol'].match(ln):
                        sol_hit = True
                    elif qt['_inline_sol_after'] and qt['_inline_sol_after'].match(ln):
                        has_stem = (len(active['texts']) > 1) or (len(active.get('stem_after_label', '')) >= 10)
                        if active['kind'] == 'answer' or has_stem:
                            sol_hit = True
                    if sol_hit:
                        if active['kind'] == 'question':
                            q_ref = active
                            flush()
                            q_uid = q_ref.get('_flushed_uid', '')
                            active = dict(
                                kind='answer',
                                qtype=q_ref['qtype'],
                                answer_routing='inline',
                                label=q_ref['label'],
                                regions=[],
                                texts=[ln],
                                is_inline_pair=True,
                                paired_q_uid=q_uid,
                                section=q_ref.get('section', ''),
                                topic_key=q_ref.get('topic_key', ''),
                                sub_batch=q_ref.get('sub_batch', 1),
                                parse_confidence=q_ref.get('parse_confidence', 'strict'),
                                qt_ref=qt,
                            )
                            _append_region(active['regions'], rel_page, pdf_page, lbox, width, height)
                        else:
                            _append_region(active['regions'], rel_page, pdf_page, lbox, width, height)
                            active['texts'].append(ln)
                        continue

                # Explicit section break ends current unit
                if sec_break_rx and sec_break_rx.match(ln):
                    flush()
                    cur_section = ln
                    continue

                # Continuation line
                if active is not None:
                    _append_region(active['regions'], rel_page, pdf_page, lbox, width, height)
                    active['texts'].append(ln)

    flush()
    return units


def _extract_block_units(book_key, b, page_records, *, has_companion=False):
    profile = qa_profiles.profile_for_book(book_key)
    if profile is not None:
        return _extract_block_units_profiled(book_key, b, page_records, profile)

    ans_book = _is_answer_book(book_key, b['title'])
    inline_split = (not ans_book) and (not has_companion)
    full_txt = '\n'.join(str(i.get('block_content', '')) for _, _, _, _, kept, _ in page_records for i in kept)
    bracket_only = len(BRACKET_UNIT_RE.findall(full_txt)) >= 2
    default_kind = 'answer' if ans_book else 'question'

    units = []
    active = None
    cur_section = ''
    seq_counter = {'question': 0, 'answer': 0}

    def flush():
        nonlocal active
        if active is not None and active['regions'] and active['texts']:
            md_text = '\n'.join(active['texts']).strip()
            plain = re.sub(r'<!--.*?-->', '', md_text, flags=re.S).strip()
            if plain:
                kind = active['kind']
                seq_counter[kind] += 1
                seq = seq_counter[kind]
                units.append(dict(
                    unit_id=_unit_id(book_key, b['block_id'], kind, seq),
                    book_key=book_key,
                    block_id=b['block_id'],
                    unit_kind=kind,
                    label=active['label'],
                    seq_in_block=seq,
                    start_page=active['regions'][0]['rel_page'],
                    end_page=active['regions'][-1]['rel_page'],
                    regions=active['regions'],
                    md_text=md_text,
                    plain_text=plain,
                    meta=_parse_unit_meta(plain, kind, is_inline_pair=active.get('is_inline_pair', False), section=active.get('section', '')),
                ))
        active = None

    for rel_page, pdf_page, width, height, kept, ocr_lines in page_records:
        for item in kept:
            for atom in _split_item_atoms(item, ocr_lines, width, height,
                                          bracket_only=bracket_only, inline_split=inline_split):
                k = atom['kind']
                if k == 'section':
                    flush()
                    if atom['text']:
                        cur_section = atom['text'].strip()
                    continue
                if k == 'unit':
                    flush()
                    active = dict(kind=default_kind, label=atom['label'], regions=[], texts=[], is_inline_pair=False, section=cur_section)
                    _append_region(active['regions'], rel_page, pdf_page, atom['bbox'], width, height)
                    if atom['text']:
                        active['texts'].append(atom['text'])
                elif k == 'inline_sol':
                    if active is not None and active['kind'] == 'question':
                        q_label = active['label']
                        q_sec = active.get('section', '')
                        flush()
                        active = dict(kind='answer', label=q_label, regions=[], texts=[], is_inline_pair=True, section=q_sec)
                        _append_region(active['regions'], rel_page, pdf_page, atom['bbox'], width, height)
                        if atom['text']:
                            active['texts'].append(atom['text'])
                    elif active is not None:
                        _append_region(active['regions'], rel_page, pdf_page, atom['bbox'], width, height)
                        if atom['text']:
                            active['texts'].append(atom['text'])
                else:  # 'cont'
                    if active is not None:
                        _append_region(active['regions'], rel_page, pdf_page, atom['bbox'], width, height)
                        if atom['text']:
                            active['texts'].append(atom['text'])
    flush()
    return units


def ingest_book_blocks(book_key, ocr_dir=None):
    from . import library, split
    from .ocr_batch import book_slug
    blocks, _, masks = library._layout(book_key)
    profile = qa_profiles.profile_for_book(book_key)
    drop_labels = set((profile or {}).get('drop_block_labels') or {'header', 'footer', 'header_image', 'footer_image', 'number'})
    pages_dir = root(ocr_dir) / 'books' / book_slug(book_key) / 'pages'
    with connect(ocr_dir) as conn:
        available_books = {r[0] for r in conn.execute('SELECT DISTINCT book_key FROM blocks_ocr')} | {book_key}
        has_companion = bool(conn.execute('SELECT 1 FROM book_pairs WHERE q_book_key=?', (book_key,)).fetchone()) or bool(paired_books(book_key, available_books, conn))
        conn.execute('DELETE FROM qa_units WHERE book_key=?', (book_key,))
        ts = now()
        for b in blocks:
            texts, done = [], 0
            page_records = []
            for p in range(b['pdf_start'], b['pdf_end'] + 1):
                try:
                    data = json.loads((pages_dir / f'p{p:04d}.json').read_text(encoding='utf-8'))
                    items = data['parsing_res_list']
                    if not isinstance(items, list):
                        continue
                except (OSError, ValueError, KeyError, TypeError):
                    continue
                rel = p - b['pdf_start'] + 1
                rects = []
                for side, active, attr in [('start', rel == 1, 'pdf2_first'), ('end', rel == b['page_count'], 'pdf1_last')]:
                    spec = masks.get((b['seq'] - 1, side)) if active else None
                    if spec is not None:
                        if not isinstance(spec, split.MaskSpec):
                            spec = split.MaskSpec.band(float(spec))
                        rects.extend(getattr(spec, attr))
                w = float(data.get('width') or 0)
                h = float(data.get('height') or 0)
                kept = []
                for item in items:
                    if item.get('block_label') in drop_labels:
                        continue
                    bbox = item.get('block_bbox')
                    if bbox and w > 0 and h > 0 and rects:
                        cx = (bbox[0] + bbox[2]) / (2.0 * w)
                        cy = (bbox[1] + bbox[3]) / (2.0 * h)
                        if any(x0 <= cx <= x1 and y0 <= cy <= y1 for x0, y0, x1, y1 in rects):
                            continue
                    kept.append(item)
                # Also filter individual ocr_lines against boundary mask rects so straddling boxes stay clean.
                raw_ocr_lines = data.get('ocr_lines') or []
                if rects and w > 0 and h > 0 and raw_ocr_lines:
                    filtered_lines = []
                    for ln in raw_ocr_lines:
                        if isinstance(ln, (list, tuple)) and len(ln) >= 5:
                            lcx = (ln[0] + ln[2]) / (2.0 * w)
                            lcy = (ln[1] + ln[3]) / (2.0 * h)
                            if any(x0 <= lcx <= x1 and y0 <= lcy <= y1 for x0, y0, x1, y1 in rects):
                                continue
                        filtered_lines.append(ln)
                else:
                    filtered_lines = raw_ocr_lines
                kept.sort(key=lambda i: (i.get('block_order') is None,
                    i.get('block_order') if i.get('block_order') is not None else 9999,
                    (i.get('block_bbox') or [0, 0])[1], (i.get('block_bbox') or [0, 0])[0]))
                texts.append(f'<!-- page: {rel} -->\n' + '\n'.join(str(i.get('block_content', '')) for i in kept))
                done += 1
                page_records.append((rel, p, int(w), int(h), kept, filtered_lines))
            md = '\n\n'.join(texts)
            plain = re.sub(r'<!--.*?-->', '', md, flags=re.S)
            conn.execute('INSERT OR REPLACE INTO blocks_ocr VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                (book_key, b['block_id'], b['title'], json.dumps(b.get('toc_path', []), ensure_ascii=False),
                 b['pdf_start'], b['pdf_end'], b['page_count'], done, md, plain, len(plain), ts))
            conn.execute('DELETE FROM blocks_fts WHERE book_key=? AND block_id=?', (book_key, b['block_id']))
            conn.execute('INSERT INTO blocks_fts VALUES(?,?,?,?)', (book_key, b['block_id'], b['title'], md))
            for u in _extract_block_units(book_key, b, page_records, has_companion=has_companion):
                conn.execute(
                    'INSERT OR REPLACE INTO qa_units VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (u['unit_id'], u['book_key'], u['block_id'], u['unit_kind'], u['label'], u['seq_in_block'],
                     u['start_page'], u['end_page'], json.dumps(u['regions'], ensure_ascii=False),
                     u['md_text'], u['plain_text'], json.dumps(u['meta'], ensure_ascii=False), ts),
                )
    return len(blocks)


def page_texts(md):
    parts = re.split(r'<!--\s*page:\s*(\d+)\s*-->', md or '')
    return [(int(parts[i]), parts[i + 1]) for i in range(1, len(parts), 2)] or [(1, md or '')]


LABEL = re.compile(
    r'【\s*\d{1,5}\s*】|大招示例|例\s*\d+|变式\s*\d+(?:[-—]\d+)?|第\s*\d+\s*题|^\s*(?:题型\s*\d+|\d{1,2}[.、．](?!\d)\s*\S)|20\d\d[·．.]\S+',
    re.M,
)
SOLUTION = re.compile(r'【?(?:解析|答案|详解)】?|解法[一二12]|分析[:：]')


def extract_entries(md):
    entries = []
    for page, text in page_texts(md):
        matches = list(LABEL.finditer(text))
        for i, m in enumerate(matches):
            label = re.sub(r'\s+', '', m.group()).strip()
            numeric = re.match(r'^(\d{1,2})[.、．]', label)
            if numeric:
                label = numeric[1]
            entries.append(dict(page=page, label=label, snippet=text[m.start():matches[i + 1].start() if i + 1 < len(matches) else len(text)].strip()[:800]))
    return entries


def chapter(title):
    m = re.search(r'(?<!\d)(\d+(?:\.\d+)+)(?!\d)', title)
    return m[1] if m else ''


def paired_books(book_key, available, conn=None):
    pairs = list(conn.execute("SELECT ans_book_key FROM book_pairs WHERE q_book_key=? AND pair_type='companion_book'", (book_key,))) if conn else [(p[1],) for p in DEFAULT_BOOK_PAIRS if p[0] == book_key and p[2] == 'companion_book']
    result = [p[0] for p in pairs if p[0] in available]
    prof = qa_profiles.profile_for_book(book_key)
    if prof and prof.get('companion_answer_book') and prof['companion_answer_book'] in available:
        if prof['companion_answer_book'] not in result:
            result.insert(0, prof['companion_answer_book'])
    parent = book_key.rpartition('/')[0]
    if parent:
        result += [k for k in available if k != book_key and k.rpartition('/')[0] == parent and '答案' in _title(k)]
    return list(dict.fromkeys(result))


def corresponding_block(q, candidates):
    code = chapter(q['title'])
    if code:
        hits = [b for b in candidates if chapter(b['title']) == code]
        if hits:
            return hits[0]
    def normalized(s):
        return re.sub(r'[\W\d_]|参考答案|答案|解析', '', s)
    ranked = [(SequenceMatcher(None, normalized(q['title']), normalized(b['title'])).ratio(), b) for b in candidates]
    return max(ranked, key=lambda x: x[0])[1] if ranked and max(x[0] for x in ranked) >= .70 else None


def _unit_row(row):
    item = dict(row)
    item['regions'] = json.loads(item.pop('regions_json') or '[]')
    item['meta'] = json.loads(item.pop('meta_json') or '{}')
    return item


def get_unit(unit_id, ocr_dir=None):
    if not (root(ocr_dir) / 'expert_library.db').is_file():
        return None
    with connect(ocr_dir) as conn:
        row = conn.execute('SELECT * FROM qa_units WHERE unit_id=?', (unit_id,)).fetchone()
        return _unit_row(row) if row else None


def list_block_units(book_key, block_id, unit_kind=None, ocr_dir=None):
    if not (root(ocr_dir) / 'expert_library.db').is_file():
        return []
    with connect(ocr_dir) as conn:
        if unit_kind:
            rows = conn.execute('SELECT * FROM qa_units WHERE book_key=? AND block_id=? AND unit_kind=? ORDER BY seq_in_block',
                                (book_key, block_id, unit_kind))
        else:
            rows = conn.execute('SELECT * FROM qa_units WHERE book_key=? AND block_id=? ORDER BY unit_kind, seq_in_block',
                                (book_key, block_id))
        return [_unit_row(r) for r in rows]


def _load_book_reviews(conn, book_key):
    by_uid = {}
    by_blk_lbl = defaultdict(list)
    for r in conn.execute('SELECT * FROM qa_reviews WHERE q_book_key=?', (book_key,)):
        d = dict(r)
        by_uid[d['q_unit_id']] = d
        if d['q_label']:
            by_blk_lbl[(d['q_block_id'], d['q_label'])].append(d)
    return by_uid, by_blk_lbl


def _lookup_review(qu, by_uid, by_blk_lbl):
    rev = by_uid.get(qu['unit_id'])
    if rev is not None:
        return rev
    cands = by_blk_lbl.get((qu['block_id'], qu['label']), [])
    return cands[0] if len(cands) == 1 else None


def match_block_answers(book_key, block_id=None, ocr_dir=None):
    if not (root(ocr_dir) / 'expert_library.db').is_file():
        return 0
    with connect(ocr_dir) as conn:
        all_rows = [dict(r) for r in conn.execute('SELECT * FROM blocks_ocr')]
        own = [r for r in all_rows if r['book_key'] == book_key]
        companions = paired_books(book_key, {r['book_key'] for r in all_rows}, conn)
        prof = qa_profiles.profile_for_book(book_key)
        all_units = [_unit_row(r) for r in conn.execute('SELECT * FROM qa_units ORDER BY book_key, block_id, seq_in_block')]
        units_by_block = {}
        units_by_id = {}
        units_by_book_kind = defaultdict(list)
        for u in all_units:
            units_by_block.setdefault((u['book_key'], u['block_id'], u['unit_kind']), []).append(u)
            units_by_id[u['unit_id']] = u
            units_by_book_kind[(u['book_key'], u['unit_kind'])].append(u)
        rev_by_uid, rev_by_blk_lbl = _load_book_reviews(conn, book_key)

        # Pre-index trailing answer blocks in same book
        trail_re = re.compile(prof['trailing_answer_block_titles']) if (prof and prof.get('trailing_answer_block_titles')) else re.compile(r'参考答案|习题答案|变式题.*答案')
        trailing_blocks = [r for r in own if trail_re.search(r['title'] or '')]
        trailing_ans_index = defaultdict(list)
        trailing_ans_by_lbl = defaultdict(list)
        for tb in trailing_blocks:
            for au in units_by_block.get((book_key, tb['block_id'], 'answer'), []):
                tk = au['meta'].get('topic_key') or ''
                sb = int(au['meta'].get('sub_batch') or 1)
                trailing_ans_index[(tk, sb, au['label'])].append(au)
                trailing_ans_by_lbl[(sb, au['label'])].append(au)

        # Pre-index companion answer books by label for global-numbered books (e.g. 2000题)
        comp_ans_global = defaultdict(list)
        for ck in companions:
            for au in units_by_book_kind.get((ck, 'answer'), []):
                comp_ans_global[(ck, au['label'])].append(au)

        # Collect candidate links across target blocks first so we can detect many-to-one collisions book-wide!
        pending_by_block = {}
        ts = now()

        for q in own:
            if block_id is not None and q['block_id'] != block_id:
                continue
            if _is_answer_book(book_key, q['title']):
                pending_by_block[q['block_id']] = []
                continue

            q_units = units_by_block.get((book_key, q['block_id'], 'question'), [])
            a_inline_units = units_by_block.get((book_key, q['block_id'], 'answer'), [])
            links = []  # dicts with keys matching qa_links columns

            if prof is not None and q_units:
                # Profile-driven per-question dual-routing matcher!
                inline_by_quid = {au['meta'].get('paired_q_uid'): au for au in a_inline_units if au['meta'].get('paired_q_uid')}
                used_inline = set()
                qt_map = {qt['kind']: qt for qt in (prof.get('question_types') or [])}

                # Prepare companion corresponding block once
                comp_block_map = {}
                for ck in companions:
                    ab = corresponding_block(q, [r for r in all_rows if r['book_key'] == ck])
                    if ab:
                        comp_block_map[ck] = (ab, units_by_block.get((ck, ab['block_id'], 'answer'), []))

                for qu in q_units:
                    rev = _lookup_review(qu, rev_by_uid, rev_by_blk_lbl)
                    if rev and rev['status'] == 'manual' and rev.get('override_ans_unit_id'):
                        au = units_by_id.get(rev['override_ans_unit_id'])
                        if au:
                            links.append(dict(
                                lbl=qu['label'], qp=qu['start_page'], qs=qu['plain_text'][:800],
                                abk=au['book_key'], abid=au['block_id'], ap=au['start_page'], ans_s=au['plain_text'][:800],
                                conf=1.0, method='manual_override', quid=qu['unit_id'], auid=au['unit_id'],
                                qregs=qu['regions'], aregs=au['regions'], manual=True,
                            ))
                            continue
                    if rev and rev['status'] == 'rejected':
                        continue

                    routing = qu['meta'].get('answer_routing') or 'none'
                    qt_cfg = qt_map.get(qu['meta'].get('qtype') or '', {})

                    if routing == 'inline':
                        au = inline_by_quid.get(qu['unit_id'])
                        if au is None:
                            for idx, cand in enumerate(a_inline_units):
                                if idx not in used_inline and cand['label'] == qu['label']:
                                    au = cand
                                    used_inline.add(idx)
                                    break
                        if au is not None:
                            links.append(dict(
                                lbl=qu['label'], qp=qu['start_page'], qs=qu['plain_text'][:800],
                                abk=book_key, abid=q['block_id'], ap=au['start_page'], ans_s=au['plain_text'][:800],
                                conf=.97, method='inline_unit_exact', quid=qu['unit_id'], auid=au['unit_id'],
                                qregs=qu['regions'], aregs=au['regions'], manual=False,
                            ))

                    elif routing == 'trailing_block':
                        tk = qu['meta'].get('topic_key') or ''
                        sb = int(qu['meta'].get('sub_batch') or 1)
                        use_tk = bool(qt_cfg.get('use_topic_key'))
                        cands = trailing_ans_index.get((tk, sb, qu['label']), []) if use_tk else trailing_ans_by_lbl.get((sb, qu['label']), [])
                        if len(cands) == 1:
                            au = cands[0]
                            links.append(dict(
                                lbl=qu['label'], qp=qu['start_page'], qs=qu['plain_text'][:800],
                                abk=book_key, abid=au['block_id'], ap=au['start_page'], ans_s=au['plain_text'][:800],
                                conf=.96, method='trailing_unit_exact', quid=qu['unit_id'], auid=au['unit_id'],
                                qregs=qu['regions'], aregs=au['regions'], manual=False,
                            ))
                        elif len(cands) > 1:
                            # Flag ambiguity explicitly instead of picking arbitrarily at 0.96
                            au = cands[0]
                            links.append(dict(
                                lbl=qu['label'], qp=qu['start_page'], qs=qu['plain_text'][:800],
                                abk=book_key, abid=au['block_id'], ap=au['start_page'], ans_s=au['plain_text'][:800],
                                conf=.40, method='trailing_ambiguous', quid=qu['unit_id'], auid=au['unit_id'],
                                qregs=qu['regions'], aregs=au['regions'], manual=False,
                            ))

                    elif routing == 'companion_book':
                        matched_au = None
                        method = 'companion_unit_exact'
                        conf = .97
                        for ck in companions:
                            # First try corresponding block
                            pair_info = comp_block_map.get(ck)
                            if pair_info:
                                _, a_units = pair_info
                                hits = [au for au in a_units if au['label'] == qu['label']]
                                if len(hits) == 1:
                                    matched_au = hits[0]
                                    break
                            # Second try book-wide unique label (essential for global numbering like 2000题 【1】..【2000】)
                            g_hits = comp_ans_global.get((ck, qu['label']), [])
                            if len(g_hits) == 1:
                                matched_au = g_hits[0]
                                conf = .95
                                break
                        if matched_au is not None:
                            links.append(dict(
                                lbl=qu['label'], qp=qu['start_page'], qs=qu['plain_text'][:800],
                                abk=matched_au['book_key'], abid=matched_au['block_id'], ap=matched_au['start_page'],
                                ans_s=matched_au['plain_text'][:800], conf=conf, method=method,
                                quid=qu['unit_id'], auid=matched_au['unit_id'],
                                qregs=qu['regions'], aregs=matched_au['regions'], manual=False,
                            ))

            else:
                # Generic fallback for non-profiled / synthetic books
                questions = extract_entries(q['md_text'])

                def align_units(ans_block, ans_units, method):
                    if not q_units or not ans_units:
                        return False
                    if method == 'trailing_unit_exact':
                        code = chapter(q['title'])
                        if code:
                            sec_units = [u for u in ans_units if u['label'].startswith(code)
                                         or code in (u['meta'].get('section') or '')
                                         or code in u['plain_text'][:80]]
                            if sec_units:
                                ans_units = sec_units
                            elif any(u['meta'].get('section') or chapter(u['plain_text'][:60]) for u in ans_units):
                                return False
                    used = set()
                    matched_any = False
                    for i, qu in enumerate(q_units):
                        hit = next((j for j, au in enumerate(ans_units) if j not in used and au['label'] == qu['label']), None)
                        exact = hit is not None
                        if hit is None and len(ans_units) == len(q_units) and i not in used:
                            hit = i
                        if hit is not None:
                            used.add(hit)
                            au = ans_units[hit]
                            links.append(dict(
                                lbl=qu['label'], qp=qu['start_page'], qs=qu['plain_text'][:800],
                                abk=ans_block['book_key'], abid=ans_block['block_id'], ap=au['start_page'],
                                ans_s=au['plain_text'][:800], conf=.96 if exact else .84, method=method,
                                quid=qu['unit_id'], auid=au['unit_id'], qregs=qu['regions'], aregs=au['regions'], manual=False,
                            ))
                            matched_any = True
                    return matched_any

                def align(ans, method):
                    entries = extract_entries(ans['md_text'])
                    section_matched = True
                    if method == 'trailing_answer_block':
                        code = chapter(q['title'])
                        if code:
                            selected, active_sec = [], False
                            for page, text in page_texts(ans['md_text']):
                                for line in text.splitlines():
                                    found = chapter(line)
                                    if found:
                                        active_sec = found == code
                                    if active_sec:
                                        selected.append(f'<!-- page: {page} -->\n{line}')
                            section_matched = bool(selected)
                            entries = extract_entries('\n'.join(selected)) if selected else []
                    used = set()
                    for i, entry in enumerate(questions):
                        hit = next((j for j, a in enumerate(entries) if j not in used and a['label'] == entry['label']), None)
                        exact = hit is not None
                        if hit is None and len(entries) == len(questions) and i not in used:
                            hit = i
                        if hit is not None:
                            used.add(hit)
                            a = entries[hit]
                            links.append(dict(
                                lbl=entry['label'], qp=entry['page'], qs=entry['snippet'],
                                abk=ans['book_key'], abid=ans['block_id'], ap=a['page'], ans_s=a['snippet'],
                                conf=.94 if exact else .8, method=method, quid=None, auid=None, qregs=None, aregs=None, manual=False,
                            ))
                    if not links and section_matched and ans['ocr_done_pages'] and q['ocr_done_pages']:
                        ap = page_texts(ans['md_text'])[0][0]
                        qp = page_texts(q['md_text'])[0][0]
                        links.append(dict(
                            lbl='章节', qp=qp, qs=q['plain_text'][:300], abk=ans['book_key'], abid=ans['block_id'],
                            ap=ap, ans_s=ans['plain_text'][:300], conf=.72, method=method,
                            quid=None, auid=None, qregs=None, aregs=None, manual=False,
                        ))

                for key in companions:
                    ans = corresponding_block(q, [r for r in all_rows if r['book_key'] == key])
                    if ans:
                        a_units = units_by_block.get((key, ans['block_id'], 'answer'), [])
                        if not align_units(ans, a_units, 'companion_unit_exact'):
                            align(ans, 'companion_book_number')
                    if links:
                        break
                if not links and q_units and a_inline_units:
                    used = set()
                    for qu in q_units:
                        hit = next((j for j, au in enumerate(a_inline_units) if j not in used and au['label'] == qu['label']), None)
                        if hit is not None:
                            used.add(hit)
                            au = a_inline_units[hit]
                            links.append(dict(
                                lbl=qu['label'], qp=qu['start_page'], qs=qu['plain_text'][:800],
                                abk=book_key, abid=q['block_id'], ap=au['start_page'], ans_s=au['plain_text'][:800],
                                conf=.97, method='inline_unit_exact', quid=qu['unit_id'], auid=au['unit_id'],
                                qregs=qu['regions'], aregs=au['regions'], manual=False,
                            ))
                if not links:
                    for ans in trailing_blocks:
                        a_units = units_by_block.get((book_key, ans['block_id'], 'answer'), [])
                        if not align_units(ans, a_units, 'trailing_unit_exact'):
                            align(ans, 'trailing_answer_block')
                if not links:
                    pages = dict(page_texts(q['md_text']))
                    for entry in questions:
                        ap = entry['page'] if SOLUTION.search(entry['snippet']) else entry['page'] + 1
                        if ap in pages and SOLUTION.search(entry['snippet'] if ap == entry['page'] else pages[ap].split('例')[0]):
                            links.append(dict(
                                lbl=entry['label'], qp=entry['page'], qs=entry['snippet'],
                                abk=q['book_key'], abid=q['block_id'], ap=ap, ans_s=pages[ap][:800],
                                conf=.95, method='inline_solution', quid=None, auid=None, qregs=None, aregs=None, manual=False,
                            ))

            pending_by_block[q['block_id']] = links

        # Book-wide many-to-one answer collision guard (never allow silent 0.96 duplicates!)
        ans_usage = Counter()
        for blks_links in pending_by_block.values():
            for lnk in blks_links:
                if lnk['auid'] and not lnk['manual']:
                    ans_usage[lnk['auid']] += 1
        collided_ans = {aid for aid, cnt in ans_usage.items() if cnt > 1}

        total = 0
        for bid, blks_links in pending_by_block.items():
            conn.execute('DELETE FROM qa_links WHERE q_book_key=? AND q_block_id=?', (book_key, bid))
            for lnk in blks_links:
                conf = lnk['conf']
                method = lnk['method']
                if lnk['auid'] in collided_ans and not lnk['manual']:
                    conf = min(conf, 0.35)
                    if not method.endswith('_collision'):
                        method = f'{method}_collision'
                conn.execute('''INSERT INTO qa_links(q_book_key,q_block_id,q_label,q_page,q_snippet,ans_book_key,
                    ans_block_id,ans_page,ans_snippet,match_confidence,match_method,updated_at,q_unit_id,ans_unit_id,q_regions_json,ans_regions_json)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                    (book_key, bid, lnk['lbl'], lnk['qp'], lnk['qs'], lnk['abk'], lnk['abid'], lnk['ap'], lnk['ans_s'],
                     conf, method, ts, lnk['quid'], lnk['auid'],
                     json.dumps(lnk['qregs'], ensure_ascii=False) if lnk['qregs'] is not None else None,
                     json.dumps(lnk['aregs'], ensure_ascii=False) if lnk['aregs'] is not None else None))
            total += len(blks_links)
    return total


def _derive_review_item(qu, lnk, rev, block_title='', ans_block_title=''):
    meta = qu.get('meta') or {}
    anomalies = list(meta.get('anomalies') or [])
    conf = lnk['match_confidence'] if lnk else 0.0
    method = lnk['match_method'] if lnk else ''
    if method.endswith('_collision') or method == 'trailing_ambiguous':
        if 'answer_collision' not in anomalies:
            anomalies.append('answer_collision')
    routing = meta.get('answer_routing') or ''
    if not lnk and routing in ('inline', 'trailing_block', 'companion_book'):
        if 'unmatched_expected' not in anomalies:
            anomalies.append('unmatched_expected')

    if rev:
        rstatus = rev['status']
        rnote = rev.get('note') or ''
    elif not lnk:
        rstatus = 'unmatched'
        rnote = ''
    elif conf < 0.75 or any(a in ('answer_collision', 'short_question', 'long_question') for a in anomalies):
        rstatus = 'suspect'
        rnote = ''
    else:
        rstatus = 'auto_ok'
        rnote = ''

    matched = None
    if lnk:
        a_regs = json.loads(lnk['ans_regions_json']) if isinstance(lnk.get('ans_regions_json'), str) else (lnk.get('ans_regions') or [])
        matched = dict(
            ans_unit_id=lnk.get('ans_unit_id'),
            ans_book_key=lnk['ans_book_key'],
            ans_book_title=_title(lnk['ans_book_key']),
            ans_block_id=lnk['ans_block_id'],
            ans_block_title=ans_block_title,
            ans_page=lnk['ans_page'],
            ans_end_page=a_regs[-1]['rel_page'] if a_regs else lnk['ans_page'],
            ans_regions=a_regs,
            ans_snippet=lnk['ans_snippet'] or '',
            match_confidence=conf,
            match_method=method,
        )

    return dict(
        unit_id=qu['unit_id'],
        book_key=qu['book_key'],
        block_id=qu['block_id'],
        block_title=block_title,
        label=qu['label'],
        seq_in_block=qu['seq_in_block'],
        start_page=qu['start_page'],
        end_page=qu['end_page'],
        pdf_page=qu['regions'][0]['pdf_page'] if qu['regions'] else qu['start_page'],
        regions=qu['regions'],
        plain_text=qu['plain_text'],
        meta=meta,
        anomalies=anomalies,
        review_status=rstatus,
        review_note=rnote,
        matched_answer=matched,
    )


def qa_review_overview(ocr_dir=None):
    if not (root(ocr_dir) / 'expert_library.db').is_file():
        return dict(books=[], totals=dict(books=0, questions=0, matched=0, unmatched=0, suspect=0, confirmed=0, rejected=0, manual=0))
    with connect(ocr_dir) as conn:
        blocks_meta = {(r['book_key'], r['block_id']): r['title'] for r in conn.execute('SELECT book_key, block_id, title FROM blocks_ocr')}
        links_by_qu = {}
        for r in conn.execute('SELECT * FROM qa_links WHERE q_unit_id IS NOT NULL'):
            if r['q_unit_id'] not in links_by_qu:
                links_by_qu[r['q_unit_id']] = dict(r)
        revs_by_book = defaultdict(lambda: ({}, defaultdict(list)))
        for r in conn.execute('SELECT * FROM qa_reviews'):
            d = dict(r)
            by_u, by_bl = revs_by_book[d['q_book_key']]
            by_u[d['q_unit_id']] = d
            if d['q_label']:
                by_bl[(d['q_block_id'], d['q_label'])].append(d)

        stats = defaultdict(lambda: dict(questions=0, answers=0, matched=0, auto_ok=0, suspect=0, unmatched=0, confirmed=0, rejected=0, manual=0))
        for r in conn.execute('SELECT book_key, unit_kind, COUNT(*) c FROM qa_units GROUP BY book_key, unit_kind'):
            if r['unit_kind'] == 'answer':
                stats[r['book_key']]['answers'] = r['c']
        for r in conn.execute("SELECT * FROM qa_units WHERE unit_kind='question'"):
            qu = _unit_row(r)
            bk = qu['book_key']
            by_u, by_bl = revs_by_book[bk]
            rev = _lookup_review(qu, by_u, by_bl)
            lnk = links_by_qu.get(qu['unit_id'])
            item = _derive_review_item(qu, lnk, rev, blocks_meta.get((bk, qu['block_id']), ''))
            st = stats[bk]
            st['questions'] += 1
            if item['matched_answer']:
                st['matched'] += 1
            st[item['review_status']] = st.get(item['review_status'], 0) + 1

        all_bks = sorted({r[0] for r in conn.execute('SELECT DISTINCT book_key FROM blocks_ocr')})
        books = []
        totals = dict(books=len(all_bks), questions=0, answers=0, matched=0, auto_ok=0, suspect=0, unmatched=0, confirmed=0, rejected=0, manual=0)
        for bk in all_bks:
            s = stats[bk]
            prof = qa_profiles.profile_for_book(bk)
            books.append(dict(
                book_key=bk,
                book_title=_title(bk),
                family=prof['family'] if prof else 'generic',
                is_answer_book=bool(prof and prof.get('is_answer_book')),
                **s,
            ))
            for k in ('questions', 'answers', 'matched', 'auto_ok', 'suspect', 'unmatched', 'confirmed', 'rejected', 'manual'):
                totals[k] += s[k]
        return dict(books=books, totals=totals)


def qa_review_book(book_key, *, status='all', block_id=None, q='', limit=200, offset=0, ocr_dir=None):
    if not (root(ocr_dir) / 'expert_library.db').is_file():
        return dict(book_key=book_key, book_title=_title(book_key), summary={}, blocks=[], items=[], total=0)
    with connect(ocr_dir) as conn:
        brows = [dict(r) for r in conn.execute(
            'SELECT block_id, title, pdf_start, pdf_end, page_count FROM blocks_ocr WHERE book_key=? ORDER BY pdf_start, block_id',
            (book_key,),
        )]
        blocks_map = {r['block_id']: r['title'] for r in brows}
        all_block_titles = {(r['book_key'], r['block_id']): r['title'] for r in conn.execute('SELECT book_key, block_id, title FROM blocks_ocr')}
        links_by_qu = {}
        for r in conn.execute('SELECT * FROM qa_links WHERE q_book_key=? AND q_unit_id IS NOT NULL', (book_key,)):
            if r['q_unit_id'] not in links_by_qu:
                links_by_qu[r['q_unit_id']] = dict(r)
        by_u, by_bl = _load_book_reviews(conn, book_key)

        qrows = conn.execute(
            "SELECT * FROM qa_units WHERE book_key=? AND unit_kind='question' ORDER BY block_id, seq_in_block",
            (book_key,),
        ).fetchall()
        ans_count = conn.execute("SELECT COUNT(*) FROM qa_units WHERE book_key=? AND unit_kind='answer'", (book_key,)).fetchone()[0]

        summary = dict(questions=0, answers=ans_count, matched=0, auto_ok=0, suspect=0, unmatched=0, confirmed=0, rejected=0, manual=0)
        all_items = []
        block_q_counts = Counter()
        for r in qrows:
            qu = _unit_row(r)
            lnk = links_by_qu.get(qu['unit_id'])
            rev = _lookup_review(qu, by_u, by_bl)
            ans_bt = all_block_titles.get((lnk['ans_book_key'], lnk['ans_block_id']), '') if lnk else ''
            item = _derive_review_item(qu, lnk, rev, blocks_map.get(qu['block_id'], ''), ans_bt)
            summary['questions'] += 1
            if item['matched_answer']:
                summary['matched'] += 1
            summary[item['review_status']] = summary.get(item['review_status'], 0) + 1
            block_q_counts[qu['block_id']] += 1
            all_items.append(item)

        ql = (q or '').strip().lower()
        filtered = []
        for it in all_items:
            if block_id and it['block_id'] != block_id:
                continue
            if status == 'matched':
                if not it['matched_answer']:
                    continue
            elif status == 'pending':
                if it['review_status'] not in ('suspect', 'unmatched'):
                    continue
            elif status and status != 'all':
                if it['review_status'] != status:
                    continue
            if ql:
                hay = f"{it['label']} {it['block_title']} {it['plain_text']} {it['review_note']} {(it['matched_answer'] or {}).get('ans_snippet', '')}".lower()
                if ql not in hay:
                    continue
            filtered.append(it)

        off = max(0, int(offset))
        lim = max(1, min(int(limit), 500))
        blocks_out = [dict(block_id=r['block_id'], title=r['title'], page_count=r['page_count'], q_count=block_q_counts.get(r['block_id'], 0)) for r in brows if block_q_counts.get(r['block_id'], 0) > 0]
        prof = qa_profiles.profile_for_book(book_key)
        return dict(
            book_key=book_key,
            book_title=_title(book_key),
            family=prof['family'] if prof else 'generic',
            summary=summary,
            blocks=blocks_out,
            total=len(filtered),
            offset=off,
            limit=lim,
            items=filtered[off:off + lim],
        )


def qa_review_candidates(q_unit_id, *, book_key=None, block_id=None, q='', limit=60, ocr_dir=None):
    if not (root(ocr_dir) / 'expert_library.db').is_file():
        return dict(q_unit_id=q_unit_id, candidates=[])
    with connect(ocr_dir) as conn:
        qrow = conn.execute('SELECT * FROM qa_units WHERE unit_id=?', (q_unit_id,)).fetchone()
        if qrow is None:
            raise FileNotFoundError('未找到该题目单元')
        qu = _unit_row(qrow)
        available = {r[0] for r in conn.execute('SELECT DISTINCT book_key FROM blocks_ocr')}
        comps = paired_books(qu['book_key'], available, conn)
        target_books = [book_key] if book_key else list(dict.fromkeys(comps + [qu['book_key']]))
        block_titles = {(r['book_key'], r['block_id']): r['title'] for r in conn.execute('SELECT book_key, block_id, title FROM blocks_ocr')}

        ph = ','.join('?' for _ in target_books)
        sql = f"SELECT * FROM qa_units WHERE unit_kind='answer' AND book_key IN ({ph})"
        params = list(target_books)
        if block_id:
            sql += ' AND block_id=?'
            params.append(block_id)
        rows = [_unit_row(r) for r in conn.execute(sql, params)]
        ql = (q or '').strip().lower()
        qlbl = qu['label']
        scored = []
        for au in rows:
            if ql and ql not in f"{au['label']} {au['plain_text']}".lower():
                continue
            score = 0
            if au['label'] == qlbl:
                score += 100
            elif qlbl and (qlbl in au['label'] or au['label'] in qlbl):
                score += 40
            if au['book_key'] == qu['book_key'] and au['block_id'] == qu['block_id']:
                score += 25
            if au['meta'].get('topic_key') and au['meta'].get('topic_key') == qu['meta'].get('topic_key'):
                score += 30
            scored.append((score, au['book_key'], au['block_id'], au['seq_in_block'], au))
        scored.sort(key=lambda x: (-x[0], x[1], x[2], x[3]))
        lim = max(1, min(int(limit), 200))
        cands = [
            dict(
                unit_id=au['unit_id'],
                book_key=au['book_key'],
                book_title=_title(au['book_key']),
                block_id=au['block_id'],
                block_title=block_titles.get((au['book_key'], au['block_id']), ''),
                label=au['label'],
                start_page=au['start_page'],
                end_page=au['end_page'],
                pdf_page=au['regions'][0]['pdf_page'] if au['regions'] else au['start_page'],
                plain_text=au['plain_text'][:500],
                score=sc,
            )
            for sc, _, _, _, au in scored[:lim]
        ]
        return dict(q_unit_id=q_unit_id, target_books=target_books, candidates=cands)


def save_qa_review(q_unit_id, *, status, override_ans_unit_id=None, note='', ocr_dir=None):
    valid = {'confirmed', 'rejected', 'manual', 'reset'}
    if status not in valid:
        raise ValueError(f'审核状态非法：{status}')
    if not isinstance(note, str):
        raise ValueError('备注须为字符串')
    with connect(ocr_dir) as conn:
        qrow = conn.execute('SELECT * FROM qa_units WHERE unit_id=?', (q_unit_id,)).fetchone()
        if qrow is None:
            raise FileNotFoundError('未找到该题目单元')
        qu = _unit_row(qrow)
        bk, bid = qu['book_key'], qu['block_id']
        ts = now()
        if status == 'reset':
            conn.execute('DELETE FROM qa_reviews WHERE q_book_key=? AND q_block_id=? AND q_unit_id=?', (bk, bid, q_unit_id))
        elif status == 'manual':
            if not override_ans_unit_id:
                raise ValueError('人工改绑必须指定答案单元 unit_id')
            arow = conn.execute("SELECT * FROM qa_units WHERE unit_id=? AND unit_kind='answer'", (override_ans_unit_id,)).fetchone()
            if arow is None:
                raise FileNotFoundError('未找到目标答案单元')
            au = _unit_row(arow)
            conn.execute('''INSERT OR REPLACE INTO qa_reviews
                (q_book_key, q_block_id, q_unit_id, q_label, status, override_ans_unit_id, override_ans_book_key, override_ans_block_id, note, updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?)''',
                (bk, bid, q_unit_id, qu['label'], 'manual', au['unit_id'], au['book_key'], au['block_id'], note.strip(), ts))
            conn.execute('DELETE FROM qa_links WHERE q_book_key=? AND q_block_id=? AND q_unit_id=?', (bk, bid, q_unit_id))
            conn.execute('''INSERT INTO qa_links(q_book_key,q_block_id,q_label,q_page,q_snippet,ans_book_key,
                ans_block_id,ans_page,ans_snippet,match_confidence,match_method,updated_at,q_unit_id,ans_unit_id,q_regions_json,ans_regions_json)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (bk, bid, qu['label'], qu['start_page'], qu['plain_text'][:800],
                 au['book_key'], au['block_id'], au['start_page'], au['plain_text'][:800],
                 1.0, 'manual_override', ts, qu['unit_id'], au['unit_id'],
                 json.dumps(qu['regions'], ensure_ascii=False), json.dumps(au['regions'], ensure_ascii=False)))
        elif status == 'rejected':
            conn.execute('''INSERT OR REPLACE INTO qa_reviews
                (q_book_key, q_block_id, q_unit_id, q_label, status, override_ans_unit_id, override_ans_book_key, override_ans_block_id, note, updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?)''',
                (bk, bid, q_unit_id, qu['label'], 'rejected', None, None, None, note.strip(), ts))
            conn.execute('DELETE FROM qa_links WHERE q_book_key=? AND q_block_id=? AND q_unit_id=?', (bk, bid, q_unit_id))
        else:  # confirmed
            existing = conn.execute('SELECT override_ans_unit_id, override_ans_book_key, override_ans_block_id FROM qa_reviews WHERE q_book_key=? AND q_block_id=? AND q_unit_id=?', (bk, bid, q_unit_id)).fetchone()
            conn.execute('''INSERT OR REPLACE INTO qa_reviews
                (q_book_key, q_block_id, q_unit_id, q_label, status, override_ans_unit_id, override_ans_book_key, override_ans_block_id, note, updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?)''',
                (bk, bid, q_unit_id, qu['label'], 'confirmed',
                 existing['override_ans_unit_id'] if existing else None,
                 existing['override_ans_book_key'] if existing else None,
                 existing['override_ans_block_id'] if existing else None,
                 note.strip(), ts))
    if status == 'reset':
        match_block_answers(bk, block_id=bid, ocr_dir=ocr_dir)
    # Return refreshed single item & book summary
    refreshed = qa_review_book(bk, block_id=bid, limit=500, ocr_dir=ocr_dir)
    item = next((x for x in refreshed['items'] if x['unit_id'] == q_unit_id), None)
    return dict(ok=True, item=item, summary=refreshed['summary'])


def rematch_book(book_key, ocr_dir=None):
    """Re-ingest a book (and its companion answer book if present) using latest boundary masks and re-match QA."""
    with connect(ocr_dir) as conn:
        available = {r[0] for r in conn.execute('SELECT DISTINCT book_key FROM blocks_ocr')} | {book_key}
        comps = paired_books(book_key, available, conn)
    ingest_book_blocks(book_key, ocr_dir=ocr_dir)
    for ck in comps:
        try:
            ingest_book_blocks(ck, ocr_dir=ocr_dir)
        except Exception:
            pass
    links_count = match_block_answers(book_key, ocr_dir=ocr_dir)
    data = qa_review_book(book_key, limit=1, ocr_dir=ocr_dir)
    return dict(ok=True, book_key=book_key, links_count=links_count, summary=data['summary'])


def _alive(pid):
    try:
        pid = int(pid)
        if pid <= 0:
            return False
        if os.name == 'nt':
            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            kernel.OpenProcess.restype = ctypes.c_void_p
            kernel.CloseHandle.argtypes = [ctypes.c_void_p]
            handle = kernel.OpenProcess(0x1000, False, pid)
            if not handle:
                return False
            try:
                code = ctypes.c_ulong()
                kernel.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
                return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259
            finally:
                kernel.CloseHandle(handle)
        os.kill(pid, 0)
        return True
    except (OSError, ValueError, TypeError, OverflowError):
        return False


def get_ocr_status(ocr_dir=None):
    result = dict(ok=True, model='PaddleOCR-VL-1.8', ocr_root=str(root(ocr_dir)), total_pages=0, done_pages=0,
        error_pages=0, priority_total=0, priority_done=0, running=False, pid=None, current_book='',
        current_page=0, avg_sec_per_page=0, updated_at=None)
    try:
        data = json.loads((root(ocr_dir) / 'status.json').read_text(encoding='utf-8'))
        if isinstance(data, dict):
            result.update(data)
    except (OSError, ValueError):
        pass
    if result['running'] and not _alive(result.get('pid')):
        result['running'] = False
    return result


def upsert_expert_card(card, ocr_dir=None):
    fields = ['book_key', 'block_id', 'topic', 'role', 'difficulty', 'reading_order_rank', 'core_concepts_json', 'methods_json', 'summary', 'pitfall_notes', 'typical_problems_json', 'updated_at']
    data = dict(card)
    for key in ('core_concepts', 'methods', 'typical_problems'):
        data[key + '_json'] = json.dumps(data.get(key, []), ensure_ascii=False)
    data['updated_at'] = now()
    with connect(ocr_dir) as conn:
        conn.execute('INSERT OR REPLACE INTO expert_cards VALUES(' + ','.join('?' for _ in fields) + ')', [data.get(f) for f in fields])


def _card(row):
    result = dict(row)
    result['book_title'] = _title(result['book_key'])
    for key in ('core_concepts', 'methods', 'typical_problems'):
        result[key] = json.loads(result.pop(key + '_json') or '[]')
    return result


def list_expert_cards(topic=None, ocr_dir=None):
    if not (root(ocr_dir) / 'expert_library.db').is_file():
        return dict(topic=topic or '', cards=[])
    with connect(ocr_dir) as conn:
        rows = conn.execute('''SELECT c.*, COALESCE(b.title,'') title, COALESCE(b.ocr_done_pages,0) ocr_done_pages,
          COALESCE(b.page_count,0) page_count, (SELECT COUNT(*) FROM qa_links q WHERE q.q_book_key=c.book_key AND q.q_block_id=c.block_id) qa_count
          FROM expert_cards c LEFT JOIN blocks_ocr b USING(book_key,block_id)
          WHERE (? IS NULL OR c.topic=?) ORDER BY c.reading_order_rank,c.book_key,c.block_id''', (topic, topic))
        return dict(topic=topic or '', cards=[_card(r) for r in rows])


def get_block_expert(book_key, block_id, ocr_dir=None):
    result = dict(book_key=book_key, block_id=block_id, title='', card=None, ocr=None, qa_links=[], units=[], answer_units=[], atoms=[])
    if not (root(ocr_dir) / 'expert_library.db').is_file():
        return result
    with connect(ocr_dir) as conn:
        b = conn.execute('SELECT * FROM blocks_ocr WHERE book_key=? AND block_id=?', (book_key, block_id)).fetchone()
        if b:
            result['title'] = b['title']
            result['ocr'] = dict(md_text=b['md_text'], done_pages=b['ocr_done_pages'], page_count=b['page_count'], char_count=b['char_count'], updated_at=b['updated_at'])
        arow_atoms = conn.execute('SELECT atoms_json FROM block_atoms WHERE book_key=? AND block_id=?', (book_key, block_id)).fetchone()
        if arow_atoms and arow_atoms['atoms_json']:
            try:
                result['atoms'] = json.loads(arow_atoms['atoms_json']) or []
            except Exception:
                result['atoms'] = []
        row = conn.execute('''SELECT c.*, COALESCE(b.title,'') title, COALESCE(b.ocr_done_pages,0) ocr_done_pages,
          COALESCE(b.page_count,0) page_count,
          (SELECT COUNT(*) FROM qa_links q WHERE q.q_book_key=c.book_key AND q.q_block_id=c.block_id) qa_count
          FROM expert_cards c LEFT JOIN blocks_ocr b USING(book_key,block_id)
          WHERE c.book_key=? AND c.block_id=?''', (book_key, block_id)).fetchone()
        result['card'] = _card(row) if row else None
        if row and not result['title']:
            result['title'] = row['title']
        by_qu = {}
        for row in conn.execute('SELECT q_label,q_page,q_snippet,ans_book_key,ans_block_id,ans_page,ans_snippet,match_confidence,match_method,q_unit_id,ans_unit_id,q_regions_json,ans_regions_json FROM qa_links WHERE q_book_key=? AND q_block_id=? ORDER BY q_page,id', (book_key, block_id)):
            d = dict(row)
            q_regs = json.loads(d.pop('q_regions_json') or 'null')
            a_regs = json.loads(d.pop('ans_regions_json') or 'null')
            d['ans_book_title'] = _title(d['ans_book_key'])
            d['q_regions'] = q_regs
            d['ans_regions'] = a_regs
            d['ans_end_page'] = a_regs[-1]['rel_page'] if a_regs else d['ans_page']
            result['qa_links'].append(d)
            if d.get('q_unit_id') and d['q_unit_id'] not in by_qu:
                by_qu[d['q_unit_id']] = d
        urows = conn.execute('SELECT * FROM qa_units WHERE book_key=? AND block_id=? AND unit_kind=? ORDER BY seq_in_block', (book_key, block_id, 'question')).fetchall()
        for ur in urows:
            u = _unit_row(ur)
            lnk = by_qu.get(u['unit_id'])
            matched = None
            if lnk:
                matched = dict(
                    ans_unit_id=lnk.get('ans_unit_id'),
                    ans_book_key=lnk['ans_book_key'],
                    ans_book_title=lnk['ans_book_title'],
                    ans_block_id=lnk['ans_block_id'],
                    ans_page=lnk['ans_page'],
                    ans_end_page=lnk['ans_end_page'],
                    ans_regions=lnk.get('ans_regions') or [],
                    ans_snippet=lnk['ans_snippet'],
                    match_confidence=lnk['match_confidence'],
                    match_method=lnk['match_method'],
                )
            u['matched_answer'] = matched
            result['units'].append(u)
        paired_by_ans = defaultdict(list)
        for p_row in conn.execute('SELECT q_unit_id, q_label, q_book_key, q_block_id, ans_unit_id FROM qa_links WHERE ans_book_key=? AND ans_block_id=? AND ans_unit_id IS NOT NULL', (book_key, block_id)):
            paired_by_ans[p_row['ans_unit_id']].append(dict(
                q_unit_id=p_row['q_unit_id'],
                q_label=p_row['q_label'],
                q_book_key=p_row['q_book_key'],
                q_block_id=p_row['q_block_id'],
            ))
        arows = conn.execute('SELECT * FROM qa_units WHERE book_key=? AND block_id=? AND unit_kind=? ORDER BY seq_in_block', (book_key, block_id, 'answer')).fetchall()
        for ar in arows:
            au = _unit_row(ar)
            au['paired_questions'] = paired_by_ans.get(au['unit_id'], [])
            result['answer_units'].append(au)
    return result


def save_qa_unit_regions(book_key, block_id, regions, *, unit_id=None, unit_kind='question', label='', ocr_dir=None):
    from . import library
    key, blk, _ = library._block(book_key, block_id)
    bid = blk['block_id']
    if unit_kind not in ('question', 'answer'):
        raise ValueError('unit_kind 必须为 question 或 answer')
    if not isinstance(regions, list) or not (1 <= len(regions) <= 24):
        raise ValueError('请至少保留 1 个有效框选区域')
    clean_regs = []
    for r in regions:
        rel_p = int(r['rel_page'])
        if not (1 <= rel_p <= blk['page_count']):
            raise ValueError(f'区域页码 {rel_p} 超出当前章节范围')
        bbox = _validate_bbox_norm(r['bbox_norm'])
        clean_regs.append(dict(
            rel_page=rel_p,
            pdf_page=blk['pdf_start'] + rel_p - 1,
            col=int(r.get('col') or 0),
            bbox_norm=bbox,
        ))
    clean_regs.sort(key=lambda x: (x['rel_page'], x['col'], x['bbox_norm'][1], x['bbox_norm'][0]))
    start_p = clean_regs[0]['rel_page']
    end_p = clean_regs[-1]['rel_page']
    ts = now()

    with connect(ocr_dir) as conn:
        # Gather OCR text from overlapping block_atoms if available
        atoms_row = conn.execute('SELECT atoms_json FROM block_atoms WHERE book_key=? AND block_id=?', (key, bid)).fetchone()
        atoms_list = json.loads(atoms_row['atoms_json']) if (atoms_row and atoms_row['atoms_json']) else []
        matched_texts = []
        for reg in clean_regs:
            rx0, ry0, rx1, ry1 = reg['bbox_norm']
            for a in atoms_list:
                if int(a.get('rel_page') or 0) != reg['rel_page'] or not a.get('bbox_norm'):
                    continue
                ax0, ay0, ax1, ay1 = a['bbox_norm']
                acx, acy = (ax0 + ax1) / 2.0, (ay0 + ay1) / 2.0
                if rx0 - 0.015 <= acx <= rx1 + 0.015 and ry0 - 0.015 <= acy <= ry1 + 0.015 and (a.get('text') or '').strip():
                    matched_texts.append(str(a['text']).strip())
        extracted_text = '\n'.join(matched_texts).strip()

        existing = conn.execute('SELECT * FROM qa_units WHERE unit_id=?', (unit_id,)).fetchone() if unit_id else None
        if existing:
            if existing['book_key'] != key or existing['block_id'] != bid:
                raise ValueError('题块所属章节不匹配')
            uid = existing['unit_id']
            final_label = (label or '').strip() or existing['label']
            final_md = extracted_text or existing['md_text']
            final_plain = re.sub(r'\s+', ' ', extracted_text).strip() or existing['plain_text']
            conn.execute(
                'UPDATE qa_units SET label=?, start_page=?, end_page=?, regions_json=?, md_text=?, plain_text=?, updated_at=? WHERE unit_id=?',
                (final_label, start_p, end_p, json.dumps(clean_regs, ensure_ascii=False), final_md, final_plain, ts, uid),
            )
            regs_json = json.dumps(clean_regs, ensure_ascii=False)
            if existing['unit_kind'] == 'question':
                conn.execute('UPDATE qa_links SET q_label=?, q_page=?, q_regions_json=?, updated_at=? WHERE q_unit_id=?',
                             (final_label, start_p, regs_json, ts, uid))
            else:
                conn.execute('UPDATE qa_links SET ans_page=?, ans_regions_json=?, updated_at=? WHERE ans_unit_id=?',
                             (start_p, regs_json, ts, uid))
        else:
            max_seq = conn.execute(
                'SELECT COALESCE(MAX(seq_in_block), 0) FROM qa_units WHERE book_key=? AND block_id=? AND unit_kind=?',
                (key, bid, unit_kind),
            ).fetchone()[0]
            seq = int(max_seq) + 1
            digest = hashlib.sha1(f'{key}::{bid}::{unit_kind}::{ts}::{seq}'.encode('utf-8')).hexdigest()[:10]
            uid = f'u_{digest}_m{unit_kind[0]}_{seq:03d}'
            final_label = (label or '').strip() or (f'自选{seq}' if unit_kind == 'question' else f'答案{seq}')
            final_md = extracted_text
            final_plain = re.sub(r'\s+', ' ', extracted_text).strip()
            conn.execute(
                'INSERT INTO qa_units VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (uid, key, bid, unit_kind, final_label, seq, start_p, end_p,
                 json.dumps(clean_regs, ensure_ascii=False), final_md, final_plain,
                 json.dumps({'manual': True}, ensure_ascii=False), ts),
            )
        saved_row = conn.execute('SELECT * FROM qa_units WHERE unit_id=?', (uid,)).fetchone()
    library.invalidate_unit_cache(uid)
    return dict(ok=True, unit=_unit_row(saved_row))


def bind_qa_unit_answer(q_unit_id, *, ans_unit_id=None, ans_book_key=None, ans_block_id=None, ans_regions=None, note='', ocr_dir=None):
    qu = get_unit(q_unit_id, ocr_dir=ocr_dir)
    if not qu or qu.get('unit_kind') != 'question':
        raise FileNotFoundError(f'未找到题目单元：{q_unit_id}')
    target_ans_id = ans_unit_id
    if ans_regions:
        if not ans_book_key or not ans_block_id:
            raise ValueError('框选答案时需提供目标书名与章节块')
        created_or_updated = save_qa_unit_regions(
            ans_book_key,
            ans_block_id,
            ans_regions,
            unit_id=ans_unit_id or None,
            unit_kind='answer',
            label=f"{qu['label']}",
            ocr_dir=ocr_dir,
        )
        target_ans_id = created_or_updated['unit']['unit_id']
    if not target_ans_id:
        raise ValueError('请点选页面上已有的答案框，或直接拖拽框选答案区域')
    res = save_qa_review(q_unit_id, status='manual', override_ans_unit_id=target_ans_id, note=note, ocr_dir=ocr_dir)
    return dict(ok=True, ans_unit_id=target_ans_id, item=res.get('item'))


def search_expert(q, topic=None, limit=30, ocr_dir=None):
    result = dict(query=q, hits=[])
    terms = q.split()
    if not terms or not (root(ocr_dir) / 'expert_library.db').is_file():
        return result
    with connect(ocr_dir) as conn:
        params = []
        condition = []
        for term in terms:
            condition.append("(b.title LIKE ? ESCAPE '\\' OR b.plain_text LIKE ? ESCAPE '\\')")
            escaped = term.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
            params.extend(['%' + escaped + '%'] * 2)
        fts = ' AND '.join('"' + t.replace('"', '""') + '"' for t in terms)
        where = '((' + ' AND '.join(condition) + ') OR EXISTS (SELECT 1 FROM blocks_fts f WHERE blocks_fts MATCH ? AND f.book_key=b.book_key AND f.block_id=b.block_id))'
        params.append(fts)
        if topic:
            where += ' AND c.topic=?'
            params.append(topic)
        params.append(max(1, min(int(limit), 10000)))
        sql = '''SELECT b.*, c.topic, c.role, c.reading_order_rank,
            (c.book_key IS NOT NULL) has_expert_card,
            (SELECT COUNT(*) FROM qa_links q WHERE q.q_book_key=b.book_key AND q.q_block_id=b.block_id) qa_count
            FROM blocks_ocr b LEFT JOIN expert_cards c USING(book_key,block_id) WHERE ''' + where + ' ORDER BY c.reading_order_rank,b.book_key,b.block_id LIMIT ?'
        result['hits'] = [dict(r) | dict(book_title=_title(r['book_key'])) for r in conn.execute(sql, params)]
    return result


def block_signals(ocr_dir=None):
    """Lightweight map of (book_key, block_id) metadata for shelf enrichment."""
    if not (root(ocr_dir) / 'expert_library.db').is_file():
        return {}
    with connect(ocr_dir) as conn:
        qa_counts = {(r[0], r[1]): r[2] for r in conn.execute(
            'SELECT q_book_key, q_block_id, COUNT(*) FROM qa_links GROUP BY q_book_key, q_block_id')}
        signals = {}
        for r in conn.execute('SELECT book_key, block_id, ocr_done_pages, plain_text FROM blocks_ocr'):
            key = (r['book_key'], r['block_id'])
            signals[key] = dict(has_expert_card=False, ocr_done_pages=r['ocr_done_pages'] or 0,
                                qa_count=qa_counts.get(key, 0), plain_text=r['plain_text'] or '')
        for r in conn.execute('SELECT book_key, block_id, topic, summary FROM expert_cards'):
            key = (r['book_key'], r['block_id'])
            entry = signals.setdefault(key, dict(has_expert_card=True, ocr_done_pages=0,
                                                 qa_count=qa_counts.get(key, 0), plain_text=''))
            entry['has_expert_card'] = True
            if r['summary']:
                entry['plain_text'] = f"{entry['plain_text']}\n{r['topic'] or ''} {r['summary']}".strip()
        return signals


# ---------------------------------------------------------------------------
# Logical Chunks (OCR-atom + rule card + gpt-6-luna semantic chunking)
# ---------------------------------------------------------------------------

CHUNK_TYPE_GROUPS = {
    'examples': {'worked_example', 'inline_demo'},
    'concepts': {'concept_explain', 'concept_theorem', 'concept_framework', 'chapter_intro', 'section_header'},
    'methods': {'method_summary', 'method_note', 'pitfall_warning'},
    'exercises': {'variant_problem', 'exercise'},
    'noise': {'noise'},
}

VALID_CHUNK_TYPES = set().union(*CHUNK_TYPE_GROUPS.values())
VALID_CHUNK_REVIEW_STATUSES = {'auto', 'auto_repaired', 'needs_review', 'confirmed', 'edited'}


def _chunk_id(book_key: str, block_id: str, seq: int) -> str:
    digest = hashlib.md5(f'{book_key}|{block_id}|{seq}'.encode('utf-8')).hexdigest()[:12]
    return f'chk_{digest}'


def _parse_json_safe(raw, fallback):
    try:
        return json.loads(raw) if raw else fallback
    except (ValueError, TypeError):
        return fallback


def _row_to_chunk(row, *, atoms_by_id=None, next_chunk_id=None, block_title='', pdf_start=1):
    atom_ids = _parse_json_safe(row['atom_ids_json'], [])
    parts = _parse_json_safe(row['parts_json'], [])
    regions = _parse_json_safe(row['regions_json'], [])
    meta = _parse_json_safe(row['meta_json'], {})
    audit_flags = _parse_json_safe(row['audit_flags_json'], [])
    out = dict(
        chunk_id=row['chunk_id'],
        book_key=row['book_key'],
        block_id=row['block_id'],
        block_title=block_title,
        seq_in_block=row['seq_in_block'],
        chunk_type=row['chunk_type'],
        label=row['label'] or '',
        title=row['title'] or '',
        start_page=row['start_page'],
        end_page=row['end_page'],
        pdf_page=pdf_start + max(0, (row['start_page'] or 1) - 1),
        atom_ids=atom_ids,
        parts=parts,
        regions=regions,
        md_text=row['md_text'] or '',
        plain_text=row['plain_text'] or '',
        meta=meta,
        review_status=row['review_status'] or 'auto',
        review_note=row['review_note'] or '',
        audit_flags=audit_flags,
        model=row['model'] or '',
        updated_at=row['updated_at'] or '',
        next_chunk_id=next_chunk_id,
    )
    if atoms_by_id is not None:
        out['atoms'] = [
            dict(
                id=a['id'],
                rel_page=a['rel_page'],
                pdf_page=a['pdf_page'],
                label=a['label'],
                bbox_norm=a['bbox_norm'],
                text=a['text'],
            )
            for aid in atom_ids
            if (a := atoms_by_id.get(aid)) is not None
        ]
    return out


def _empty_chunk_summary():
    return dict(
        chunks=0,
        examples=0,
        concepts=0,
        methods=0,
        exercises=0,
        noise=0,
        needs_review=0,
        auto_repaired=0,
        confirmed=0,
        edited=0,
    )


def _accumulate_chunk_summary(summary, chunk_type, review_status, audit_flags):
    summary['chunks'] += 1
    for bucket, types in CHUNK_TYPE_GROUPS.items():
        if chunk_type in types:
            summary[bucket] += 1
            break
    if review_status == 'needs_review' or 'needs_review' in (audit_flags or []):
        summary['needs_review'] += 1
    if 'auto_repaired' in (audit_flags or []) or review_status == 'auto_repaired':
        summary['auto_repaired'] += 1
    if review_status == 'confirmed':
        summary['confirmed'] += 1
    elif review_status == 'edited':
        summary['edited'] += 1


def _book_chunk_summary_conn(conn, book_key):
    s = _empty_chunk_summary()
    for r in conn.execute(
        'SELECT chunk_type, review_status, audit_flags_json FROM logical_chunks WHERE book_key=?',
        (book_key,),
    ):
        _accumulate_chunk_summary(s, r['chunk_type'], r['review_status'], _parse_json_safe(r['audit_flags_json'], []))
    return s


def get_chunk(chunk_id, ocr_dir=None):
    with connect(ocr_dir) as conn:
        row = conn.execute('SELECT * FROM logical_chunks WHERE chunk_id=?', (chunk_id,)).fetchone()
        if not row:
            return None
        blk = conn.execute(
            'SELECT title, pdf_start FROM blocks_ocr WHERE book_key=? AND block_id=?',
            (row['book_key'], row['block_id']),
        ).fetchone()
        return _row_to_chunk(
            row,
            block_title=blk['title'] if blk else '',
            pdf_start=blk['pdf_start'] if blk else 1,
        )


def get_block_atoms(book_key, block_id, ocr_dir=None):
    with connect(ocr_dir) as conn:
        row = conn.execute(
            'SELECT atoms_json FROM block_atoms WHERE book_key=? AND block_id=?',
            (book_key, block_id),
        ).fetchone()
        if not row:
            return []
        return _parse_json_safe(row['atoms_json'], [])


def save_block_chunks(book_key, block_id, atoms, chunks, *, model='gpt-6-luna', ocr_dir=None):
    """Atomically replace block_atoms and logical_chunks for one (book_key, block_id)."""
    ts = now()
    with connect(ocr_dir) as conn:
        conn.execute(
            'INSERT OR REPLACE INTO block_atoms VALUES(?,?,?,?,?)',
            (book_key, block_id, json.dumps(atoms, ensure_ascii=False), len(atoms), ts),
        )
        conn.execute('DELETE FROM logical_chunks WHERE book_key=? AND block_id=?', (book_key, block_id))
        rows = []
        for seq, ch in enumerate(chunks, 1):
            cid = ch.get('chunk_id') or _chunk_id(book_key, block_id, seq)
            audit_flags = list(ch.get('audit_flags') or [])
            rev_status = ch.get('review_status') or (
                'needs_review' if 'needs_review' in audit_flags
                else ('auto_repaired' if 'auto_repaired' in audit_flags else 'auto')
            )
            rows.append((
                cid,
                book_key,
                block_id,
                seq,
                ch.get('chunk_type') or 'concept_explain',
                ch.get('label') or '',
                ch.get('title') or '',
                int(ch.get('start_page') or 1),
                int(ch.get('end_page') or ch.get('start_page') or 1),
                json.dumps(list(ch.get('atom_ids') or []), ensure_ascii=False),
                json.dumps(list(ch.get('parts') or []), ensure_ascii=False),
                json.dumps(list(ch.get('regions') or []), ensure_ascii=False),
                ch.get('md_text') or '',
                ch.get('plain_text') or '',
                json.dumps(ch.get('meta') or {}, ensure_ascii=False),
                rev_status,
                ch.get('review_note') or '',
                json.dumps(audit_flags, ensure_ascii=False),
                ch.get('model') or model,
                ts,
            ))
        conn.executemany(
            'INSERT OR REPLACE INTO logical_chunks VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            rows,
        )
    return len(chunks)


def chunk_review_overview(ocr_dir=None):
    from . import logical_chunker
    with connect(ocr_dir) as conn:
        blocks_meta = {}
        for r in conn.execute(
            'SELECT book_key, COUNT(*) AS cnt, COALESCE(SUM(page_count),0) AS pgs FROM blocks_ocr GROUP BY book_key'
        ):
            blocks_meta[r['book_key']] = (r['cnt'], r['pgs'])

        chunked_blocks = {
            r['book_key']: r['cnt']
            for r in conn.execute(
                'SELECT book_key, COUNT(DISTINCT block_id) AS cnt FROM logical_chunks GROUP BY book_key'
            )
        }
        per_book = {bk: _empty_chunk_summary() for bk in blocks_meta}
        for r in conn.execute(
            'SELECT book_key, chunk_type, review_status, audit_flags_json FROM logical_chunks'
        ):
            s = per_book.setdefault(r['book_key'], _empty_chunk_summary())
            _accumulate_chunk_summary(
                s,
                r['chunk_type'],
                r['review_status'],
                _parse_json_safe(r['audit_flags_json'], []),
            )

        books = []
        totals = _empty_chunk_summary() | dict(books=0, blocks=0, chunked_blocks=0, pages=0)
        for bk, (blk_cnt, pgs) in blocks_meta.items():
            s = per_book.get(bk, _empty_chunk_summary())
            cb = chunked_blocks.get(bk, 0)
            rule = logical_chunker.rule_for_book(bk)
            entry = dict(
                book_key=bk,
                book_title=_title(bk),
                family=rule.get('family') or 'default',
                blocks=blk_cnt,
                chunked_blocks=cb,
                pages=pgs,
                **s,
            )
            books.append(entry)
            totals['books'] += 1
            totals['blocks'] += blk_cnt
            totals['chunked_blocks'] += cb
            totals['pages'] += pgs
            for k in _empty_chunk_summary():
                totals[k] += s[k]

        books.sort(key=lambda b: (-int(b['chunked_blocks'] > 0), -b['chunked_blocks'], -b['chunks'], -b['needs_review'], b['book_key']))
        return dict(books=books, totals=totals)


def chunk_review_book(book_key, *, chunk_type='all', review_status='all', block_id=None, q='', limit=300, offset=0, ocr_dir=None):
    from . import logical_chunker
    rule = logical_chunker.rule_for_book(book_key)
    with connect(ocr_dir) as conn:
        blk_rows = list(conn.execute(
            'SELECT block_id, title, page_count, pdf_start FROM blocks_ocr WHERE book_key=? ORDER BY block_id',
            (book_key,),
        ))
        blk_info = {r['block_id']: dict(r) for r in blk_rows}
        chunk_counts = {
            r['block_id']: r['cnt']
            for r in conn.execute(
                'SELECT block_id, COUNT(*) AS cnt FROM logical_chunks WHERE book_key=? GROUP BY block_id',
                (book_key,),
            )
        }
        blocks = [
            dict(
                block_id=r['block_id'],
                title=r['title'],
                page_count=r['page_count'],
                chunk_count=chunk_counts.get(r['block_id'], 0),
                chunked=chunk_counts.get(r['block_id'], 0) > 0,
            )
            for r in blk_rows
        ]
        summary = _book_chunk_summary_conn(conn, book_key)

        all_rows = list(conn.execute(
            'SELECT * FROM logical_chunks WHERE book_key=? ORDER BY block_id, seq_in_block',
            (book_key,),
        ))
        # Build next_chunk_id map within each block
        next_map = {}
        for i in range(len(all_rows) - 1):
            if all_rows[i]['block_id'] == all_rows[i + 1]['block_id']:
                next_map[all_rows[i]['chunk_id']] = all_rows[i + 1]['chunk_id']

        atoms_cache = {}
        for r in conn.execute('SELECT block_id, atoms_json FROM block_atoms WHERE book_key=?', (book_key,)):
            alist = _parse_json_safe(r['atoms_json'], [])
            atoms_cache[r['block_id']] = {a['id']: a for a in alist if isinstance(a, dict) and 'id' in a}

        q_low = (q or '').strip().lower()
        filtered = []
        for r in all_rows:
            if block_id and r['block_id'] != block_id:
                continue
            ctype = r['chunk_type'] or ''
            if chunk_type and chunk_type != 'all':
                if chunk_type in CHUNK_TYPE_GROUPS:
                    if ctype not in CHUNK_TYPE_GROUPS[chunk_type]:
                        continue
                elif ctype != chunk_type:
                    continue
            rev = r['review_status'] or 'auto'
            flags = _parse_json_safe(r['audit_flags_json'], [])
            if review_status and review_status != 'all':
                if review_status == 'needs_review':
                    if rev != 'needs_review' and 'needs_review' not in flags:
                        continue
                elif review_status == 'pending':
                    if rev not in ('needs_review', 'auto_repaired') and 'needs_review' not in flags:
                        continue
                elif rev != review_status:
                    continue
            if q_low:
                hay = f"{r['label']} {r['title']} {r['plain_text']}".lower()
                if q_low not in hay:
                    continue
            filtered.append(r)

        total = len(filtered)
        off = max(0, int(offset or 0))
        lim = max(1, min(int(limit or 300), 1000))
        page_rows = filtered[off:off + lim]
        items = [
            _row_to_chunk(
                r,
                atoms_by_id=atoms_cache.get(r['block_id'], {}),
                next_chunk_id=next_map.get(r['chunk_id']),
                block_title=(blk_info.get(r['block_id']) or {}).get('title', ''),
                pdf_start=(blk_info.get(r['block_id']) or {}).get('pdf_start', 1),
            )
            for r in page_rows
        ]
        return dict(
            book_key=book_key,
            book_title=_title(book_key),
            family=rule.get('family') or 'default',
            rule_card=rule,
            summary=summary,
            blocks=blocks,
            total=total,
            offset=off,
            limit=lim,
            items=items,
        )


def chunk_page_overlay(book_key, block_id, rel_page, ocr_dir=None):
    rel_page = int(rel_page)
    with connect(ocr_dir) as conn:
        rows = conn.execute(
            'SELECT chunk_id, seq_in_block, chunk_type, label, title, review_status, regions_json '
            'FROM logical_chunks WHERE book_key=? AND block_id=? ORDER BY seq_in_block',
            (book_key, block_id),
        ).fetchall()
        items = []
        for r in rows:
            regs = [reg for reg in _parse_json_safe(r['regions_json'], []) if int(reg.get('rel_page', 0)) == rel_page]
            if not regs:
                continue
            items.append(dict(
                chunk_id=r['chunk_id'],
                seq_in_block=r['seq_in_block'],
                chunk_type=r['chunk_type'],
                label=r['label'] or '',
                title=r['title'] or '',
                review_status=r['review_status'] or 'auto',
                regions=regs,
            ))
        return dict(book_key=book_key, block_id=block_id, rel_page=rel_page, chunks=items)


def _renumber_block_chunks(conn, book_key, block_id):
    rows = conn.execute(
        'SELECT chunk_id FROM logical_chunks WHERE book_key=? AND block_id=? ORDER BY seq_in_block, chunk_id',
        (book_key, block_id),
    ).fetchall()
    for seq, r in enumerate(rows, 1):
        conn.execute('UPDATE logical_chunks SET seq_in_block=? WHERE chunk_id=?', (seq, r['chunk_id']))


def _load_block_chunk_context(conn, book_key, block_id):
    blk = conn.execute(
        'SELECT title, pdf_start FROM blocks_ocr WHERE book_key=? AND block_id=?',
        (book_key, block_id),
    ).fetchone()
    atoms_row = conn.execute(
        'SELECT atoms_json FROM block_atoms WHERE book_key=? AND block_id=?',
        (book_key, block_id),
    ).fetchone()
    atoms_list = _parse_json_safe(atoms_row['atoms_json'], []) if atoms_row else []
    atoms_by_id = {a['id']: a for a in atoms_list if isinstance(a, dict) and 'id' in a}
    all_rows = list(conn.execute(
        'SELECT * FROM logical_chunks WHERE book_key=? AND block_id=? ORDER BY seq_in_block',
        (book_key, block_id),
    ))
    return (
        blk['title'] if blk else '',
        blk['pdf_start'] if blk else 1,
        atoms_by_id,
        all_rows,
    )


def update_chunk_review(chunk_id, *, review_status=None, chunk_type=None, label=None, title=None, review_note=None, ocr_dir=None):
    ts = now()
    with connect(ocr_dir) as conn:
        row = conn.execute('SELECT * FROM logical_chunks WHERE chunk_id=?', (chunk_id,)).fetchone()
        if not row:
            raise FileNotFoundError(f'逻辑组块不存在：{chunk_id}')
        new_status = row['review_status']
        if review_status is not None:
            if review_status not in VALID_CHUNK_REVIEW_STATUSES:
                raise ValueError(f'不支持的审核状态：{review_status}')
            new_status = review_status
        new_type = row['chunk_type']
        if chunk_type is not None:
            if chunk_type not in VALID_CHUNK_TYPES:
                raise ValueError(f'不支持的组块类型：{chunk_type}')
            new_type = chunk_type
            if review_status is None and new_status in ('auto', 'auto_repaired', 'needs_review'):
                new_status = 'edited'
        new_label = row['label'] if label is None else str(label).strip()
        new_title = row['title'] if title is None else str(title).strip()
        new_note = row['review_note'] if review_note is None else str(review_note)
        conn.execute(
            'UPDATE logical_chunks SET review_status=?, chunk_type=?, label=?, title=?, review_note=?, updated_at=? WHERE chunk_id=?',
            (new_status, new_type, new_label, new_title, new_note, ts, chunk_id),
        )
        blk_title, pdf_start, atoms_by_id, all_rows = _load_block_chunk_context(conn, row['book_key'], row['block_id'])
        next_id = None
        updated_row = None
        for i, r in enumerate(all_rows):
            if r['chunk_id'] == chunk_id:
                updated_row = r
                if i + 1 < len(all_rows):
                    next_id = all_rows[i + 1]['chunk_id']
                break
        item = _row_to_chunk(updated_row, atoms_by_id=atoms_by_id, next_chunk_id=next_id, block_title=blk_title, pdf_start=pdf_start)
        summary = _book_chunk_summary_conn(conn, row['book_key'])
        return dict(ok=True, item=item, summary=summary)


def merge_chunks(chunk_id, next_chunk_id, ocr_dir=None):
    from . import logical_chunker
    ts = now()
    with connect(ocr_dir) as conn:
        r1 = conn.execute('SELECT * FROM logical_chunks WHERE chunk_id=?', (chunk_id,)).fetchone()
        r2 = conn.execute('SELECT * FROM logical_chunks WHERE chunk_id=?', (next_chunk_id,)).fetchone()
        if not r1 or not r2:
            raise FileNotFoundError('待合并的逻辑组块不存在')
        if r1['book_key'] != r2['book_key'] or r1['block_id'] != r2['block_id']:
            raise ValueError('只能合并同一章节块内的逻辑组块')
        if chunk_id == next_chunk_id:
            raise ValueError('不能与自身合并')
        book_key, block_id = r1['book_key'], r1['block_id']
        rule = logical_chunker.rule_for_book(book_key)
        blk_title, pdf_start, atoms_by_id, all_rows = _load_block_chunk_context(conn, book_key, block_id)

        ids1 = _parse_json_safe(r1['atom_ids_json'], [])
        ids2 = _parse_json_safe(r2['atom_ids_json'], [])
        merged_ids = sorted(set(ids1) | set(ids2))

        other_atom_ids = set()
        for r in all_rows:
            if r['chunk_id'] in (chunk_id, next_chunk_id) or r['chunk_type'] == 'noise':
                continue
            other_atom_ids.update(_parse_json_safe(r['atom_ids_json'], []))

        merged_parts = _parse_json_safe(r1['parts_json'], []) + _parse_json_safe(r2['parts_json'], [])
        rebuilt = logical_chunker.rebuild_chunk_from_atoms(
            atoms_by_id,
            merged_ids,
            parts=merged_parts,
            chunk_type=r1['chunk_type'],
            label=r1['label'],
            title=r1['title'] or r2['title'],
            layout_mode=rule.get('layout_mode') or 'single',
            other_atom_ids=other_atom_ids,
        )
        merged_note = ' / '.join(x for x in (r1['review_note'], r2['review_note']) if x)
        conn.execute(
            'UPDATE logical_chunks SET start_page=?, end_page=?, atom_ids_json=?, parts_json=?, regions_json=?, '
            'md_text=?, plain_text=?, review_status=?, review_note=?, updated_at=? WHERE chunk_id=?',
            (
                rebuilt['start_page'], rebuilt['end_page'],
                json.dumps(rebuilt['atom_ids'], ensure_ascii=False),
                json.dumps(rebuilt['parts'], ensure_ascii=False),
                json.dumps(rebuilt['regions'], ensure_ascii=False),
                rebuilt['md_text'], rebuilt['plain_text'],
                'edited', merged_note, ts, chunk_id,
            ),
        )
        conn.execute('DELETE FROM logical_chunks WHERE chunk_id=?', (next_chunk_id,))
        _renumber_block_chunks(conn, book_key, block_id)

        _, _, _, fresh_rows = _load_block_chunk_context(conn, book_key, block_id)
        updated_row, new_next = None, None
        for i, r in enumerate(fresh_rows):
            if r['chunk_id'] == chunk_id:
                updated_row = r
                if i + 1 < len(fresh_rows):
                    new_next = fresh_rows[i + 1]['chunk_id']
                break
        item = _row_to_chunk(updated_row, atoms_by_id=atoms_by_id, next_chunk_id=new_next, block_title=blk_title, pdf_start=pdf_start)
        summary = _book_chunk_summary_conn(conn, book_key)
        return dict(ok=True, item=item, removed_chunk_id=next_chunk_id, summary=summary)


def split_chunk(chunk_id, split_before_atom_id, ocr_dir=None):
    from . import logical_chunker
    ts = now()
    split_before_atom_id = int(split_before_atom_id)
    with connect(ocr_dir) as conn:
        row = conn.execute('SELECT * FROM logical_chunks WHERE chunk_id=?', (chunk_id,)).fetchone()
        if not row:
            raise FileNotFoundError(f'逻辑组块不存在：{chunk_id}')
        book_key, block_id = row['book_key'], row['block_id']
        rule = logical_chunker.rule_for_book(book_key)
        blk_title, pdf_start, atoms_by_id, all_rows = _load_block_chunk_context(conn, book_key, block_id)

        atom_ids = sorted(set(_parse_json_safe(row['atom_ids_json'], [])))
        if split_before_atom_id not in atom_ids:
            raise ValueError('拆分点原子不在当前组块内')
        idx = atom_ids.index(split_before_atom_id)
        if idx <= 0:
            raise ValueError('不能在组块的第一个原子前拆分')
        first_ids = atom_ids[:idx]
        second_ids = atom_ids[idx:]

        other_for_first = set(second_ids)
        other_for_second = set(first_ids)
        for r in all_rows:
            if r['chunk_id'] == chunk_id or r['chunk_type'] == 'noise':
                continue
            ids = _parse_json_safe(r['atom_ids_json'], [])
            other_for_first.update(ids)
            other_for_second.update(ids)

        orig_parts = _parse_json_safe(row['parts_json'], [])
        first_rebuilt = logical_chunker.rebuild_chunk_from_atoms(
            atoms_by_id, first_ids, parts=orig_parts,
            chunk_type=row['chunk_type'], label=row['label'], title=row['title'],
            layout_mode=rule.get('layout_mode') or 'single', other_atom_ids=other_for_first,
        )
        second_rebuilt = logical_chunker.rebuild_chunk_from_atoms(
            atoms_by_id, second_ids, parts=orig_parts,
            chunk_type=row['chunk_type'],
            label=(row['label'] + '-续') if row['label'] else '拆出块',
            title=row['title'],
            layout_mode=rule.get('layout_mode') or 'single', other_atom_ids=other_for_second,
        )

        # Make space right after row['seq_in_block']
        new_cid = 'chk_' + hashlib.md5(f'{chunk_id}|split|{split_before_atom_id}|{ts}'.encode('utf-8')).hexdigest()[:12]
        conn.execute(
            'UPDATE logical_chunks SET seq_in_block = seq_in_block + 1 WHERE book_key=? AND block_id=? AND seq_in_block > ?',
            (book_key, block_id, row['seq_in_block']),
        )
        conn.execute(
            'UPDATE logical_chunks SET start_page=?, end_page=?, atom_ids_json=?, parts_json=?, regions_json=?, '
            'md_text=?, plain_text=?, review_status=?, updated_at=? WHERE chunk_id=?',
            (
                first_rebuilt['start_page'], first_rebuilt['end_page'],
                json.dumps(first_rebuilt['atom_ids'], ensure_ascii=False),
                json.dumps(first_rebuilt['parts'], ensure_ascii=False),
                json.dumps(first_rebuilt['regions'], ensure_ascii=False),
                first_rebuilt['md_text'], first_rebuilt['plain_text'],
                'edited', ts, chunk_id,
            ),
        )
        conn.execute(
            'INSERT INTO logical_chunks VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (
                new_cid, book_key, block_id, row['seq_in_block'] + 1,
                second_rebuilt['chunk_type'], second_rebuilt['label'], second_rebuilt['title'],
                second_rebuilt['start_page'], second_rebuilt['end_page'],
                json.dumps(second_rebuilt['atom_ids'], ensure_ascii=False),
                json.dumps(second_rebuilt['parts'], ensure_ascii=False),
                json.dumps(second_rebuilt['regions'], ensure_ascii=False),
                second_rebuilt['md_text'], second_rebuilt['plain_text'],
                row['meta_json'] or '{}', 'edited', '', '[]', row['model'] or '', ts,
            ),
        )
        _renumber_block_chunks(conn, book_key, block_id)

        _, _, _, fresh_rows = _load_block_chunk_context(conn, book_key, block_id)
        by_id = {r['chunk_id']: r for r in fresh_rows}
        order = [r['chunk_id'] for r in fresh_rows]
        def _next_of(cid):
            pos = order.index(cid)
            return order[pos + 1] if pos + 1 < len(order) else None
        first_item = _row_to_chunk(by_id[chunk_id], atoms_by_id=atoms_by_id, next_chunk_id=_next_of(chunk_id), block_title=blk_title, pdf_start=pdf_start)
        second_item = _row_to_chunk(by_id[new_cid], atoms_by_id=atoms_by_id, next_chunk_id=_next_of(new_cid), block_title=blk_title, pdf_start=pdf_start)
        summary = _book_chunk_summary_conn(conn, book_key)
        return dict(ok=True, first=first_item, second=second_item, summary=summary)


def _validate_bbox_norm(bbox_norm) -> list[float]:
    if not isinstance(bbox_norm, (list, tuple)) or len(bbox_norm) != 4:
        raise ValueError('bbox_norm 须为 4 个数字 [x0, y0, x1, y1]')
    vals = [max(0.0, min(1.0, float(v))) for v in bbox_norm]
    x0, y0, x1, y1 = vals
    if x1 <= x0 or y1 <= y0:
        raise ValueError('bbox_norm 区域宽高必须大于 0')
    return [round(x0, 5), round(y0, 5), round(x1, 5), round(y1, 5)]


def _renumber_block_chunks_by_pos(conn, book_key, block_id):
    rows = conn.execute(
        'SELECT chunk_id, start_page, regions_json, seq_in_block FROM logical_chunks WHERE book_key=? AND block_id=?',
        (book_key, block_id),
    ).fetchall()
    def _sort_key(r):
        regs = _parse_json_safe(r['regions_json'], [])
        first_y = regs[0]['bbox_norm'][1] if regs and regs[0].get('bbox_norm') else 0.0
        return (int(r['start_page'] or 1), float(first_y), int(r['seq_in_block'] or 0), r['chunk_id'])
    ordered = sorted(rows, key=_sort_key)
    for seq, r in enumerate(ordered, 1):
        conn.execute('UPDATE logical_chunks SET seq_in_block=? WHERE chunk_id=?', (seq, r['chunk_id']))


def _chunk_response_for_id(conn, chunk_id, book_key, block_id):
    blk_title, pdf_start, atoms_by_id, fresh_rows = _load_block_chunk_context(conn, book_key, block_id)
    updated_row, next_id = None, None
    for i, r in enumerate(fresh_rows):
        if r['chunk_id'] == chunk_id:
            updated_row = r
            if i + 1 < len(fresh_rows):
                next_id = fresh_rows[i + 1]['chunk_id']
            break
    item = _row_to_chunk(updated_row, atoms_by_id=atoms_by_id, next_chunk_id=next_id, block_title=blk_title, pdf_start=pdf_start) if updated_row else None
    summary = _book_chunk_summary_conn(conn, book_key)
    return item, summary


def _detach_atoms_from_other_chunks(conn, book_key, block_id, remove_set: set[int], exclude_chunk_id: str | None, layout_mode: str, ts: str):
    if not remove_set:
        return []
    _, _, atoms_by_id, all_rows = _load_block_chunk_context(conn, book_key, block_id)
    non_noise_all = set()
    for r in all_rows:
        if r['chunk_type'] != 'noise':
            non_noise_all.update(_parse_json_safe(r['atom_ids_json'], []))
    affected = []
    for r in all_rows:
        if exclude_chunk_id and r['chunk_id'] == exclude_chunk_id:
            continue
        cur_ids = _parse_json_safe(r['atom_ids_json'], [])
        if not cur_ids:
            continue
        new_ids = [a for a in cur_ids if a not in remove_set]
        if len(new_ids) == len(cur_ids):
            continue
        if not new_ids:
            conn.execute('DELETE FROM logical_chunks WHERE chunk_id=?', (r['chunk_id'],))
            affected.append(r['chunk_id'])
            continue
        others = non_noise_all - set(new_ids)
        rebuilt = __import__('tocgen.logical_chunker', fromlist=['rebuild_chunk_from_atoms']).rebuild_chunk_from_atoms(
            atoms_by_id,
            new_ids,
            parts=_parse_json_safe(r['parts_json'], []),
            chunk_type=r['chunk_type'],
            label=r['label'],
            title=r['title'],
            layout_mode=layout_mode,
            other_atom_ids=others,
        )
        conn.execute(
            'UPDATE logical_chunks SET start_page=?, end_page=?, atom_ids_json=?, parts_json=?, regions_json=?, '
            'md_text=?, plain_text=?, review_status=?, updated_at=? WHERE chunk_id=?',
            (
                rebuilt['start_page'], rebuilt['end_page'],
                json.dumps(rebuilt['atom_ids'], ensure_ascii=False),
                json.dumps(rebuilt['parts'], ensure_ascii=False),
                json.dumps(rebuilt['regions'], ensure_ascii=False),
                rebuilt['md_text'], rebuilt['plain_text'],
                'edited', ts, r['chunk_id'],
            ),
        )
        affected.append(r['chunk_id'])
    return affected


def chunk_block_scene(book_key, block_id, ocr_dir=None):
    """Return full PDF block scene: all chunks + all OCR atoms for direct interactive editing."""
    from . import logical_chunker
    rule = logical_chunker.rule_for_book(book_key)
    with connect(ocr_dir) as conn:
        blk = conn.execute(
            'SELECT block_id, title, page_count, pdf_start FROM blocks_ocr WHERE book_key=? AND block_id=?',
            (book_key, block_id),
        ).fetchone()
        if not blk:
            raise FileNotFoundError(f'章节块不存在：{book_key} [{block_id}]')
        atoms_row = conn.execute(
            'SELECT atoms_json FROM block_atoms WHERE book_key=? AND block_id=?',
            (book_key, block_id),
        ).fetchone()
        atoms_list = _parse_json_safe(atoms_row['atoms_json'], []) if atoms_row else []
        atoms_by_id = {a['id']: a for a in atoms_list if isinstance(a, dict) and 'id' in a}
        rows = list(conn.execute(
            'SELECT * FROM logical_chunks WHERE book_key=? AND block_id=? ORDER BY seq_in_block',
            (book_key, block_id),
        ))
        chunks = []
        for i, r in enumerate(rows):
            nxt = rows[i + 1]['chunk_id'] if i + 1 < len(rows) else None
            chunks.append(_row_to_chunk(
                r,
                atoms_by_id=atoms_by_id,
                next_chunk_id=nxt,
                block_title=blk['title'],
                pdf_start=blk['pdf_start'],
            ))
        summary = _book_chunk_summary_conn(conn, book_key)
        return dict(
            book_key=book_key,
            book_title=_title(book_key),
            block_id=blk['block_id'],
            block_title=blk['title'],
            page_count=int(blk['page_count'] or 1),
            pdf_start=int(blk['pdf_start'] or 1),
            family=rule.get('family') or 'default',
            rule_card=rule,
            summary=summary,
            chunks=chunks,
            atoms=atoms_list,
        )


def update_chunk_region(chunk_id, region_index, bbox_norm, ocr_dir=None):
    bbox = _validate_bbox_norm(bbox_norm)
    idx = int(region_index)
    ts = now()
    with connect(ocr_dir) as conn:
        row = conn.execute('SELECT * FROM logical_chunks WHERE chunk_id=?', (chunk_id,)).fetchone()
        if not row:
            raise FileNotFoundError(f'逻辑组块不存在：{chunk_id}')
        regions = _parse_json_safe(row['regions_json'], [])
        if idx < 0 or idx >= len(regions):
            raise IndexError(f'区域索引越界：{idx}')
        regions[idx]['bbox_norm'] = bbox
        conn.execute(
            'UPDATE logical_chunks SET regions_json=?, review_status=?, updated_at=? WHERE chunk_id=?',
            (json.dumps(regions, ensure_ascii=False), 'edited', ts, chunk_id),
        )
        item, summary = _chunk_response_for_id(conn, chunk_id, row['book_key'], row['block_id'])
        return dict(ok=True, item=item, summary=summary)


def add_chunk_region(chunk_id, rel_page, bbox_norm, ocr_dir=None):
    bbox = _validate_bbox_norm(bbox_norm)
    rel_page = int(rel_page)
    ts = now()
    with connect(ocr_dir) as conn:
        row = conn.execute('SELECT * FROM logical_chunks WHERE chunk_id=?', (chunk_id,)).fetchone()
        if not row:
            raise FileNotFoundError(f'逻辑组块不存在：{chunk_id}')
        blk = conn.execute(
            'SELECT page_count, pdf_start FROM blocks_ocr WHERE book_key=? AND block_id=?',
            (row['book_key'], row['block_id']),
        ).fetchone()
        if not blk or rel_page < 1 or rel_page > int(blk['page_count'] or 1):
            raise ValueError('页码超出当前章节块范围')
        regions = _parse_json_safe(row['regions_json'], [])
        regions.append(dict(
            rel_page=rel_page,
            pdf_page=int(blk['pdf_start']) + rel_page - 1,
            col=0,
            bbox_norm=bbox,
        ))
        start_p = min(int(r['rel_page']) for r in regions)
        end_p = max(int(r['rel_page']) for r in regions)
        conn.execute(
            'UPDATE logical_chunks SET start_page=?, end_page=?, regions_json=?, review_status=?, updated_at=? WHERE chunk_id=?',
            (start_p, end_p, json.dumps(regions, ensure_ascii=False), 'edited', ts, chunk_id),
        )
        item, summary = _chunk_response_for_id(conn, chunk_id, row['book_key'], row['block_id'])
        return dict(ok=True, item=item, summary=summary)


def delete_chunk_region(chunk_id, region_index, ocr_dir=None):
    idx = int(region_index)
    ts = now()
    with connect(ocr_dir) as conn:
        row = conn.execute('SELECT * FROM logical_chunks WHERE chunk_id=?', (chunk_id,)).fetchone()
        if not row:
            raise FileNotFoundError(f'逻辑组块不存在：{chunk_id}')
        regions = _parse_json_safe(row['regions_json'], [])
        if idx < 0 or idx >= len(regions):
            raise IndexError(f'区域索引越界：{idx}')
        regions.pop(idx)
        if not regions:
            conn.execute('DELETE FROM logical_chunks WHERE chunk_id=?', (chunk_id,))
            _renumber_block_chunks(conn, row['book_key'], row['block_id'])
            summary = _book_chunk_summary_conn(conn, row['book_key'])
            return dict(ok=True, deleted=True, chunk_id=chunk_id, summary=summary)
        start_p = min(int(r['rel_page']) for r in regions)
        end_p = max(int(r['rel_page']) for r in regions)
        conn.execute(
            'UPDATE logical_chunks SET start_page=?, end_page=?, regions_json=?, review_status=?, updated_at=? WHERE chunk_id=?',
            (start_p, end_p, json.dumps(regions, ensure_ascii=False), 'edited', ts, chunk_id),
        )
        item, summary = _chunk_response_for_id(conn, chunk_id, row['book_key'], row['block_id'])
        return dict(ok=True, deleted=False, item=item, summary=summary)


def create_chunk(book_key, block_id, *, chunk_type='concept_explain', label='', title='', atom_ids=None, manual_region=None, ocr_dir=None):
    from . import logical_chunker
    if chunk_type not in VALID_CHUNK_TYPES:
        raise ValueError(f'不支持的组块类型：{chunk_type}')
    rule = logical_chunker.rule_for_book(book_key)
    layout_mode = rule.get('layout_mode') or 'single'
    ts = now()
    with connect(ocr_dir) as conn:
        blk = conn.execute(
            'SELECT title, page_count, pdf_start FROM blocks_ocr WHERE book_key=? AND block_id=?',
            (book_key, block_id),
        ).fetchone()
        if not blk:
            raise FileNotFoundError(f'章节块不存在：{book_key} [{block_id}]')
        new_cid = 'chk_' + hashlib.md5(f'{book_key}|{block_id}|manual|{ts}|{atom_ids}|{manual_region}'.encode('utf-8')).hexdigest()[:12]
        if atom_ids:
            clean_ids = sorted({int(a) for a in atom_ids})
            _detach_atoms_from_other_chunks(conn, book_key, block_id, set(clean_ids), None, layout_mode, ts)
            _, _, atoms_by_id, all_rows = _load_block_chunk_context(conn, book_key, block_id)
            valid_ids = [a for a in clean_ids if a in atoms_by_id]
            if not valid_ids:
                raise ValueError('所选原子在当前章节块中不存在')
            other_non_noise = set()
            for r in all_rows:
                if r['chunk_type'] != 'noise':
                    other_non_noise.update(_parse_json_safe(r['atom_ids_json'], []))
            rebuilt = logical_chunker.rebuild_chunk_from_atoms(
                atoms_by_id, valid_ids, parts=None, chunk_type=chunk_type,
                label=label or '手动块', title=title, layout_mode=layout_mode,
                other_atom_ids=other_non_noise - set(valid_ids),
            )
            conn.execute(
                'INSERT INTO logical_chunks VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (
                    new_cid, book_key, block_id, 99999,
                    rebuilt['chunk_type'], rebuilt['label'], rebuilt['title'],
                    rebuilt['start_page'], rebuilt['end_page'],
                    json.dumps(rebuilt['atom_ids'], ensure_ascii=False),
                    json.dumps(rebuilt['parts'], ensure_ascii=False),
                    json.dumps(rebuilt['regions'], ensure_ascii=False),
                    rebuilt['md_text'], rebuilt['plain_text'],
                    '{}', 'edited', '', '[]', 'manual', ts,
                ),
            )
        elif isinstance(manual_region, dict):
            rel_page = int(manual_region.get('rel_page') or 1)
            if rel_page < 1 or rel_page > int(blk['page_count'] or 1):
                raise ValueError('页码超出当前章节块范围')
            bbox = _validate_bbox_norm(manual_region.get('bbox_norm'))
            reg = dict(rel_page=rel_page, pdf_page=int(blk['pdf_start']) + rel_page - 1, col=0, bbox_norm=bbox)
            conn.execute(
                'INSERT INTO logical_chunks VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (
                    new_cid, book_key, block_id, 99999,
                    chunk_type, (label or '').strip() or '手绘块', (title or '').strip(),
                    rel_page, rel_page,
                    '[]', '[]', json.dumps([reg], ensure_ascii=False),
                    '', '', '{}', 'edited', '', '[]', 'manual', ts,
                ),
            )
        else:
            raise ValueError('创建组块须提供 atom_ids 或 manual_region')

        _renumber_block_chunks_by_pos(conn, book_key, block_id)
        item, summary = _chunk_response_for_id(conn, new_cid, book_key, block_id)
        return dict(ok=True, item=item, summary=summary)


def merge_many_chunks(chunk_ids, ocr_dir=None):
    from . import logical_chunker
    ids = list(dict.fromkeys(str(c) for c in (chunk_ids or []) if c))
    if len(ids) < 2:
        raise ValueError('至少需要选择 2 个组块进行合并')
    ts = now()
    with connect(ocr_dir) as conn:
        placeholders = ','.join('?' for _ in ids)
        rows = list(conn.execute(f'SELECT * FROM logical_chunks WHERE chunk_id IN ({placeholders})', ids))
        if len(rows) != len(ids):
            raise FileNotFoundError('部分待合并组块不存在')
        book_keys = {r['book_key'] for r in rows}
        block_ids = {r['block_id'] for r in rows}
        if len(book_keys) != 1 or len(block_ids) != 1:
            raise ValueError('只能合并同一章节块内的逻辑组块')
        book_key = next(iter(book_keys))
        block_id = next(iter(block_ids))
        rows.sort(key=lambda r: (r['seq_in_block'], r['chunk_id']))
        target = rows[0]
        others = rows[1:]
        remove_ids = [r['chunk_id'] for r in others]

        rule = logical_chunker.rule_for_book(book_key)
        layout_mode = rule.get('layout_mode') or 'single'
        _, _, atoms_by_id, all_rows = _load_block_chunk_context(conn, book_key, block_id)

        merged_atom_ids = []
        merged_parts = []
        manual_regions = []
        for r in rows:
            aids = _parse_json_safe(r['atom_ids_json'], [])
            if aids:
                merged_atom_ids.extend(aids)
                merged_parts.extend(_parse_json_safe(r['parts_json'], []))
            else:
                manual_regions.extend(_parse_json_safe(r['regions_json'], []))
        merged_atom_ids = sorted(set(merged_atom_ids))
        other_non_noise = set()
        drop_set = {r['chunk_id'] for r in rows}
        for r in all_rows:
            if r['chunk_id'] in drop_set or r['chunk_type'] == 'noise':
                continue
            other_non_noise.update(_parse_json_safe(r['atom_ids_json'], []))

        if merged_atom_ids:
            rebuilt = logical_chunker.rebuild_chunk_from_atoms(
                atoms_by_id, merged_atom_ids, parts=merged_parts,
                chunk_type=target['chunk_type'],
                label=target['label'],
                title=target['title'] or next((r['title'] for r in others if r['title']), ''),
                layout_mode=layout_mode,
                other_atom_ids=other_non_noise,
            )
            regions = rebuilt['regions'] + manual_regions
            start_p = min((int(reg['rel_page']) for reg in regions), default=rebuilt['start_page'])
            end_p = max((int(reg['rel_page']) for reg in regions), default=rebuilt['end_page'])
            md_text = rebuilt['md_text']
            plain_text = rebuilt['plain_text']
            parts_out = rebuilt['parts']
            title_out = rebuilt['title']
        else:
            regions = manual_regions
            start_p = min((int(reg['rel_page']) for reg in regions), default=target['start_page'])
            end_p = max((int(reg['rel_page']) for reg in regions), default=target['end_page'])
            md_text = target['md_text']
            plain_text = target['plain_text']
            parts_out = []
            title_out = target['title'] or next((r['title'] for r in others if r['title']), '')

        merged_note = ' / '.join(dict.fromkeys(x for x in (r['review_note'] for r in rows) if x))
        conn.execute(
            'UPDATE logical_chunks SET title=?, start_page=?, end_page=?, atom_ids_json=?, parts_json=?, '
            'regions_json=?, md_text=?, plain_text=?, review_status=?, review_note=?, updated_at=? WHERE chunk_id=?',
            (
                title_out, start_p, end_p,
                json.dumps(merged_atom_ids, ensure_ascii=False),
                json.dumps(parts_out, ensure_ascii=False),
                json.dumps(regions, ensure_ascii=False),
                md_text, plain_text, 'edited', merged_note, ts, target['chunk_id'],
            ),
        )
        rem_ph = ','.join('?' for _ in remove_ids)
        conn.execute(f'DELETE FROM logical_chunks WHERE chunk_id IN ({rem_ph})', remove_ids)
        _renumber_block_chunks(conn, book_key, block_id)
        item, summary = _chunk_response_for_id(conn, target['chunk_id'], book_key, block_id)
        return dict(ok=True, item=item, removed_chunk_ids=remove_ids, summary=summary)


def append_atoms_to_chunk(chunk_id, atom_ids, ocr_dir=None):
    from . import logical_chunker
    add_ids = sorted({int(a) for a in (atom_ids or [])})
    if not add_ids:
        raise ValueError('请先选择要并入的原子')
    ts = now()
    with connect(ocr_dir) as conn:
        row = conn.execute('SELECT * FROM logical_chunks WHERE chunk_id=?', (chunk_id,)).fetchone()
        if not row:
            raise FileNotFoundError(f'逻辑组块不存在：{chunk_id}')
        book_key, block_id = row['book_key'], row['block_id']
        rule = logical_chunker.rule_for_book(book_key)
        layout_mode = rule.get('layout_mode') or 'single'
        _detach_atoms_from_other_chunks(conn, book_key, block_id, set(add_ids), chunk_id, layout_mode, ts)
        _, _, atoms_by_id, all_rows = _load_block_chunk_context(conn, book_key, block_id)
        cur_ids = _parse_json_safe(row['atom_ids_json'], [])
        manual_regs = _parse_json_safe(row['regions_json'], []) if not cur_ids else []
        merged_ids = sorted({a for a in set(cur_ids) | set(add_ids) if a in atoms_by_id})
        other_non_noise = set()
        for r in all_rows:
            if r['chunk_id'] == chunk_id or r['chunk_type'] == 'noise':
                continue
            other_non_noise.update(_parse_json_safe(r['atom_ids_json'], []))
        rebuilt = logical_chunker.rebuild_chunk_from_atoms(
            atoms_by_id, merged_ids, parts=_parse_json_safe(row['parts_json'], []),
            chunk_type=row['chunk_type'], label=row['label'], title=row['title'],
            layout_mode=layout_mode, other_atom_ids=other_non_noise,
        )
        regions = rebuilt['regions'] + manual_regs
        start_p = min((int(reg['rel_page']) for reg in regions), default=rebuilt['start_page'])
        end_p = max((int(reg['rel_page']) for reg in regions), default=rebuilt['end_page'])
        conn.execute(
            'UPDATE logical_chunks SET start_page=?, end_page=?, atom_ids_json=?, parts_json=?, regions_json=?, '
            'md_text=?, plain_text=?, review_status=?, updated_at=? WHERE chunk_id=?',
            (
                start_p, end_p,
                json.dumps(rebuilt['atom_ids'], ensure_ascii=False),
                json.dumps(rebuilt['parts'], ensure_ascii=False),
                json.dumps(regions, ensure_ascii=False),
                rebuilt['md_text'], rebuilt['plain_text'],
                'edited', ts, chunk_id,
            ),
        )
        _renumber_block_chunks(conn, book_key, block_id)
        item, summary = _chunk_response_for_id(conn, chunk_id, book_key, block_id)
        return dict(ok=True, item=item, summary=summary)


def delete_chunk(chunk_id, ocr_dir=None):
    with connect(ocr_dir) as conn:
        row = conn.execute('SELECT book_key, block_id FROM logical_chunks WHERE chunk_id=?', (chunk_id,)).fetchone()
        if not row:
            raise FileNotFoundError(f'逻辑组块不存在：{chunk_id}')
        conn.execute('DELETE FROM logical_chunks WHERE chunk_id=?', (chunk_id,))
        _renumber_block_chunks(conn, row['book_key'], row['block_id'])
        summary = _book_chunk_summary_conn(conn, row['book_key'])
        return dict(ok=True, deleted_chunk_id=chunk_id, summary=summary)
