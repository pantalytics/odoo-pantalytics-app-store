# SPDX-License-Identifier: LGPL-3.0-or-later
"""An app's page: the listing the store sends, for our apps and Odoo's."""

from odoo.tests import tagged

from .test_pan_apps import PanAppsCase, _app

SHOT = "https://cdn.example.com/shot1.webp"
LISTING = {
    "rating": 4.6,
    "rating_count": 120,
    "installs": 2300,
    "updated": "2026-12-01",
    "size": 2_400_000,
    "screenshots": [SHOT, "http://insecure.example.com/x.png", 7],
    "description_html": "<p>Mail from Outlook</p><script>alert(1)</script>",
    "whats_new": "Shared inboxes",
}


@tagged("post_install", "-at_install")
class TestListing(PanAppsCase):
    def test_our_app_carries_its_listing(self):
        self.platform.apps = [_app(listing=LISTING)]
        self._connect()
        record = self._record()
        self.assertEqual((record.pan_rating, record.pan_installs), (4.6, 2300))
        self.assertEqual(record.pan_screenshots, [SHOT])
        self.assertNotIn("<script", record.pan_listing_html)
        page = record.pan_page_html
        for text in ("4.6", "2.3K", "Shared inboxes", SHOT, "2.3 MB"):
            self.assertIn(text, page)
        self.assertEqual(record.pan_card_line, "Free · ★ 4.6 · 2.3K installs")

    def test_odoos_own_app_gets_its_listing_by_name(self):
        self.platform.answers = {}
        listing = dict(LISTING, rating_count=2)
        original = self.platform.__class__.__call__

        def call(fake, path, body, key=None, method="POST", timeout=None):
            status, answer = original(fake, path, body, key, method)
            if path.endswith("/state"):
                answer = dict(answer, listings={"base_setup": listing})
            return status, answer

        self.platform.__class__.__call__ = call
        self.addCleanup(setattr, self.platform.__class__, "__call__", original)
        self._connect()
        base_setup = self.Module.search([("name", "=", "base_setup")])
        self.assertEqual(base_setup.pan_installs, 2300)
        self.assertIn("Not enough ratings", base_setup.pan_page_html)
        self.assertEqual(base_setup.pan_card_line, "2.3K installs")

    def test_a_listing_with_nonsense_is_left_empty(self):
        self.platform.apps = [
            _app(listing={"rating": "x", "installs": -4, "screenshots": "nope"})
        ]
        self._connect()
        record = self._record()
        self.assertEqual((record.pan_rating, record.pan_installs), (0, 0))
        self.assertFalse(record.pan_screenshots)

    def test_the_size_of_code_that_is_here_is_measured(self):
        base_setup = self.Module.search([("name", "=", "base_setup")])
        self.assertIn("Size", base_setup.pan_page_html)

    def test_our_app_shows_price_plan_usage_and_manage(self):
        self.platform.apps = [
            _app(
                price="Paid",
                plan="Pro",
                usage="42 of 1000 mails today",
                manage_url="https://mcp.example.com/admin/apps/mail_pro",
            )
        ]
        self._connect()
        record = self._record()
        page = record.pan_page_html
        for text in ("Pro", "42 of 1000 mails today", "Manage plan"):
            self.assertIn(text, page)
        self.assertEqual(record.pan_card_line, "Paid")

    def test_a_manage_link_that_is_not_https_is_dropped(self):
        self.platform.apps = [_app(manage_url="javascript:alert(1)")]
        self._connect()
        self.assertFalse(self._record().pan_manage_url)
