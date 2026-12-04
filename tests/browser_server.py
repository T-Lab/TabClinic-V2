"""Local application plus deterministic model fixture for the browser test."""
import json
import sys
import tempfile
from pathlib import Path
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fixtures import ModelFixture
from tabclinic.server import create_handler
from tabclinic.workspace import Workspace

with tempfile.TemporaryDirectory() as store, ModelFixture() as model:
    app = ThreadingHTTPServer(('127.0.0.1', 0), create_handler(Workspace(store)))
    print(json.dumps({'app': f'http://127.0.0.1:{app.server_port}', 'model': model.url}), flush=True)
    try:
        app.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.server_close()
