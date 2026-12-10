# SPDX-License-Identifier: AGPL-3.0-or-later
"""Share usage counts with Pantalytics: off until an administrator turns
it on in Settings, Pantalytics Apps.

Once a day the cron sends how this Odoo is set up, in counts only (`payload`,
`schema: 1`): the Odoo version and edition, the main company's country, the
number of internal users as a range, the installed modules that Odoo, the
OCA or Pantalytics publish (`published`; a module written for one company
is left out, its name can be the company's) and their versions, and for
a fixed list of main tables (`MODELS`) the number of records as a range
(`BUCKETS`). Never a name, a login or anything in a
record. The platform keeps the latest send only and returns the counts to
everyone as benchmarks, in groups of at least five companies.

Turning it off, Disconnect and uninstalling send the delete at once
(`withdraw_before_disconnect`). A copy (`pan.apps.link.is_copy`:
neutralized, or staging by the platform's answer) sends nothing, and so
does an Odoo that is not connected.

The cron's own state (when it last sent) is a parameter of its own,
`pan_apps.insights_sent_at`, not a field on any business table, and a run
within `MIN_GAP` of the last send does nothing: the jobs that came due
during a restart run once afterwards.
"""

import logging
import os
import re
from datetime import timedelta

import odoo
from odoo import api, fields, models, release
from odoo.modules.module import get_module_path

from . import platform

_logger = logging.getLogger(__name__)

PARAM = "pan_apps.share_insights"
SENT_PARAM = "pan_apps.insights_sent_at"
PENDING_DELETE_PARAM = "pan_apps.insights_delete_pending"
SCHEMA = 1
MIN_GAP = timedelta(hours=20)

# The platform's apps/insights.py holds the same list and refuses anything
# else, so a table is added in both places or in neither.
MODELS = (
    "res.partner",
    "crm.lead",
    "sale.order",
    "purchase.order",
    "account.move",
    "stock.picking",
    "mrp.production",
    "project.task",
    "helpdesk.ticket",
    "hr.employee",
    "fsm.order",
    "dms.file",
    "sign.oca.request",
    "pan.mail.mailbox",
    "pan.mail.account",
    "pan.fsm.photo",
)
BUCKETS = ("0", "1-10", "11-100", "101-1000", "1001-10000", "10000+")

_MODULE_NAME = re.compile(r"^[a-z0-9_]{1,64}$")

# Whose modules are named in a send. A module written for one company
# (`acme_invoicing`) can carry that company's name, so only modules
# published by Odoo, the OCA or Pantalytics go out; every other installed
# module is left out of `modules`.
_ODOO_AUTHORS = ("Odoo S.A.", "Odoo SA")
_OCA_AUTHOR = "Odoo Community Association (OCA)"
_OUR_AUTHOR = "Pantalytics"


def _core_dirs():
    """Where Odoo's own addons live: `odoo/addons` in the package, and
    `addons` beside it in a source checkout."""
    dirs = []
    for package in odoo.__path__:
        dirs.append(os.path.join(package, "addons"))
        dirs.append(os.path.join(os.path.dirname(package), "addons"))
    return tuple(os.path.realpath(d) + os.sep for d in dirs)


def published(name, author, path):
    """Is this a module anyone can look up, so naming it says nothing
    about the company that runs it? Odoo's own (it lives in Odoo's addons,
    or Odoo S.A. wrote it: Enterprise), the OCA's, or one of ours."""
    author = author or ""
    if path and os.path.realpath(path).startswith(_core_dirs()):
        return True
    if any(a in author for a in _ODOO_AUTHORS) or _OCA_AUTHOR in author:
        return True
    return name.startswith("pan_") and _OUR_AUTHOR in author


_MODULE_VERSION = re.compile(r"^[0-9A-Za-z.~+_-]{0,32}$")


def bucket(n):
    """A count as a range: never the number itself."""
    if n <= 0:
        return "0"
    if n <= 10:
        return "1-10"
    if n <= 100:
        return "11-100"
    if n <= 1000:
        return "101-1000"
    if n <= 10000:
        return "1001-10000"
    return "10000+"


