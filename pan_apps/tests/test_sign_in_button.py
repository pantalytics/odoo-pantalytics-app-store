# SPDX-License-Identifier: LGPL-3.0-or-later
"""Sign In on the refusal itself: installing or updating on an Odoo whose
connection ended offers the button, which pairs at once and goes on with the
install once approved. The cron keeps a sentence: it has nobody to ask."""

from odoo.exceptions import AccessError, RedirectWarning
from odoo.tests import new_test_user, tagged

from ..models import platform
from ..models.link_sign_in import INSTALL_AFTER_CONNECT_PARAM, INSTALL_KEY
from .test_pan_apps import KEY, PanAppsCase


@tagged("post_install", "-at_install")
class TestSignInButton(PanAppsCase):
    def setUp(self):
        super().setUp()
        self._connect()
        self.link = self.Link.current()
        self.link.status = "revoked"
        self.action = self.env.ref("pan_apps.action_pan_apps_sign_in")

    def _refusal(self, button):
        with self.assertRaises(RedirectWarning) as caught:
            button()
        message, action, label, context = caught.exception.args
        self.assertEqual(message, "Connect this Odoo to Pantalytics first.")
        self.assertEqual((action, label), (self.action.id, "Connect"))
        return context

    def test_activate_signs_in_and_then_installs(self):
        context = self._refusal(self._record().button_immediate_install)
        self.assertEqual(context, {INSTALL_KEY: "style_pro"})
        action = self.action.with_context(**context).run()
        self.assertEqual(action["type"], "ir.actions.act_url")
        self.assertEqual(self.Link.current().status, "pending")
        self.assertEqual(
            self.params.get_param(INSTALL_AFTER_CONNECT_PARAM), "style_pro"
        )
        self.platform.answers[platform.LINK_PREFIX + "/poll"] = (
            200,
            {"status": "linked", "key": KEY},
        )
        self.Link.current().action_check_approval()
        self.assertEqual(self.Link.current().status, "active")
        self.assertIn(platform.INSTALL_PATH, self.platform.paths())
        self.assertFalse(self.params.get_param(INSTALL_AFTER_CONNECT_PARAM))

    def test_update_signs_in_and_installs_nothing(self):
        self.assertFalse(self._refusal(self._record().action_pan_update))
        self.action.run()
        self.assertFalse(self.params.get_param(INSTALL_AFTER_CONNECT_PARAM))

    def test_the_cron_keeps_a_sentence(self):
        record = self._record()
        record._pan_queue("install")
        self.Module._pan_run_queued(record.name, "install")
        self.assertEqual(
            record.pan_store_error,
            "Connect this Odoo to Pantalytics first: Settings, Pantalytics Apps.",
        )

    def test_only_an_administrator_signs_in(self):
        user = new_test_user(self.env, login="pan.sign", groups="base.group_user")
        with self.assertRaises(AccessError):
            self.Link.with_user(user).action_sign_in()
