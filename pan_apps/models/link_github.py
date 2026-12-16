# SPDX-License-Identifier: LGPL-3.0-or-later
"""The person's name, and the workspace's GitHub, from the state answer.

The platform's answer to the store's state (`/api/v1/apps/state`) carries:

- `person`: `{name, email}` for a call that names a person
  (`X-Pantalytics-Person`), or null when that person key is unknown or
  revoked: that administrator is then signed out here too. A call made for
  nobody (a cron) changes no one; an answer without `person` (an older
  platform) leaves the person as they are.
- `github`: "connected" or "not_connected", for the workspace: the
  company's GitHub, connected once for everyone, whoever asks.
- `github_accounts`: the GitHub accounts or organisations connected.
- `github_url`: the page of the admin panel where GitHub is connected,
  absolute.

GitHub is kept per database in `ir.config_parameter` by every sync, a
cron's included. An answer without it (an older platform, an Odoo
Pantalytics does not host) clears it.
"""

from odoo import api, models

GITHUB_STATES = ("connected", "not_connected")
GITHUB_PARAM = "pan_apps.github"
GITHUB_URL_PARAM = "pan_apps.github_url"
#: The connected accounts, comma separated.
GITHUB_ACCOUNTS_PARAM = "pan_apps.github_accounts"
MAX_ACCOUNTS = 10


def _web(url):
    url = url.strip() if isinstance(url, str) else ""
    return url if url.startswith(("https://", "http://")) else False


def _accounts(value):
    """GitHub logins: letters, digits and hyphens, at most 39 each."""
    if not isinstance(value, list):
        return []
    logins = []
    for login in value[:MAX_ACCOUNTS]:
        login = login.strip() if isinstance(login, str) else ""
        if (
            login
            and len(login) <= 39
            and all(char.isalnum() or char == "-" for char in login)
            and login not in logins
        ):
            logins.append(login)
    return logins


class PanAppsLinkGithub(models.Model):
    _inherit = "pan.apps.link"

    @api.model
    def _pan_keep_person(self, answer):
        """Keep what the state answer says about the person the call was
        made for: their name and address."""
        if not self._person_key() or not isinstance(answer, dict):
            return
        user = self.env.user.sudo()
        if "person" in answer and not answer["person"]:
            # The platform did not know the key, or revoked it.
            user._pan_apps_forget_person()
            return
        vals = {}
        person = answer.get("person")
        if isinstance(person, dict):
            for field, key in (
                ("pan_apps_person_name", "name"),
                ("pan_apps_person_email", "email"),
            ):
                value = person.get(key)
                if isinstance(value, str) and value.strip():
                    vals[field] = value.strip()[:200]
        if vals:
            user.write(vals)

    @api.model
    def _pan_keep_github(self, answer):
        """Keep the workspace's `github`, `github_accounts` and
        `github_url`; a state that is not one of the two words is none, and
        so is an address that is not a web page."""
        answer = answer if isinstance(answer, dict) else {}
        state = answer.get("github")
        url = _web(answer.get("github_url"))
        accounts = _accounts(answer.get("github_accounts"))
        if state not in GITHUB_STATES:
            state, url, accounts = False, False, []
        params = self.env["ir.config_parameter"].sudo()
        params.set_param(GITHUB_PARAM, state)
        params.set_param(GITHUB_URL_PARAM, url)
        params.set_param(GITHUB_ACCOUNTS_PARAM, ",".join(accounts) or False)

    @api.model
    def github_state(self):
        """(state, url) of the workspace's GitHub: "connected" or
        "not_connected", and the page where it is connected, or False when
        the platform has not said (not connected to Pantalytics)."""
        link = self.current()
        params = self.env["ir.config_parameter"].sudo()
        state = params.get_param(GITHUB_PARAM)
        url = params.get_param(GITHUB_URL_PARAM)
        if not link or link.status != "active" or state not in GITHUB_STATES:
            return "not_connected", False
        return state, url or False

    @api.model
    def github_accounts(self):
        """The GitHub accounts connected to the workspace, when connected."""
        if self.github_state()[0] != "connected":
            return []
        value = self.env["ir.config_parameter"].sudo().get_param(GITHUB_ACCOUNTS_PARAM)
        return [login for login in (value or "").split(",") if login]
