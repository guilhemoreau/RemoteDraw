"""HTTP server: one static page and a small JSON API over a Runner."""
import json
from urllib.parse import parse_qs
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .runner import Busy, Runner

MAX_UPLOAD = 20 * 1024 * 1024
INDEX = Path(__file__).with_name("static") / "index.html"
ACTIONS = {"/api/plot": "plot", "/api/cut": "cut", "/api/pause": "pause", "/api/resume": "resume",
           "/api/cancel": "cancel", "/api/poweroff": "poweroff",
           "/api/restart": "restart"}


class Handler(BaseHTTPRequestHandler):
    runner: Runner = None
    server_version = "AxiDraw"

    def log_message(self, *args):
        pass

    # ---- responses ---------------------------------------------------
    def _send(self, status, body: bytes, ctype):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, status=200):
        self._send(status, json.dumps(data).encode(), "application/json")

    def _error(self, status, message):
        self._json({"error": message}, status)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length else b""

    def _json_body(self):
        try:
            data = json.loads(self._body() or b"{}")
        except ValueError:
            raise ValueError("The request is not valid JSON.")
        if not isinstance(data, dict):
            raise ValueError("The request must be a JSON object.")
        return data

    def _guard(self, fn):
        try:
            fn()
        except Busy as e:
            self._error(409, str(e))
        except ValueError as e:
            self._error(400, str(e))

    # ---- routes ------------------------------------------------------
    def do_GET(self):
        url = urlsplit(self.path)
        path = url.path
        if path in ("/", "/index.html"):
            self._send(200, INDEX.read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/state":
            self._json(self.runner.state())
        elif path == "/api/settings":
            self._json(self.runner.get_settings())
        elif path == "/api/file":
            kind = (parse_qs(url.query).get("kind") or [""])[0]
            f = {"cut": self.runner.cut_svg, "preview": self.runner.cut_preview}.get(kind, self.runner.current)
            if self.runner.state()["state"] == "empty" or not f.exists():
                self._error(404, "No file.")
            else:
                self._send(200, f.read_bytes(), "image/svg+xml")
        else:
            self._error(404, "Not found.")

    def do_PUT(self):
        path = urlsplit(self.path).path
        if path == "/api/settings":
            return self._guard(lambda: self._json(self.runner.set_settings(self._json_body())))
        if path == "/api/view":
            def view():
                self.runner.set_view(str(self._json_body().get("view")))
                self._json(self.runner.state())
            return self._guard(view)
        self._error(404, "Not found.")

    def do_POST(self):
        path = urlsplit(self.path).path
        if path == "/api/upload":
            return self._upload()
        if path in ACTIONS:
            def act():
                getattr(self.runner, ACTIONS[path])()
                self._json(self.runner.state())
            return self._guard(act)
        if path == "/api/manual":
            def manual():
                data = self._json_body()
                self.runner.manual(str(data.get("cmd")), data.get("settings") or {})
                self._json(self.runner.state())
            return self._guard(manual)
        self._error(404, "Not found.")

    def _upload(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length > MAX_UPLOAD:
            self.close_connection = True
            return self._error(413, "The file is larger than 20 MB.")
        data = self.rfile.read(length) if length else b""
        if not data:
            return self._error(400, "The file is empty.")
        name = unquote(self.headers.get("X-Filename") or "drawing.svg")

        def up():
            self.runner.upload(name, data)
            self._json(self.runner.state())
        self._guard(up)


def make_server(runner: Runner, host: str, port: int) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"runner": runner})
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server
