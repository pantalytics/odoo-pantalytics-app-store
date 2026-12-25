# SPDX-License-Identifier: LGPL-3.0-or-later
"""This database's link to its Pantalytics workspace, the key Apps calls with.

**Pairing.** The platform pairs a new Odoo itself when it builds it: it
signs in as the admin and calls `accept_key`. After a restore onto another
database (a new database uuid, so the old key answers `wrong_database`),
the Pantalytics row in Settings, Pantalytics Apps (or Sign In under
Preferences, tab Pantalytics) pairs it again: the platform's
approval page opens, and its button back lands on
`/pan_apps/pantalytics/return`, which collects the key. That button brings
a one-time value (`confirm`), kept when its hash is the one the start was
answered with (`take_confirm`); the platform hands the key to a poll that
shows it, so only to the Odoo at the address that was approved. The answer also
carries the approver's person key: who started the pairing
(`person_user_id`) is signed in at once (res_users.py).

**People.** Every call made for an administrator (a button, a screen)
carries that administrator's person key in `X-Pantalytics-Person`
(`_person_key`); a cron's call carries none (NO_PERSON).

**Trust.** One heartbeat a day brings a signed entitlement. It is stored
only when its Ed25519 signature checks out against the key this module
ships and its database uuid is this database's. It says `staging` for a
copy, and a copy installs nothing (`is_copy`): neither does a database Odoo
neutralized.

**There is one row**, created at the first connect; `current()` is it.
"""

import hashlib
import hmac
import json
import logging
import os
import re
import time
from urllib.parse import urlsplit

from odoo import _, api, fields, models, release
from odoo.exceptions import AccessError, UserError
from odoo.http import request

from . import platform

_logger = logging.getLogger(__name__)

#: Where Connect was pressed, for the way back from the approval page to land
#: on. The platform sends every approval to one fixed path on this Odoo
#: (`/pan_apps/pantalytics/return`), so the place lives in the session, set
#: by `action_connect` and popped once by the return route (`safe_back`).
CONNECT_BACK_KEY = "pan_apps_pantalytics_back"
#: One line for the screen the way back lands on (`{title, message,
#: type}`): set when the approval starts an install (`remember_notice`),
#: shown once as a notification and popped by `ir.http.session_info`.
NOTICE_KEY = "pan_apps_notice"
#: Where the way back lands when nobody said, or what was said is not a path
#: on this Odoo.
DEFAULT_BACK = "/odoo/apps"
#: Odoo.sh's stage names for a branch that is not production.
COPY_STAGES = ("staging", "dev")
#: Context key of a call made for nobody (a cron): no person header.
NO_PERSON = "pan_apps_no_person"
#: Context key of the way back from an approval page: a poll answered
#: `too_soon` waits the platform's floor once and asks again.
WAIT_ONCE = "pan_apps_wait_once"
#: Where to connect, for a sentence that sends someone there.
CONNECT_FIRST = "Not connected. Connect under Settings > Apps."


def safe_back(back, fallback=DEFAULT_BACK):
    """A path on this Odoo, or `fallback`. Never another host: no scheme,
    no `//`, and no backslash, which a browser reads as a slash."""
    if (
        isinstance(back, str)
        and back.startswith("/")
        and not back.startswith("//")
        and "\\" not in back
    ):
        return back
    return fallback


def remember_notice(title, message, kind="info"):
    """Keep one line for the next screen this browser loads (NOTICE_KEY).
    Nothing outside a request: a cron has nobody to tell."""
    if request:
        request.session[NOTICE_KEY] = {
            "title": title,
            "message": message,
            "type": kind,
        }


def _referer_path():
    """The screen a button was pressed on: the path of the RPC's Referer, on
    this host only."""
    httprequest = getattr(request, "httprequest", None)
    if not httprequest or not httprequest.referrer:
        return False
    parts = urlsplit(httprequest.referrer)
    if parts.netloc != httprequest.host:
        return False
    return parts.path + (f"?{parts.query}" if parts.query else "")


STATUS = [
    ("not_connected", "Not Connected"),
    ("pending", "Waiting for Approval"),
    ("active", "Connected"),
    ("revoked", "Disconnected"),
    ("invalid", "Key Refused"),
]

