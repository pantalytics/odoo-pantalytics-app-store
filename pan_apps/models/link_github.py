# SPDX-License-Identifier: LGPL-3.0-or-later
"""Whether the workspace connected GitHub, as Settings shows it.

The platform's answer to the store's state (`/api/v1/apps/state`) carries
two keys (`apps/pan_apps_github.py` in odoo-mcp-pro-admin):

- `github`: "connected" or "not_connected";
- `github_url`: the page of the admin panel where an administrator
  connects GitHub, absolute.

Each sync keeps them in `ir.config_parameter`, beside the other things the
state answer says (`pan_apps.auto_update`). An answer without them (an
older platform, an Odoo Pantalytics does not host) clears them, and
Settings then shows no GitHub row: there is no page to send anyone to.
"""

from odoo import api, models

GITHUB_PARAM = "pan_apps.github"
GITHUB_URL_PARAM = "pan_apps.github_url"
GITHUB_STATES = ("connected", "not_connected")


class PanAppsLinkGithub(models.Model):
    _inherit = "pan.apps.link"

    @api.model
    def _pan_keep_github(self, answer):
        """Keep the state answer's `github` and `github_url`; anything else
        (missing, not one of the two words, not a web address) is none."""
        answer = answer if isinstance(answer, dict) else {}
        state = answer.get("github")
        url = answer.get("github_url")
        url = url.strip() if isinstance(url, str) else ""
        if state not in GITHUB_STATES or not url.startswith(("https://", "http://")):
            state, url = False, False
        params = self.env["ir.config_parameter"].sudo()
        params.set_param(GITHUB_PARAM, state)
        params.set_param(GITHUB_URL_PARAM, url)

    @api.model
    def github_state(self):
        """(state, url) to show in Settings, or (False, False) when there is
        no GitHub row: not connected to Pantalytics, or the platform did not
        say."""
        link = self.current()
        if not link or link.status != "active":
            return False, False
        params = self.env["ir.config_parameter"].sudo()
        state = params.get_param(GITHUB_PARAM)
        url = params.get_param(GITHUB_URL_PARAM)
        if state not in GITHUB_STATES or not url:
            return False, False
        return state, url
