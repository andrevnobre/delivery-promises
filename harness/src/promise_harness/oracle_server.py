"""The oracle candidate: the candidate interface served by `Expectations`, so correct by
construction and slow. Not a contestant: it exists to test the harness end to end (the
checker must pass it, and must fail it when an answer is tampered with).

    uv run python -m promise_harness.oracle_server --data data/generated/S-42 --listen 127.0.0.1:8080
"""

from __future__ import annotations

import argparse
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .expected import Expectations, RequestError


def make_handler(ex: Expectations, lock: threading.Lock, tamper=None):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"  # keep-alive

        def log_message(self, *args):  # quiet
            pass

        def _send(self, status: int, body: dict | None) -> None:
            raw = b"" if body is None else json.dumps(body, separators=(",", ":")).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            try:
                return json.loads(self.rfile.read(n) or b"null")
            except json.JSONDecodeError:
                raise RequestError("bad_request", "malformed JSON") from None

        def do_GET(self):
            if self.path == "/ready":
                return self._send(200, {"ready": True})
            self._send(404, {"error": "bad_request"})

        def do_POST(self):
            try:
                body = self._body()
                with lock:
                    if self.path == "/listing":
                        out = ex.listing(body)
                        return self._send(200, tamper(body, out) if tamper else out)
                    if self.path == "/stock-events":
                        if not isinstance(body, dict) or not isinstance(body.get("events"), list):
                            raise RequestError("bad_request", "events")
                        ex.apply_events(body["events"])
                        return self._send(202, None)
                    if self.path == "/area-events":
                        if not isinstance(body, dict) or not isinstance(body.get("events"), list):
                            raise RequestError("bad_request", "events")
                        ex.apply_area_events(body["events"])
                        return self._send(202, None)
                    if self.path == "/rate-tables":
                        if not isinstance(body, dict) or not isinstance(body.get("path"), str):
                            raise RequestError("bad_request", "path")
                        ex.replace_service(body.get("service"), Path(body["path"]))
                        return self._send(202, None)
                raise RequestError("bad_request", "unknown endpoint")
            except RequestError as e:
                self._send(400, {"error": e.code})

    return Handler


def serve(data: Path, listen: str, tamper=None) -> ThreadingHTTPServer:
    host, port = listen.rsplit(":", 1)
    ex = Expectations(data, geo=(data / "geo_areas.parquet").exists())  # Phase 7 files, when the dataset has them
    return ThreadingHTTPServer((host, int(port)), make_handler(ex, threading.Lock(), tamper))


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--listen", default="127.0.0.1:8080")
    a = p.parse_args()
    serve(a.data, a.listen).serve_forever()


if __name__ == "__main__":
    main()
