import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from tabclinic.server import create_handler
from tabclinic.workspace import Workspace


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.workspace = Workspace(self.temp.name)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), create_handler(self.workspace))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temp.cleanup()

    def request(self, path, data=None, headers=None):
        request = urllib.request.Request(self.base + path, data=json.dumps(data).encode() if data is not None else None,
            headers={'Content-Type': 'application/json', **(headers or {})})
        return urllib.request.urlopen(request)

    def test_static_allowlist_and_real_upload(self):
        with self.request('/') as response:
            self.assertIn(b'Model settings', response.read())
            self.assertIn("default-src 'self'", response.headers['Content-Security-Policy'])
        with self.request('/api/workspace/import', {'dirtyContent': 'name,value\na,1\n'}) as response:
            dataset = json.load(response)
        with self.request('/api/workspace/state?dataset=' + dataset['dataset']) as response:
            self.assertEqual(json.load(response)['patches'][0]['rows'], 1)
        for path in ['/README.md', '/user_data/', '/.git/config', '/static/../tabclinic/llm.py']:
            with self.assertRaises(urllib.error.HTTPError) as caught:
                self.request(path)
            self.assertEqual(caught.exception.code, 404)

    def test_cross_origin_and_rebound_host_cannot_configure_api(self):
        for headers in [{'Origin': 'https://other.example'}, {'Host': 'other.example'}, {'Sec-Fetch-Site': 'cross-site'}]:
            with self.assertRaises(urllib.error.HTTPError) as caught:
                self.request('/api/workspace/settings', {'forget': True}, headers)
            self.assertEqual(caught.exception.code, 403)

    def test_credentials_not_in_config_response_or_bad_request_errors(self):
        key = 'test-' + 'credential-only'
        with self.request('/api/workspace/settings', {'provider': 'custom', 'baseUrl': self.base,
            'model': 'model', 'apiKey': key}) as response:
            self.assertNotIn(key.encode(), response.read())
        with self.request('/api/workspace/capabilities') as response:
            self.assertNotIn(key.encode(), response.read())
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.request('/api/workspace/cell?dataset=invalid&patch=invalid&row=0&column=x')
        self.assertNotIn(key.encode(), caught.exception.read())


if __name__ == '__main__':
    unittest.main()
