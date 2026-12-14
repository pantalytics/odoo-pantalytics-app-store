# SPDX-License-Identifier: LGPL-3.0-or-later
"""The Apps tile on the home screen wears the store's icon."""

from odoo.addons.pan_apps import APPS_ICON, uninstall_hook
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestAppsIcon(TransactionCase):
    def test_the_apps_tile_wears_the_stores_icon(self):
        menu = self.env.ref("base.menu_management")
        self.assertEqual(menu.web_icon, "pan_apps,static/description/icon.png")
        self.assertTrue(menu.web_icon_data, "the icon file was not found")

    def test_uninstall_gives_odoos_icon_back(self):
        menu = self.env.ref("base.menu_management")
        uninstall_hook(self.env)
        self.assertEqual(menu.web_icon, APPS_ICON)

    def test_uninstall_leaves_an_icon_someone_else_set(self):
        menu = self.env.ref("base.menu_management")
        menu.web_icon = "other_module,static/description/icon.png"
        uninstall_hook(self.env)
        self.assertEqual(menu.web_icon, "other_module,static/description/icon.png")
