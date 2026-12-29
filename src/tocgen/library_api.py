"""Local HTTP adapter shared by the review app and the standalone library."""
from dataclasses import dataclass
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

from . import _http, catalog, library, onenote_blocks, paths, expert_db, logical_chunker, shelf_meta

_CHUNK_JOBS: dict[str, dict] = {}
_CHUNK_JOBS_LOCK = threading.Lock()


def _start_chunk_job(book_key: str, *, block_id: str | None = None, force: bool = False) -> dict:
    with _CHUNK_JOBS_LOCK:
        cur = _CHUNK_JOBS.get(book_key)
        if cur and cur.get('running'):
            return dict(cur)
        job = dict(
            running=True,
            book_key=book_key,
            block_id=block_id,
            done_blocks=0,
            total_blocks=1 if block_id else 0,
            current_block=block_id or '',
            error='',
            updated_at=expert_db.now(),
        )
        _CHUNK_JOBS[book_key] = job

    def _worker():
        try:
            def _cb(done, total, res):
                with _CHUNK_JOBS_LOCK:
                    j = _CHUNK_JOBS.get(book_key)
                    if j is None:
                        return
                    j['done_blocks'] = done
                    j['total_blocks'] = total
                    j['current_block'] = res.get('block_id') or ''
                    if res.get('error'):
                        j['error'] = str(res['error'])
                    j['updated_at'] = expert_db.now()

            if block_id:
                res = logical_chunker.chunk_block(book_key, block_id)
                _cb(1, 1, res)
            else:
                with expert_db.connect() as conn:
                    total = conn.execute('SELECT COUNT(*) FROM blocks_ocr WHERE book_key=?', (book_key,)).fetchone()[0]
                with _CHUNK_JOBS_LOCK:
                    if book_key in _CHUNK_JOBS:
                        _CHUNK_JOBS[book_key]['total_blocks'] = total
                logical_chunker.chunk_book(book_key, force=force, workers=4, progress_cb=_cb)
        except Exception as exc:
            with _CHUNK_JOBS_LOCK:
                if book_key in _CHUNK_JOBS:
                    _CHUNK_JOBS[book_key]['error'] = str(exc)
        finally:
            with _CHUNK_JOBS_LOCK:
                if book_key in _CHUNK_JOBS:
                    _CHUNK_JOBS[book_key]['running'] = False
                    _CHUNK_JOBS[book_key]['updated_at'] = expert_db.now()

    threading.Thread(target=_worker, daemon=True).start()
    return dict(job)


@dataclass(frozen=True)
class _BinaryResponse:
    body: bytes
    content_type: str
    filename: str | None = None


def allowed_origin(origin, host):
    if not origin:
        return True
    try:
        parsed = urlsplit(origin)
        port = parsed.port
    except ValueError:
        return False
    if (parsed.scheme != 'http' or not parsed.hostname or parsed.path or parsed.query
            or parsed.fragment or parsed.username is not None):
        return False
    return (parsed.netloc == host or (parsed.hostname in ('127.0.0.1', 'localhost') and
            port in (8790, 8792, 5173, 5174, 4173)))