# What the platform's refusal codes mean to the person who pressed a button.
REFUSALS = {
    "staging": "This is a staging database. Install apps on production.",
    "not_hosted": "This Odoo instance is not hosted by Pantalytics.",
    "unknown_app": "App not found.",
    "not_offered": "App not available. Refresh Apps and try again.",
    "host_error": "The server did not answer. Try again in a minute.",
    "host_unreachable": "The server did not answer. Try again in a minute.",
    "host_refused": "The server refused the request. Mail support@pantalytics.com.",
    "limited": "Hourly limit for this app reached. Try again later.",
    "busy": "This app is already being installed or updated.",
    "no_space": "Not enough disk space on the server.",
    "too_soon": "Too many requests. Try again in a minute.",
    "wrong_database": "Connected as another database. Connect again under Settings > Apps.",
    "store_unavailable": "The store is not available. Try again in a few minutes.",
    "revoked": "Disconnected. Connect again under Settings > Apps.",
    "github_not_connected": "Private repository: connect GitHub first.",
    "invalid": "Key refused. Connect again under Settings > Apps.",
}


#: The pairing poll's answers after which there is nothing left to collect.
#: Any other answer, or none, keeps the pairing under way.
FINAL_POLL = ("expired", "unknown", "collected", "bad_request")
#: The store's refusals that mean this Odoo's key no longer works.
DEAD = ("revoked", "invalid", "wrong_database")
#: A 200 without what the route must carry: a web page at the platform's
#: address, a proxy that mangled the body.
UNREADABLE = "Unexpected answer. Try again in a minute."
#: Any answer this module has no sentence for: the code goes to the log,
#: never to the screen.
NOT_NOW = "Pantalytics is not available. Try again in a few minutes."
#: A second start within the platform's floor (429).
TOO_MANY = "Too many tries. Try again in a minute."
#: Disconnect when Pantalytics could not be told: done here all the same.
NOT_ENDED = "Disconnected here. Pantalytics still lists it as connected."


#: A search is not about one app: its own sentences for these refusals.
SEARCH_REFUSALS = {
    "busy": "Busy. Try again in a minute.",
    "limited": "Hourly search limit reached. Try again later.",
    "bad_request": "Search failed. Reload the page and try again.",
}


class Refusal(UserError):
    """A UserError of ours that the screen shows as Odoo's own warning.

    The web client picks the dialog by the exception's class name and knows
    only Odoo's own (web/static/src/core/errors/error_handlers.js), so a
    subclass would open the error dialog with a traceback. It falls back to
    `context["exception_class"]`, which names UserError here."""

    def __init__(self, message):
        super().__init__(message)
        self.context = {"exception_class": "odoo.exceptions.UserError"}


class StoreRefused(Refusal):
    """The platform refused a store call. `status` is its code, for a
    caller that handles some refusals itself."""

    def __init__(self, message, status=""):
        super().__init__(message)
        self.status = status


class NoAnswerInTime(Refusal):
    """The request reached Pantalytics but no answer came in time: it may
    be doing what it was asked."""


#: What Find More Apps says on an Odoo that is not connected.
SEARCH_CONNECT = "Not connected to Pantalytics."
#: What Find More Apps says to someone who is not an administrator.
SEARCH_ADMIN = "Ask your administrator to add apps."
#: The panel's page of Odoo instances: install happens there for now.
PANEL_PATH = "/admin/instances"
#: Results one search asks for, the platform's most.
SEARCH_LIMIT = 50


