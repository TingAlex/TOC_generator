"""On-demand OneNote sections; the ledger never owns/deletes handwriting files."""
import hashlib
import json
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from . import _lock, catalog, paths

_LOCK = threading.RLock()
_AVAIL_CACHE = {'ts': 0.0, 'value': False}
BRIDGE = Path(__file__).with_name('onenote') / 'block_bridge.ps1'


class OneNoteUnavailable(RuntimeError):
    def __init__(self, message, pdf_path=None):
        super().__init__(message)
        self.pdf_path = pdf_path


def _bridge(action, *, timeout=180, **payload):
    try:
        result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-STA',
                                 '-ExecutionPolicy', 'Bypass', '-File', str(BRIDGE), '-Action', action],
                                input=json.dumps(payload, ensure_ascii=True), capture_output=True,
                                encoding='utf-8', timeout=timeout, check=False,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        response = json.loads(result.stdout.lstrip('\ufeff').strip())
        if not isinstance(response, dict):
            raise OneNoteUnavailable('OneNote 桥接返回了无效响应')
        if result.returncode != 0 or response.get('ok') is not True:
            raise OneNoteUnavailable(response.get('error', '桌面 OneNote 不可用'))
        return response
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        raise OneNoteUnavailable(f'桌面 OneNote 不可用或桥接失败：{e}') from e


def available(*,refresh=False):
    now = time.monotonic()
    if not refresh and _AVAIL_CACHE['ts'] > 0 and now - _AVAIL_CACHE['ts'] < 60.0:
        return _AVAIL_CACHE['value']
    try:
        ok = bool(_bridge('available', timeout=3).get('available'))
    except RuntimeError:
        ok = False
    _AVAIL_CACHE['ts'] = time.monotonic()
    _AVAIL_CACHE['value'] = ok
    return ok


def load_bindings():
    p = paths.onenote_bindings_path()
    return json.loads(p.read_text(encoding='utf-8-sig')).get('bindings', []) if p.exists() else []


def _save(records):
    catalog.atomic_json(paths.onenote_bindings_path(), dict(version=1, bindings=records))


def _find_binding(records, key, *, block_uid=None, block_id=None):
    if block_uid:
        found = next((r for r in records if r['book_key'] == key and r.get('block_uid') == block_uid), None)
        if found is not None:
            return found
    if block_id:
        return next((r for r in records
                     if r['book_key'] == key and not r.get('block_uid') and r.get('block_id') == block_id), None)
    return None


def _resolve_ref(key, block_ref):
    from . import library
    if not isinstance(block_ref, str) or not (block_ref.isdigit() and len(block_ref) >= 3 or library.BLOCK_UID_RE.fullmatch(block_ref)):
        raise ValueError('块编号非法')
    try:
        _, b, _ = library._block(key, block_ref)
        return b['block_uid'], b['block_id']
    except FileNotFoundError:
        return (block_ref, None) if block_ref.startswith('blk_') else (None, block_ref)


def _matches_target(record, key, uid, bid):
    if record.get('book_key') != key:
        return False
    if uid and record.get('block_uid') == uid:
        return True
    return bool(bid and not record.get('block_uid') and record.get('block_id') == bid)


def get_binding(book_key, block_id):
    key = catalog.validate_key(book_key)
    uid, bid = _resolve_ref(key, block_id)
    with _LOCK:
        return _find_binding(load_bindings(), key, block_uid=uid, block_id=bid)


def _one_path(value):
    path = Path(value)
    if path.suffix.lower() != '.one':
        raise ValueError('绑定文件须为 OneNote 分区')
    return paths.within(path, paths.onenote_blocks_dir())


def _page_answers(key, block):
    from . import expert_db, library
    by_page, seen, targets = {}, set(), {}
    offset=0
    while True:
        data=expert_db.qa_review_book(key,block_id=block['block_id'],limit=500,offset=offset)
        for q in data['items']:
            a=q.get('matched_answer')
            automatic = (a and q['review_status']=='auto_ok'
                         and a.get('match_method') in {'companion_unit_exact','trailing_unit_exact'}
                         and a.get('match_confidence',0)>=0.95 and not q.get('anomalies'))
            if not a or (not automatic and q['review_status'] not in ('confirmed','manual')) or not a.get('ans_unit_id'):
                continue
            if not q.get('regions') or not a.get('ans_regions') or a['ans_unit_id'] in seen:
                continue
            def valid(b,regions):
                return all(1<=r['rel_page']<=b['page_count'] and
                           b['pdf_start']+r['rel_page']-1==r['pdf_page'] for r in regions)
            if not valid(block,q['regions']):
                continue
            try:
                ref=(a['ans_book_key'],a['ans_block_id'])
                if ref not in targets:
                    targets[ref]=library._block(*ref)[1]
                target=targets[ref]
            except (ValueError,KeyError,FileNotFoundError):
                continue
            if not valid(target,a['ans_regions']):
                continue
            # Same-page solutions are already visible on the teaching material.
            if a['ans_book_key']==key and all(block['pdf_start']<=r['pdf_page']<block['pdf_start']+block['page_count'] for r in a['ans_regions']):
                continue
            page=max(r['rel_page'] for r in q['regions'])
            by_page.setdefault(page,[]).append((q['label']+('（自动匹配，待核对）' if automatic else ''),a))
            seen.add(a['ans_unit_id'])
        offset+=len(data['items'])
        if not data['items'] or offset>=data['total']:
            return by_page


