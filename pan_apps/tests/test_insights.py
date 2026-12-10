# SPDX-License-Identifier: AGPL-3.0-or-later
"""Share usage counts with Pantalytics, in a real Odoo: off by default,
nothing goes out while off, the daily send carries exactly the documented
keys and no names, turning it off sends the delete, and a copy sends
nothing.
"""

from datetime import timedelta
from unittest.mock import patch

from odoo import fields, release
from odoo.tests import TransactionCase, tagged

from ..models import insights, platform
from .test_pan_apps import KEY, FakePlatform

PAYLOAD_KEYS = {
    "schema",
    "db_uuid",
    "odoo_version",
    "edition",
    "country_code",
    "internal_users_bucket",
    "modules",
    "model_counts",
}


@tagged("post_install", "-at_install")
class TestShareInsights(TransactionCase):
    def setUp(self):
        super().setUp()
        self.platform = FakePlatform(self)
        for target, value in (
            ("odoo.addons.pan_apps.models.platform.call", self.platform),
            (
                "odoo.addons.pan_apps.models.platform.public_key",
                lambda: self.platform.public,
            ),
        ):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.Insights = self.env["pan.apps.insights"]
        self.params = self.env["ir.config_parameter"].sudo()
        self.env["pan.apps.link"].accept_key(KEY)
        self.platform.calls.clear()
        self.uuid = self.params.get_param("database.uuid")

    def _settings(self, **values):
        return self.env["res.config.settings"].create(values)

    def _insight_calls(self):
        return [c for c in self.platform.calls if c[1] == platform.INSIGHTS_PATH]

    def test_the_setting_is_off_by_default(self):
        self.assertFalse(self.Insights.enabled())
        self.assertFalse(self._settings().pan_apps_share_insights)

    def test_off_no_request_is_made(self):
        with patch("odoo.addons.pan_apps.models.platform.requests.request") as wire:
            self.assertFalse(self.Insights._cron_share())
            self._settings(pan_apps_share_insights=False).execute()
        wire.assert_not_called()
        self.assertEqual(self._insight_calls(), [])

    def test_on_the_cron_sends_exactly_the_documented_payload(self):
        self._settings(pan_apps_share_insights=True).execute()
        self.assertEqual(self._insight_calls(), [])  # the cron sends, not the save
        self.env["res.partner"].create({"name": "Secret Customer BV"})
        self.assertTrue(self.Insights._cron_share())
        [(method, _path, body, key)] = self._insight_calls()
        self.assertEqual((method, key), ("POST", KEY))
        self.assertEqual(set(body), PAYLOAD_KEYS)
        self.assertEqual(body["schema"], 1)
        self.assertEqual(body["db_uuid"], self.uuid)
        self.assertEqual(body["odoo_version"], release.major_version)
        self.assertIn(body["edition"], ("community", "enterprise"))
        company = self.env["res.company"].search([], order="id", limit=1)
        self.assertEqual(body["country_code"], company.country_id.code or None)
        users = self.env["res.users"].search_count([("share", "=", False)])
        self.assertEqual(body["internal_users_bucket"], insights.bucket(users))
        names = {m["name"] for m in body["modules"]}
        self.assertTrue({"base", "pan_apps"} <= names)
        for module in body["modules"]:
            self.assertEqual(set(module), {"name", "version"})
        self.assertTrue(set(body["model_counts"]) <= set(insights.MODELS))
        self.assertIn("res.partner", body["model_counts"])
        self.assertNotIn("crm.lead", body["model_counts"])  # not installed here
        self.assertTrue(set(body["model_counts"].values()) <= set(insights.BUCKETS))
        text = repr(body)
        for secret in ("Secret Customer", company.name, self.env.user.login):
            self.assertNotIn(secret, text)

    def test_the_cron_sends_once_a_day(self):
        self._settings(pan_apps_share_insights=True).execute()
        self.assertTrue(self.Insights._cron_share())
        self.assertFalse(self.Insights._cron_share())
        self.assertEqual(len(self._insight_calls()), 1)
        yesterday = fields.Datetime.now() - timedelta(hours=21)
        self.params.set_param(insights.SENT_PARAM, fields.Datetime.to_string(yesterday))
        self.assertTrue(self.Insights._cron_share())
        self.assertEqual(len(self._insight_calls()), 2)

    def test_switching_off_sends_the_delete_right_away(self):
        self._settings(pan_apps_share_insights=True).execute()
        self.Insights._cron_share()
        self._settings(pan_apps_share_insights=False).execute()
        method, _path, body, key = self._insight_calls()[-1]
        self.assertEqual((method, body, key), ("DELETE", {"db_uuid": self.uuid}, KEY))
        self.assertFalse(self.Insights.enabled())
        self.assertFalse(self.params.get_param(insights.PENDING_DELETE_PARAM))

    def test_a_delete_that_did_not_get_through_is_asked_again_by_the_cron(self):
        self._settings(pan_apps_share_insights=True).execute()
        self.platform.answers[platform.INSIGHTS_PATH] = (502, {})
        self._settings(pan_apps_share_insights=False).execute()
        self.assertFalse(self.Insights.enabled())
        self.assertEqual(self.params.get_param(insights.PENDING_DELETE_PARAM), "1")
        del self.platform.answers[platform.INSIGHTS_PATH]
        self.Insights._cron_share()
        self.assertEqual(self._insight_calls()[-1][0], "DELETE")
        self.assertFalse(self.params.get_param(insights.PENDING_DELETE_PARAM))

    def test_a_neutralized_database_sends_nothing(self):
        self._settings(pan_apps_share_insights=True).execute()
        self.params.set_param("database.is_neutralized", True)
        self.assertFalse(self.Insights._cron_share())
        self._settings(pan_apps_share_insights=False).execute()
        self.assertEqual(self._insight_calls(), [])

    def test_only_published_modules_are_named(self):
        """A module written for one company can carry its name: it stays
        home. Odoo's own, the OCA's and ours go out."""
        Module = self.env["ir.module.module"]
        for name, author in (
            ("acme_invoicing", "Acme Trading BV"),
            ("juffermans_custom", "Pantalytics"),
            ("x_oca_helper", "Tecnativa, Odoo Community Association (OCA)"),
            ("x_enterprise_like", "Odoo S.A."),
            ("pan_test_store_app", "Pantalytics"),
        ):
            Module.create({"name": name, "author": author, "state": "installed"})
        names = {m["name"] for m in self.Insights.payload()["modules"]}
        self.assertNotIn("acme_invoicing", names)
        self.assertNotIn("juffermans_custom", names)
        self.assertTrue(
            {"base", "web", "pan_apps", "x_oca_helper", "x_enterprise_like"} <= names
        )
        self.assertIn("pan_test_store_app", names)
        self.assertNotIn("Acme", repr(self.Insights.payload()))

    def test_disconnecting_sends_the_delete_before_the_key_goes(self):
        self._settings(pan_apps_share_insights=True).execute()
        self.Insights._cron_share()
        self.env["pan.apps.link"].current().action_disconnect()
        method, _path, body, key = self._insight_calls()[-1]
        self.assertEqual((method, body, key), ("DELETE", {"db_uuid": self.uuid}, KEY))
        self.assertFalse(self.Insights.enabled())
        self.assertFalse(self.params.get_param(insights.PENDING_DELETE_PARAM))

    def test_a_disconnect_whose_delete_failed_asks_again_once_reconnected(self):
        self._settings(pan_apps_share_insights=True).execute()
        self.Insights._cron_share()
        self.platform.answers[platform.INSIGHTS_PATH] = (502, {})
        self.env["pan.apps.link"].current().action_disconnect()
        self.assertEqual(self.params.get_param(insights.PENDING_DELETE_PARAM), "1")
        del self.platform.answers[platform.INSIGHTS_PATH]
        self.Insights._cron_share()  # not connected: still pending
        self.assertEqual(self.params.get_param(insights.PENDING_DELETE_PARAM), "1")
        self.env["pan.apps.link"].accept_key(KEY)
        self.Insights._cron_share()
        self.assertEqual(self._insight_calls()[-1][0], "DELETE")
        self.assertFalse(self.params.get_param(insights.PENDING_DELETE_PARAM))

    def test_disconnecting_without_ever_sharing_asks_nothing(self):
        self.env["pan.apps.link"].current().action_disconnect()
        self.assertEqual(self._insight_calls(), [])

    def test_uninstalling_sends_the_delete(self):
        from odoo.addons.pan_apps import uninstall_hook

        self._settings(pan_apps_share_insights=True).execute()
        self.Insights._cron_share()
        uninstall_hook(self.env)
        self.assertEqual(self._insight_calls()[-1][0], "DELETE")
        self.assertFalse(self.Insights.enabled())
