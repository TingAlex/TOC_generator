"""Logical chunks, reviews, page overlays and region editing."""
import hashlib
import json

from .schema import _parse_json_safe, _title, connect, now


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
    from .. import logical_chunker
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
    from .. import logical_chunker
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
    from .. import logical_chunker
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
    from .. import logical_chunker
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
    from .. import logical_chunker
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
    from .. import logical_chunker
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
    from .. import logical_chunker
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
    from .. import logical_chunker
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
