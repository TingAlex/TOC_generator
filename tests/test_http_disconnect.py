"""在传输层注入断连，不依赖真实浏览器取消请求的时序。"""
from email.message import Message
from io import BytesIO
import unittest
from unittest.mock import Mock, patch

from tocgen import library_api, mask_review


class DisconnectTests(unittest.TestCase):
    errors = (ConnectionAbortedError, BrokenPipeError, ConnectionResetError)

    def handler(self, method, library):
        app = Mock()
        app.books.return_value = app.update.return_value = {}
        cls = library_api.make_handler() if library else mask_review.make_handler(app)
        h = cls.__new__(cls)
        h.command = method
        h.path = ('/api/lib/books' if library else '/api/books') if method == 'GET' else (
            '/api/lib/catalog' if library else '/api/save-page')
        h.headers = Message()
        h.headers['Content-Length'] = '2'
        h.headers['Content-Type'] = 'application/json'
        h.rfile, h.wfile = BytesIO(b'{}'), Mock()
        h.send_response, h.send_header, h.end_headers = Mock(), Mock(), Mock()
        h.close_connection = False
        return h, app

    def test_writes_including_error_responses_never_retry(self):
        for library in (False, True):
            for method in ('GET', 'POST'):
                for error in self.errors:
                    for headers in (False, True):
                        for status in (200, 400, 500):
                            with self.subTest(library=library, method=method, error=error, headers=headers, status=status):
                                h, app = self.handler(method, library)
                                failure = {200: None, 400: ValueError(), 500: RuntimeError()}[status]
                                app.books.side_effect = app.update.side_effect = failure
                                writer = h.end_headers if headers else h.wfile.write
                                writer.side_effect = error()
                                with patch.object(library_api.LibraryService, method.lower(),
                                                  side_effect=failure, return_value={}):
                                    getattr(h, 'do_' + method)()
                                h.send_response.assert_called_once_with(status)
                                writer.assert_called_once()
                                self.assertEqual(h.wfile.write.call_count, int(not headers))
                                self.assertTrue(h.close_connection)

    def test_interrupted_body_never_commits_or_responds(self):
        for library in (False, True):
            for error in (*self.errors, None):
                h, app = self.handler('POST', library)
                h.rfile = Mock()
                h.rfile.read.side_effect = error
                h.rfile.read.return_value = b'{}'
                h.headers.replace_header('Content-Length', '3')
                with patch.object(library_api.LibraryService, 'post') as post:
                    h.do_POST()
                    post.assert_not_called()
                app.update.assert_not_called()
                h.send_response.assert_not_called()
                self.assertTrue(h.close_connection)

    def test_delegated_options_and_invalid_origin(self):
        h, _ = self.handler('GET', False)
        h.path, h.command = '/api/lib/books', 'OPTIONS'
        h.wfile.write.side_effect = ConnectionResetError()
        h.do_OPTIONS()
        h.send_response.assert_called_once_with(200)
        for origin in ('http://localhost:bad', 'http://[', 'http://@localhost:5173'):
            self.assertFalse(library_api.allowed_origin(origin, 'localhost:8766'))
        h, app = self.handler('POST', False)
        h.headers['Origin'] = 'https://localhost:8765'
        h.headers['Host'] = 'localhost:8765'
        h.do_POST()
        h.send_response.assert_called_once_with(403)
        app.update.assert_not_called()