class LibraryService:
    def books(self):
        return library.list_books()

    def bindings(self):
        active = set(catalog.active_books())
        return [b for b in onenote_blocks.load_bindings() if b['book_key'] in active]

    def get(self, path, q):
        if path == '/api/lib/feedback-list':
            from .study import reports
            return reports()
        if path == '/api/lib/ocr-status':
            return expert_db.get_ocr_status()
        if path == '/api/lib/expert/blocks':
            data = expert_db.list_expert_cards(topic=q.get('topic', [None])[0])
            return dict(data, blocks=data['cards'])
        if path == '/api/lib/shelf-meta':
            books = library.list_books()['books']
            return dict(version=1, books={b['book_key']: dict(
                starred=b.get('starred', False),
                parent_book_key=b.get('parent_book_key'),
                companion_kind=b.get('companion_kind'),
                companion_label=b.get('companion_label', ''),
                companions=b.get('companions', []),
                box_stats=b.get('box_stats', {}),
            ) for b in books})
        if path == '/api/lib/expert/block':
            key, b, _ = library._block(q['book'][0], q['block'][0])
            return expert_db.get_block_expert(key, b['block_id'])
        if path == '/api/lib/expert/units':
            key, b, _ = library._block(q['book'][0], q['block'][0])
            kind = q.get('kind', [None])[0]
            return dict(book_key=key, block_id=b['block_id'], units=expert_db.list_block_units(key, b['block_id'], unit_kind=kind))
        if path == '/api/lib/unit-image':
            return library.render_unit_image(q['unit'][0], dpi=int(q.get('dpi', ['180'])[0]))
        if path == '/api/lib/chunk-image':
            return library.render_chunk_image(
                q['chunk'][0],
                dpi=int(q.get('dpi', ['180'])[0]),
                part_role=q.get('part', [None])[0] or None,
            )
        if path == '/api/lib/chunks/overview':
            return expert_db.chunk_review_overview()
        if path == '/api/lib/chunks/book':
            book_key = library._book(q['book'][0])
            return expert_db.chunk_review_book(
                book_key,
                chunk_type=q.get('type', ['all'])[0],
                review_status=q.get('status', ['all'])[0],
                block_id=q.get('block', [None])[0] or None,
                q=q.get('q', [''])[0],
                limit=int(q.get('limit', ['300'])[0]),
                offset=int(q.get('offset', ['0'])[0]),
            )
        if path == '/api/lib/chunks/overlay':
            book_key = library._book(q['book'][0])
            return expert_db.chunk_page_overlay(book_key, q['block'][0], int(q['page'][0]))
        if path == '/api/lib/chunks/scene':
            book_key = library._book(q['book'][0])
            return expert_db.chunk_block_scene(book_key, q['block'][0])
        if path == '/api/lib/chunks/rule':
            book_key = library._book(q['book'][0])
            return logical_chunker.rule_for_book(book_key)
        if path == '/api/lib/chunks/job':
            book_key = library._book(q['book'][0])
            with _CHUNK_JOBS_LOCK:
                job = _CHUNK_JOBS.get(book_key)
            return dict(job) if job else dict(
                running=False, book_key=book_key, block_id=None,
                done_blocks=0, total_blocks=0, current_block='', error='', updated_at='',
            )
        if path == '/api/lib/basket-pdf':
            filename = q['file'][0]
            return _BinaryResponse(library.read_basket_pdf(filename), 'application/pdf', filename)
        if path == '/api/lib/expert/search':
            return expert_db.search_expert(q.get('q', [''])[0], topic=q.get('topic', [None])[0])
        if path == '/api/lib/qa-review/overview':
            return expert_db.qa_review_overview()
        if path == '/api/lib/qa-review/book':
            book_key = library._book(q['book'][0])
            return expert_db.qa_review_book(
                book_key,
                status=q.get('status', ['all'])[0],
                block_id=q.get('block', [None])[0] or None,
                q=q.get('q', [''])[0],
                limit=int(q.get('limit', ['200'])[0]),
                offset=int(q.get('offset', ['0'])[0]),
            )
        if path == '/api/lib/qa-review/candidates':
            bk = library._book(q['book'][0]) if q.get('book', [''])[0] else None
            return expert_db.qa_review_candidates(
                q['unit'][0],
                book_key=bk,
                block_id=q.get('block', [None])[0] or None,
                q=q.get('q', [''])[0],
                limit=int(q.get('limit', ['60'])[0]),
            )
        if path == '/api/lib/health':
            return dict(ok=True, book_count=len(catalog.active_books()), binding_count=len(self.bindings()),
                        data_dir=str(paths.data_dir().resolve()), onenote_available=onenote_blocks.available())
        if path == '/api/lib/books':
            return self.books()
        if path == '/api/lib/book':
            return library.book_detail(q['book'][0])
        if path == '/api/lib/plan':
            return library.plan_topic_shelf(q['q'][0], topic_hint=q.get('topic', [None])[0])
        if path == '/api/lib/toc-search':
            limit = int(q.get('limit', ['120'])[0])
            book = q.get('book', [None])[0] or None
            return library.search_toc(q.get('q', [''])[0], book_key=book, limit=limit, study=q.get("study")==["1"])
        if path == '/api/lib/anchor-page':
            from .study_bridge import render
            return render(q)
        if path == '/api/lib/block-page':
            return library.render_block_page(q['book'][0], q['block'][0], int(q.get('page', ['1'])[0]), original=q.get('original')==['1'], dpi=int(q.get('dpi', ['144'])[0]))
        if path == '/api/lib/bindings':
            return dict(bindings=self.bindings())
        raise FileNotFoundError('未找到书库接口')

    def post(self, path, data):
        if path == '/api/lib/build-clip':
            from .study_bridge import to_clip
            return to_clip(data['item'])
        if path == '/api/lib/study-ocr':
            from .study_bridge import read_saved_ocr
            return dict(text=read_saved_ocr(data['anchors'],data['kind']))
        if path == '/api/lib/study-clips':
            from .study_bridge import publish
            return publish(data['items'])
        if path == '/api/lib/walkthrough':
            from .study import feedback
            return feedback(data)
        if path == '/api/lib/catalog':
            return catalog.update_book_profile(data['book'], data['patch'])
        if path == '/api/lib/export-basket':
            return library.export_basket_pdf(data['items'], title=data.get('title', ''))
        if path == '/api/lib/qa-review/save':
            return expert_db.save_qa_review(
                data['unit_id'],
                status=data['status'],
                override_ans_unit_id=data.get('override_ans_unit_id') or None,
                note=data.get('note', ''),
            )
        if path == '/api/lib/qa-unit/save-regions':
            return expert_db.save_qa_unit_regions(
                data['book'],
                data['block'],
                data['regions'],
                unit_id=data.get('unit_id') or None,
                unit_kind=data.get('unit_kind', 'question'),
                label=data.get('label', ''),
            )
        if path == '/api/lib/qa-unit/bind-answer':
            return expert_db.bind_qa_unit_answer(
                data['q_unit_id'],
                ans_unit_id=data.get('ans_unit_id') or None,
                ans_book_key=data.get('ans_book') or None,
                ans_block_id=data.get('ans_block') or None,
                ans_regions=data.get('ans_regions') or None,
                note=data.get('note', ''),
            )
        if path == '/api/lib/qa-review/rematch':
            book_key = library._book(data['book'])
            return expert_db.rematch_book(book_key)
        if path == '/api/lib/shelf-meta':
            kwargs = {}
            if 'starred' in data:
                kwargs['starred'] = data['starred']
            if 'parent_book_key' in data:
                kwargs['parent_book_key'] = data['parent_book_key']
            if 'companion_kind' in data:
                kwargs['companion_kind'] = data['companion_kind']
            if 'companion_label' in data:
                kwargs['companion_label'] = data['companion_label']
            return shelf_meta.update_shelf_meta(data['book'], **kwargs)
        if path == '/api/lib/chunks/rule':
            book_key = library._book(data['book'])
            return dict(ok=True, rule_card=logical_chunker.save_book_rule_override(book_key, data))
        if path == '/api/lib/chunks/update':
            return expert_db.update_chunk_review(
                data['chunk_id'],
                review_status=data.get('review_status'),
                chunk_type=data.get('chunk_type'),
                label=data.get('label'),
                title=data.get('title'),
                review_note=data.get('review_note'),
            )
        if path == '/api/lib/chunks/merge':
            return expert_db.merge_chunks(data['chunk_id'], data['next_chunk_id'])
        if path == '/api/lib/chunks/split':
            return expert_db.split_chunk(data['chunk_id'], int(data['split_before_atom_id']))
        if path == '/api/lib/chunks/update-region':
            return expert_db.update_chunk_region(data['chunk_id'], int(data['region_index']), data['bbox_norm'])
        if path == '/api/lib/chunks/add-region':
            return expert_db.add_chunk_region(data['chunk_id'], int(data['rel_page']), data['bbox_norm'])
        if path == '/api/lib/chunks/delete-region':
            return expert_db.delete_chunk_region(data['chunk_id'], int(data['region_index']))
        if path == '/api/lib/chunks/create':
            book_key = library._book(data['book'])
            return expert_db.create_chunk(
                book_key,
                data['block'],
                chunk_type=data.get('chunk_type', 'concept_explain'),
                label=data.get('label', ''),
                title=data.get('title', ''),
                atom_ids=data.get('atom_ids'),
                manual_region=data.get('manual_region'),
            )
        if path == '/api/lib/chunks/merge-many':
            return expert_db.merge_many_chunks(data['chunk_ids'])
        if path == '/api/lib/chunks/append-atoms':
            return expert_db.append_atoms_to_chunk(data['chunk_id'], data['atom_ids'])
        if path == '/api/lib/chunks/delete':
            return expert_db.delete_chunk(data['chunk_id'])
        if path == '/api/lib/chunks/run':
            book_key = library._book(data['book'])
            block_id = data.get('block_id') or None
            if block_id:
                library._block(book_key, block_id)
            return dict(ok=True, job=_start_chunk_job(book_key, block_id=block_id, force=bool(data.get('force'))))
        actions = {'/api/lib/export-block': library.export_block_pdf, '/api/lib/onenote/bind': onenote_blocks.bind_and_open,
                   '/api/lib/onenote/open': onenote_blocks.open_binding, '/api/lib/onenote/unbind': onenote_blocks.unbind_block}
        if path not in actions:
            raise FileNotFoundError('未找到书库接口')
        block_ref = data['block']
        if path == '/api/lib/onenote/unbind':
            library._book(data['book'])
            if not isinstance(block_ref, str) or not (re.fullmatch(r'\d{3,}', block_ref) or library.BLOCK_UID_RE.fullmatch(block_ref)):
                raise ValueError('块编号非法')
        else:
            library._block(data['book'], block_ref)
        kwargs = dict(topic=data.get('topic', '')) if path.endswith('/bind') else {}
        if path.endswith(('/bind','/open')) and 'page' in data:
            kwargs['page'] = data['page']
        return actions[path](data['book'], block_ref, **kwargs)

    def handle(self, handler):
        origin = handler.headers.get('Origin')
        cors = False
        def respond(status, value=None):
            headers = None
            if isinstance(value, _BinaryResponse):
                body = value.body
                content_type = value.content_type
                if value.filename:
                    headers = {'Content-Disposition': f"attachment; filename*=UTF-8''{quote(value.filename)}"}
            elif isinstance(value, bytes):
                body = value
                content_type = 'image/png'
            else:
                body = json.dumps(value, ensure_ascii=False, allow_nan=False).encode('utf-8')
                content_type = 'application/json; charset=utf-8'
            _http.send_bytes(
                handler,
                status,
                body,
                content_type,
                cached=isinstance(value, bytes),
                origin=origin if cors else None,
                headers=headers,
            )

        try:
            cors = allowed_origin(origin, handler.headers.get('Host'))
            if not cors:
                respond(403, dict(error='不接受此来源的书库请求'))
                return
            url = urlsplit(handler.path)
            if handler.command == 'OPTIONS':
                respond(200, dict(ok=True))
            elif handler.command == 'GET':
                respond(200, self.get(url.path, parse_qs(url.query)))
            elif handler.command == 'POST':
                data = _http.read_json(handler)
                if data is None:
                    return
                respond(200, self.post(url.path, data))
        except onenote_blocks.OneNoteUnavailable as e:
            respond(503, dict(ok=False, error=str(e), pdf_path=e.pdf_path))
        except FileNotFoundError as e:
            respond(404, dict(error=str(e)))
        except (ValueError, KeyError, TypeError, IndexError, OverflowError) as e:
            respond(400, dict(error=str(e)))
        except Exception as e:
            respond(500, dict(error=str(e)))


def make_handler(service=None):
    service = service or LibraryService()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            service.handle(self)

        do_POST = do_GET
        do_OPTIONS = do_GET
    return Handler


def create_server(host='127.0.0.1', port=8766, *, service=None):
    return ThreadingHTTPServer((host, port), make_handler(service))
