# SPDX-License-Identifier: AGPL-3.0-or-later
"""A stand-in for the Pantalytics platform, for tools/e2e_self_hosted.sh.

Serves the public catalog from <data>/catalog.json (the test rewrites it
between steps), answers the anonymous ping with 204 and a pairing start
with a made-up code. Every request is appended to <data>/calls.jsonl, so
the test can check what pan_apps sent.

    python3 stub_platform.py <data dir> [port]
"""

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DATA = Path(sys.argv[1])
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8000


class Handler(BaseHTTPRequestHandler):
    def _record(self, body):
        with (DATA / "calls.jsonl").open("a", encoding="utf-8") as calls:
            calls.write(
                json.dumps({"method": self.command, "path": self.path, "body": body})
                + "\n"
            )

    def _answer(self, status, payload=None):
        data = json.dumps(payload).encode() if payload is not None else b""
        self.send_response(status)
        if data:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._record(None)
        if self.path.split("?")[0] == "/api/v1/apps/catalog":
            self._answer(200, json.loads((DATA / "catalog.json").read_text()))
        else:
            self._answer(404, {"error": "not here"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw or b"null")
        except ValueError:
            body = raw.decode("utf-8", "replace")
        self._record(body)
        path = self.path.split("?")[0]
        if path == "/api/v1/apps/ping":
            self._answer(204)
        elif path == "/api/v1/apps/link/start":
            self._answer(
                200,
                {
                    "status": "started",
                    "user_code": "E2E-0000",
                    "verify_url": "https://example.com/connect",
                    "verify_url_complete": "https://example.com/connect?code=E2E-0000",
                    "device_token": "e2e-device-token",
                },
            )
        elif path == "/api/v1/apps/link/poll":
            self._answer(200, {"status": "pending"})
        else:
            self._answer(404, {"error": "not here"})

    def log_message(self, fmt, *args):
        sys.stderr.write("stub: " + fmt % args + "\n")


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
