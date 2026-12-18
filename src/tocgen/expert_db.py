"""Local, incremental OCR knowledge store. No GPU runtime is imported here."""
import ctypes
import hashlib
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path

from . import paths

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
            # Map split markers cleanly to text slices from block_content if possible.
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

    # Text fallback splitting inside block_content (for inline blocks or when ocr_lines is absent).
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


def _parse_unit_meta(text, unit_kind, is_inline_pair=False, section=''):
    m = re.search(r'[（(](20\d\d)[·．.]([^★)）]+?)(?:[·．.](★+))?[)）]', text or '')
    return dict(
        year=m[1] if m else '',
        exam_source=m[2].strip('·．. ') if m else '',
        stars=len(m[3]) if m and m[3] else (text.count('★') if '★' in (text or '')[:120] else 0),
        is_inline_pair=bool(is_inline_pair),
        section=section,
    )


def _append_region(regions, rel_page, pdf_page, bbox, width, height):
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


def _extract_block_units(book_key, b, page_records, *, has_companion=False):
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
                kept = []
                for item in items:
                    if item.get('block_label') in {'header', 'footer', 'header_image', 'footer_image', 'number'}:
                        continue
                    bbox = item.get('block_bbox')
                    if bbox and data.get('width', 0) > 0 and data.get('height', 0) > 0:
                        cx = (bbox[0]+bbox[2])/(2*data['width'])
                        cy = (bbox[1]+bbox[3])/(2*data['height'])
                        if any(x0 <= cx <= x1 and y0 <= cy <= y1 for x0,y0,x1,y1 in rects):
                            continue
                    kept.append(item)
                kept.sort(key=lambda i: (i.get('block_order') is None,
                    i.get('block_order') if i.get('block_order') is not None else 9999,
                    (i.get('block_bbox') or [0,0])[1], (i.get('block_bbox') or [0,0])[0]))
                texts.append(f'<!-- page: {rel} -->\n' + '\n'.join(str(i.get('block_content', '')) for i in kept))
                done += 1
                page_records.append((rel, p, int(data.get('width') or 0), int(data.get('height') or 0),
                                     kept, data.get('ocr_lines') or []))
            md = '\n\n'.join(texts)
            plain = re.sub(r'<!--.*?-->', '', md, flags=re.S)
            conn.execute('INSERT OR REPLACE INTO blocks_ocr VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                (book_key, b['block_id'], b['title'], json.dumps(b.get('toc_path', []), ensure_ascii=False),
                 b['pdf_start'], b['pdf_end'], b['page_count'], done, md, plain, len(plain), ts))
            conn.execute('DELETE FROM blocks_fts WHERE book_key=? AND block_id=?', (book_key,b['block_id']))
            conn.execute('INSERT INTO blocks_fts VALUES(?,?,?,?)', (book_key,b['block_id'],b['title'],md))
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
    return [(int(parts[i]), parts[i+1]) for i in range(1,len(parts),2)] or [(1, md or '')]


LABEL = re.compile(
    r'【\s*\d{1,5}\s*】|大招示例|例\s*\d+|变式\s*\d+(?:[-—]\d+)?|第\s*\d+\s*题|^\s*(?:题型\s*\d+|\d{1,2}[.、．](?!\d)\s*\S)|20\d\d[·．.]\S+',
    re.M,
)
SOLUTION = re.compile(r'【?(?:解析|答案|详解)】?|解法[一二12]|分析[:：]')


def extract_entries(md):
    entries = []
    for page, text in page_texts(md):
        matches = list(LABEL.finditer(text))
        for i,m in enumerate(matches):
            label = re.sub(r'\s+', '', m.group()).strip()
            # Numeric labels exclude the first character of the question body.
            numeric = re.match(r'^(\d{1,2})[.、．]', label)
            if numeric:
                label = numeric[1]
            entries.append(dict(page=page, label=label, snippet=text[m.start():matches[i+1].start() if i+1<len(matches) else len(text)].strip()[:800]))
    return entries


def chapter(title):
    m = re.search(r'(?<!\d)(\d+(?:\.\d+)+)(?!\d)', title)
    return m[1] if m else ''