def _study_images(key,block,directory):
    from . import library
    from urllib.parse import urlencode
    answers=_page_answers(key,block)
    images,layout=[],[]
    def insert(png,caption,link,gap):
        image=Path(directory)/f'{len(images):05d}.png'
        image.write_bytes(png)
        images.append(str(image))
        layout.append(dict(caption=caption,link=link,gap=gap))
    for n in range(1,block['page_count']+1):
        query=urlencode(dict(book=key,block=block['block_uid'],page=n))
        insert(library.render_block_page(key,block['block_uid'],n,dpi=150),
               f"原书 · 第 {block['printed_start']+n-1} 页",'http://127.0.0.1:8771/?'+query,144)
        for label,a in answers.get(n,[]):
            query=urlencode(dict(book=a['ans_book_key'],block=a['ans_block_id'],page=a['ans_page']))
            insert(library.render_unit_image(a['ans_unit_id'],dpi=150),
                   f"{label} · 解析 · {a['ans_book_title']}",'http://127.0.0.1:8771/?'+query,64)
    return images,layout


def _focus_link(key, block, page):
    from urllib.parse import urlencode
    if page is None:
        return ''
    if type(page) is not int or not 1 <= page <= block['page_count']:
        raise ValueError('页码超出当前章节')
    return 'http://127.0.0.1:8771/?' + urlencode(dict(book=key,block=block['block_uid'],page=page))


def bind_and_open(book_key: str, block_id: str, *, topic: str = '', page=None) -> dict:
    from . import library
    key, block, _ = library._block(book_key, block_id)
    focus = _focus_link(key, block, page)
    uid, bid = block['block_uid'], block['block_id']
    if not isinstance(topic, str):
        raise ValueError('topic 须为字符串')
    exported = dict(title=block['title'],page_count=block['page_count'],pdf_path='')
    ledger = paths.onenote_bindings_path()
    with _LOCK, _lock.file_lock(ledger):
        existing = _find_binding(load_bindings(), key, block_uid=uid, block_id=bid)
    if existing:
        exported['pdf_path']=existing.get('pdf_path','')
    if existing and _one_path(existing['one_path']).is_file():
        try:
            nav = _bridge('open', focus=focus, path=existing['one_path'])
        except OneNoteUnavailable as e:
            e.pdf_path = exported['pdf_path']
            raise
        if (existing.get('block_uid') != uid or existing.get('block_id') != bid
                or existing.get('title') != block['title']
                or existing.get('printed_start') != block['printed_start']):
            with _LOCK, _lock.file_lock(ledger):
                records = load_bindings()
                current = _find_binding(records, key, block_uid=uid, block_id=bid) or existing
                migrated = dict(current, book_key=key, block_id=bid, block_uid=uid, title=block['title'],
                                toc_path=block['toc_path'], printed_start=block['printed_start'],
                                pdf_path=exported['pdf_path'], page_count=exported['page_count'],
                                updated_at=catalog.now())
                _save([r for r in records if not _matches_target(r, key, uid, bid)] + [migrated])
                return dict(ok=True, focused=bool(nav.get("focused")), **migrated)
        return dict(ok=True, focused=bool(nav.get("focused")), **existing)
    digest = hashlib.sha256(f'{key}\0{uid}'.encode()).hexdigest()[:24]
    dest = _one_path(paths.onenote_blocks_dir() / f'{digest}.one')
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        if dest.exists():
            nav = _bridge('open', focus=focus, path=str(dest.resolve()))
        else:
            with tempfile.TemporaryDirectory(prefix='tocgen-block-') as directory:
                images,layout=_study_images(key,block,directory)
                nav = _bridge('create', focus=focus, path=str(dest.resolve()), title=exported['title'], images=images,layout=layout)
        if not dest.is_file():
            raise OneNoteUnavailable('OneNote 未生成目标分区文件')
    except OneNoteUnavailable as e:
        # Keep the existing explicit fallback for a failed desktop handoff.
        e.pdf_path = library.export_block_pdf(key,uid)['pdf_path']
        raise
    profile = library.book_detail(key)['profile']
    with _LOCK, _lock.file_lock(ledger):
        records = load_bindings()
        current = _find_binding(records, key, block_uid=uid, block_id=bid) or existing
        record = dict(book_key=key, block_id=bid, block_uid=uid, title=exported['title'], book_title=profile['title'],
                      toc_path=block['toc_path'], printed_start=block['printed_start'],
                      topic=topic or '、'.join(profile['topics']), one_path=str(dest.resolve()),
                      pdf_path=exported['pdf_path'], page_count=exported['page_count'],
                      created_at=(current or {}).get('created_at', catalog.now()), updated_at=catalog.now())
        _save([r for r in records if not _matches_target(r, key, uid, bid)] + [record])
        return dict(ok=True, focused=bool(nav.get("focused")), **record)


def open_binding(book_key, block_id, *, page=None):
    from . import library
    key, block, _ = library._block(book_key, block_id)
    focus = _focus_link(key, block, page)
    record = get_binding(key, block['block_uid'])
    if not record or not _one_path(record['one_path']).is_file():
        raise FileNotFoundError('未找到 OneNote 绑定文件')
    try:
        nav = _bridge('open', focus=focus, path=record['one_path'])
    except OneNoteUnavailable as e:
        e.pdf_path = record['pdf_path']
        raise
    return dict(ok=True, focused=bool(nav.get("focused")), **record)


def unbind_block(book_key, block_id):
    key = catalog.validate_key(book_key)
    uid, bid = _resolve_ref(key, block_id)
    with _LOCK, _lock.file_lock(paths.onenote_bindings_path()):
        records = load_bindings()
        record = _find_binding(records, key, block_uid=uid, block_id=bid)
        _save([r for r in records if not _matches_target(r, key, uid, bid)])
    return dict(ok=True, retained_one_path=record['one_path'] if record else None)
