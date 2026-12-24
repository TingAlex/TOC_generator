"""Match question and answer units and manage manual review and region edits."""
import hashlib
import json
import re
from collections import Counter, defaultdict

from .. import qa_profiles
from .chunks import _validate_bbox_norm
from .ingest import (
    SOLUTION, _is_answer_book, chapter, corresponding_block, extract_entries,
    ingest_book_blocks, page_texts, paired_books,
)
from .schema import _title, connect, now, root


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


def save_qa_unit_regions(book_key, block_id, regions, *, unit_id=None, unit_kind='question', label='', ocr_dir=None):
    from .. import library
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
