# SPDX-License-Identifier: LGPL-3.0-or-later
"""Who may install or update an app of ours: an administrator, as with
Odoo's own Install. Anyone else is refused before anything is queued or
asked of the platform."""

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import tagged

from ..models import platform
from ..models.ir_module_module_self import QUEUE_PREFIX
from .test_pan_apps import PanAppsCase, _app


@tagged("post_install", "-at_install")
class TestRights(PanAppsCase):
    def setUp(self):
        super().setUp()
        self.sales = (
            self.env["res.users"]
            .with_context(no_reset_password=True)
            .create(
                {
                    "name": "Sam Sales",
                    "login": "sam.sales@example.com",
                    "group_ids": [Command.set([self.env.ref("base.group_user").id])],
                }
            )
        )

    def _queued(self):
        return self.params.search([("key", "=like", QUEUE_PREFIX + "%")])

    def _refused(self, record, method):
        before = len(self.platform.calls)
        with self.assertRaises(AccessError):
            getattr(record.with_user(self.sales), method)()
        self.assertFalse(self._queued())
        asked = [path for _m, path, _b, _k in self.platform.calls[before:]]
        self.assertNotIn(platform.INSTALL_PATH, asked)
        self.assertNotIn(platform.UPDATE_PATH, asked)

    def test_a_user_who_is_not_an_administrator_cannot_install(self):
        self._connect()
        record = self._record()
        self._refused(record, "button_immediate_install")
        self.assertEqual(record.pan_store_state, "available")

    def test_a_user_who_is_not_an_administrator_cannot_update(self):
        self.platform.apps = [
            _app(
                key="mine",
                module="base_setup",
                state="installed",
                update_available=True,
            )
        ]
        self._connect()
        record = self.Module.search([("name", "=", "base_setup")])
        self._refused(record, "action_pan_update")
        self._refused(record, "action_pan_retry_sync")

    def test_an_administrator_still_installs(self):
        self._connect()
        self._record().button_immediate_install()
        self.assertIn(platform.INSTALL_PATH, self.platform.paths())
