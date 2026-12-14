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


@tagged("post_install", "-at_install")
class TestAppsFindsNothing(TransactionCase):
    """A search on Apps that finds nothing points to Find more apps."""

    def test_the_empty_apps_page_links_find_more_apps(self):
        help_ = self.env.ref("base.open_module_tree").help
        self.assertIn("/odoo/action-pan_apps.action_pan_apps_store_search", help_)
        self.assertTrue(self.env.ref("pan_apps.action_pan_apps_store_search"))

    def test_uninstall_gives_odoos_text_back(self):
        uninstall_hook(self.env)
        help_ = self.env.ref("base.open_module_tree").help
        self.assertIn("No module found!", help_)
        self.assertNotIn("pan_apps", help_)
