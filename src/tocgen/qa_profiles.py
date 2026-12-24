"""Declarative per-series book profiles for QA unit extraction & matching (stdlib only)."""
from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
import re

PROFILES_PATH = Path(__file__).with_name('qa_profiles.json')

CIRCLED_MAP = {c: i + 1 for i, c in enumerate('①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳')}
CN_NUM = {
    '一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9, '十': 10,
    '十一': 11, '十二': 12, '十三': 13, '十四': 14, '十五': 15,
}


@lru_cache(maxsize=1)
def load_profiles() -> list[dict]:
    data = json.loads(PROFILES_PATH.read_text(encoding='utf-8'))
    return list(data.get('profiles') or [])


def profile_for_book(book_key: str) -> dict | None:
    if not book_key:
        return None
    for prof in load_profiles():
        for pat in prof.get('book_key_patterns') or []:
            if pat in book_key:
                return prof
    return None


def norm_label(raw: str, mode: str) -> tuple[str, int | None]:
    """Normalize a raw extracted question/answer label to a stable matching key."""
    s = re.sub(r'\s+', '', str(raw or '')).strip('.、．')
    if mode == 'bracket_int':
        if s in CIRCLED_MAP:
            n = CIRCLED_MAP[s]
            return f'【{n}】', n
        m = re.search(r'\d+', s)
        if m:
            n = int(m.group(0))
            return f'【{n}】', n
        return s, None
    if mode in ('int', 'int_or_circled'):
        if s in CIRCLED_MAP:
            n = CIRCLED_MAP[s]
            return str(n), n
        m = re.search(r'\d+', s)
        if m:
            n = int(m.group(0))
            return str(n), n
        return s, None
    if mode == 'prefix_example_int':
        m = re.search(r'\d+', s)
        if m:
            n = int(m.group(0))
            return f'例{n}', n
        return s, None
    if mode == 'prefix_lian_int':
        m = re.search(r'\d+', s)
        if m:
            n = int(m.group(0))
            return f'练{n}', n
        return s, None
    if mode == 'prefix_example_dotted':
        m = re.search(r'\d+(?:\.\d+)+', s)
        return (f'例{m.group(0)}', None) if m else (s, None)
    if mode == 'prefix_variant_dotted':
        m = re.search(r'\d+(?:\.\d+)+', s)
        return (f'变式{m.group(0)}', None) if m else (s, None)
    return s, None


def norm_section_key(text: str, key_re: str | None) -> str:
    if not text or not key_re:
        return ''
    m = re.search(key_re, text)
    if not m:
        return ''
    tok = re.sub(r'\s+', '', m.group(0))
    for cn, val in sorted(CN_NUM.items(), key=lambda x: -len(x[0])):
        tok = tok.replace(cn, str(val))
    return tok


def compute_block_topic_key(title: str, toc_path: list[str] | None, profile: dict | None) -> str:
    if not profile:
        return ''
    key_re = profile.get('appendix_topic_key_re')
    if not key_re:
        return ''
    parts = [str(x) for x in (toc_path or [])]
    joined = (title or '') + ' | ' + ' | '.join(parts)
    sk = norm_section_key(title or '', key_re) or norm_section_key(joined, key_re)
    if profile.get('appendix_part_re'):
        pk = norm_section_key(joined, profile.get('appendix_part_key_re') or profile['appendix_part_re'])
        if pk and sk:
            return f'{pk}::{sk}'
    return sk


def infer_initial_macro(title: str, toc_path: list[str] | None, profile: dict | None) -> str:
    macro_defs = (profile or {}).get('macro_sections')
    if not macro_defs:
        return 'default'
    candidates = list(reversed([str(x) for x in (toc_path or [])])) + [title or '']
    for cand in candidates:
        cstr = cand.strip()
        for d in macro_defs:
            if re.search(d['pattern'], cstr):
                return d['name']
    return 'preface'


def extract_balanced_source_meta(text: str) -> dict:
    """Balanced-paren exam source parser handling nested parens like （2020·上海（春）·1·★）."""
    if not text:
        return {}
    head = text[:160]
    m_open = re.search(r'[\(\（\[\【]', head)
    tag = ''
    if m_open:
        sub = head[m_open.start():]
        depth = 0
        for idx, ch in enumerate(sub):
            if ch in '（([':
                depth += 1
            elif ch in '）)]':
                depth -= 1
                if depth == 0:
                    tag = sub[:idx + 1]
                    break
            elif ch == '【' and idx == 0:
                end = sub.find('】')
                if end > 0:
                    tag = sub[:end + 1]
                break
        if not tag:
            first_ln = sub.splitlines()[0]
            if re.search(r'(?:19|20)\d\d', first_ln):
                tag = first_ln[:60]
    if not tag:
        return {}
    ym = re.search(r'((?:19|20)\d{2})', tag)
    if not ym:
        return {}
    year = ym.group(1)
    inner = tag[1:-1] if len(tag) >= 2 and tag[-1] in ')）]】' else tag[1:]
    stars = tag.count('★')
    # Remove trailing stars/dots for clean exam_source
    cleaned = re.sub(r'[·•．.\s]*★+.*$', '', inner).strip('·•．. ')
    # Remove leading year if at start
    src = re.sub(r'^' + re.escape(year) + r'[年·•．.\s]*', '', cleaned).strip('·•．. ')
    if not src:
        src = cleaned
    return dict(year=year, exam_source=src[:80], stars=stars)
