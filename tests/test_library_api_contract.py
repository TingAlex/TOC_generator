"""HTTP contracts used by math-teaching-hub, independent of its checkout."""

from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from tocgen import library_api


class LibraryApiContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.addClassCleanup(library_api.paths.set_data_dir, library_api.paths.data_dir())
        library_api.paths.set_data_dir(cls.root)
        cls.enterClassContext(patch.dict('os.environ', TOCGEN_OCR_VL_DIR=str(cls.root / 'ocr')))
        cls.enterClassContext(patch.object(library_api.onenote_blocks, 'available', return_value=False))

        server = cls.enterClassContext(library_api.create_server(port=0))
        cls.address = server.server_address
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05})
        thread.start()
        cls.addClassCleanup(thread.join)
        cls.addClassCleanup(server.shutdown)

    def request(self, method, route, status=200, data=None):
        body = json.dumps(data).encode() if data is not None else None
        with closing(HTTPConnection(*self.address, timeout=5)) as conn:
            conn.request(method, '/api/lib/' + route, body, {'Content-Type': 'application/json'})
            with conn.getresponse() as response:
                self.assertEqual(response.headers.get_content_type(), 'application/json')
                result = json.load(response)
                self.assertEqual(response.status, status, result)
                if status >= 400:
                    self.assertIsInstance(result['error'], str)
                    self.assertTrue(result['error'].strip())
                return result

    def test_health_and_ocr_status(self):
        health = self.request('GET', 'health')
        self.assertIs(health['ok'], True)
        self.assertEqual(health['data_dir'], str(self.root.resolve()))
        self.assertEqual(health['book_count'], 0)
        self.assertEqual(health['binding_count'], 0)
        self.assertIs(health['onenote_available'], False)

        ocr = self.request('GET', 'ocr-status')
        self.assertIs(ocr['ok'], True)
        self.assertEqual(Path(ocr['ocr_root']), self.root / 'ocr')
        self.assertIs(ocr['running'], False)
        self.assertEqual(ocr['total_pages'], 0)

    def test_empty_indexes(self):
        self.assertEqual(self.request('GET', 'books')['books'], [])
        self.assertEqual(self.request('GET', 'bindings')['bindings'], [])
        self.assertEqual(self.request('GET', 'plan?q=algebra')['books'], [])
        self.assertEqual(self.request('GET', 'toc-search?q=algebra')['hits'], [])
        expert = self.request('GET', 'expert/blocks?topic=algebra')
        self.assertEqual(expert['topic'], 'algebra')
        self.assertEqual(expert['cards'], [])
        self.assertEqual(expert['blocks'], expert['cards'])

    def test_missing_query_parameters(self):
        for route in ('book', 'plan', 'toc-search', 'block-page', 'unit-image',
                      'expert/block', 'qa-review/book', 'qa-review/candidates'):
            with self.subTest(route=route):
                self.request('GET', route, 400)

    def test_missing_post_fields(self):
        # Send a valid JSON object so validation reaches each route's dispatcher.
        for route in ('build-clip', 'qa-review/save', 'qa-unit/save-regions',
                      'qa-unit/bind-answer', 'export-block', 'onenote/bind',
                      'onenote/open', 'onenote/unbind'):
            with self.subTest(route=route):
                self.request('POST', route, 400, {})

    def test_catalog_is_post_only(self):
        self.request('GET', 'catalog', 404)
        self.request('POST', 'catalog', 400, {'book': 'fixture'})
