"""Deterministic local model endpoint for integration tests, not a runtime mode."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class ModelFixture:
    def __init__(self):
        self.requests = []
        self.status = 200
        self.invalid = False
        self.echo_key = False
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                owner.requests.append(request)
                if owner.status != 200:
                    self.send_response(owner.status)
                    self.end_headers()
                    self.wfile.write(self.headers.get('Authorization', '').encode())
                    return
                prompt = request['messages'][1]['content']
                rows = json.loads(prompt.split('\nSAMPLE:\n')[1].split('\nTYPO_PROFILE:\n')[0])
                token = 'BAD_B' if request['model'] == 'checker-b' else 'BAD_A'
                payload = rule_payload(rows, token)
                if owner.echo_key:
                    payload['name'] = self.headers.get('Authorization', '').removeprefix('Bearer ')
                if owner.invalid:
                    payload['nodes'][0]['code'] = 'import os\ndef rule_fn(row, col):\n    return os.environ'
                response = {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(payload)}}]}
                raw = json.dumps(response).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self):
        return f'http://127.0.0.1:{self.server.server_port}'

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


def rule_payload(rows, token='BAD_A'):
    return {'name': 'Invalid token', 'nodes': [
        {'node_id': 'root', 'kind': 'rule', 'name': 'Invalid token',
         'params': {'display_function': 'invalid_token()'},
         'code': f'def rule_fn(row, col):\n    return row.get(col, "") == {token!r}',
         'true_child': 'error', 'false_child': 'clean'},
        {'node_id': 'error', 'kind': 'leaf', 'name': 'Error', 'leaf_value': True},
        {'node_id': 'clean', 'kind': 'leaf', 'name': 'No error', 'leaf_value': False}],
        'sample_labels': [{'row_id': i, 'column': col, 'is_error': value == token,
            'path': ['root', 'error' if value == token else 'clean']}
            for i, row in enumerate(rows) for col, value in row.items()]}
