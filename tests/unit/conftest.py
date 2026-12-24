"""A small Koha on a real HTTP port. Its answers were captured from Koha 26.11.00."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest


class FakeKoha:
    def __init__(self):
        self.requests = []
        self.tokens = 0
        self.expires_in = 3600
        self.valid = set()
        self.routes = {}
        self.rows = [{"patron_id": n, "surname": f"Khan {n}", "cardnumber": f"C{n}"} for n in range(1, 251)]

    def answer(self, method, path, status, body, headers=None):
        self.routes[method, path] = (status, body, headers or {})

    def handle(self, method, target, headers, body):
        parts = urlsplit(target)
        path, query = parts.path.removeprefix("/api/v1"), {k: v[0] for k, v in parse_qs(parts.query).items()}
        self.requests.append({"method": method, "path": path, "query": query, "headers": headers, "body": body})
        if (method, path) in self.routes:
            return self.routes[method, path]
        if path == "/oauth/token":
            form = parse_qs(body.decode())
            if form.get("client_secret") != ["s3cret"]:
                return 403, {"error": "unauthorized_client"}, {}
            self.tokens += 1
            self.valid = {f"token{self.tokens}"}
            return 200, {"access_token": f"token{self.tokens}", "expires_in": self.expires_in}, {}
        if headers.get("Authorization", "").removeprefix("Bearer ") not in self.valid:
            return 401, {"error": "Authentication failure."}, {}
        if path == "/patrons":
            page, size = int(query.get("_page", 1)), int(query.get("_per_page", 20))
            return 200, self.rows[(page - 1) * size : page * size], {"X-Total-Count": str(len(self.rows))}
        if path == "/libraries":
            return 200, [{"library_id": "CPL", "name": "Centerville"}], {"X-Total-Count": "1"}
        return 404, {"error": "Not found", "error_code": "not_found"}, {}

    def sent(self, path):
        return [request for request in self.requests if request["path"] == path]


@pytest.fixture
def fake():
    koha = FakeKoha()

    class Handler(BaseHTTPRequestHandler):
        def reply(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            status, answer, headers = koha.handle(self.command, self.path, dict(self.headers), body)
            data = answer if isinstance(answer, bytes) else b"" if answer is None else json.dumps(answer).encode()
            self.send_response(status)
            for name, value in {"Content-Type": "application/json;charset=UTF-8", **headers}.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_PUT = do_DELETE = reply

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    koha.url = f"http://127.0.0.1:{server.server_port}"
    yield koha
    server.shutdown()
    server.server_close()


@pytest.fixture(autouse=True)
def own_config(tmp_path, monkeypatch):
    """No test may read or write the real saved keys."""
    for name in ("KOHA_URL", "KOHA_CLIENT_ID", "KOHA_CLIENT_SECRET", "KOHA_AUTH", "KOHA_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / "config" / "config.toml"
    monkeypatch.setenv("KOHA_API_CONFIG", str(path))
    return path
