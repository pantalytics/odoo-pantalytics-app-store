# SPDX-License-Identifier: LGPL-3.0-or-later
"""Settings, Pantalytics Apps: the connection, Automatic updates and the
anonymous count.

Automatic updates is on by default. On, every Pantalytics app is brought
to its newest version by itself. Off, Apps shows Update on an app with a
newer version. On an Odoo we host the switch is the platform's to set on
the server: saving it here tells the platform, and a save the platform did
not take is refused, so the page never says something the server does not
do. An Odoo that installs our apps itself keeps the switch here alone.
Stored as `pan_apps.auto_update` = on / off (no value is on).

Anonymous usage (on by default) counts installs and updates without
saying who: `pan_apps.anonymous_usage` = on / off.

The section is one card of rows (views/res_config_settings_views.xml): the
workspace (one row whose click does what its state needs), GitHub (shown
only when the platform said where to connect it, link_github.py) and the
two switches, which wait for Save like any setting.
"""

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from . import platform

PARAM = "pan_apps.auto_update"
USAGE_PARAM = "pan_apps.anonymous_usage"


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    pan_apps_auto_update = fields.Boolean("Automatic updates", default=True)
    pan_apps_anonymous_usage = fields.Boolean("Anonymous usage", default=True)
    pan_apps_status = fields.Char(compute="_compute_pan_apps_link")
    pan_apps_connected = fields.Boolean(compute="_compute_pan_apps_link")
    pan_apps_pending = fields.Boolean(compute="_compute_pan_apps_link")
    pan_apps_copy = fields.Boolean(compute="_compute_pan_apps_link")
    pan_apps_error = fields.Char(compute="_compute_pan_apps_link")
    pan_apps_github = fields.Char(compute="_compute_pan_apps_github")
    pan_apps_github_url = fields.Char(compute="_compute_pan_apps_github")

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

    @api.depends("company_id")
    def _compute_pan_apps_github(self):
        state, url = self.env["pan.apps.link"].github_state()
        label = {"connected": _("Connected"), "not_connected": _("Not connected")}
        for settings in self:
            settings.pan_apps_github = label.get(state, False)
            settings.pan_apps_github_url = url or False

    @api.model
    def get_values(self):
        res = super().get_values()
        value = self.env["ir.config_parameter"].sudo().get_param(PARAM, "on")
        res["pan_apps_auto_update"] = value != "off"
        usage = self.env["ir.config_parameter"].sudo().get_param(USAGE_PARAM, "on")
        res["pan_apps_anonymous_usage"] = usage != "off"
        return res

    def set_values(self):
        super().set_values()
        params = self.env["ir.config_parameter"].sudo()
        params.set_param(USAGE_PARAM, "on" if self.pan_apps_anonymous_usage else "off")
        was = params.get_param(PARAM, "on") != "off"
        want = bool(self.pan_apps_auto_update)
        if was == want:
            return
        Link = self.env["pan.apps.link"]
        link = Link.current()
        if Link.is_copy():
            pass  # a copy installs nothing and updates nothing
        elif not self.env["ir.module.module"]._pan_self_path():
            link.store_call(platform.AUTO_UPDATE_PATH, {"enabled": want}, method="PUT")
        params.set_param(PARAM, "on" if want else "off")

    def action_pan_apps_workspace(self):
        """The workspace row: Connect, Check approval or Refresh Apps, by
        the state of the link."""
        status = self.env["pan.apps.link"].current().status
        if status == "pending":
            return self.action_pan_apps_check()
        if status == "active":
            return self.action_pan_apps_sync()
        return self.action_pan_apps_connect()

    def action_pan_apps_github(self):
        """The GitHub row: the platform's page where GitHub is connected,
        in a new tab."""
        _state, url = self.env["pan.apps.link"].github_state()
        if not url:
            raise UserError(
                _("Connect this Odoo to Pantalytics first: Settings, Pantalytics Apps.")
            )
        return {"type": "ir.actions.act_url", "url": url, "target": "new"}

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
