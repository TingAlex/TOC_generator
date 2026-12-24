"""Expert cards, OCR status, search and block signals."""
import ctypes
import json
import os
from collections import defaultdict

from .qa_review import _unit_row
from .schema import _title, connect, now, root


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