def paired_books(book_key, available, conn=None):
    pairs = list(conn.execute('SELECT ans_book_key FROM book_pairs WHERE q_book_key=?', (book_key,))) if conn else [(p[1],) for p in DEFAULT_BOOK_PAIRS if p[0] == book_key]
    result = [p[0] for p in pairs if p[0] in available]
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
    return max(ranked,key=lambda x:x[0])[1] if ranked and max(x[0] for x in ranked) >= .75 else None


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


def match_block_answers(book_key, block_id=None, ocr_dir=None):
    if not (root(ocr_dir)/'expert_library.db').is_file():
        return 0
    with connect(ocr_dir) as conn:
        all_rows = [dict(r) for r in conn.execute('SELECT * FROM blocks_ocr')]
        own = [r for r in all_rows if r['book_key'] == book_key]
        companions = paired_books(book_key, {r['book_key'] for r in all_rows}, conn)
        all_units = [_unit_row(r) for r in conn.execute('SELECT * FROM qa_units ORDER BY book_key, block_id, seq_in_block')]
        units_by_block = {}
        for u in all_units:
            units_by_block.setdefault((u['book_key'], u['block_id'], u['unit_kind']), []).append(u)
        total = 0
        ts = now()
        for q in own:
            if block_id is not None and q['block_id'] != block_id:
                continue
            conn.execute('DELETE FROM qa_links WHERE q_book_key=? AND q_block_id=?', (book_key,q['block_id']))
            if _is_answer_book(book_key, q['title']):
                continue
            q_units = units_by_block.get((book_key, q['block_id'], 'question'), [])
            a_inline_units = units_by_block.get((book_key, q['block_id'], 'answer'), [])
            questions = extract_entries(q['md_text'])
            links = []  # (label, q_page, q_snip, ans_bk, ans_bid, ans_page, ans_snip, conf, method, q_uid, a_uid, q_regs, a_regs)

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
                        links.append((qu['label'], qu['start_page'], qu['plain_text'][:800],
                                      ans_block['book_key'], ans_block['block_id'], au['start_page'], au['plain_text'][:800],
                                      .96 if exact else .84, method, qu['unit_id'], au['unit_id'], qu['regions'], au['regions']))
                        matched_any = True
                return matched_any

            def align(ans, method):
                entries = extract_entries(ans['md_text'])
                section_matched = True
                if method == 'trailing_answer_block':
                    code = chapter(q['title'])
                    # Restrict a shared answer chapter to the matching section before extracting labels.
                    if code:
                        selected, active = [], False
                        for page,text in page_texts(ans['md_text']):
                            for line in text.splitlines():
                                found = chapter(line)
                                if found:
                                    active = found == code
                                if active:
                                    selected.append(f'<!-- page: {page} -->\n{line}')
                        section_matched = bool(selected)
                        entries = extract_entries('\n'.join(selected)) if selected else []
                used = set()
                for i,entry in enumerate(questions):
                    hit = next((j for j,a in enumerate(entries) if j not in used and a['label'] == entry['label']), None)
                    exact = hit is not None
                    if hit is None and len(entries) == len(questions) and i not in used:
                        hit = i
                    if hit is not None:
                        used.add(hit)
                        a = entries[hit]
                        links.append((entry['label'], entry['page'], entry['snippet'],
                                      ans['book_key'], ans['block_id'], a['page'], a['snippet'],
                                      .94 if exact else .8, method, None, None, None, None))
                if not links and section_matched and ans['ocr_done_pages'] and q['ocr_done_pages']:
                    ap = page_texts(ans['md_text'])[0][0]
                    qp = page_texts(q['md_text'])[0][0]
                    links.append(('章节', qp, q['plain_text'][:300], ans['book_key'], ans['block_id'],
                                  ap, ans['plain_text'][:300], .72, method, None, None, None, None))

            # Layer 1: Companion book (unit-to-unit first, text fallback second)
            for key in companions:
                ans = corresponding_block(q, [r for r in all_rows if r['book_key'] == key])
                if ans:
                    a_units = units_by_block.get((key, ans['block_id'], 'answer'), [])
                    if not align_units(ans, a_units, 'companion_unit_exact'):
                        align(ans, 'companion_book_number')
                if links:
                    break
            # Layer 2: Inline solution units directly inside the same block (e.g. 例1 + 解析)
            if not links and q_units and a_inline_units:
                used = set()
                for qu in q_units:
                    hit = next((j for j, au in enumerate(a_inline_units) if j not in used and au['label'] == qu['label']), None)
                    if hit is not None:
                        used.add(hit)
                        au = a_inline_units[hit]
                        links.append((qu['label'], qu['start_page'], qu['plain_text'][:800],
                                      book_key, q['block_id'], au['start_page'], au['plain_text'][:800],
                                      .97, 'inline_unit_exact', qu['unit_id'], au['unit_id'], qu['regions'], au['regions']))
            # Layer 3: Trailing answer block in same book
            if not links:
                for ans in own:
                    if re.search(r'参考答案|习题答案|变式题.*答案', ans['title']):
                        a_units = units_by_block.get((book_key, ans['block_id'], 'answer'), [])
                        if not align_units(ans, a_units, 'trailing_unit_exact'):
                            align(ans, 'trailing_answer_block')
            if not links:
                pages = dict(page_texts(q['md_text']))
                for entry in questions:
                    ap = entry['page'] if SOLUTION.search(entry['snippet']) else entry['page']+1
                    if ap in pages and SOLUTION.search(entry['snippet'] if ap==entry['page'] else pages[ap].split('例')[0]):
                        links.append((entry['label'], entry['page'], entry['snippet'],
                                      q['book_key'], q['block_id'], ap, pages[ap][:800], .95, 'inline_solution',
                                      None, None, None, None))
            for lbl, qp, qs, abk, abid, ap, ans_s, conf, method, quid, auid, qregs, aregs in links:
                conn.execute('''INSERT INTO qa_links(q_book_key,q_block_id,q_label,q_page,q_snippet,ans_book_key,
                    ans_block_id,ans_page,ans_snippet,match_confidence,match_method,updated_at,q_unit_id,ans_unit_id,q_regions_json,ans_regions_json)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                    (book_key, q['block_id'], lbl, qp, qs, abk, abid, ap, ans_s, conf, method, ts,
                     quid, auid, json.dumps(qregs, ensure_ascii=False) if qregs is not None else None,
                     json.dumps(aregs, ensure_ascii=False) if aregs is not None else None))
            total += len(links)
    return total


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
        os.kill(pid,0)
        return True
    except (OSError, ValueError, TypeError, OverflowError):
        return False


def get_ocr_status(ocr_dir=None):
    result = dict(ok=True, model='PaddleOCR-VL-1.8', ocr_root=str(root(ocr_dir)), total_pages=0, done_pages=0,
        error_pages=0, priority_total=0, priority_done=0, running=False, pid=None, current_book='',
        current_page=0, avg_sec_per_page=0, updated_at=None)
    try:
        data = json.loads((root(ocr_dir)/'status.json').read_text(encoding='utf-8'))
        if isinstance(data,dict):
            result.update(data)
    except (OSError, ValueError):
        pass
    if result['running'] and not _alive(result.get('pid')):
        result['running'] = False
    return result


def upsert_expert_card(card, ocr_dir=None):
    fields = ['book_key','block_id','topic','role','difficulty','reading_order_rank','core_concepts_json','methods_json','summary','pitfall_notes','typical_problems_json','updated_at']
    data = dict(card)
    for key in ('core_concepts','methods','typical_problems'):
        data[key+'_json'] = json.dumps(data.get(key,[]),ensure_ascii=False)
    data['updated_at'] = now()
    with connect(ocr_dir) as conn:
        conn.execute('INSERT OR REPLACE INTO expert_cards VALUES('+','.join('?' for _ in fields)+')', [data.get(f) for f in fields])


def _card(row):
    result = dict(row)
    result['book_title'] = _title(result['book_key'])
    for key in ('core_concepts','methods','typical_problems'):
        result[key] = json.loads(result.pop(key+'_json') or '[]')
    return result


def list_expert_cards(topic=None, ocr_dir=None):
    if not (root(ocr_dir)/'expert_library.db').is_file():
        return dict(topic=topic or '',cards=[])
    with connect(ocr_dir) as conn:
        rows = conn.execute('''SELECT c.*, COALESCE(b.title,'') title, COALESCE(b.ocr_done_pages,0) ocr_done_pages,
          COALESCE(b.page_count,0) page_count, (SELECT COUNT(*) FROM qa_links q WHERE q.q_book_key=c.book_key AND q.q_block_id=c.block_id) qa_count
          FROM expert_cards c LEFT JOIN blocks_ocr b USING(book_key,block_id)
          WHERE (? IS NULL OR c.topic=?) ORDER BY c.reading_order_rank,c.book_key,c.block_id''',(topic,topic))
        return dict(topic=topic or '',cards=[_card(r) for r in rows])


def get_block_expert(book_key, block_id, ocr_dir=None):
    result = dict(book_key=book_key,block_id=block_id,title='',card=None,ocr=None,qa_links=[],units=[])
    if not (root(ocr_dir)/'expert_library.db').is_file():
        return result
    with connect(ocr_dir) as conn:
        b = conn.execute('SELECT * FROM blocks_ocr WHERE book_key=? AND block_id=?',(book_key,block_id)).fetchone()
        if b:
            result['title'] = b['title']
            result['ocr'] = dict(md_text=b['md_text'],done_pages=b['ocr_done_pages'],page_count=b['page_count'],char_count=b['char_count'],updated_at=b['updated_at'])
        row = conn.execute('''SELECT c.*, COALESCE(b.title,'') title, COALESCE(b.ocr_done_pages,0) ocr_done_pages,
          COALESCE(b.page_count,0) page_count,
          (SELECT COUNT(*) FROM qa_links q WHERE q.q_book_key=c.book_key AND q.q_block_id=c.block_id) qa_count
          FROM expert_cards c LEFT JOIN blocks_ocr b USING(book_key,block_id)
          WHERE c.book_key=? AND c.block_id=?''', (book_key, block_id)).fetchone()
        result['card'] = _card(row) if row else None
        if row and not result['title']:
            result['title'] = row['title']
        by_qu = {}
        for row in conn.execute('SELECT q_label,q_page,q_snippet,ans_book_key,ans_block_id,ans_page,ans_snippet,match_confidence,match_method,q_unit_id,ans_unit_id,q_regions_json,ans_regions_json FROM qa_links WHERE q_book_key=? AND q_block_id=? ORDER BY q_page,id',(book_key,block_id)):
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
    return result


def search_expert(q, topic=None, limit=30, ocr_dir=None):
    result = dict(query=q,hits=[])
    terms = q.split()
    if not terms or not (root(ocr_dir)/'expert_library.db').is_file():
        return result
    with connect(ocr_dir) as conn:
        params = []
        condition = []
        for term in terms:
            condition.append("(b.title LIKE ? ESCAPE '\\' OR b.plain_text LIKE ? ESCAPE '\\')")
            escaped = term.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')
            params.extend(['%'+escaped+'%']*2)
        fts = ' AND '.join('"'+t.replace('"','""')+'"' for t in terms)
        # UNION semantics preserve substring hits even when FTS returns some Chinese matches.
        where = '(('+' AND '.join(condition)+') OR EXISTS (SELECT 1 FROM blocks_fts f WHERE blocks_fts MATCH ? AND f.book_key=b.book_key AND f.block_id=b.block_id))'
        params.append(fts)
        if topic:
            where += ' AND c.topic=?'
            params.append(topic)
        params.append(max(1,min(int(limit),10000)))
        sql = '''SELECT b.*, c.topic, c.role, c.reading_order_rank,
            (c.book_key IS NOT NULL) has_expert_card,
            (SELECT COUNT(*) FROM qa_links q WHERE q.q_book_key=b.book_key AND q.q_block_id=b.block_id) qa_count
            FROM blocks_ocr b LEFT JOIN expert_cards c USING(book_key,block_id) WHERE '''+where+' ORDER BY c.reading_order_rank,b.book_key,b.block_id LIMIT ?'
        result['hits'] = [dict(r) | dict(book_title=_title(r['book_key'])) for r in conn.execute(sql,params)]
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
