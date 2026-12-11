# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pantalytics apps in Odoo's own Apps.

The platform says which apps there are and what each is on this Odoo
(`/api/v1/apps/state`). Every app becomes a module record: the one Odoo
already has when its code is here, or a record of our own while it is not
(state `uninstalled`, the platform's name, summary and icon). Activate on
such a record asks the platform, which has the server attach the app's
repository and install the module. Odoo then knows the module the way it
knows any other, and its record is the one the install wrote.

`pan_store_state` is what the platform says: installing while the server is
at work, failed with `pan_store_error` when the install did not land (the
server leaves nothing half installed). With Automatic updates off an
installed app with a newer version shows Update.

The store is read again every minute while something installs, else once an
hour (`_cron_sync`), and right after any button here.
"""

import logging
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.modules.module import Manifest

from . import platform

_logger = logging.getLogger(__name__)

STORE_STATES = [
    ("available", "Available"),
    ("installing", "Installing"),
    ("installed", "Installed"),
    ("failed", "Install failed"),
    ("broken", "Files missing"),
]
RESYNC_AFTER = timedelta(hours=1)
COPY_MESSAGE = "This database is a copy. Install apps on the production database."


def code_here(name):
    return bool(Manifest.for_addon(name, display_warning=False))


class IrModuleModule(models.Model):
    _inherit = "ir.module.module"

    pan_store_key = fields.Char("Pantalytics app", readonly=True, copy=False)
    pan_store_state = fields.Selection(STORE_STATES, readonly=True, copy=False)
    pan_store_error = fields.Char(readonly=True, copy=False)
    pan_update_available = fields.Boolean(readonly=True, copy=False)
    pan_updating = fields.Boolean(readonly=True, copy=False)

    # ---- the store -----------------------------------------------------

    @api.model
    def _pan_link(self):
        link = self.env["pan.apps.link"].current()
        if not link or link.status != "active":
            raise UserError(
                _("Connect this Odoo to Pantalytics first: Settings, Pantalytics Apps.")
            )
        return link

    @api.model
    def _pan_sync(self):
        """Read the store and bring the module records in line with it."""
        link = self._pan_link()
        answer = link.store_call(platform.STATE_PATH, {})
        # What the server does is the switch's truth; with no app attached
        # yet it says nothing, and the switch stays as it was set.
        auto = answer.get("auto_update")
        if isinstance(auto, bool):
            params = self.env["ir.config_parameter"].sudo()
            params.set_param("pan_apps.auto_update", "on" if auto else "off")
        seen = set()
        Module = self.sudo()
        for app in answer.get("apps") or []:
            name, key = app.get("module"), app.get("key")
            if not name or not key:
                continue
            seen.add(key)
            vals = {
                "pan_store_key": key,
                "pan_store_state": app.get("state") or "available",
                "pan_store_error": (app.get("error") or "")[:500] or False,
                "pan_update_available": bool(app.get("update_available")),
                "pan_updating": bool(app.get("updating")),
            }
            record = Module.search([("name", "=", name)], limit=1)
            if not record:
                record = Module.create(
                    {"name": name, "state": "uninstalled", **self._pan_shown(app)}
                )
            elif record.state == "uninstalled" and not code_here(name):
                vals.update(self._pan_shown(app))
            record.write(vals)
        stale = Module.search(
            [("pan_store_key", "!=", False), ("pan_store_key", "not in", list(seen))]
        )
        for record in stale:
            if record.state == "uninstalled" and not code_here(record.name):
                record.unlink()
            else:
                record.write({"pan_store_key": False, "pan_store_state": False})
        link.sudo().write({"last_sync": fields.Datetime.now()})

    @api.model
    def _pan_shown(self, app):
        """How a module that is not here yet shows in Apps."""
        return {
            "shortdesc": app.get("name") or app["module"],
            "summary": app.get("summary") or "",
            "icon": app.get("icon") or False,
            "author": "Pantalytics",
            "website": "https://pantalytics.com",
            "application": True,
            "license": "Other proprietary",
        }

    @api.model
    def _pan_sync_guarded(self):
        """_pan_sync for a cron or a side step: a failure is recorded on the
        link, never raised."""
        link = self.env["pan.apps.link"].current()
        if not link or link.status != "active":
            return
        try:
            with self.env.cr.savepoint():
                self._pan_sync()
        except Exception as error:  # noqa: BLE001 - recorded, never raised
            _logger.warning("[Apps] store sync failed: %s", error)
            link.sudo().write({"last_error": str(error)[:250]})

    @api.model
    def _cron_sync(self):
        link = self.env["pan.apps.link"].current()
        if not link or link.status != "active":
            return
        busy = self.sudo().search_count(
            ["|", ("pan_store_state", "=", "installing"), ("pan_updating", "=", True)]
        )
        due = (
            not link.last_sync or link.last_sync < fields.Datetime.now() - RESYNC_AFTER
        )
        if busy or due:
            self._pan_sync_guarded()

    # ---- buttons -------------------------------------------------------

    def _pan_from_store(self):
        """The records of this set that only the platform can install: ours,
        and their code not here."""
        return self.filtered(lambda m: m.pan_store_key and not code_here(m.name))

    def _pan_refuse_on_copy(self):
        if self.env["pan.apps.link"].is_copy():
            raise UserError(_(COPY_MESSAGE))

    def _pan_install(self):
        self._pan_refuse_on_copy()
        link = self._pan_link()
        auto = (
            self.env["ir.config_parameter"]
            .sudo()
            .get_param("pan_apps.auto_update", "on")
            != "off"
        )
        for module in self:
            link.store_call(
                platform.INSTALL_PATH,
                {"app": module.pan_store_key, "auto_update": auto},
            )
            module.sudo().write(
                {"pan_store_state": "installing", "pan_store_error": False}
            )
        self.env.ref("pan_apps.cron_sync")._trigger()
        names = ", ".join(self.mapped("shortdesc"))
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Installing %s", names),
                "message": _(
                    "This takes a few minutes. Odoo restarts once to load it."
                ),
                "type": "info",
                "sticky": False,
                "next": {"type": "ir.actions.client", "tag": "reload"},
            },
        }

    def button_immediate_install(self):
        ours = self._pan_from_store()
        if ours and ours == self:
            return ours._pan_install()
        if ours:
            raise UserError(
                _("Install %s on its own first.", ", ".join(ours.mapped("shortdesc")))
            )
        return super().button_immediate_install()

    def button_install(self):
        ours = self._pan_from_store()
        if ours:
            raise UserError(
                _(
                    "%s is installed through Pantalytics. Press Activate on it in Apps.",
                    ", ".join(ours.mapped("shortdesc")),
                )
            )
        return super().button_install()

    def action_pan_update(self):
        """Update with Automatic updates off: the server pulls the app's
        newest version, takes a backup and upgrades the module."""
        self._pan_refuse_on_copy()
        link = self._pan_link()
        for module in self.filtered("pan_store_key"):
            link.store_call(platform.UPDATE_PATH, {"app": module.pan_store_key})
            module.sudo().write({"pan_updating": True, "pan_update_available": False})
        self.env.ref("pan_apps.cron_sync")._trigger()
        return {"type": "ir.actions.client", "tag": "reload"}

    def action_pan_suggest_idea(self):
        """Suggest an idea for this app: the Propose dialog of Apps > Ideas,
        with the app already chosen."""
        self.ensure_one()
        return (
            self.env["pan.apps.idea"]
            .with_context(default_about=self.pan_store_key)
            .action_propose()
        )

    def action_pan_retry_sync(self):
        self._pan_sync()
        return {"type": "ir.actions.client", "tag": "reload"}