class PanAppsInsights(models.AbstractModel):
    _name = "pan.apps.insights"
    _description = "Pantalytics Apps: shared usage counts"

    @api.model
    def enabled(self):
        return self.env["ir.config_parameter"].sudo().get_param(PARAM) == "on"

    @api.model
    def _sendable_link(self):
        """The connection to send with, or nothing: not on a copy, not
        without a working connection."""
        Link = self.env["pan.apps.link"]
        link = Link.current()
        if Link.is_copy() or not link or link.status != "active":
            return Link.browse()
        if not link.sudo().key:
            return Link.browse()
        return link

    # ---- what is sent ---------------------------------------------------

    @api.model
    def payload(self):
        """Everything one send carries, and nothing more."""
        env = self.env(su=True)
        modules = env["ir.module.module"].search(
            [("state", "=", "installed")], order="name"
        )
        company = env["res.company"].search([], order="id", limit=1)
        users = (
            env["res.users"]
            .with_context(active_test=True)
            .search_count([("share", "=", False)])
        )
        return {
            "schema": SCHEMA,
            "db_uuid": env["pan.apps.link"]._db_uuid(),
            "odoo_version": release.major_version,
            "edition": "enterprise"
            if "web_enterprise" in modules.mapped("name")
            else "community",
            "country_code": company.country_id.code or None,
            "internal_users_bucket": bucket(users),
            "modules": [
                {"name": m.name, "version": m.latest_version or ""}
                for m in modules
                if _MODULE_NAME.match(m.name)
                and _MODULE_VERSION.match(m.latest_version or "")
                and published(
                    m.name, m.author, get_module_path(m.name, display_warning=False)
                )
            ],
            "model_counts": {
                model: bucket(
                    env[model].with_context(active_test=False).search_count([])
                )
                for model in MODELS
                if model in env
            },
        }

    # ---- the cron and the switch -------------------------------------------

    @api.model
    def _cron_share(self):
        """The daily send. Does nothing unless the switch is on, the
        connection works, this is not a copy and the last send is not
        recent; never raises. With the switch off it retries a delete that
        did not get through when the switch went off."""
        if not self.enabled():
            if self.env["ir.config_parameter"].sudo().get_param(PENDING_DELETE_PARAM):
                self.withdraw_guarded()
            return False
        link = self._sendable_link()
        if not link:
            return False
        params = self.env["ir.config_parameter"].sudo()
        last = fields.Datetime.to_datetime(params.get_param(SENT_PARAM) or False)
        now = fields.Datetime.now()
        if last and now - last < MIN_GAP:
            return False
        try:
            link.store_call(platform.INSIGHTS_PATH, self.payload())
        except Exception:  # noqa: BLE001 - logged, tried again tomorrow
            _logger.exception("[Apps] sharing usage counts failed")
            return False
        params.set_param(SENT_PARAM, fields.Datetime.to_string(now))
        return True

    @api.model
    def withdraw_guarded(self):
        """The switch went off: ask the platform to delete what it has, at
        once. When it cannot be asked now (no answer, not connected), the
        ask is kept and the daily cron tries again until it gets through.
        A copy asks nothing: it never sent anything."""
        params = self.env["ir.config_parameter"].sudo()
        params.set_param(SENT_PARAM, False)
        if self.env["pan.apps.link"].is_copy():
            params.set_param(PENDING_DELETE_PARAM, False)
            return False
        link = self._sendable_link()
        try:
            if not link:
                raise platform.PlatformError("not connected")
            with self.env.cr.savepoint():
                link.store_call(platform.INSIGHTS_PATH, {}, method="DELETE")
        except Exception:  # noqa: BLE001 - kept, asked again by the cron
            _logger.warning("[Apps] the delete of shared counts is still to do")
            params.set_param(PENDING_DELETE_PARAM, "1")
            return False
        params.set_param(PENDING_DELETE_PARAM, False)
        return True

    @api.model
    def withdraw_before_disconnect(self):
        """The connection is about to go (Disconnect, or pan_apps being
        uninstalled): switch sharing off and ask the platform to delete what
        it has while the key still works. If the ask does not get through,
        it stays pending and the cron asks again once this Odoo is
        connected again."""
        params = self.env["ir.config_parameter"].sudo()
        shared = self.enabled() or params.get_param(SENT_PARAM)
        if not (shared or params.get_param(PENDING_DELETE_PARAM)):
            return False
        params.set_param(PARAM, "off")
        return self.withdraw_guarded()
