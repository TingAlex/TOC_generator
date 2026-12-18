"""Local HTTP adapter shared by the review app and the standalone library."""
from dataclasses import dataclass
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

from . import _http, catalog, library, onenote_blocks, paths, expert_db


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
        if path == '/api/lib/ocr-status':
            return expert_db.get_ocr_status()
        if path == '/api/lib/expert/blocks':
            data = expert_db.list_expert_cards(topic=q.get('topic', [None])[0])
            return dict(data, blocks=data['cards'])
        if path == '/api/lib/expert/block':
            key, b, _ = library._block(q['book'][0], q['block'][0])
            return expert_db.get_block_expert(key, b['block_id'])
        if path == '/api/lib/expert/units':
            key, b, _ = library._block(q['book'][0], q['block'][0])
            kind = q.get('kind', [None])[0]
            return dict(book_key=key, block_id=b['block_id'], units=expert_db.list_block_units(key, b['block_id'], unit_kind=kind))
        if path == '/api/lib/unit-image':
            return library.render_unit_image(q['unit'][0], dpi=int(q.get('dpi', ['180'])[0]))
        if path == '/api/lib/basket-pdf':
            filename = q['file'][0]
            return _BinaryResponse(library.read_basket_pdf(filename), 'application/pdf', filename)
        if path == '/api/lib/expert/search':
            return expert_db.search_expert(q.get('q', [''])[0], topic=q.get('topic', [None])[0])
        if path == '/api/lib/health':
            return dict(ok=True, book_count=len(catalog.active_books()), binding_count=len(self.bindings()),
                        data_dir=str(paths.data_dir().resolve()), onenote_available=onenote_blocks.available())
        if path == '/api/lib/books':
            return self.books()
        if path == '/api/lib/book':
            return library.book_detail(q['book'][0])
        if path == '/api/lib/plan':
            return library.plan_topic_shelf(q['q'][0], topic_hint=q.get('topic', [None])[0])
        if path == '/api/lib/block-page':
            return library.render_block_page(q['book'][0], q['block'][0], int(q.get('page', ['1'])[0]), dpi=int(q.get('dpi', ['144'])[0]))
        if path == '/api/lib/bindings':
            return dict(bindings=self.bindings())
        raise FileNotFoundError('未找到书库接口')

    def post(self, path, data):
        if path == '/api/lib/catalog':
            return catalog.update_book_profile(data['book'], data['patch'])
        if path == '/api/lib/export-basket':
            return library.export_basket_pdf(data['items'], title=data.get('title', ''))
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
            _http.send_bytes(handler, status, body, content_type, origin=origin if cors else None, headers=headers)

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
