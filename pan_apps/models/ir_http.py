# SPDX-License-Identifier: LGPL-3.0-or-later
"""The line the approval left for the screen it lands on (link.NOTICE_KEY):
handed to the web client once, which shows it as a notification
(static/src/apps_kanban/notice.js)."""

from odoo import models
from odoo.http import request

from .link import NOTICE_KEY


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    def session_info(self):
        info = super().session_info()
        if request and request.session.uid:
            self.env["pan.apps.link"]._see_address()
        if request and NOTICE_KEY in request.session:
            notice = request.session.pop(NOTICE_KEY)
            if isinstance(notice, dict) and notice.get("title"):
                info["pan_apps_notice"] = notice
        return info
