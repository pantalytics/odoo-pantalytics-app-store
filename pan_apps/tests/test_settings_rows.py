# SPDX-License-Identifier: LGPL-3.0-or-later
"""Settings, Pantalytics Apps, in the states a person meets after the
first day: a restored database, an Odoo we do not host, and ending the
connection."""

from odoo.tests import tagged

from ..models import platform
from .test_pan_apps import PanAppsCase


@tagged("post_install", "-at_install")
class TestSettingsRows(PanAppsCase):
    def _settings(self):
        return self.env["res.config.settings"].create({})

    def _arch(self):
        return self.env["res.config.settings"].get_views([(False, "form")])["views"][
            "form"
        ]["arch"]

    def test_a_restored_database_offers_connect_again(self):
        """The platform refuses another database's key (`wrong_database`);
        the row must offer Connect, not say Connected."""
        self._connect()
        self.assertTrue(self._settings().pan_apps_connected)
        self.params.set_param("database.uuid", "11111111-2222-3333-4444-555555555555")
        settings = self._settings()
        self.assertFalse(settings.pan_apps_connected)
        self.assertEqual(settings.pan_apps_workspace, "Not Connected")
        self.assertFalse(self.Module._pan_connected())
        action = settings.action_pan_apps_connect()
        self.assertEqual(action["type"], "ir.actions.act_url")

    def test_github_is_not_offered_where_the_platform_adds_no_repository(self):
        self.assertTrue(self._settings().pan_apps_github_shown)  # connects first
        self._connect()
        self.assertTrue(self._settings().pan_apps_github_shown)
        self.platform.answers[platform.STATE_PATH] = (409, {"status": "not_hosted"})
        self.Module._pan_sync()
        self.assertFalse(self._settings().pan_apps_github_shown)
        self.assertIn('invisible="not pan_apps_github_shown"', self._arch())

    def test_the_connected_row_disconnects_after_a_confirmation(self):
        self._connect()
        arch = self._arch()
        start = arch.index('name="action_pan_apps_disconnect"')
        row = arch[arch.rindex("<a", 0, start) : arch.index(">", start)]
        self.assertIn('confirm-label="Disconnect"', row)
        self.assertIn("o_pan_apps_workspace", row)
        action = self._settings().action_pan_apps_disconnect()
        self.assertEqual(action["tag"], "reload")
        self.assertEqual(self.Link.current().status, "not_connected")
        self.assertFalse(self._settings().pan_apps_connected)
