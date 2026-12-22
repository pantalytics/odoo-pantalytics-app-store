# SPDX-License-Identifier: LGPL-3.0-or-later
"""Version check for our customer monitoring (Uptime Kuma).

Every five minutes the cron compares, per installed module, the version in
the code with the version in the database, and pushes the result to the
push monitor whose URL is in `MONITOR_PUSH_URL_PARAM`: `up`, or `down` with
the modules that drift. Kuma alarms on a `down`, and also when no push
arrives for its window, so a silent Odoo is an alarm too.

The URL is read from `MONITOR_PUSH_URL_PARAM`, else from the parameter
Self Learning used before the check moved here. No URL: nothing is pushed.
A push that fails is logged and never in the way of the cron; the next run
pushes again.

Handover from Self Learning: while its own monitor cron is still active,
this check pushes nothing, so the monitor never gets two pushes. The
release of Self Learning that drops its cron hands over within one run,
without a gap."""

import logging
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import requests

from odoo import api, models
from odoo.modules.module import Manifest, adapt_version

_logger = logging.getLogger(__name__)

MONITOR_PUSH_URL_PARAM = "pan_apps.monitor_push_url"
#: The parameter Self Learning used before the check moved here.
OLD_MONITOR_PUSH_URL_PARAM = "pan_self_learning.monitor_push_url"
#: Self Learning's own job, for as long as a database still has it.
OLD_MONITOR_CRON_NAME = "Odoo Self Learning: Monitor"
#: A module in one of these states has code and database to compare.
CHECKED_STATES = ("installed", "to upgrade")
PUSH_TIMEOUT = 10
#: Kuma keeps a message of at most this many characters.
MAX_MESSAGE = 250


def push_url(url, status, message):
    """The push URL with Kuma's status and message, keeping any other
    parameter the URL already carries."""
    parts = urlsplit(url.strip())
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key not in ("status", "msg", "ping")
    ]
    query += [("status", status), ("msg", message), ("ping", "")]
    return urlunsplit(parts._replace(query=urlencode(query)))


def drift_message(drift):
    """`drift: account 19.0.1.4->19.0.1.5, ...`, database version first."""
    text = "drift: " + ", ".join(
        f"{name} {database}->{code}" for name, database, code in drift
    )
    if len(text) > MAX_MESSAGE:
        text = text[: MAX_MESSAGE - 3] + "..."
    return text


class IrModuleModule(models.Model):
    _inherit = "ir.module.module"

    @api.model
    def _pan_version_drift(self):
        """(name, database version, code version) of every installed module
        whose code has another version than its database. A module whose
        code is not on disk has no code version to compare and is left out."""
        # Code placed without a restart: read the manifests from disk.
        Manifest._get_manifest_from_addons.cache_clear()
        drift = []
        modules = self.sudo().search([("state", "in", CHECKED_STATES)], order="name")
        for module in modules:
            manifest = Manifest.for_addon(module.name, display_warning=False)
            if not manifest:
                continue
            try:
                code = adapt_version(manifest.get("version") or "1.0")
            except ValueError:
                continue
            if code != (module.latest_version or ""):
                drift.append((module.name, module.latest_version or "none", code))
        return drift

    @api.model
    def _pan_monitor_url(self):
        params = self.env["ir.config_parameter"].sudo()
        return (
            params.get_param(MONITOR_PUSH_URL_PARAM)
            or params.get_param(OLD_MONITOR_PUSH_URL_PARAM)
            or ""
        ).strip()

    @api.model
    def _pan_old_monitor_runs(self):
        """Self Learning still pushes from its own cron."""
        return bool(
            self.env["ir.cron"]
            .sudo()
            .with_context(lang="en_US")
            .search_count([("name", "=", OLD_MONITOR_CRON_NAME)], limit=1)
        )

    @api.model
    def _cron_pan_monitor(self):
        url = self._pan_monitor_url()
        if not url:
            _logger.debug("[Apps] no monitor push URL set: nothing pushed")
            return False
        if self._pan_old_monitor_runs():
            _logger.debug("[Apps] Self Learning still pushes: nothing pushed")
            return False
        try:
            drift = self._pan_version_drift()
        except Exception as error:  # noqa: BLE001 - the monitor must hear of it
            _logger.exception("[Apps] the version check failed")
            drift = None
            status, message = "down", f"check failed: {type(error).__name__}"
        if drift is not None:
            status, message = ("down", drift_message(drift)) if drift else ("up", "OK")
        try:
            response = requests.get(
                push_url(url, status, message), timeout=PUSH_TIMEOUT
            )
            response.raise_for_status()
        except requests.RequestException as error:
            # Not the error's text: it holds the URL, and the URL the token.
            _logger.warning("[Apps] monitor push failed: %s", type(error).__name__)
            return False
        if drift:
            _logger.warning("[Apps] version drift pushed: %s", message)
        return True
