# SPDX-License-Identifier: AGPL-3.0-or-later
"""Apps outside developer mode: Odoo's apps and the store's, no noise."""

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestCuratedApps(TransactionCase):
    def setUp(self):
        super().setUp()
        Module = self.env["ir.module.module"].sudo()
        self.app = Module.create(
            {"name": "pan_t_app", "application": True, "state": "uninstalled"}
        )
        self.extra = Module.create(
            {"name": "pan_t_extra", "application": False, "state": "uninstalled"}
        )
        self.to_buy = Module.create(
            {"name": "pan_t_buy", "application": True, "to_buy": True}
        )
        self.broken = Module.create(
            {"name": "pan_t_broken", "application": True, "state": "uninstallable"}
        )
        self.ours = Module.create(
            {"name": "pan_t_ours", "application": False, "pan_store_key": "t_ours"}
        )
        self.names = {
            "pan_t_app",
            "pan_t_extra",
            "pan_t_buy",
            "pan_t_broken",
            "pan_t_ours",
        }

    def _shown(self, context):
        Module = self.env["ir.module.module"].with_context(**context)
        rows = Module.web_search_read([("name", "in", list(self.names))], {"name": {}})[
            "records"
        ]
        return {row["name"] for row in rows}

    def test_apps_shows_apps_and_the_store(self):
        self.assertEqual(
            self._shown({"pan_apps_store": 1}), {"pan_t_app", "pan_t_ours"}
        )

    def test_the_apps_filter_keeps_our_apps(self):
        """Apps opens with its "Apps" filter on. One of ours whose code is
        here reads as no application in its manifest; it stays in Apps."""
        Module = self.env["ir.module.module"].with_context(pan_apps_store=1)
        rows = Module.web_search_read(
            [("name", "in", list(self.names)), ("application", "=", True)],
            {"name": {}},
        )["records"]
        self.assertEqual({row["name"] for row in rows}, {"pan_t_app", "pan_t_ours"})

    def test_other_screens_see_every_module(self):
        self.assertEqual(self._shown({}), self.names)

    def test_the_search_panel_counts_what_is_shown(self):
        Module = self.env["ir.module.module"].with_context(pan_apps_store=1)
        narrowed = Module._pan_narrow([("name", "in", list(self.names))])
        self.assertEqual(
            set(Module.search(narrowed).mapped("name")), {"pan_t_app", "pan_t_ours"}
        )

    def test_the_apps_action_carries_the_store_flag(self):
        action = self.env.ref("base.open_module_tree")
        self.assertIn("pan_apps_store", action.context)

    def test_links_to_other_stores_are_for_developer_mode(self):
        no_one = self.env.ref("base.group_no_one")
        for xmlid in ("base.menu_third_party", "base.menu_theme_store"):
            self.assertIn(no_one, self.env.ref(xmlid).group_ids)
