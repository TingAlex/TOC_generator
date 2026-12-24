"""Extract OCR units and atoms, ingest blocks and identify companion books."""
import hashlib
import json
import re
from difflib import SequenceMatcher

from .. import qa_profiles
from .schema import DEFAULT_BOOK_PAIRS, _title, connect, now, root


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
    from .. import library, split
    from ..ocr_batch import book_slug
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