class PanAppsLink(models.Model):
    _name = "pan.apps.link"
    _description = "Pantalytics Apps connection"

    status = fields.Selection(STATUS, default="not_connected", required=True)
    key = fields.Char(groups="base.group_system", copy=False)
    user_code = fields.Char(copy=False)
    verify_url = fields.Char(copy=False)
    device_token = fields.Char(groups="base.group_system", copy=False)
    #: The hash of the value the approval page's button brings back, and the
    #: value once it did (`take_confirm`). Neither: a platform from before it.
    #: prefetch=False: see ir_module_module.py.
    confirm_hash = fields.Char(groups="base.group_system", copy=False, prefetch=False)
    confirm = fields.Char(groups="base.group_system", copy=False, prefetch=False)
    staging = fields.Boolean(readonly=True, copy=False)
    valid_until = fields.Datetime(readonly=True, copy=False)
    entitlement_json = fields.Text(readonly=True, copy=False)
    last_check = fields.Datetime(readonly=True, copy=False)
    last_sync = fields.Datetime(readonly=True, copy=False)
    last_error = fields.Char(readonly=True, copy=False)
    #: Who started the pairing under way: the approval's person key is
    #: theirs (res_users.py).
    person_user_id = fields.Many2one("res.users", readonly=True, copy=False)
    #: Until when the approval page under way can still be approved, as the
    #: platform said: Connect pressed again opens that page, not a new one.
    pairing_expires = fields.Datetime(readonly=True, copy=False)

    @api.model
    def current(self):
        return self.sudo().search([], limit=1)

    @api.model
    def _db_uuid(self):
        return self.env["ir.config_parameter"].sudo().get_param("database.uuid", "")

    @api.model
    def _module_version(self):
        module = self.env["ir.module.module"].sudo().search([("name", "=", "pan_apps")])
        return module.latest_version or ""

    def belongs_here(self):
        """False when the last signed answer named another database: a
        restore that got a new database.uuid. The platform refuses every
        call then (`wrong_database`), and the screens offer Connect."""
        self.ensure_one()
        try:
            named = json.loads(self.entitlement_json or "{}").get("db_uuid")
        except (ValueError, AttributeError):
            return True
        return not named or named == self._db_uuid()

    def is_connected(self):
        """Connected, and to this database."""
        return bool(self) and self.status == "active" and self.belongs_here()

    @api.model
    def is_copy(self):
        """A database Odoo neutralized, or one the platform says is staging."""
        param = (
            self.env["ir.config_parameter"].sudo().get_param("database.is_neutralized")
        )
        return bool(param) or bool(self.current().staging)

    def _check_admin(self):
        if not self.env.su and not self.env.user.has_group("base.group_system"):
            raise AccessError(
                _("Only administrators can change the Pantalytics connection.")
            )

    def checking(self):
        """Connected, and Pantalytics has not confirmed it (any more): no
        answer yet, or the last one ended. What the screens then say."""
        return self.is_connected() and (
            not self.valid_until or self.valid_until < fields.Datetime.now()
        )

    # ---- pairing -------------------------------------------------------

    @api.model
    def action_connect(self):
        """Ask the platform for a pairing and open its approval page. One
        under way and not expired: its page again, so there is only ever
        one page to approve."""
        self._check_admin()
        link = self.current() or self.sudo().create({})
        if link.is_connected():
            # A tab opened before connecting: starting a pairing now would
            # disconnect an Odoo whose key works.
            return {"type": "ir.actions.client", "tag": "reload"}
        if link._pairing_open():
            self._remember_back()
            return {
                "type": "ir.actions.act_url",
                "url": link.verify_url,
                "target": "self",
            }
        start = {
            "db_uuid": self._db_uuid(),
            "odoo_url": self._address()
            if self._restored()
            else self.env["ir.config_parameter"].sudo().get_param("web.base.url", ""),
            "module_version": self._module_version(),
            "confirm": True,
        }
        if self.sees_a_copy():
            # Only on a copy: the approval page then asks which production
            # it is a copy of. Never `staging: false`.
            start["staging"] = True
        code, body = self._call(platform.LINK_PREFIX + "/start", start)
        if code != 200 or body.get("status") != "started":
            _logger.warning("[Apps] pairing start answered HTTP %s: %s", code, body)
            raise UserError(_(TOO_MANY) if code == 429 else _(NOT_NOW))
        link.sudo().write(
            {
                "status": "pending",
                "user_code": body["user_code"],
                "verify_url": body.get("verify_url_complete") or body["verify_url"],
                "device_token": body["device_token"],
                "confirm_hash": body.get("confirm_sha256"),
                "confirm": False,
                "last_error": False,
                "person_user_id": self.env.uid,
                "pairing_expires": platform.expires(body),
            }
        )
        self._remember_back()
        return {"type": "ir.actions.act_url", "url": link.verify_url, "target": "self"}

    def _pairing_open(self):
        """A pairing under way whose page can still be approved."""
        self.ensure_one()
        return bool(
            self.status == "pending"
            and self.verify_url
            and self.sudo().device_token
            and self.pairing_expires
            and self.pairing_expires > fields.Datetime.now()
        )

    @api.model
    def sees_a_copy(self):
        """Can this database tell from where it stands that it is a copy:
        Odoo neutralized it, or Odoo.sh runs it as a staging or dev branch.
        What the start call reports as `staging`; never an echo of the
        platform's own answer (`staging` on the row), which would keep a
        database staging after the platform moved it."""
        param = (
            self.env["ir.config_parameter"].sudo().get_param("database.is_neutralized")
        )
        return bool(param) or os.environ.get("ODOO_STAGE", "") in COPY_STAGES

    @api.model
    def _remember_back(self):
        """Keep where Connect was pressed, for the return route to land on.

        A caller that knows says so in the context (`pan_apps_back`, the
        Inbox's gate of Mail Pro); otherwise the Referer of the RPC. Checked
        on the way out (`safe_back`), never trusted here."""
        if not request:
            return
        back = self.env.context.get("pan_apps_back") or _referer_path()
        request.session[CONNECT_BACK_KEY] = back or False

    @api.private
    def take_confirm(self, value):
        """Keep the value the approval page sent back with, when it is the
        one this pairing was started with. The browser that brings it need
        not be signed in here: a colleague may have approved the link."""
        link = self.current()
        if (
            link
            and link.status == "pending"
            and link.confirm_hash
            and isinstance(value, str)
            and hmac.compare_digest(
                hashlib.sha256(value.encode()).hexdigest(), link.confirm_hash
            )
        ):
            link.confirm = value

    def _poll(self):
        link = self.sudo()
        body = {"device_token": link.device_token}
        if link.confirm:
            body["confirm"] = link.confirm
        return self._call(platform.LINK_PREFIX + "/poll", body)

    def action_check_approval(self):
        """Collect the key once the pairing is approved."""
        self.ensure_one()
        self._check_admin()
        if self.status != "pending" or not self.sudo().device_token:
            return False
        code, body = self._poll()
        if body.get("status") == "too_soon" and self.env.context.get(WAIT_ONCE):
            # The way back from the approval page: asked within the
            # platform's floor of another look. Wait it out once.
            time.sleep(platform.POLL_FLOOR_SECONDS)
            code, body = self._poll()
        if body.get("status") == "linked" and body.get("key"):
            # The approver is signed in at once: before the first sync, so
            # that sync is already theirs.
            person = self.sudo().person_user_id or self.env.user
            if body.get("person_key"):
                person._pan_apps_signed_in_as(body, sync=False, notice=False)
            self.sudo().person_user_id = False
            # What was asked for is the connection: say that, not the
            # sign-in that came with it. An install the approval started
            # (`_pan_after_connect`) says its own line instead.
            remember_notice(_("Connected"), _("Connected to Pantalytics"), "success")
            self.accept_key(body["key"])
            name = self.workspace_name()
            if (
                name
                and request
                and request.session.get(NOTICE_KEY, {}).get("title") == _("Connected")
            ):
                remember_notice(_("Connected"), _("Connected to %s", name), "success")
            return True
        status = body.get("status")
        if status not in FINAL_POLL:
            # Still waiting, or an answer this Odoo cannot read (a gateway
            # page while Pantalytics deploys): the approval may still be
            # there to collect, so the pairing stays.
            return False
        if status == "collected":
            remember_notice(
                _("Not Connected"),
                _("Not approved. Connect again."),
                "warning",
            )
        self.sudo().write(
            {
                "status": "not_connected",
                "device_token": False,
                "confirm_hash": False,
                "confirm": False,
                "user_code": False,
                "person_user_id": False,
                "pairing_expires": False,
            }
        )
        return False

    @api.model
    def accept_key(self, key):
        """The platform hands this Odoo its key: at the build, or after a
        pairing approved in its panel."""
        self._check_admin()
        if not isinstance(key, str) or not key.startswith("mp_") or len(key) > 128:
            raise UserError(_("This is not a Pantalytics installation key."))
        link = self.current() or self.sudo().create({})
        link.sudo().write(
            {
                "key": key,
                "status": "active",
                "user_code": False,
                "verify_url": False,
                "device_token": False,
                "confirm_hash": False,
                "confirm": False,
                "pairing_expires": False,
                "valid_until": False,
                # The new key is this database's: what was signed for the
                # one before (a restore) must not keep it disconnected
                # until the next heartbeat.
                "entitlement_json": False,
                "staging": False,
                "last_error": False,
            }
        )
        link._heartbeat_guarded()
        Module = self.env["ir.module.module"]
        synced = Module._pan_sync_guarded()
        Module._pan_after_connect(synced=synced)
        return {"status": link.status, "last_error": link.last_error or ""}

    def action_disconnect(self):
        """Forget the key here, after asking Pantalytics to end the pairing
        (`_end_at_platform`). Pantalytics not reached: disconnected here all
        the same, and `last_error` says so in one sentence."""
        self.ensure_one()
        self._check_admin()
        ended = self._end_at_platform()
        self.sudo().write(
            {
                "status": "not_connected",
                "key": False,
                "staging": False,
                "valid_until": False,
                "entitlement_json": False,
                "last_error": False if ended else _(NOT_ENDED),
            }
        )
        return True

    def _end_at_platform(self):
        """Ask Pantalytics to end this pairing, so the key stops working
        there too (`link/end`). True when it did, or when there is nothing
        of this database's to end: no key, the key is already dead there,
        or it belongs to another database. A neutralized copy whose key the
        platform never called staging holds production's key: ending it
        would disconnect production, so it is left alone."""
        key = self.sudo().key
        if not key:
            return True
        if self.sees_a_copy() and not self.staging:
            return True
        try:
            code, answer = self._call(
                platform.LINK_END_PATH,
                {"db_uuid": self._db_uuid()},
                key=key,
                timeout=platform.END_TIMEOUT,
                address=self._address(),
            )
        except UserError:
            return False
        status = answer.get("status") or ("invalid" if code == 401 else "")
        if status == "wrong_database" and self.belongs_here():
            # Another address is the connected one: a restore's Disconnect
            # is its own only. The connected database itself, opened at
            # another address, stays listed.
            return self._restored()
        if (code == 200 and status == "ended") or status in DEAD:
            return True
        _logger.warning("[Apps] link/end answered HTTP %s (%r)", code, status)
        return False

    # ---- calls ---------------------------------------------------------

    @api.model
    def _person_key(self):
        """The person key of the administrator this call is made for: the
        user of the button or screen, when signed in. None for a cron's
        call (NO_PERSON) and for anyone not signed in."""
        if self.env.context.get(NO_PERSON):
            return None
        user = self.env.user
        if not user or not user.has_group("base.group_system"):
            return None
        return user.sudo().pan_apps_person_key or None

    @api.model
    def _call(
        self,
        path,
        body,
        key=None,
        method="POST",
        timeout=platform.TIMEOUT,
        person=None,
        address=None,
    ):
        # Only a call for a person names one, and only a restored database
        # says its address: a stand-in that does not know a header is not
        # handed it.
        extra = {"person": person} if person else {}
        address = address or (self.address_header() if key else "")
        if address:
            extra["address"] = address
        try:
            return platform.call(
                path, body, key=key, method=method, timeout=timeout, **extra
            )
        except platform.PlatformTimeout as error:
            raise NoAnswerInTime(str(error)) from error
        except platform.PlatformError as error:
            raise UserError(str(error)) from error

    @api.private
    def store_call(
        self,
        path,
        body,
        method="POST",
        refusals=None,
        quiet=(),
        timeout=platform.TIMEOUT,
        platform_message=False,
        person=None,
    ):
        """One call of the store routes with this database's key. Returns
        the answer, or raises UserError with what the refusal means:
        `refusals` first (a screen's own sentences), then, with
        `platform_message`, the refusal's own `message` (a route that words
        its refusals itself), then REFUSALS. A status in `quiet` is a state
        the caller handles, not a failure: it returns None. A refusal raises
        StoreRefused, which carries its status.

        The call names the acting administrator (`_person_key`) unless
        `person` names a key itself, or is False for no one."""
        self.ensure_one()
        key = self.sudo().key
        if not self.is_connected() or not key:
            raise UserError(_(CONNECT_FIRST))
        code, answer = self._call(
            path,
            {"db_uuid": self._db_uuid(), **body},
            key=key,
            method=method,
            timeout=timeout,
            person=self._person_key() if person is None else person or None,
        )
        if code == 200:
            return answer
        # The answer's own word first: a 401 for one person's sign-in
        # (`unknown`) says nothing about this Odoo's key.
        status = answer.get("status") or ("invalid" if code == 401 else "")
        if status in quiet:
            return None
        if status in DEAD:
            self.sudo().write(
                {"status": "revoked" if status == "revoked" else "invalid"}
            )
        said = answer.get("message")
        if (
            platform_message
            and isinstance(said, str)
            and said.strip()
            and status not in DEAD
            and not (refusals or {}).get(status)
        ):
            raise StoreRefused(said.strip()[:500], status)
        message = (refusals or {}).get(status) or REFUSALS.get(status)
        if not message:
            _logger.warning("[Apps] %s answered HTTP %s (%r)", path, code, status)
            message = NOT_NOW
        raise StoreRefused(_(message), status)

    def _keep_refusal(self, error):
        """Write again what `store_call` wrote for a dead key, after the
        savepoint or the raise that undid it: Settings then offers Connect
        at once, not after the daily check. Any other error: nothing."""
        status = getattr(error, "status", "")
        if self and status in DEAD:
            self.sudo().write(
                {"status": "revoked" if status == "revoked" else "invalid"}
            )
        return status in DEAD

    def _refused_notice(self, error):
        """A screen's answer to a dead key: keep it (`_keep_refusal`), then
        say so and reload, so the screen shows Not Connected. None when the
        error is not about the key."""
        if not self._keep_refusal(error):
            return None
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Not Connected"),
                "message": str(error.args[0]),
                "type": "warning",
                "sticky": False,
                "next": {"type": "ir.actions.client", "tag": "reload"},
            },
        }

    # ---- the open store --------------------------------------------------

    @api.model
    def search_store(self, query="", sources=None):
        """Search the open store: any module, from any source, for this Odoo's
        series (Apps > Find More Apps). Returns {"results": [...], "message":
        ""}; a refusal or no answer is the message, never an error, so the
        screen can show it next to the search box."""
        if not self.env.su and not self.env.user.has_group("base.group_system"):
            # Nothing to try again: `final` keeps the screen's Try again off.
            return {"results": [], "message": _(SEARCH_ADMIN), "final": True}
        link = self.current()
        if not link.is_connected():
            return {"results": [], "message": _(SEARCH_CONNECT), "connect": True}
        if self.is_copy():
            return {"results": [], "message": _(REFUSALS["staging"])}
        ask = {
            "series": release.major_version,
            "q": (query or "").strip()[:200],
            "limit": SEARCH_LIMIT,
        }
        if sources:
            ask["source"] = [s for s in sources if isinstance(s, str)][:8]
        try:
            # A refusal can mark the link invalid; the savepoint keeps that
            # as it is for every other call, undone with the refusal.
            with self.env.cr.savepoint():
                answer = link.store_call(
                    platform.SEARCH_PATH, ask, method="GET", refusals=SEARCH_REFUSALS
                )
        except UserError as error:
            if link._keep_refusal(error):
                # Not connected any more: the sentence, and Connect beside it.
                return {"results": [], "message": str(error.args[0]), "connect": True}
            return {"results": [], "message": str(error.args[0])}
        rows = answer.get("results") if isinstance(answer, dict) else None
        if not isinstance(rows, list):
            return {
                "results": [],
                "message": _(UNREADABLE),
            }
        results = [self._search_result(row) for row in rows if isinstance(row, dict)]
        results = [row for row in results if row["module"]]
        installed = set(
            self.env["ir.module.module"]
            .sudo()
            .search(
                [
                    ("name", "in", [row["module"] for row in results]),
                    ("state", "=", "installed"),
                ]
            )
            .mapped("name")
        )
        for row in results:
            row["installed"] = row["module"] in installed
        return {
            "results": results,
            "message": "",
            "panel_url": self._panel_url(),
            # Older platforms do not say: then this screen does not install.
            "can_install": answer.get("can_install") is True,
        }

    @api.model
    def _panel_url(self):
        """The Pantalytics panel's list of Odoo instances, where Add app
        installs a module the store found."""
        try:
            return platform.server_url() + PANEL_PATH
        except platform.PlatformError:
            return platform.SERVER_URL + PANEL_PATH

    @api.model
    def _search_result(self, row):
        """One result as the screen shows it: text only, and a link only to
        a web page."""

        def text(name):
            value = row.get(name)
            return value.strip() if isinstance(value, str) else ""

        url = text("url")
        if not url.startswith(("https://", "http://")):
            url = ""
        price = text("price")
        return {
            "module": text("module"),
            "name": text("name") or text("module"),
            "summary": text("summary"),
            "author": text("author"),
            "source": text("source"),
            "label": text("label"),
            "recommended": row.get("recommended") is True,
            "license": text("license"),
            "version": text("version"),
            "price": price,
            # Not installed from Find More Apps: a paid app needs its plan.
            # The platform's own word when it says; an older platform does
            # not, and then a price of 0, in any currency, is free.
            "paid": row.get("paid") is True
            if "paid" in row
            else bool(re.search(r"[1-9]", price)),
            "url": url,
            "status": text("status"),
            "installable": row.get("installable") is True,
            "note": text("note"),
        }

    # ---- heartbeat -----------------------------------------------------

    @api.model
    def _cron_heartbeat(self):
        link = self.with_context(**{NO_PERSON: True}).current()
        if link and link.sudo().key:
            link._heartbeat_guarded()

    def _heartbeat_guarded(self):
        try:
            with self.env.cr.savepoint():
                self._heartbeat()
        except Exception as error:  # noqa: BLE001 - recorded, never raised
            _logger.exception("[Apps] heartbeat failed")
            self.sudo().write(
                {"last_check": fields.Datetime.now(), "last_error": str(error)[:250]}
            )

    def _heartbeat(self):
        self.ensure_one()
        key = self.sudo().key
        if not key:
            return
        now = fields.Datetime.now()
        sent = self._heartbeat_body(
            {
                "db_uuid": self._db_uuid(),
                "module_version": self._module_version(),
                "odoo_version": release.major_version,
            }
        )
        code, body = self._call(platform.HEARTBEAT_PATH, sent, key=key)
        if code in (401, 403):
            status = body.get("status") or "invalid"
            self.sudo().write(
                {
                    "status": "revoked" if status == "revoked" else "invalid",
                    "last_check": now,
                    "last_error": REFUSALS.get(status, REFUSALS["invalid"]),
                }
            )
            return
        if code == 429 and body.get("status") == "too_soon":
            # One within the platform's minute (pairing just sent one): no
            # news, the last answer stands.
            self.sudo().write({"last_check": now})
            return
        if code != 200:
            _logger.warning("[Apps] heartbeat answered HTTP %s", code)
            self.sudo().write({"last_check": now, "last_error": _(NOT_NOW)})
            return
        payload = body.get("entitlement") or {}
        if not platform.verify_signature(
            payload, body.get("signature"), platform.public_key()
        ):
            self.sudo().write(
                {
                    "last_check": now,
                    "last_error": _("The answer was not signed by Pantalytics."),
                }
            )
            return
        if (
            payload.get("db_uuid") != self._db_uuid()
            or payload.get("app") != "pan_apps"
        ):
            self.sudo().write(
                {
                    "last_check": now,
                    "last_error": _("The answer was for another database."),
                }
            )
            return
        active = payload.get("status") != "revoked"
        pairing = (
            {
                "user_code": False,
                "verify_url": False,
                "device_token": False,
                "confirm_hash": False,
                "confirm": False,
                "pairing_expires": False,
            }
            if active
            else {}
        )
        self.sudo().write(
            {
                **pairing,
                "status": "active" if active else "revoked",
                "staging": bool(payload.get("staging")),
                "valid_until": platform.naive_utc(payload.get("valid_until")),
                "entitlement_json": json.dumps(payload, sort_keys=True),
                "last_check": now,
                "last_error": False,
            }
        )
        self._heartbeat_answered(sent, body)

    def _heartbeat_body(self, body):
        """What the heartbeat sends; link_carried.py adds the other apps."""
        return body

    def _heartbeat_answered(self, sent, answer):
        """The platform's answer, once pan_apps' own entitlement checked out."""
