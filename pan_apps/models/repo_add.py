# SPDX-License-Identifier: LGPL-3.0-or-later
"""Apps > Add from GitHub: put a GitHub repository on this Odoo.

The platform asks the host to add the repository's code on the branch chosen
from the list GitHub gives (the one of this Odoo's version to start with), or
without a list on the branch of this Odoo's version; Apps then installs its modules as any other
(`apps/pan_apps_repo.py` in odoo-mcp-pro-admin). A public repository works
for any administrator; a private one uses the company's GitHub, connected
once for the workspace (Settings, Pantalytics Apps), and the platform
otherwise refuses it with `github_not_connected`.

Only where the platform lets this Odoo add a repository (`repo_add` in the
state answer, link_github.py) does Apps show the button; Add refuses
elsewhere too, with why, for a screen that showed it from before.

The address is checked here first, so a typo costs no call: it is trimmed
and must be a page on github.com. Every refusal of the platform carries its
own sentence, and that is what the administrator reads; only where to
connect GitHub is said here, since the place is this module's.
"""

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from . import platform

GITHUB_PREFIX = "https://github.com/"
#: The door's refusals carry no sentence of their own; the route's do.
REPO_REFUSALS = {
    "bad_request": "Repository not added. Check the address.",
    "github_not_connected": "Private repository: connect GitHub first.",
}
#: Why this Odoo may not add a repository: the state answer's `repo_add`.
REPO_ADD_OFF = {
    "not_hosted": "This Odoo instance is not hosted by Pantalytics.",
    "no_version": "Odoo version unknown. Try again later.",
    "staging": "This is a staging database. Add repositories on production.",
}
REPO_ADD_OFF_OTHER = "Repositories cannot be added to this Odoo instance."
MAX_URL = 500


class PanAppsRepoBranch(models.TransientModel):
    _name = "pan.apps.repo.branch"
    _description = "Branch of a GitHub repository"
    _order = "id"

    name = fields.Char(required=True)
    #: The address it was asked for, as typed in the wizard.
    url = fields.Char(required=True)


class PanAppsRepoAdd(models.TransientModel):
    _name = "pan.apps.repo.add"
    _description = "Add from GitHub"

    # Not required here: "Connect GitHub" must work before an address is
    # typed. _clean_url refuses an empty one when Add is pressed.
    url = fields.Char("Repository")
    branch_id = fields.Many2one("pan.apps.repo.branch", "Branch", ondelete="set null")
    #: Whether GitHub gave a list for this address: then one is chosen.
    has_branches = fields.Boolean()
    #: "connected" or "not_connected": whether the workspace's GitHub lets
    #: a private repository in, and where it is connected (link_github.py).
    github_state = fields.Char(compute="_compute_github")
    github_url = fields.Char(compute="_compute_github")
    #: The line under the address when GitHub is connected.
    github_note = fields.Char(compute="_compute_github")

    def _compute_github(self):
        Link = self.env["pan.apps.link"]
        state, url = Link.github_state()
        accounts = ", ".join(Link.github_accounts())
        note = (
            _("GitHub: Connected as %s", accounts)
            if accounts
            else _("GitHub: Connected")
        )
        for wizard in self:
            wizard.github_state = state or False
            wizard.github_url = url or False
            wizard.github_note = note if state == "connected" else False

    @api.onchange("url")
    def _onchange_url(self):
        """The branches to choose from. Without a list (a typo, a private
        repository, no answer) the field stays away and Add says why."""
        Branch = self.env["pan.apps.repo.branch"]
        self.branch_id = False
        names, start = self._branches()
        Branch.search([("create_uid", "=", self.env.uid)]).unlink()
        rows = Branch.create([{"name": name, "url": self.url} for name in names])
        self.has_branches = bool(rows)
        self.branch_id = rows.filtered(lambda row: row.name == start)[:1]

    def _branches(self):
        """(the names, the one to start on) of the address, ([], "") when
        there are none to show."""
        Link = self.env["pan.apps.link"]
        if Link.repo_add_state() != "on":
            return [], ""
        try:
            answer = Link._store_link().store_call(
                platform.REPO_BRANCHES_PATH,
                {"repo": self._clean_url()},
                timeout=platform.REPO_BRANCHES_TIMEOUT,
            )
        except UserError:
            return [], ""
        names = answer.get("branches")
        if not isinstance(names, list):
            return [], ""
        return [n for n in names if isinstance(n, str) and n], answer.get("branch")

    def action_connect_github(self):
        """The admin panel's page where the company connects GitHub,
        in a new tab, once the platform said where; otherwise Settings,
        Pantalytics Apps, where this Odoo is connected first."""
        _state, url = self.env["pan.apps.link"].github_state()
        if url:
            return {"type": "ir.actions.act_url", "url": url, "target": "new"}
        return self.env["res.config.settings"]._pan_apps_open_settings()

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
                    "Not a GitHub repository. Enter an address that starts with https://github.com/."
                )
            )
        return url

    def action_add(self):
        self.ensure_one()
        url = self._clean_url()
        Link = self.env["pan.apps.link"]
        if not Link.current().is_connected() and not Link.is_copy():
            raise Link._sign_in_first()
        link = Link._store_link()
        off = Link.repo_add_state()
        if off != "on":
            raise UserError(_(REPO_ADD_OFF.get(off, REPO_ADD_OFF_OTHER)))
        body = {"repo": url}
        if self.branch_id:
            body["branch"] = self.branch_id.name
        answer = link.store_call(
            platform.REPO_ADD_PATH,
            body,
            refusals=REPO_REFUSALS,
            platform_message=True,
        )
        if not isinstance(answer, dict) or answer.get("ok") is not True:
            said = answer.get("message") if isinstance(answer, dict) else None
            raise UserError(
                said.strip()
                if isinstance(said, str) and said.strip()
                else _("Unexpected answer. Try again in a minute.")
            )
        repo = answer.get("repo")
        repo = repo.strip() if isinstance(repo, str) and repo.strip() else url
        if repo.startswith(GITHUB_PREFIX):
            repo = repo[len(GITHUB_PREFIX) :].removesuffix(".git")
        # Started: the server restarts this Odoo within a second, and any
        # call made here first loses the answer to the person. The store is
        # too busy to be read then anyway; the cron does it. Otherwise a
        # failure is kept on the link and does not undo what was added.
        if not answer.get("started"):
            self.env["ir.module.module"]._pan_sync_guarded()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "message": _("%s added. Its apps are in Find More Apps.", repo),
                "next": {"type": "ir.actions.act_window_close"},
            },
        }
