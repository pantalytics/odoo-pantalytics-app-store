# SPDX-License-Identifier: LGPL-3.0-or-later
"""A stand-in for the Pantalytics platform, for tools/e2e_self_hosted.sh and
tools/e2e_mail_pro_activate.sh.

Serves the public catalog from <data>/catalog.json (the test rewrites it
between steps), answers the anonymous ping with 204 and a pairing start
with a made-up code. Every request is appended to <data>/calls.jsonl, so
the test can check what pan_apps sent.

The pairing runs the way a person runs it: the start names an approval
page on this stub (`STUB_PUBLIC_URL`, the address a browser reaches it on;
example.com without it), Approve there marks the pairing approved and
sends the browser back to the Odoo that started it
(`<odoo_url>/pan_apps/pantalytics/return`, the platform's 303), and the
poll hands over the key once approved, never before.

A person signing in on the paired Odoo runs the same way: person/start
names `/person` on this stub, Sign in there marks it approved and sends the
browser to `<odoo_url>/pan_apps/pantalytics/person/return` (the platform's
person_page 303), and person/poll hands over the person key once.

With `PAN_STUB_PRIVATE_KEY` (base64 Ed25519; `keygen` prints a pair) it
also answers the connected routes: the heartbeat with a signed pan_apps
entitlement and a signed one for each app section it carries (Mail Pro's
`mail_pro`), and the store's state with the catalog and `hosted: false`,
the answer for an Odoo no provider of ours hosts. The Odoo checks those
signatures against the public half (`PAN_APPS_PUBLIC_KEY`). Without it
those routes are 404, as before.

    python3 stub_platform.py <data dir> [port]
    python3 stub_platform.py keygen        # "<private> <public>", base64
"""

import base64
import html
import json
import os
import sys
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

KEY = "mp_e2e_pan_apps_key"
DEVICE_TOKEN = "e2e-device-token"
USER_CODE = "E2E-0000"
PUBLIC_URL = (os.environ.get("STUB_PUBLIC_URL") or "").rstrip("/")
# The pairing as the platform keeps it: which Odoo started it, approved or not.
PAIRING = {"odoo_url": "", "approved": False}
# A person signing in on the paired Odoo (docs/plans/per-person-sign-in.md):
# approved on /person, collected once by person/poll.
PERSON_TOKEN = "e2e-person-token"
PERSON_CODE = "E2E-1111"
PERSON_KEY = "pp_e2e_person_key"
PERSON = {"approved": False, "collected": False}
LOCK = threading.Lock()
DATA = Path(".")


def _iso(value):
    return value.astimezone(UTC).replace(microsecond=0).isoformat()


def _signed(payload):
    """The platform's apps/signing.py: Ed25519 over canonical JSON."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    raw = base64.b64decode(os.environ["PAN_STUB_PRIVATE_KEY"])
    data = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    signature = Ed25519PrivateKey.from_private_bytes(raw).sign(data)
    return {"entitlement": payload, "signature": base64.b64encode(signature).decode()}


def pan_apps_entitlement(db_uuid):
    now = datetime.now(UTC)
    return {
        "version": 1,
        "app": "pan_apps",
        "installation_id": 2,
        "db_uuid": db_uuid,
        "status": "active",
        "staging": False,
        "issued_at": _iso(now),
        "valid_until": _iso(now + timedelta(days=7)),
    }


def mail_pro_entitlement(db_uuid):
    """The shape of the platform's apps/entitlement.py for Mail Pro."""
    now = datetime.now(UTC)
    return {
        "version": 1,
        "installation_id": 1,
        "db_uuid": db_uuid,
        "status": "active",
        "plan": "e2e",
        "daily_send_limit": 1000,
        "mails_included": 0,
        "mails_used_month": 0,
        "card": True,
        "issued_at": _iso(now),
        "valid_until": _iso(now + timedelta(days=7)),
        "latest_version": "",
        "message": "",
        "improve": False,
        "improve_host": "",
        "improve_token": "",
        "replay_sample": 0.0,
        "staging": False,
        "workspace_name": "E2E Workspace",
    }


