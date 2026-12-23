# SPDX-License-Identifier: LGPL-3.0-or-later
"""The other Pantalytics apps on this Odoo, carried by pan_apps' heartbeat
(docs/plans/pan-apps-as-base.md, step 2).

**Plugging in.** An app extends `pan.apps.carried` and adds its own section:

    class MailProCarried(models.AbstractModel):
        _inherit = "pan.apps.carried"

        def _pan_apps_sections(self):
            sections = super()._pan_apps_sections()
            sections["mail_pro"] = {...Mail Pro's own heartbeat body...}
            return sections

The body is the app's own, `db_uuid` included: the platform hands it to that
app's heartbeat unchanged (`apps/pan_apps_carried.py` in odoo-mcp-pro-admin).

**Sending.** With no section, the heartbeat body is exactly what it was
before this file existed. With sections, it gains `apps: {code: body}`.

**The answer.** Per app, `{entitlement, signature}` or `{status}` with a
refusal. An entitlement is kept only when it is signed with the key
pan_apps already pins and names this database; then
`env["pan.apps.link"].entitlement(code)` reads it. One row per app in
`pan.apps.entitlement`, which only the heartbeat writes.
"""

import json
import logging

from odoo import _, api, fields, models

from . import platform

_logger = logging.getLogger(__name__)

#: The platform refuses a heartbeat with more (`MAX_CARRIED`), and that
#: refusal would cost pan_apps its own entitlement too.
MAX_SECTIONS = 10
MAX_CODE = 64
#: Refusals that say nothing about the app's right to run: the last signed
#: entitlement stands until its `valid_until`. Every other refusal drops it.
TRANSIENT = ("too_soon", "bad_request")


class PanAppsCarried(models.AbstractModel):
    _name = "pan.apps.carried"
    _description = "Pantalytics apps carried by the heartbeat"

    @api.model
    def _pan_apps_sections(self):
        """{app code: that app's own heartbeat body}. Apps extend this."""
        return {}

    @api.model
    def _sections(self):
        """The sections the platform accepts. A hook that fails, a code that
        is not a short string or a body that is not an object is left out
        with a log line: one app must not stop pan_apps' own heartbeat."""
        try:
            sections = self._pan_apps_sections() or {}
        except Exception:  # noqa: BLE001 - logged, never raised
            _logger.exception("[Apps] an app's heartbeat section failed")
            return {}
        kept = {}
        for code in sorted(sections, key=str):
            body = sections[code]
            if not isinstance(code, str) or not 0 < len(code) <= MAX_CODE:
                _logger.warning("[Apps] app code %r left out of the heartbeat", code)
            elif not isinstance(body, dict):
                _logger.warning("[Apps] %s: heartbeat section is not an object", code)
            elif len(kept) >= MAX_SECTIONS:
                _logger.warning("[Apps] %s: more than %s apps", code, MAX_SECTIONS)
            else:
                kept[code] = body
        return kept


class PanAppsEntitlement(models.Model):
    _name = "pan.apps.entitlement"
    _description = "Pantalytics app entitlement"
    _order = "code"

    code = fields.Char(required=True, readonly=True)
    status = fields.Char(
        readonly=True,
        help="The entitlement's own status (active, revoked), or the "
        "platform's refusal for this app (unknown_app, owned_elsewhere, ...).",
    )
    entitlement_json = fields.Text(readonly=True)
    valid_until = fields.Datetime(readonly=True)
    last_check = fields.Datetime(readonly=True)
    last_error = fields.Char(readonly=True)

    _sql_constraints = [("code_unique", "UNIQUE(code)", "One row per app.")]

    @api.model
    def _take(self, sent, answers, db_uuid):
        """Store the platform's answer for each app this heartbeat carried."""
        answers = answers if isinstance(answers, dict) else {}
        now = fields.Datetime.now()
        for code in sent:
            row = self.search([("code", "=", code)]) or self.create({"code": code})
            vals = self._answer_vals(code, answers.get(code), db_uuid)
            row.write({"last_check": now, **vals})

    @api.model
    def _answer_vals(self, code, answer, db_uuid):
        if not isinstance(answer, dict):
            return {"last_error": _("Pantalytics did not answer for this app.")}
        if "entitlement" not in answer:
            status = str(answer.get("status") or "bad_answer")[:MAX_CODE]
            vals = {"status": status, "last_error": False}
            if status not in TRANSIENT:
                vals.update(entitlement_json=False, valid_until=False)
            return vals
        payload = answer.get("entitlement")
        if not isinstance(payload, dict) or not platform.verify_signature(
            payload, answer.get("signature"), platform.public_key()
        ):
            return {"last_error": _("The answer was not signed by Pantalytics.")}
        if payload.get("db_uuid") != db_uuid or payload.get("app", code) != code:
            return {"last_error": _("The answer was for another database or app.")}
        try:
            valid_until = platform.naive_utc(payload.get("valid_until"))
        except (TypeError, ValueError):
            return {"last_error": _("The answer has no readable end date.")}
        return {
            "status": str(payload.get("status") or "active")[:MAX_CODE],
            "entitlement_json": json.dumps(payload, sort_keys=True),
            "valid_until": valid_until,
            "last_error": False,
        }


