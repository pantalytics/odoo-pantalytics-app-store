# SPDX-License-Identifier: LGPL-3.0-or-later
"""Settings say Checking once the last answer ended, and an app placed by hand
links to its new version instead of offering an update of a folder that is not
ours."""

from odoo.tests import tagged

from .test_pan_apps import PanAppsCase, _app


@tagged("post_install", "-at_install")
class TestCheckingAndByHand(PanAppsCase):
    def test_settings_say_checking_once_the_answer_ended(self):
        self.platform.workspace_name = "Acme"
        link = self._connect()
        settings = self.env["res.config.settings"].create({})
        self.assertEqual(settings.pan_apps_workspace, "Acme")
        link.valid_until = "2020-01-01 00:00:00"
        settings = self.env["res.config.settings"].create({})
        self.assertEqual(settings.pan_apps_workspace, "Checking")
        self.assertTrue(settings.pan_apps_connected)

    def test_an_app_placed_by_hand_links_to_its_new_version(self):
        self.platform.hosted = False
        source = {"repo": "https://github.com/example/app", "commits": {}}
        module = self.env.ref("base.module_web")
        entry = {**_app(), "module": "web", "version": "18.0.99.0.0"}
        module.pan_source = source
        self.assertEqual(module._pan_newer_by_hand(entry["version"]), "18.0.99.0.0")
        module.pan_newer_version = "18.0.99.0.0"
        self.assertEqual(
            module.action_pan_releases()["url"],
            "https://github.com/example/app/releases",
        )
        for same in (module.latest_version, "18.0.0.1", "19.0.99.0.0", "x", None):
            self.assertFalse(module._pan_newer_by_hand(same), same)