APPROVE_PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>Pantalytics: connect Odoo</title>
<style>body{{font:16px system-ui;max-width:32rem;margin:4rem auto}}
button{{font-size:1rem;padding:.5rem 1.5rem}}</style></head>
<body><h1>Connect this Odoo to Pantalytics</h1>
<p>Code <b id="code">{code}</b></p><p>Odoo: <span id="odoo">{odoo}</span></p>
<form method="post" action="/approve"><input type="hidden" name="code" value="{code}">
<button id="approve" type="submit">Approve</button></form>
<p><small>e2e stub platform</small></p></body></html>"""


PERSON_PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>Sign in from Odoo</title>
<style>body{{font:16px system-ui;max-width:28rem;margin:3rem auto}}
button{{font-size:1rem;padding:.5rem 1.5rem}}</style></head>
<body><h1>Sign in from Odoo</h1>
<p>Sign in on <b id="odoo">{odoo}</b> as <b>ann@example.com</b>.</p>
<form method="post" action="/person"><input type="hidden" name="code" value="{code}">
<button id="sign-in" type="submit">Sign in</button></form>
<p><small>e2e stub platform</small></p></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def _record(self, body):
        with (DATA / "calls.jsonl").open("a", encoding="utf-8") as calls:
            calls.write(
                json.dumps({"method": self.command, "path": self.path, "body": body})
                + "\n"
            )

    def _send(self, status, data=b"", content_type=None, headers=()):
        self.send_response(status)
        if content_type:
            self.send_header("Content-Type", content_type)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _answer(self, status, payload=None):
        if payload is None:
            return self._send(status)
        return self._send(status, json.dumps(payload).encode(), "application/json")

    def _catalog(self):
        return json.loads((DATA / "catalog.json").read_text())

    def do_GET(self):
        self._record(None)
        parts = urlsplit(self.path)
        if parts.path == "/api/v1/apps/catalog":
            self._answer(200, self._catalog())
        elif parts.path == "/approve":
            code = (parse_qs(parts.query).get("code") or [""])[0]
            page = APPROVE_PAGE.format(
                code=html.escape(code), odoo=html.escape(PAIRING["odoo_url"])
            )
            self._send(200, page.encode(), "text/html; charset=utf-8")
        elif parts.path == "/person":
            code = (parse_qs(parts.query).get("code") or [""])[0]
            page = PERSON_PAGE.format(
                code=html.escape(code), odoo=html.escape(PAIRING["odoo_url"])
            )
            self._send(200, page.encode(), "text/html; charset=utf-8")
        else:
            self._answer(404, {"error": "not here"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        path = self.path.split("?")[0]
        if path == "/approve":
            self._record(raw.decode("utf-8", "replace"))
            with LOCK:
                PAIRING["approved"] = True
                back = PAIRING["odoo_url"]
            # The platform's link_page.approve: 303 to the Odoo's return route.
            self._send(
                303, headers=[("Location", f"{back}/pan_apps/pantalytics/return")]
            )
            return
        if path == "/person":
            self._record(raw.decode("utf-8", "replace"))
            with LOCK:
                PERSON["approved"] = True
                back = PAIRING["odoo_url"]
            # The platform's person_page: 303 to the Odoo's person return route.
            self._send(
                303,
                headers=[("Location", f"{back}/pan_apps/pantalytics/person/return")],
            )
            return
        try:
            body = json.loads(raw or b"null")
        except ValueError:
            body = raw.decode("utf-8", "replace")
        self._record(body)
        body = body if isinstance(body, dict) else {}
        signs = bool(os.environ.get("PAN_STUB_PRIVATE_KEY"))
        if path == "/api/v1/apps/ping":
            self._answer(204)
        elif path == "/api/v1/apps/link/start":
            with LOCK:
                PAIRING["odoo_url"] = (body.get("odoo_url") or "").rstrip("/")
                PAIRING["approved"] = False
            verify = (
                f"{PUBLIC_URL}/approve" if PUBLIC_URL else "https://example.com/connect"
            )
            self._answer(
                200,
                {
                    "status": "started",
                    "user_code": USER_CODE,
                    "verify_url": verify,
                    "verify_url_complete": f"{verify}?code={USER_CODE}",
                    "device_token": DEVICE_TOKEN,
                },
            )
        elif path == "/api/v1/apps/link/poll":
            with LOCK:
                approved = PAIRING["approved"]
            if approved and body.get("device_token") == DEVICE_TOKEN:
                self._answer(200, {"status": "linked", "key": KEY})
            else:
                self._answer(200, {"status": "pending"})
        elif path == "/api/v1/apps/person/start":
            with LOCK:
                PERSON.update(approved=False, collected=False)
            verify = (
                f"{PUBLIC_URL}/person" if PUBLIC_URL else "https://example.com/person"
            )
            self._answer(
                200,
                {
                    "status": "started",
                    "user_code": PERSON_CODE,
                    "verify_url": verify,
                    "verify_url_complete": f"{verify}?code={PERSON_CODE}",
                    "device_token": PERSON_TOKEN,
                    "interval_seconds": 2,
                },
            )
        elif path == "/api/v1/apps/person/poll":
            with LOCK:
                ready = PERSON["approved"] and not PERSON["collected"]
                done = PERSON["collected"]
                if ready and body.get("device_token") == PERSON_TOKEN:
                    PERSON["collected"] = True
            if done:
                self._answer(409, {"status": "collected"})
            elif ready:
                self._answer(
                    200,
                    {
                        "status": "approved",
                        "person_key": PERSON_KEY,
                        "name": "Ann Example",
                        "email": "ann@example.com",
                    },
                )
            else:
                self._answer(200, {"status": "pending"})
        elif path == "/api/v1/apps/heartbeat" and signs:
            answer = _signed(pan_apps_entitlement(body.get("db_uuid", "")))
            apps = {}
            for code, section in (body.get("apps") or {}).items():
                if code != "mail_pro":
                    apps[code] = {"status": "unknown_app"}
                    continue
                # The carried body is Mail Pro's own, db_uuid included.
                apps[code] = _signed(mail_pro_entitlement(section.get("db_uuid", "")))
            if apps:
                answer["apps"] = apps
            self._answer(200, answer)
        elif path == "/api/v1/apps/state" and signs:
            # An Odoo no provider of ours hosts: the apps as the catalog has
            # them, and `hosted: false`, so it installs them itself.
            self._answer(200, {**self._catalog(), "hosted": False})
        else:
            self._answer(404, {"error": "not here"})

    def log_message(self, fmt, *args):
        sys.stderr.write("stub: " + fmt % args + "\n")


def keygen():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = Ed25519PrivateKey.generate()
    private = key.private_bytes(
        serialization.Encoding.Raw,
        serialization.PrivateFormat.Raw,
        serialization.NoEncryption(),
    )
    public = key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    print(base64.b64encode(private).decode(), base64.b64encode(public).decode())


if __name__ == "__main__":
    if sys.argv[1] == "keygen":
        keygen()
        sys.exit(0)
    DATA = Path(sys.argv[1])
    PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8000
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
