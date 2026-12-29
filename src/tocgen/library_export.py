"""Chapter library export and disposable local search index."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import html
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import time
import fitz
from . import catalog, library, paths, shelf_meta, study

DEFAULT_LIBRARY_DIR = Path(r'C:\Users\tinga\OneDrive\高中数学教辅库')
DEFAULT_INDEX_DB = Path(os.environ.get('LOCALAPPDATA') or (Path.home() / 'AppData' / 'Local')) / 'OpusMathSearch' / 'math_search.db'
MANIFEST_FILENAME = '_manifest.json'
SCHEMA_VERSION = 1
_EXPORT_LOCK = threading.RLock()


def sanitize_block_filename(block_id: str, title: str) -> str:
    if not re.fullmatch(r'[\w-]+', block_id):
        raise ValueError('Invalid block id')
    safe_title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', title).strip('. ')[:90] or 'untitled'
    return f'{block_id}-{safe_title}.pdf'


def build_block_toc(block: dict, toc_items: list[dict]) -> list[list]:
    rows = [[1, str(block['title']).strip() or 'untitled', 1]]
    for item in toc_items:
        title = str(item.get('title') or '').strip()
        if item.get('block_uid') != block['block_uid'] or not title:
            continue
        page = max(1, min(int(block['page_count']), int(item['page'])-int(block['printed_start'])+1))
        if title == rows[0][1] and page == 1:
            continue
        level = max(2, min(int(item['level'])-int(block.get('level',1))+1, rows[-1][0]+1))
        rows.append([level,title,page])
    return rows


def _now():
    return datetime.now(timezone.utc).isoformat()


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), default=asdict)


def _replace(source, dest):
    for attempt in range(7):
        try:
            os.replace(source, dest)
            return
        except OSError:
            if attempt == 6:
                raise
            time.sleep(.025 * 2**attempt)


def _atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        _replace(name,path)
    finally:
        Path(name).unlink(missing_ok=True)


def _fast_update_index_fingerprints(index_db_path: Path, previous_blocks: list[dict], combined: list[dict]) -> dict | None:
    if not index_db_path.is_file() or len(previous_blocks) != len(combined):
        return None
    prev_map = {(b['book_key'], b['block_id']): b for b in previous_blocks}
    updates = []
    for b in combined:
        old = prev_map.get((b['book_key'], b['block_id']))
        if old is None:
            return None
        if {k: v for k, v in old.items() if k != 'fingerprint'} != {k: v for k, v in b.items() if k != 'fingerprint'}:
            return None
        if old.get('fingerprint') != b.get('fingerprint'):
            updates.append((b['fingerprint'], b['book_key'], b['block_id']))
    conn = sqlite3.connect(index_db_path, timeout=5.0)
    try:
        meta = dict(conn.execute('SELECT key, value FROM meta').fetchall())
        if int(meta.get('schema_version') or 0) != SCHEMA_VERSION or int(meta.get('block_count') or -1) != len(combined):
            return None
        with conn:
            if updates:
                conn.executemany('UPDATE blocks SET fingerprint=? WHERE book_key=? AND block_id=?', updates)
            conn.execute('INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)', ('built_at', _now()))
        return dict(
            block_count=int(meta.get('block_count') or len(combined)),
            ocr_block_count=int(meta.get('ocr_block_count') or 0),
            page_count=int(meta.get('page_count') or 0),
            companion_count=int(meta.get('companion_count') or 0),
            fast_updated=len(updates),
        )
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def export_library(output_dir=DEFAULT_LIBRARY_DIR, index_db_path=DEFAULT_INDEX_DB, *, books=None, workers=4, prune=False, dry_run=False, rebuild_index=True, index_only=False, skip_if_unchanged=False, fast_index=False) -> dict:
    with _EXPORT_LOCK:
        output_dir, index_db_path = Path(output_dir).resolve(), Path(index_db_path).resolve()
        manifest_path = output_dir / MANIFEST_FILENAME
        previous = json.loads(manifest_path.read_text(encoding='utf-8')) if manifest_path.exists() else dict(books={},blocks=[])
        summary = dict(
            book_count=0,
            block_count=0,
            written=0,
            skipped=0,
            pruned=0,
            written_items=[],
            pruned_items=[],
            changed_books=[],
            unchanged=False,
            errors=[],
            output_dir=str(output_dir),
            manifest_path=str(manifest_path),
            index_db_path=str(index_db_path),
            index_stats={},
            dry_run=dry_run,
        )
        if index_only:
            if not manifest_path.exists():
                raise FileNotFoundError(manifest_path)
            summary.update(book_count=len(previous['books']),block_count=len(previous['blocks']))
            if not dry_run:
                summary['index_stats'] = build_search_index(previous['blocks'],index_db_path,library_dir=output_dir)
            return summary
        active = catalog.active_books()
        selected = list(active)
        if books is not None:
            selected = []
            for needle in books:
                hits = [needle] if needle in active else [k for k in active if needle in k]
                if len(hits) != 1:
                    raise LookupError(f'{needle!r}: expected one active book, found {hits}')
                if hits[0] not in selected:
                    selected.append(hits[0])
        profiles = catalog.load_catalog()['books'].copy()
        for key in active:
            if key not in profiles:
                profiles[key] = catalog.infer_book_profile(key)
        metas = shelf_meta.resolve_effective_meta(active,profiles)
        old = {(b['book_key'],b['block_id']):b for b in previous['blocks']}
        def run(key):
            entries, written, skipped, written_items = [],0,0,[]
            blocks,items,masks = library._layout(key)
            source = paths.source_pdf(key)
            stat,p = source.stat(),profiles[key]
            names = set()
            with fitz.open(source) as src:
                for b in blocks:
                    name = sanitize_block_filename(b['block_id'],b['title'])
                    if name.casefold() in names:
                        raise ValueError(f'Duplicate filename: {name}')
                    names.add(name.casefold())
                    dest = paths.within(output_dir / Path(*key.split('/')) / name,output_dir)
                    sub_toc = build_block_toc(b,items)
                    fp = hashlib.sha256(_json([key,b['block_uid'],b['pdf_start'],b['pdf_end'],masks.get((b['seq']-1,'start')),masks.get((b['seq']-1,'end')),sub_toc,stat.st_mtime_ns,stat.st_size]).encode()).hexdigest()
                    rel = dest.relative_to(output_dir).as_posix()
                    entry = dict(b,book_key=key,book_title=p['title'],series=p['series'],role=p['role'],role_order=catalog.ROLE_ORDER[p['role']],stage_label=library.STAGES[p['role']],difficulty=p['difficulty'],topics_json=_json(p['topics']),**metas[key],pdf_path=str(dest),rel_path=rel,fingerprint=fp)
                    prior = old.get((key,b['block_id']),{})
                    if dest.is_file() and prior.get('fingerprint') == fp and prior.get('rel_path') == rel:
                        skipped += 1
                    else:
                        if not dry_run:
                            with fitz.open() as tmp:
                                tmp.insert_pdf(src,from_page=b['pdf_start']-1,to_page=b['pdf_end']-1)
                                library._apply(tmp,b,masks)
                                tmp.set_toc(sub_toc)
                                data = tmp.tobytes(garbage=3,deflate=True)
                            _atomic(dest,data)
                        written += 1
                        written_items.append(dict(
                            book_key=key,
                            block_id=b['block_id'],
                            title=b['title'],
                            rel_path=rel,
                            action='updated' if (prior or dest.is_file()) else 'added',
                        ))
                    entries.append(entry)
            return entries,written,skipped,written_items
        results = {}
        with ThreadPoolExecutor(max_workers=max(1,workers)) as pool:
            futures = [(key,pool.submit(run,key)) for key in selected]
            for key,future in futures:
                try:
                    entries,written,skipped,written_items = future.result()
                    results[key] = entries
                    summary['written'] += written
                    summary['skipped'] += skipped
                    summary['written_items'].extend(written_items)
                except Exception as exc:
                    summary['errors'].append(dict(book_key=key,error=str(exc)))
        combined = [b for b in previous['blocks'] if b['book_key'] not in results and (books is not None or b['book_key'] in selected)]
        combined += [b for entries in results.values() for b in entries]
        combined.sort(key=lambda b:(b['book_key'],b['block_id']))
        if prune:
            current = {b['rel_path'] for b in combined}
            for b in previous['blocks']:
                if books is not None and b['book_key'] not in results:
                    continue
                if b['rel_path'] not in current:
                    dest = paths.within(output_dir / b['rel_path'],output_dir)
                    if dest.suffix.lower() == '.pdf' and dest.is_file():
                        if not dry_run:
                            dest.unlink()
                        summary['pruned'] += 1
                        summary['pruned_items'].append(dict(
                            book_key=b['book_key'],
                            block_id=b['block_id'],
                            title=b.get('title', ''),
                            rel_path=b['rel_path'],
                        ))
        summary['written_items'].sort(key=lambda i:(i['book_key'],i['block_id']))
        summary['pruned_items'].sort(key=lambda i:(i['book_key'],i['block_id']))
        summary['changed_books'] = sorted({i['book_key'] for i in summary['written_items']} | {i['book_key'] for i in summary['pruned_items']})
        book_map = {k:profiles.get(k,previous['books'].get(k,{})) for k in sorted({b['book_key'] for b in combined})}
        summary.update(book_count=len(book_map),block_count=len(combined))
        if not dry_run:
            no_changes = (
                skip_if_unchanged
                and summary['written'] == 0
                and summary['pruned'] == 0
                and not summary['errors']
                and manifest_path.exists()
                and (not rebuild_index or index_db_path.exists())
            )
            if no_changes:
                summary['unchanged'] = True
            else:
                _atomic(manifest_path,(_json(dict(version=1,generated_at=_now(),library_dir=str(output_dir),books=book_map,blocks=combined))+'\n').encode())
                if rebuild_index:
                    fast = _fast_update_index_fingerprints(index_db_path, previous['blocks'], combined) if fast_index else None
                    summary['index_stats'] = fast if fast is not None else build_search_index(combined,index_db_path,library_dir=output_dir)
        return summary


def _read_ocr(path):
    result = {}
    if not path.is_file():
        return result
    conn = sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)
    conn.row_factory = sqlite3.Row
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in ('blocks_ocr','expert_cards','qa_links','book_pairs'):
            result[table] = [dict(r) for r in conn.execute(f'SELECT * FROM {table}')] if table in tables else []
    finally:
        conn.close()
    return result


def build_search_index(manifest_blocks: list[dict], index_db_path: Path = DEFAULT_INDEX_DB, *, library_dir: Path | None = None, ocr_db_path: Path | None = None) -> dict:
    from .expert.ingest import corresponding_block
    index_db_path = Path(index_db_path)
    ocr = _read_ocr(Path(ocr_db_path) if ocr_db_path is not None else paths.ocr_db_path())
    records = {(r['book_key'],r['block_id']):r for r in ocr.get('blocks_ocr',[])}
    cards = {(r['book_key'],r['block_id']) for r in ocr.get('expert_cards',[])}
    index_db_path.parent.mkdir(parents=True,exist_ok=True)
    fd,name = tempfile.mkstemp(dir=index_db_path.parent,suffix='.db')
    os.close(fd)
    conn = sqlite3.connect(name)
    try:
        texts = 'book_key book_title series role stage_label topics_json block_id block_uid title toc_path sub_headings pdf_path rel_path plain_text fingerprint'.split()
        ints = 'role_order difficulty starred seq printed_start printed_end page_count ocr_done_pages has_expert_card qa_count'.split()
        nullable = ['parent_book_key','companion_kind','companion_label']
        fields = texts+ints+nullable
        conn.execute('CREATE TABLE blocks ('+','.join([f'{f} TEXT NOT NULL' for f in texts]+[f'{f} INTEGER NOT NULL' for f in ints]+[f'{f} TEXT' for f in nullable])+',PRIMARY KEY(book_key,block_id))')
        conn.executescript('''
CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT);
CREATE TABLE pages(id INTEGER PRIMARY KEY AUTOINCREMENT,book_key TEXT NOT NULL,block_id TEXT NOT NULL,rel_page INTEGER NOT NULL,printed_page INTEGER NOT NULL,kind TEXT NOT NULL,text TEXT NOT NULL);
CREATE TABLE companions(book_key TEXT NOT NULL,block_id TEXT NOT NULL,companion_book_key TEXT NOT NULL,companion_kind TEXT NOT NULL,companion_label TEXT NOT NULL,companion_block_id TEXT NOT NULL,companion_pdf_path TEXT NOT NULL,score REAL NOT NULL);
CREATE VIRTUAL TABLE blocks_fts USING fts5(book_key UNINDEXED,block_id UNINDEXED,book_title,title,toc_path,sub_headings,plain_text,tokenize='trigram');
CREATE VIRTUAL TABLE pages_fts USING fts5(page_id UNINDEXED,book_key UNINDEXED,block_id UNINDEXED,text,tokenize='trigram');
CREATE INDEX idx_blocks_pdf_path ON blocks(pdf_path);
CREATE INDEX idx_blocks_parent ON blocks(parent_book_key);
CREATE INDEX idx_pages_block ON pages(book_key,block_id);
CREATE INDEX idx_companions_src ON companions(book_key,block_id);
CREATE INDEX idx_companions_dst ON companions(companion_book_key,companion_block_id);
''')
        ocr_count,grouped = 0,{}
        for b in manifest_blocks:
            key,bid = b['book_key'],b['block_id']
            grouped.setdefault(key,[]).append(b)
            r = records.get((key,bid),{})
            parts = re.split(r'<!--\s*page:\s*(\d+)\s*-->',r.get('md_text') or '')
            pages = zip(parts[1::2],parts[2::2]) if len(parts)>1 else [('1',parts[0])]
            clean_pages = []
            for num,raw in pages:
                text = html.unescape(re.sub(r'<[^>]+>',' ',raw)).strip()
                if not text:
                    continue
                rel = max(1,min(b['page_count'],int(num)))
                clean_pages.append(text)
                cur = conn.execute('INSERT INTO pages(book_key,block_id,rel_page,printed_page,kind,text) VALUES(?,?,?,?,?,?)',(key,bid,rel,b['printed_start']+rel-1,study.category(text[:120],study.category(b['title'])),text))
                conn.execute('INSERT INTO pages_fts VALUES(?,?,?,?)',(cur.lastrowid,key,bid,text))
            ocr_count += bool(clean_pages)
            row = dict(b,plain_text='\n'.join(clean_pages),ocr_done_pages=int(r.get('ocr_done_pages') or len(clean_pages)),has_expert_card=int((key,bid) in cards),qa_count=sum(1 for q in ocr.get('qa_links',[]) if (q.get('q_book_key'),q.get('q_block_id'))==(key,bid) or (q.get('ans_book_key'),q.get('ans_block_id'))==(key,bid)))
            for f in ('toc_path','sub_headings'):
                row[f] = ' / '.join(row.get(f,[])) if isinstance(row.get(f,[]),list) else row[f]
            conn.execute('INSERT INTO blocks ('+','.join(fields)+') VALUES('+','.join('?' for _ in fields)+')',[row.get(f,0 if f in ints else '') for f in fields])
            conn.execute('INSERT INTO blocks_fts VALUES(?,?,?,?,?,?,?)',[row[f] for f in ('book_key','block_id','book_title','title','toc_path','sub_headings','plain_text')])
        meta = shelf_meta.resolve_effective_meta(list(grouped),{k:{'role':bs[0]['role']} for k,bs in grouped.items()})
        pairs = {k:(m.get('parent_book_key') or grouped[k][0].get('parent_book_key'),m.get('companion_kind') or grouped[k][0].get('companion_kind') or 'supplement',m.get('companion_label') or grouped[k][0].get('companion_label') or '') for k,m in meta.items()}
        for p in ocr.get('book_pairs',[]):
            if not pairs.get(p['ans_book_key'],(None,))[0]:
                pairs[p['ans_book_key']] = (p['q_book_key'],'answer','答案册')
        def tokens(title):
            s = re.sub(r'参考答案|答案|解析|[^\w]','',title).lower()
            return {s[i:i+2] for i in range(max(1,len(s)-1))}
        for child,(parent,kind,label) in pairs.items():
            if child not in grouped or parent not in grouped:
                continue
            for b in grouped[parent]:
                match,score = corresponding_block(b,grouped[child]),1.0
                if match is None:
                    a = tokens(b['title'])
                    score,match = max([(len(a & tokens(c['title']))/max(1,len(a | tokens(c['title']))),c) for c in grouped[child]],key=lambda x:x[0])
                if score > .15:
                    conn.execute('INSERT INTO companions VALUES(?,?,?,?,?,?,?,?)',(parent,b['block_id'],child,kind,label,match['block_id'],match['pdf_path'],score))
        stats = dict(block_count=len(manifest_blocks),ocr_block_count=ocr_count,page_count=conn.execute('SELECT count(*) FROM pages').fetchone()[0],companion_count=conn.execute('SELECT count(*) FROM companions').fetchone()[0])
        values = dict(schema_version=SCHEMA_VERSION,built_at=_now(),library_dir=str(library_dir or ''),**stats)
        conn.executemany('INSERT INTO meta VALUES(?,?)',[(k,str(v)) for k,v in values.items()])
        conn.commit()
        conn.close()
        _replace(name,index_db_path)
        return stats
    finally:
        conn.close()
        Path(name).unlink(missing_ok=True)
