# SPDX-License-Identifier: LGPL-3.0-or-later
"""Settings, Pantalytics Apps: the connection and the anonymous count.

Pantalytics apps always update by themselves, so there is no switch for it.

Anonymous Usage (on by default) counts installs and updates without
saying who: `pan_apps.anonymous_usage` = on / off. What is sent is in the
README and on the app's page.

The section is one card of rows (views/res_config_settings_views.xml). What
is the company's is here: Pantalytics (this Odoo's connection, with the
workspace's name), GitHub (the workspace's, link_github.py) and the
switch, which waits for Save like any setting. An administrator's own
Pantalytics Account is under Preferences, tab Pantalytics (res_users.py).
"""

from odoo import _, api, fields, models

from .link import remember_notice

USAGE_PARAM = "pan_apps.anonymous_usage"
#: The section in Settings' list on the left: the `name` of the view's
#: <app>, which Odoo opens from the action's context or the URL's hash.
SECTION = "pan_apps"
SETTINGS_PATH = f"/odoo/settings#{SECTION}"


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    pan_apps_anonymous_usage = fields.Boolean("Anonymous Usage", default=True)
    pan_apps_connected = fields.Boolean(compute="_compute_pan_apps_link")
    pan_apps_workspace = fields.Char("Pantalytics", compute="_compute_pan_apps_link")
    pan_apps_github = fields.Char("GitHub", compute="_compute_pan_apps_link")
    pan_apps_github_shown = fields.Boolean(compute="_compute_pan_apps_link")
    pan_apps_copy = fields.Boolean(compute="_compute_pan_apps_link")

    @api.depends("company_id")
    def _compute_pan_apps_link(self):
        Link = self.env["pan.apps.link"]
        link = Link.current()
        connected = link.is_connected()
        # Only once connected, and only where the platform adds
        # repositories (as Add from GitHub): before that the row has nothing
        # of its own to offer, and a second way to connect reads as a
        # second thing to do.
        github_shown = connected and Link.repo_add_state() == "on"
        if not connected:
            workspace = _("Not Connected")
        elif link.checking():
            # The word Mail Pro has for the same state.
            workspace = _("Checking")
        else:
            workspace = Link.workspace_name() or _("Connected")
        for settings in self:
            settings.pan_apps_connected = connected
            settings.pan_apps_workspace = workspace
            settings.pan_apps_github = Link.github_status()
            settings.pan_apps_github_shown = github_shown
            settings.pan_apps_copy = Link.is_copy()

    @api.model
    def get_values(self):
        res = super().get_values()
        usage = self.env["ir.config_parameter"].sudo().get_param(USAGE_PARAM, "on")
        res["pan_apps_anonymous_usage"] = usage != "off"
        return res

    def set_values(self):
        super().set_values()
        params = self.env["ir.config_parameter"].sudo()
        params.set_param(USAGE_PARAM, "on" if self.pan_apps_anonymous_usage else "off")

    def action_pan_apps_connect(self):
        """The Pantalytics row, not connected: collect an approval that is
        already given, else start one."""
        link = self.env["pan.apps.link"].current()
        if (
            link.status == "pending"
            and link.with_user(self.env.user).action_check_approval()
        ):
            return {"type": "ir.actions.client", "tag": "reload"}
        return (
            self.env["pan.apps.link"]
            .with_context(pan_apps_back=SETTINGS_PATH)
            .action_connect()
        )

    @api.model
    def _pan_apps_open_settings(self):
        """Settings, on the section Apps: without `module` Odoo opens it on
        General Settings."""
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "base_setup.action_general_configuration"
        )
        return dict(action, context={"module": SECTION, "bin_size": False})

    def action_pan_apps_disconnect(self):
        """The Pantalytics row, connected: after the confirmation. When
        Pantalytics could not be told, the one sentence why, on the screen
        the reload brings (a notification before a full reload is lost)."""
        link = self.env["pan.apps.link"].current()
        link.with_user(self.env.user).action_disconnect()
        if link.last_error:
            remember_notice(_("Disconnected"), link.last_error, "warning")
        return {"type": "ir.actions.client", "tag": "reload"}

    def action_pan_apps_github(self):
        """The GitHub row."""
        return self.env["pan.apps.link"].action_github()
