# SPDX-License-Identifier: LGPL-3.0-or-later
"""Disconnect in Settings asks for administrator rights."""

import json

from odoo import Command
from odoo.tests import HttpCase, tagged

from ..models import platform
from .test_pan_apps import PanAppsCase


@tagged("post_install", "-at_install")
class TestDisconnectRights(PanAppsCase, HttpCase):
    def _user(self, login, group):
        # Odoo 18 calls the field groups_id.
        Users = self.env["res.users"].with_context(no_reset_password=True)
        groups = "group_ids" if "group_ids" in Users._fields else "groups_id"
        return Users.create(
            {
                "name": login,
                "login": login,
                "password": login,
                groups: [Command.set([self.env.ref(group).id])],
            }
        )

    def _press_over_rpc(self, login):
        self.authenticate(login, login)
        return self.url_open(
            "/web/dataset/call_kw/res.config.settings/action_pan_apps_disconnect",
            data=json.dumps(
                {
                    "jsonrpc": "2.0",
                    "method": "call",
                    "params": {
                        "model": "res.config.settings",
                        "method": "action_pan_apps_disconnect",
                        "args": [[]],
                        "kwargs": {},
                    },
                }
            ),
            headers={"Content-Type": "application/json"},
        ).json()

    def _still_connected_after(self, login, group):
        self._connect()
        self._user(login, group)
        self._press_over_rpc(login)
        self.assertNotIn(platform.LINK_END_PATH, self.platform.paths())
        link = self.env["pan.apps.link"].current()
        link.invalidate_recordset()
        self.assertEqual(link.status, "active")
        self.assertTrue(link.key)

    def test_a_portal_user_cannot_disconnect(self):
        self._still_connected_after("pat.portal", "base.group_portal")

    def test_an_employee_cannot_disconnect(self):
        self._still_connected_after("sam.sales.rpc", "base.group_user")
