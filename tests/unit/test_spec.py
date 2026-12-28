"""The cases that every Koha Solutions client passes, whatever its language: cases.json of koha-api-spec."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import pytest

from koha_api import Koha, KohaError, contains

CASES = json.loads((Path(__file__).parents[1] / "spec/cases.json").read_text(encoding="utf-8"))["cases"]
SIGN_IN = {"key": ("id", "s3cret", "oauth"), "basic": ("user", "päss", "basic"), "none": ("", "", "none")}


def rows(value):
    if isinstance(value, dict) and set(value) == {"rows"}:
        return [{"patron_id": n} for n in range(value["rows"][0], value["rows"][1] + 1)]
    return value


class Script(HTTPServer):
    """Answers the listed requests in their order and notes every difference."""

    def __init__(self, case):
        super().__init__(("127.0.0.1", 0), Handler)
        self.case, self.wrong, self.sign_ins, self.next = case, [], 0, 0

    def answer(self, method, target, headers, body):
        parts = urlsplit(target)
        path = parts.path.removeprefix("/api/v1")
        if path == "/oauth/token":
            self.sign_ins += 1
            told = {"grant_type": "client_credentials", "client_id": "id", "client_secret": "s3cret"}
            self.same("the sign-in", dict(parse_qsl(body.decode())), told)
            return self.case.get("token") or {"status": 200, "body": {"access_token": f"token{self.sign_ins}"}}
        if self.next == len(self.case["server"]):
            self.wrong.append(f"one request too many: {method} {target}")
            return {"status": 500, "body": None}
        step = self.case["server"][self.next]
        self.next += 1
        want = step["expect"]
        self.same("the request", (method, path), (want["method"], want["path"]))
        if "query" in want:
            got = dict(parse_qsl(parts.query, keep_blank_values=True))
            for name, value in want["query"].items():
                if isinstance(value, dict) and name in got:
                    got[name] = {"json": json.loads(got[name])}
            self.same("the query", got, want["query"])
        for name, value in want.get("headers", {}).items():
            self.same(name, headers.get(name), value)
        for name in want.get("withoutHeaders", []):
            self.same(name, headers.get(name), None)
        if "body" in want:
            self.same("the body", json.loads(body), want["body"])
        return step["answer"]

    def same(self, what, got, want):
        if got != want:
            self.wrong.append(f"{what}: {got!r}, not {want!r}")


class Handler(BaseHTTPRequestHandler):
    def reply(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        answer = self.server.answer(self.command, self.path, self.headers, body)
        content = rows({"rows": answer["rows"]}) if "rows" in answer else answer.get("body")
        data = answer["text"] if "text" in answer else "" if content is None else json.dumps(content)
        self.send_response(answer["status"])
        for name, value in {"Content-Type": "application/json;charset=UTF-8", **answer.get("headers", {})}.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(data.encode())))
        self.end_headers()
        self.wfile.write(data.encode())

    do_GET = do_POST = do_PUT = do_DELETE = reply

    def log_message(self, *args):
        pass


def perform(koha, do):
    if "on" not in do:
        more = {"params": do.get("params")} if do["call"] == "get" else {"body": do["body"]} if "body" in do else {}
        return getattr(koha, do["call"])(do["path"], **more)
    collection = getattr(koha, do["on"])
    embed = do.get("embed", "")
    if do["call"] == "get":
        return collection.get(do["id"], embed=embed)
    fields = {
        name: contains(value["contains"]) if isinstance(value, dict) else value
        for name, value in do.get("filters", {}).items()
    }
    if do["call"] == "find":
        return collection.find(do.get("q"), embed=embed, **fields)
    return list(
        collection.list(do.get("q"), limit=do.get("limit"), order_by=do.get("orderBy", ""), embed=embed, **fields)
    )


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_shared_case(case):
    with Script(case) as server:
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        name, secret, auth = SIGN_IN[case.get("signIn", "key")]
        koha = Koha(f"http://127.0.0.1:{server.server_port}", name, secret, auth=auth, sleep=lambda seconds: None)
        try:
            if "fails" in case:
                with pytest.raises(KohaError) as caught:
                    perform(koha, case["do"])
                want = case["fails"]
                assert want["reason"] in caught.value.message
                assert want.get("fix", "") in caught.value.fix
                assert "status" not in want or caught.value.status == want["status"]
            else:
                assert perform(koha, case["do"]) == rows(case["gives"])
        finally:
            server.shutdown()
        assert server.wrong == []
        assert server.next == len(case["server"]), "not every request was sent"
        assert server.sign_ins == case.get("signIns", 1)
