# SPDX-License-Identifier: LGPL-3.0-or-later
"""Whether the signed-in administrator connected GitHub, as Preferences,
tab Pantalytics and Add an Unlisted App show it.

The platform's answer to the store's state (`/api/v1/apps/state`), for a
call that names a person (`X-Pantalytics-Person`), carries:

- `person`: `{name, email}`, or null when the person key is unknown or
  revoked: that administrator is then signed out here too;
- `github`: "connected" or "not_connected", for the GitHub installations
  that person linked;
- `github_url`: the page of the admin panel where they connect GitHub,
  absolute.

Each sync made for a person keeps them on that user (res_users.py). A sync
made for nobody (a cron) changes no one. An answer without `person` (an
older platform) leaves the person as they are.
"""

from odoo import api, models

GITHUB_STATES = ("connected", "not_connected")


def _web(url):
    url = url.strip() if isinstance(url, str) else ""
    return url if url.startswith(("https://", "http://")) else False


class PanAppsLinkGithub(models.Model):
    _inherit = "pan.apps.link"

    @api.model
    def _pan_keep_person(self, answer):
        """Keep what the state answer says about the person the call was
        made for: their name, and their `github` and `github_url`."""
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
        state = answer.get("github")
        url = _web(answer.get("github_url"))
        if state in GITHUB_STATES:
            vals["pan_apps_github"] = state
            vals["pan_apps_github_url"] = url
        if vals:
            user.write(vals)

    @api.model
    def github_state(self):
        """(state, url) of the acting administrator's GitHub: "connected" or
        "not_connected", and the page where they connect it, or False when
        the platform has not said (not signed in)."""
        user = self.env.user.sudo()
        if not user.pan_apps_person_key:
            return "not_connected", False
        state = user.pan_apps_github
        return (
            state if state in GITHUB_STATES else "not_connected",
            user.pan_apps_github_url or False,
        )
