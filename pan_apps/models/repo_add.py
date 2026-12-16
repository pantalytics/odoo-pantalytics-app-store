# SPDX-License-Identifier: LGPL-3.0-or-later
"""Apps > Add an unlisted app: put a GitHub repository on this Odoo.

The platform asks the host to add the repository's code on the branch of
this Odoo's version; Apps then installs its modules as any other
(`apps/pan_apps_repo.py` in odoo-mcp-pro-admin). A private repository
needs GitHub connected to the workspace (Settings, Pantalytics Apps).

The address is checked here first, so a typo costs no call: it is trimmed
and must be a page on github.com. Every refusal of the platform carries its
own sentence, and that is what the administrator reads.
"""

from odoo import _, fields, models
from odoo.exceptions import UserError

from . import platform

GITHUB_PREFIX = "https://github.com/"
#: The door's refusals carry no sentence of their own; the route's do.
REPO_REFUSALS = {
    "bad_request": "Pantalytics could not read the request. Check the address and try again.",
}
MAX_URL = 500


class PanAppsRepoAdd(models.TransientModel):
    _name = "pan.apps.repo.add"
    _description = "Add an app from GitHub"

    url = fields.Char("GitHub URL", required=True)
    #: "connected", "not_connected" or empty: whether a private repository
    #: can be added, and where to connect GitHub (link_github.py).
    github_state = fields.Char(compute="_compute_github")
    github_url = fields.Char(compute="_compute_github")

    def _compute_github(self):
        state, url = self.env["pan.apps.link"].github_state()
        for wizard in self:
            wizard.github_state = state or False
            wizard.github_url = url or False

    def action_connect_github(self):
        """The admin panel's page where GitHub is connected, in a new tab."""
        _state, url = self.env["pan.apps.link"].github_state()
        if not url:
            raise UserError(
                _("Connect this Odoo to Pantalytics first: Settings, Pantalytics Apps.")
            )
        return {"type": "ir.actions.act_url", "url": url, "target": "new"}

    def _clean_url(self):
        url = (self.url or "").strip()
        if (
            not url.startswith(GITHUB_PREFIX)
            or len(url) <= len(GITHUB_PREFIX)
            or len(url) > MAX_URL
            or any(char.isspace() for char in url)
        ):
            raise UserError(
                _(
                    "That is not a GitHub address. Paste the address of the repository, starting with https://github.com/."
                )
            )
        return url

    def action_add(self):
        self.ensure_one()
        url = self._clean_url()
        Link = self.env["pan.apps.link"]
        link = Link._store_link()
        answer = link.store_call(
            platform.REPO_ADD_PATH,
            {"repo": url},
            refusals=REPO_REFUSALS,
            platform_message=True,
        )
        if not isinstance(answer, dict) or answer.get("ok") is not True:
            said = answer.get("message") if isinstance(answer, dict) else None
            raise UserError(
                said.strip()
                if isinstance(said, str) and said.strip()
                else _(
                    "Pantalytics sent an answer this Odoo cannot read. Try again in a minute."
                )
            )
        repo = answer.get("repo")
        repo = repo.strip() if isinstance(repo, str) and repo.strip() else url
        if repo.startswith(GITHUB_PREFIX):
            repo = repo[len(GITHUB_PREFIX) :].removesuffix(".git")
        # The store learns the repository's apps; a failure here is kept
        # on the link and does not undo what the platform did.
        self.env["ir.module.module"]._pan_sync_guarded()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "message": _("Added %s. Its apps are in Find more apps.", repo),
                "next": {"type": "ir.actions.act_window_close"},
            },
        }
