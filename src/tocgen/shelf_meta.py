"""Shelf metadata: star markers and main/companion book relations.

Stored separately from book_catalog.json so catalog.validate_profile keeps its
exact 8-field contract intact.
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from . import _lock, catalog, paths, split_plan

LOCK = threading.RLock()

COMPANION_KINDS = ('practice', 'supplement', 'answer')
_KIND_ORDER = {k: i for i, k in enumerate(COMPANION_KINDS)}
_ANSWER_SUFFIX_RE = re.compile(r'(?:参考)?答案(?:\s*\d+|册|解析)?$')


def shelf_meta_path() -> Path:
    return paths.books_work() / 'shelf_meta.json'


def load_shelf_meta() -> dict:
    p = shelf_meta_path()
    if not p.is_file():
        return {'version': 1, 'books': {}}
    try:
        data = json.loads(p.read_text(encoding='utf-8-sig'))
        if not isinstance(data, dict) or not isinstance(data.get('books'), dict):
            return {'version': 1, 'books': {}}
        return {'version': 1, 'books': dict(data['books'])}
    except (OSError, ValueError):
        return {'version': 1, 'books': {}}


def _save_shelf_meta(data: dict) -> dict:
    payload = {'version': 1, 'books': data.get('books') or {}}
    content = (json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=2) + '\n').encode('utf-8')
    with LOCK, _lock.file_lock(shelf_meta_path()):
        split_plan._atomic_write(shelf_meta_path(), content)
    return payload


def infer_default_relations(book_keys: list[str], profiles: dict[str, dict] | None = None) -> dict[str, dict]:
    """Infer default parent -> companion bindings (answer books, i练习, 狂K重难点)."""
    key_set = set(book_keys)
    relations: dict[str, dict] = {}

    def _link(child: str, parent: str, kind: str, label: str):
        if child in key_set and parent in key_set and child != parent:
            relations[child] = {
                'parent_book_key': parent,
                'kind': kind,
                'label': label,
            }

    # Explicit known pairs
    _link(
        '2027数学真题分类全刷2000/2000题答案',
        '2027数学真题分类全刷2000/2027高考数学分类狂刷2000题主书',
        'answer',
        '答案册',
    )
    _link(
        '育甲-导数解题技巧分类精讲/导数解题技巧分类精讲-答案30',
        '育甲-导数解题技巧分类精讲/导数解题技巧分类精讲-178',
        'answer',
        '答案册',
    )
    _link(
        '2027高考必刷题数学/狂K重难点',
        '2027高考必刷题数学/主书',
        'supplement',
        '狂K重难点',
    )

    # 新高掌 i练习 -> 对应主书
    for key in book_keys:
        m = re.match(r'^(新高掌（2026版3\+3）/新高掌)i练习-(.+)$', key)
        if m:
            parent = f'{m.group(1)}-{m.group(2)}'
            _link(key, parent, 'practice', 'i练习')

    # Generic same-directory fallback for answer books when directory has exactly 1 main book
    by_dir: dict[str, list[str]] = {}
    for key in book_keys:
        if '/' not in key:
            continue
        parent_dir = key.rpartition('/')[0]
        by_dir.setdefault(parent_dir, []).append(key)

    for parent_dir, members in by_dir.items():
        if len(members) < 2:
            continue
        def _is_ans(k: str) -> bool:
            prof = (profiles or {}).get(k) or {}
            if prof.get('role') == 'answer':
                return True
            return bool(_ANSWER_SUFFIX_RE.search(k.rsplit('/', 1)[-1]))

        mains = [k for k in members if not _is_ans(k) and k not in relations]
        if len(mains) != 1:
            continue
        main_key = mains[0]
        for k in members:
            if k in relations or k == main_key:
                continue
            if _is_ans(k):
                _link(k, main_key, 'answer', '答案册')

    return relations


def resolve_effective_meta(book_keys: list[str], profiles: dict[str, dict] | None = None) -> dict[str, dict]:
    """Merge inferred defaults with persisted user overrides in shelf_meta.json."""
    defaults = infer_default_relations(book_keys, profiles)
    stored = load_shelf_meta().get('books') or {}
    key_set = set(book_keys)
    out: dict[str, dict] = {}
    for key in book_keys:
        ov = stored.get(key) if isinstance(stored.get(key), dict) else {}
        starred = bool(ov.get('starred', False))
        parent = None
        kind = None
        label = ''
        if ov.get('detached') is True:
            parent = None
        elif 'parent_book_key' in ov and ov.get('parent_book_key'):
            cand = str(ov['parent_book_key'])
            if cand in key_set and cand != key:
                parent = cand
                kind = ov.get('companion_kind') if ov.get('companion_kind') in COMPANION_KINDS else 'supplement'
                label = str(ov.get('companion_label') or '').strip() or _default_label(kind, key)
        elif key in defaults:
            rel = defaults[key]
            parent = rel['parent_book_key']
            kind = rel['kind']
            label = rel['label']
        out[key] = {
            'starred': starred,
            'parent_book_key': parent,
            'companion_kind': kind,
            'companion_label': label,
        }

    # Break any accidental cycles or chains (only 1-level parent->companion nesting)
    for key, meta in out.items():
        p = meta['parent_book_key']
        if not p:
            continue
        if out.get(p, {}).get('parent_book_key') is not None:
            seen = {key}
            cur = p
            while cur and cur not in seen and out.get(cur, {}).get('parent_book_key'):
                seen.add(cur)
                cur = out[cur]['parent_book_key']
            if cur in seen:
                meta['parent_book_key'] = None
                meta['companion_kind'] = None
                meta['companion_label'] = ''
            else:
                meta['parent_book_key'] = cur
    return out


def _default_label(kind: str, book_key: str) -> str:
    if kind == 'answer':
        return '答案册'
    if kind == 'practice':
        return '练习册'
    title = book_key.rsplit('/', 1)[-1]
    return title[:12]


def update_shelf_meta(
    book_key: str,
    *,
    starred: bool | None = None,
    parent_book_key: str | None = ...,  # type: ignore[assignment]
    companion_kind: str | None = None,
    companion_label: str | None = None,
) -> dict:
    """Persist user overrides for a book's star flag and/or parent companion link."""
    key = catalog.validate_key(book_key)
    active = catalog.active_books()
    if key not in active:
        raise FileNotFoundError('书籍不存在或已归档')

    with LOCK, _lock.file_lock(shelf_meta_path()):
        data = load_shelf_meta()
        cur = dict(data['books'].get(key) or {})
        if starred is not None:
            if not isinstance(starred, bool):
                raise ValueError('starred 须为布尔值')
            cur['starred'] = starred
        if parent_book_key is not ...:
            if parent_book_key is None or str(parent_book_key).strip() == '':
                cur.pop('parent_book_key', None)
                cur.pop('companion_kind', None)
                cur.pop('companion_label', None)
                cur['detached'] = True
            else:
                parent_key = catalog.validate_key(str(parent_book_key))
                if parent_key not in active:
                    raise FileNotFoundError(f'目标主书不存在或已归档：{parent_key}')
                if parent_key == key:
                    raise ValueError('不能将书籍收纳到自身名下')
                # Reject direct/indirect cycle
                eff = resolve_effective_meta(active)
                cursor = parent_key
                visited = {key}
                while cursor:
                    if cursor in visited:
                        raise ValueError('主从关系不能形成循环')
                    visited.add(cursor)
                    cursor = eff.get(cursor, {}).get('parent_book_key') or ''
                kind = companion_kind if companion_kind in COMPANION_KINDS else cur.get('companion_kind') or 'supplement'
                lbl = (companion_label if companion_label is not None else cur.get('companion_label') or '').strip()
                cur['parent_book_key'] = parent_key
                cur['companion_kind'] = kind
                cur['companion_label'] = lbl or _default_label(kind, key)
                cur.pop('detached', None)
        else:
            if companion_kind is not None:
                if companion_kind not in COMPANION_KINDS:
                    raise ValueError('companion_kind 非法')
                cur['companion_kind'] = companion_kind
            if companion_label is not None:
                cur['companion_label'] = str(companion_label).strip()
        data['books'][key] = cur
        _save_shelf_meta(data)

    eff = resolve_effective_meta(active)
    return {'ok': True, 'book_key': key, **eff[key]}


