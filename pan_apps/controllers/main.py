# SPDX-License-Identifier: LGPL-3.0-or-later
"""Where the platform's approval page sends the browser back to: collect the
key the person just approved, then land where Connect was pressed (the
session's `CONNECT_BACK_KEY`, popped once), or Apps."""

from odoo import http
from odoo.http import request

from ..models.link import CONNECT_BACK_KEY, safe_back


class PanAppsReturn(http.Controller):
    @http.route("/pan_apps/pantalytics/return", type="http", auth="user")
    def pantalytics_return(self, **_kwargs):
        if request.env.user.has_group("base.group_system"):
            link = request.env["pan.apps.link"].current()
            if link and link.status == "pending":
                link.with_user(request.env.user).action_check_approval()
        back = request.session.pop(CONNECT_BACK_KEY, None)
        return request.redirect(safe_back(back))
