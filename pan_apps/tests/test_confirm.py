# SPDX-License-Identifier: LGPL-3.0-or-later
"""The value the approval page's button brings back (`confirm`): kept when
its hash is the one the start was answered with, shown on the next poll."""

import hashlib

from odoo.exceptions import AccessError
from odoo.service.model import get_public_method
from odoo.tests import HttpCase, tagged

from ..controllers.main import RETURN_PATH
from ..models import platform
from .test_pan_apps import KEY, PanAppsCase

START = platform.LINK_PREFIX + "/start"
POLL = platform.LINK_PREFIX + "/poll"
VALUE = "value-of-the-test"


@tagged("post_install", "-at_install")
class TestConfirm(PanAppsCase, HttpCase):
    def _start(self, **extra):
        self.platform.answers[START] = (
            200,
            {
                "status": "started",
                "user_code": "KHQH-NG34",
                "device_token": "dev",
                "verify_url": "https://apps.test/link",
                "expires_at": "2099-01-01T00:00:00+00:00",
                **extra,
            },
        )
        self.platform.answers[POLL] = (200, {"status": "pending"})
        self.Link.action_connect()
        return self.Link.current()

    def _with_confirm(self):
        return self._start(confirm_sha256=hashlib.sha256(VALUE.encode()).hexdigest())

    def _polled(self):
        self.Link.current().action_check_approval()
        return next(
            body for _m, path, body, _k in reversed(self.platform.calls) if path == POLL
        )

    def test_connect_asks_for_it(self):
        self._with_confirm()
        sent = next(body for _m, path, body, _k in self.platform.calls if path == START)
        self.assertIs(sent["confirm"], True)

    def test_the_poll_shows_what_came_back(self):
        self._with_confirm()
        self.assertEqual(self._polled(), {"device_token": "dev"})
        self.Link.take_confirm(VALUE)
        self.assertEqual(self._polled(), {"device_token": "dev", "confirm": VALUE})

    def test_another_value_is_not_kept(self):
        link = self._with_confirm()
        for value in ("other", "", None, 7):
            self.Link.take_confirm(value)
            self.assertFalse(link.confirm)

    def test_it_goes_with_the_pairing(self):
        link = self._with_confirm()
        self.Link.take_confirm(VALUE)
        self.platform.answers[POLL] = (200, {"status": "linked", "key": KEY})
        self.assertTrue(link.action_check_approval())
        self.assertEqual(link.status, "active")
        self.assertFalse(link.confirm or link.confirm_hash)
        self.Link.take_confirm(VALUE)
        self.assertFalse(link.confirm)

    def test_a_platform_without_it(self):
        link = self._start()
        self.Link.take_confirm(VALUE)
        self.assertFalse(link.confirm)
        self.assertEqual(self._polled(), {"device_token": "dev"})

    def test_it_is_not_a_method_for_rpc(self):
        with self.assertRaises(AccessError):
            get_public_method(self.Link, "take_confirm")

    def test_the_way_back_keeps_it_and_asks_to_sign_in(self):
        link = self._with_confirm()
        self.authenticate(None, None)
        answer = self.url_open(f"{RETURN_PATH}?confirm=other", allow_redirects=False)
        self.assertIn("/web/login", answer.headers["Location"])
        link.invalidate_recordset()
        self.assertFalse(link.confirm)
        answer = self.url_open(f"{RETURN_PATH}?confirm={VALUE}", allow_redirects=False)
        self.assertIn("/web/login", answer.headers["Location"])
        self.assertIn("pantalytics/return", answer.headers["Location"])
        self.assertNotIn(VALUE, answer.headers["Location"])
        link.invalidate_recordset()
        self.assertEqual(link.confirm, VALUE)
        self.assertEqual(link.status, "pending")
