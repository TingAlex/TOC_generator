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


def available():
    now = time.monotonic()
    if _AVAIL_CACHE['ts'] > 0 and now - _AVAIL_CACHE['ts'] < 60.0:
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


def bind_and_open(book_key: str, block_id: str, *, topic: str = '') -> dict:
    from . import library
    key, block, _ = library._block(book_key, block_id)
    uid, bid = block['block_uid'], block['block_id']
    if not isinstance(topic, str):
        raise ValueError('topic 须为字符串')
    exported = library.export_block_pdf(key, uid)
    ledger = paths.onenote_bindings_path()
    with _LOCK, _lock.file_lock(ledger):
        existing = _find_binding(load_bindings(), key, block_uid=uid, block_id=bid)
    if existing and _one_path(existing['one_path']).is_file():
        try:
            _bridge('open', path=existing['one_path'])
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
                return dict(ok=True, **migrated)
        return dict(ok=True, **existing)
    digest = hashlib.sha256(f'{key}\0{uid}'.encode()).hexdigest()[:24]
    dest = _one_path(paths.onenote_blocks_dir() / f'{digest}.one')
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        if dest.exists():
            _bridge('open', path=str(dest.resolve()))
        else:
            with tempfile.TemporaryDirectory(prefix='tocgen-block-') as directory:
                images = []
                for n in range(1, exported['page_count'] + 1):
                    image = Path(directory) / f'{n:04d}.png'
                    image.write_bytes(library.render_block_page(key, uid, n, dpi=150))
                    images.append(str(image))
                _bridge('create', path=str(dest.resolve()), title=exported['title'], images=images)
        if not dest.is_file():
            raise OneNoteUnavailable('OneNote 未生成目标分区文件')
    except OneNoteUnavailable as e:
        e.pdf_path = exported['pdf_path']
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
        return dict(ok=True, **record)


def open_binding(book_key, block_id):
    from . import library
    key, block, _ = library._block(book_key, block_id)
    record = get_binding(key, block['block_uid'])
    if not record or not _one_path(record['one_path']).is_file():
        raise FileNotFoundError('未找到 OneNote 绑定文件')
    try:
        _bridge('open', path=record['one_path'])
    except OneNoteUnavailable as e:
        e.pdf_path = record['pdf_path']
        raise
    return dict(ok=True, **record)


def unbind_block(book_key, block_id):
    key = catalog.validate_key(book_key)
    uid, bid = _resolve_ref(key, block_id)
    with _LOCK, _lock.file_lock(paths.onenote_bindings_path()):
        records = load_bindings()
        record = _find_binding(records, key, block_uid=uid, block_id=bid)
        _save([r for r in records if not _matches_target(r, key, uid, bid)])
    return dict(ok=True, retained_one_path=record['one_path'] if record else None)
