# SPDX-License-Identifier: LGPL-3.0-or-later
"""Where the platform's approval pages send the browser back to.

- `/pan_apps/pantalytics/return`, after a pairing: keep the value it brings
  (`take_confirm`), signed in or not. Then an administrator collects the key
  and lands where Connect was pressed (the session's `CONNECT_BACK_KEY`,
  popped once), or Apps; nobody signed in signs in first and comes back here.
- `/pan_apps/pantalytics/person/return`, after a sign-in on a paired Odoo:
  collect that administrator's person key (res_users.py), then land where
  Sign In was pressed."""

from odoo import http
from odoo.exceptions import UserError
from odoo.http import request

from ..models.link import CONNECT_BACK_KEY, WAIT_ONCE, remember_notice, safe_back
from ..models.res_users import person_back

RETURN_PATH = "/pan_apps/pantalytics/return"


class PanAppsReturn(http.Controller):
    @http.route(RETURN_PATH, type="http", auth="public")
    def pantalytics_return(self, confirm=None, **_kwargs):
        request.env["pan.apps.link"].take_confirm(confirm)
        if request.env.user._is_public():
            return request.redirect("/web/login?redirect=" + RETURN_PATH)
        if request.env.user.has_group("base.group_system"):
            link = request.env["pan.apps.link"].current()
            failed = False
            if link and link.status == "pending":
                try:
                    link.with_user(request.env.user).with_context(
                        **{WAIT_ONCE: True}
                    ).action_check_approval()
                except UserError as error:
                    # Pantalytics did not answer: a page of Odoo's with the
                    # sentence, never a bare error page. The pairing stays.
                    failed = True
                    remember_notice(
                        request.env._("Not connected yet"),
                        str(error.args[0]),
                        "warning",
                    )
            if link and link.status == "pending" and not failed:
                # Nothing to land on silently: say what is still to do.
                remember_notice(
                    request.env._("Not connected yet"),
                    request.env._("Press Pantalytics in Settings to finish."),
                    "warning",
                )
        back = request.session.pop(CONNECT_BACK_KEY, None)
        return request.redirect(safe_back(back))

    @http.route("/pan_apps/pantalytics/person/return", type="http", auth="user")
    def pantalytics_person_return(self, **_kwargs):
        user = request.env.user
        if user.has_group("base.group_system"):
            signed_in = user.with_context(**{WAIT_ONCE: True})._pan_apps_person_poll()
            if not signed_in and user.sudo().pan_apps_person_token:
                remember_notice(
                    request.env._("Not signed in yet"),
                    request.env._(
                        "Press Sign In under Preferences, tab Pantalytics, to finish."
                    ),
                    "warning",
                )
        return request.redirect(person_back())
