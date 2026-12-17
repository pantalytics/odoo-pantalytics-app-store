# SPDX-License-Identifier: LGPL-3.0-or-later
"""The other apps on the heartbeat (models/link_carried.py): nothing changes
without them, a section is sent, and each app's answer is kept only when
Pantalytics signed it for this database."""

import base64
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import tagged

from ..models import platform
from . import test_pan_apps

SECTION = {"module_version": "19.0.9.0.0", "mailboxes_connected": 2}


@tagged("post_install", "-at_install")
class TestCarried(test_pan_apps.PanAppsCase):
    def setUp(self):
        super().setUp()
        self.sections = {}
        patcher = patch.object(
            type(self.env["pan.apps.carried"]),
            "_pan_apps_sections",
            lambda _self: dict(self.sections),
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.apps = {}

    def _signed(self, payload, private=None):
        private = private or self.platform.private
        signature = private.sign(platform.canonical_json(payload))
        return {
            "entitlement": payload,
            "signature": base64.b64encode(signature).decode(),
        }

    def _mail_pro(self, **over):
        payload = {
            "db_uuid": self.uuid,
            "status": "active",
            "plan": "beta",
            "staging": False,
            "valid_until": "2099-01-01T00:00:00+00:00",
        }
        payload.update(over)
        return payload

    def _heartbeat(self):
        own = self.platform.entitlement(self.uuid)
        if self.apps:
            own["apps"] = self.apps
        self.platform.answers[platform.HEARTBEAT_PATH] = (200, own)
        link = self.Link.current()
        if link:
            link._heartbeat()
        else:
            link = self._connect()
        return link

    def _sent(self):
        return [
            b for _m, p, b, _k in self.platform.calls if p == platform.HEARTBEAT_PATH
        ]

    def test_no_section_sends_the_body_of_before(self):
        self._heartbeat()
        body = self._sent()[-1]
        self.assertEqual(sorted(body), ["db_uuid", "module_version", "odoo_version"])

    def test_a_section_is_sent_as_the_apps_own_body(self):
        self.sections = {"mail_pro": SECTION}
        self._heartbeat()
        self.assertEqual(self._sent()[-1]["apps"], {"mail_pro": SECTION})

    def test_a_section_that_is_not_an_object_or_a_failing_hook_is_left_out(self):
        self.sections = {"mail_pro": "nope", "x" * 65: {}}
        self._heartbeat()
        self.assertNotIn("apps", self._sent()[-1])

        def broken(_self):
            raise RuntimeError("boom")

        hook = patch.object(
            type(self.env["pan.apps.carried"]), "_pan_apps_sections", broken
        )
        with hook, self.assertLogs("odoo.addons.pan_apps.models.link_carried", "ERROR"):
            link = self._heartbeat()
        self.assertNotIn("apps", self._sent()[-1])
        self.assertFalse(link.last_error)

    def test_a_signed_answer_is_kept_and_read(self):
        self.sections = {"mail_pro": SECTION}
        self.apps = {"mail_pro": self._signed(self._mail_pro())}
        self._heartbeat()
        got = self.Link.entitlement("mail_pro")
        self.assertEqual(got["plan"], "beta")
        self.assertEqual(self.Link.app_status("mail_pro"), "active")
        self.assertIsNone(self.Link.entitlement("ai_pro"))
        self.assertEqual(self.Link.app_status("ai_pro"), "")

    def test_an_answer_not_signed_by_pantalytics_is_not_kept(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        self.sections = {"mail_pro": SECTION}
        self.apps = {
            "mail_pro": self._signed(self._mail_pro(), Ed25519PrivateKey.generate())
        }
        self._heartbeat()
        self.assertIsNone(self.Link.entitlement("mail_pro"))
        row = self.env["pan.apps.entitlement"].search([("code", "=", "mail_pro")])
        self.assertIn("not signed", row.last_error)

    def test_an_answer_for_another_database_or_app_is_not_kept(self):
        self.sections = {"mail_pro": SECTION}
        self.apps = {"mail_pro": self._signed(self._mail_pro(db_uuid="other"))}
        self._heartbeat()
        self.assertIsNone(self.Link.entitlement("mail_pro"))
        self.apps = {"mail_pro": self._signed(self._mail_pro(app="pan_apps"))}
        self._heartbeat()
        self.assertIsNone(self.Link.entitlement("mail_pro"))

    def test_a_refusal_is_stored_and_drops_the_entitlement(self):
        self.sections = {"mail_pro": SECTION}
        self.apps = {"mail_pro": self._signed(self._mail_pro())}
        self._heartbeat()
        self.apps = {"mail_pro": {"status": "too_soon"}}
        self._heartbeat()
        self.assertEqual(self.Link.app_status("mail_pro"), "too_soon")
        self.assertTrue(self.Link.entitlement("mail_pro"))
        self.apps = {"mail_pro": {"status": "owned_elsewhere"}}
        self._heartbeat()
        self.assertEqual(self.Link.app_status("mail_pro"), "owned_elsewhere")
        self.assertIsNone(self.Link.entitlement("mail_pro"))

    def test_a_restored_database_reads_no_entitlement_and_no_workspace(self):
        """A restore that got a new database.uuid and was not neutralized:
        the answers it carries are the other database's."""
        self.sections = {"mail_pro": SECTION}
        self.apps = {"mail_pro": self._signed(self._mail_pro(workspace_name="Acme"))}
        self._heartbeat()
        self.assertTrue(self.Link.entitlement("mail_pro"))
        self.assertEqual(self.Link.workspace_name(), "Acme")
        self.params.set_param("database.uuid", "restored-elsewhere")
        self.assertFalse(self.Link.is_copy())
        self.assertIsNone(self.Link.entitlement("mail_pro"))
        self.assertEqual(self.Link.workspace_name(), "")

    def test_an_expired_entitlement_is_not_read(self):
        self.sections = {"mail_pro": SECTION}
        past = fields.Datetime.now() - timedelta(days=1)
        self.apps = {
            "mail_pro": self._signed(self._mail_pro(valid_until=past.isoformat()))
        }
        self._heartbeat()
        self.assertIsNone(self.Link.entitlement("mail_pro"))

    def test_a_copy_reads_staging_and_disconnect_forgets(self):
        self.sections = {"mail_pro": SECTION}
        self.apps = {"mail_pro": self._signed(self._mail_pro())}
        link = self._heartbeat()
        self.assertFalse(self.Link.entitlement("mail_pro")["staging"])
        self.params.set_param("database.is_neutralized", True)
        self.assertTrue(self.Link.entitlement("mail_pro")["staging"])
        link.action_disconnect()
        self.assertIsNone(self.Link.entitlement("mail_pro"))
        self.assertEqual(self.Link.app_status("mail_pro"), "")