def _empty_stats() -> dict:
    return {
        'curated_chunks': 0,
        'starred_chunks': 0,
        'curated_pages': 0,
        'paired_questions': 0,
    }


def enrich_books_with_shelf_meta(
    books: list[dict],
    box_stats_by_book: dict[str, dict] | None = None,
) -> list[dict]:
    """Attach starred, parent/companion links, and curation stats to book dicts."""
    keys = [b['book_key'] for b in books]
    profiles = {b['book_key']: b.get('profile') or {} for b in books}
    meta_map = resolve_effective_meta(keys, profiles)
    by_key = {b['book_key']: b for b in books}

    children_by_parent: dict[str, list[dict]] = {}
    for b in books:
        key = b['book_key']
        m = meta_map[key]
        parent = m['parent_book_key']
        if parent and parent in by_key:
            children_by_parent.setdefault(parent, []).append({
                'book_key': key,
                'title': b.get('title') or key.rsplit('/', 1)[-1],
                'kind': m['companion_kind'] or 'supplement',
                'label': m['companion_label'] or _default_label(m['companion_kind'] or 'supplement', key),
                'has_source_pdf': bool(b.get('has_source_pdf', True)),
                'total_pages': b.get('total_pages'),
                'block_count': b.get('block_count'),
            })

    for items in children_by_parent.values():
        items.sort(key=lambda c: (_KIND_ORDER.get(c['kind'], 9), c['title']))

    enriched = []
    for b in books:
        key = b['book_key']
        m = meta_map[key]
        stats = dict(_empty_stats(), **((box_stats_by_book or {}).get(key) or {}))
        copy_b = dict(b)
        copy_b['starred'] = m['starred']
        copy_b['parent_book_key'] = m['parent_book_key']
        copy_b['companion_kind'] = m['companion_kind']
        copy_b['companion_label'] = m['companion_label']
        copy_b['companions'] = children_by_parent.get(key, [])
        copy_b['box_stats'] = stats
        enriched.append(copy_b)
    return enriched
