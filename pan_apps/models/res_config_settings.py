# SPDX-License-Identifier: LGPL-3.0-or-later
"""Settings, Pantalytics Apps: the connection and Automatic updates.

Automatic updates is on by default. On, the server this Odoo runs on brings
every Pantalytics app to its newest version by itself. Off, Apps shows
Update on an app with a newer version. The switch is the platform's to set
on the server: saving it here tells the platform, and a save the platform
did not take is refused, so the page never says something the server does
not do. Stored as `pan_apps.auto_update` = on / off (no value is on).
"""

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from . import platform

PARAM = "pan_apps.auto_update"


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    pan_apps_auto_update = fields.Boolean("Automatic updates", default=True)
    pan_apps_status = fields.Char(compute="_compute_pan_apps_link")
    pan_apps_connected = fields.Boolean(compute="_compute_pan_apps_link")
    pan_apps_pending = fields.Boolean(compute="_compute_pan_apps_link")
    pan_apps_copy = fields.Boolean(compute="_compute_pan_apps_link")
    pan_apps_error = fields.Char(compute="_compute_pan_apps_link")

    @api.depends("company_id")
    def _compute_pan_apps_link(self):
        Link = self.env["pan.apps.link"]
        link = Link.current()
        labels = dict(link._fields["status"].selection)
        for settings in self:
            settings.pan_apps_status = labels.get(link.status or "not_connected")
            settings.pan_apps_connected = link.status == "active"
            settings.pan_apps_pending = link.status == "pending"
            settings.pan_apps_copy = Link.is_copy()
            settings.pan_apps_error = link.last_error or False

    @api.model
    def get_values(self):
        res = super().get_values()
        value = self.env["ir.config_parameter"].sudo().get_param(PARAM, "on")
        res["pan_apps_auto_update"] = value != "off"
        return res

    def set_values(self):
        super().set_values()
        params = self.env["ir.config_parameter"].sudo()
        was = params.get_param(PARAM, "on") != "off"
        want = bool(self.pan_apps_auto_update)
        if was == want:
            return
        Link = self.env["pan.apps.link"]
        link = Link.current()
        if Link.is_copy():
            pass  # a copy installs nothing and updates nothing
        elif link and link.status == "active":
            link.store_call(platform.AUTO_UPDATE_PATH, {"enabled": want}, method="PUT")
        elif want is False:
            raise UserError(
                _(
                    "Connect this Odoo to Pantalytics before turning off Automatic updates."
                )
            )
        params.set_param(PARAM, "on" if want else "off")

    def action_pan_apps_connect(self):
        return self.env["pan.apps.link"].action_connect()

    def action_pan_apps_check(self):
        link = self.env["pan.apps.link"].current()
        if link:
            link.action_check_approval()
        return {"type": "ir.actions.client", "tag": "reload"}

    def action_pan_apps_sync(self):
        self.env["ir.module.module"]._pan_sync()
        return {"type": "ir.actions.client", "tag": "reload"}
