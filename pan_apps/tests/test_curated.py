# SPDX-License-Identifier: LGPL-3.0-or-later
"""Apps outside developer mode: Odoo's apps and the store's, no noise."""

from unittest.mock import patch

from lxml import etree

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

    def test_pantalytics_apps_is_the_first_choice_under_apps(self):
        field = self.env["ir.module.module"]._fields["module_type"]
        choices = field._description_selection(self.env)
        self.assertEqual(choices[0], ("pantalytics", "Pantalytics Apps"))
        self.assertIn("official", dict(choices))

    def test_industries_goes_to_odoos_store_untouched(self):
        """Industries sends Apps' domain to apps.odoo.com as JSON."""
        Module = self.env["ir.module.module"].with_context(pan_apps_store=1)
        domain = [("module_type", "=", "industries"), ("application", "=", True)]
        seen = []

        def from_apps(self, fields, module_type, module_name, domain=None, **kw):
            seen.append(domain)
            return []

        with patch.object(type(Module), "_get_modules_from_apps", from_apps):
            Module.web_search_read(domain, {"name": {}})
        self.assertEqual(seen, [domain])

    def test_our_cards_install_with_odoos_install_button(self):
        arch = self.env["ir.module.module"].get_view(view_type="kanban")["arch"]
        tree = etree.fromstring(arch)
        install = tree.xpath("//button[@name='button_immediate_install']")[0]
        self.assertIn("'pantalytics'", install.get("invisible"))
        for button in tree.xpath("//button[@name='button_immediate_install_app']"):
            self.assertIn("'pantalytics'", button.get("invisible"))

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

    def test_the_store_choice_is_a_filter_in_the_search_bar(self):
        arch = self.env["ir.module.module"].get_view(view_type="search")["arch"]
        tree = etree.fromstring(arch)
        self.assertFalse(tree.xpath("//searchpanel/field[@name='module_type']"))
        filters = {f.get("name"): f.get("string") for f in tree.xpath("//filter")}
        self.assertEqual(filters.get("pantalytics"), "Pantalytics Apps")
        self.assertIn("official", filters)
        self.assertIn("industries", filters)

    def test_an_installed_card_says_installed(self):
        """Odoo's card shows Installed under a variable only its dropdown
        sets; ours sets it in the card too."""
        arch = self.env["ir.module.module"].get_view(view_type="kanban")["arch"]
        tree = etree.fromstring(arch)
        card = tree.xpath("//t[@t-name='card']")[0]
        first = card[0]
        self.assertEqual(first.get("t-set"), "installed")
        self.assertTrue(card.xpath(".//*[@t-if='installed']"))