class PanAppsLink(models.Model):
    _inherit = "pan.apps.link"

    @api.model
    @api.private
    def entitlement(self, code):
        """The signed entitlement of app `code` as a dict, or None: never
        answered, refused, past its `valid_until`, or this Odoo is not
        connected, or the answer names another database. On a copy (`is_copy`) the answer says `staging: true`,
        also when the platform did not know it was one."""
        link = self.current()
        if not link.is_connected():
            return None
        row = self.env["pan.apps.entitlement"].sudo().search([("code", "=", code)])
        if not row.entitlement_json:
            return None
        if row.valid_until and row.valid_until < fields.Datetime.now():
            return None
        payload = json.loads(row.entitlement_json)
        if payload.get("db_uuid") != self._db_uuid():
            # A restore that got a new database.uuid: that answer was for
            # the database it came from.
            return None
        if self.is_copy():
            payload["staging"] = True
        return payload

    @api.model
    @api.private
    def workspace_name(self):
        """The workspace this Odoo is connected to, as a signed entitlement
        names it: ours, or that of another app here (one Odoo has one
        workspace). "" when none does."""
        link = self.current()
        if not link.is_connected():
            return ""
        rows = self.env["pan.apps.entitlement"].sudo().search([])
        for signed in (link.entitlement_json, *rows.mapped("entitlement_json")):
            name = json.loads(signed).get("workspace_name") if signed else ""
            if isinstance(name, str) and name.strip():
                return name.strip()[:200]
        return ""

    @api.model
    @api.private
    def app_status(self, code):
        """What the platform last said about app `code`: the entitlement's
        own status (active, revoked), a refusal (unknown_app,
        owned_elsewhere, revoked, staging, bad_request, too_soon,
        wrong_database), or "" before the first answer."""
        row = self.env["pan.apps.entitlement"].sudo().search([("code", "=", code)])
        return row.status or ""

    def _heartbeat_body(self, body):
        body = super()._heartbeat_body(body)
        sections = self.env["pan.apps.carried"]._sections()
        return {**body, "apps": sections} if sections else body

    def _heartbeat_answered(self, sent, answer):
        super()._heartbeat_answered(sent, answer)
        if sent.get("apps"):
            self.env["pan.apps.entitlement"].sudo()._take(
                list(sent["apps"]), answer.get("apps"), sent["db_uuid"]
            )

    @api.model
    def accept_key(self, key):
        # A new key is this database's: the carried apps' answers signed
        # for another database (a restore) must not stand until the next
        # heartbeat.
        if isinstance(key, str) and key.startswith("mp_"):
            here = self._db_uuid()
            for row in self.env["pan.apps.entitlement"].sudo().search([]):
                try:
                    named = json.loads(row.entitlement_json or "{}").get("db_uuid")
                except (ValueError, AttributeError):
                    named = None
                if named and named != here:
                    row.write({"entitlement_json": False, "valid_until": False})
        return super().accept_key(key)

    def action_disconnect(self):
        result = super().action_disconnect()
        self.env["pan.apps.entitlement"].sudo().search([]).unlink()
        return result
