"""Local-only HTTP interface. Serves an explicit static-file allowlist."""
import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
from .workspace import Workspace, ROOT


def create_handler(workspace):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, value, status=200, content_type="application/json; charset=utf-8"):
            raw = json.dumps(value, ensure_ascii=False, allow_nan=False).encode() if content_type.startswith("application/json") else value.encode() if isinstance(value, str) else value
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; form-action 'self'")
            self.end_headers()
            self.wfile.write(raw)

        def allowed(self, write=False):
            host = self.headers.get("Host", "")
            if urlparse("http://" + host).hostname not in {"127.0.0.1", "localhost", "::1"}:
                self.respond({"error": "Use the local application address."}, 403)
                return False
            origin = self.headers.get("Origin")
            if write and origin and urlparse(origin).netloc != host:
                self.respond({"error": "Cross-origin requests are not allowed."}, 403)
                return False
            if self.headers.get("Sec-Fetch-Site") == "cross-site":
                self.respond({"error": "Cross-site requests are not allowed."}, 403)
                return False
            return True

        def handle_error(self, error):
            if isinstance(error, FileNotFoundError):
                return self.respond({"error": "Workspace or data source not found."}, 404)
            if isinstance(error, (ValueError, KeyError, StopIteration, TypeError)):
                message = str(error) if isinstance(error, ValueError) else "Invalid request or data source."
                return self.respond({"error": message}, 400)
            return self.respond({"error": "The application could not complete this request."}, 500)

        def do_GET(self):
            if not self.allowed():
                return
            try:
                url = urlparse(self.path)
                q = {k: v[0] for k, v in parse_qs(url.query).items()}
                static = {"/": ("workspace.html", "text/html; charset=utf-8"),
                    "/static/workspace.js": ("workspace.js", "text/javascript; charset=utf-8"),
                    "/static/workspace.css": ("workspace.css", "text/css; charset=utf-8")}
                if url.path in static:
                    name, kind = static[url.path]
                    return self.respond((ROOT / "tabclinic_static" / name).read_bytes(), content_type=kind)
                route = url.path.removeprefix("/api/workspace/")
                if route == "capabilities":
                    return self.respond(workspace.capabilities())
                if route == "datasets":
                    return self.respond(workspace.datasets())
                if route == "state":
                    return self.respond(workspace.state(q["dataset"]))
                if route == "cells":
                    view = q.get("flagged", "1")
                    return self.respond(workspace.cells(q["dataset"], q["patch"], view == "1", q.get("column", ""),
                        int(q.get("offset", 0)), int(q.get("limit", 50)), view if view in {"tp", "fp", "fn", "tn"} else ""))
                if route == "cell":
                    return self.respond(workspace.cell(q["dataset"], q["patch"], int(q["row"]), q["column"]))
                if route == "export":
                    return self.respond(workspace.export(q["dataset"]), content_type="text/csv; charset=utf-8")
                self.respond({"error": "Not found"}, 404)
            except Exception as exc:
                self.handle_error(exc)

        def do_POST(self):
            if not self.allowed(write=True):
                return
            try:
                if self.headers.get_content_type() != "application/json":
                    return self.respond({"error": "Expected application/json."}, 415)
                length = int(self.headers.get("Content-Length", 0))
                if not 0 < length <= 26_000_000:
                    raise ValueError("Request exceeds the upload limit.")
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload, dict):
                    raise ValueError("Expected a JSON object.")
                routes = {"/api/workspace/import": workspace.import_csv, "/api/workspace/settings": workspace.configure,
                    "/api/workspace/analyze": workspace.analyze, "/api/workspace/merge": workspace.merge,
                    "/api/workspace/review": workspace.review}
                action = routes.get(urlparse(self.path).path)
                if not action:
                    return self.respond({"error": "Not found"}, 404)
                self.respond(action(payload))
            except Exception as exc:
                self.handle_error(exc)
    return Handler


def main():
    parser = argparse.ArgumentParser(description="TabClinic: interactive data quality assessment")
    parser.add_argument("--host", choices=["127.0.0.1", "localhost"], default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8767)
    parser.add_argument("--store", help="Local directory for uploaded data, results and reviews")
    args = parser.parse_args()
    os.umask(0o077)
    workspace = Workspace(args.store)
    server = ThreadingHTTPServer((args.host, args.port), create_handler(workspace))
    print(f"TabClinic is available at http://{args.host}:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        workspace.config.clear()
        server.server_close()


if __name__ == "__main__":
    main()
