# SPDX-License-Identifier: LGPL-3.0-or-later
"""One page to approve: Connect or Sign In pressed twice opens the page
already under way, and the way back from it either collects the approval
or says what is still to do. Never a silent landing."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from odoo import Command, fields
from odoo.tests import tagged

from ..controllers.main import PanAppsReturn
from ..models import link as link_module
from ..models import platform
from ..models import res_users as users_module
from .test_pan_apps import KEY, PanAppsCase

START = platform.LINK_PREFIX + "/start"
POLL = platform.LINK_PREFIX + "/poll"
PERSON = "pp_" + "B" * 40


class _Session(dict):
    pass


@tagged("post_install", "-at_install")
class TestOneApproval(PanAppsCase):
    def setUp(self):
        super().setUp()
        self.platform.answers[START] = (
            200,
            {
                "status": "started",
                "user_code": "KHQH-NG34",
                "device_token": "dev",
                "verify_url": "https://apps.test/link",
                "verify_url_complete": "https://apps.test/link?code=KHQH-NG34",
                "expires_at": "2099-01-01T00:00:00+00:00",
                "interval_seconds": 5,
            },
        )
        self.session = _Session()
        self.request = SimpleNamespace(
            session=self.session,
            env=self.env,
            httprequest=SimpleNamespace(referrer=False, host="odoo.test"),
            redirect=lambda url: url,
        )
        for module in (link_module, users_module):
            patcher = patch.object(module, "request", self.request)
            patcher.start()
            self.addCleanup(patcher.stop)
        sleeper = patch.object(link_module.time, "sleep", lambda _s: None)
        sleeper.start()
        self.addCleanup(sleeper.stop)

    def _starts(self, path=START):
        return self.platform.paths().count(path)

    def _return(self):
        with patch("odoo.addons.pan_apps.controllers.main.request", self.request):
            return PanAppsReturn.pantalytics_return.__wrapped__(PanAppsReturn())

    def test_connect_twice_opens_the_same_page(self):
        first = self.Link.action_connect()
        again = self.Link.action_connect()
        self.assertEqual(again["url"], first["url"])
        self.assertEqual(self._starts(), 1)
        # Approving that one page connects this Odoo.
        self.platform.answers[POLL] = (200, {"status": "linked", "key": KEY})
        self.assertTrue(self.Link.current().action_check_approval())
        self.assertEqual(self.Link.current().status, "active")

    def test_an_expired_page_is_started_again(self):
        self.Link.action_connect()
        self.Link.current().pairing_expires = fields.Datetime.now() - timedelta(
            minutes=1
        )
        self.Link.action_connect()
        self.assertEqual(self._starts(), 2)

    def test_the_way_back_waits_out_too_soon_once(self):
        self.Link.action_connect()
        answers = iter(
            [(429, {"status": "too_soon"}), (200, {"status": "linked", "key": KEY})]
        )
        real = self.platform.__call__

        def poll(path, body, **kwargs):
            if path == POLL:
                self.platform.calls.append(("POST", path, body, None))
                return next(answers)
            return real(path, body, **kwargs)

        with patch.object(link_module.platform, "call", poll):
            self._return()
        self.assertEqual(self.Link.current().status, "active")
        self.assertEqual(self.session[link_module.NOTICE_KEY]["title"], "Connected")

    def test_the_way_back_says_connected_not_signed_in(self):
        """The approval also signs its approver in, but Connect was what
        was pressed: the line says Connected, with the workspace's name
        once pan_apps' own answer carries it."""
        self.Link.action_connect()
        self.platform.answers[POLL] = (
            200,
            {"status": "linked", "key": KEY, "person_key": PERSON, "name": "Ann"},
        )
        self._return()
        notice = self.session[link_module.NOTICE_KEY]
        self.assertEqual(notice["title"], "Connected")
        self.assertEqual(notice["message"], "This Odoo is connected to Pantalytics.")
        self.assertEqual(notice["type"], "success")
        self.assertTrue(self.env.user.sudo().pan_apps_person_key)
        # With the workspace named in the signed answer.
        self.Link.current().action_disconnect()
        self.platform.workspace_name = "Acme BV"
        self.Link.action_connect()
        self._return()
        notice = self.session[link_module.NOTICE_KEY]
        self.assertEqual(notice["message"], "This Odoo is connected to Acme BV.")

    def test_the_way_back_says_when_nothing_is_in_yet(self):
        self.Link.action_connect()
        self.platform.answers[POLL] = (200, {"status": "pending"})
        self._return()
        self.assertEqual(self.Link.current().status, "pending")
        notice = self.session[link_module.NOTICE_KEY]
        self.assertEqual(notice["title"], "Not connected yet")
        self.assertEqual(notice["type"], "warning")

    def test_sign_in_twice_opens_the_same_page(self):
        self.Link.accept_key(KEY)
        ann = (
            self.env["res.users"]
            .with_context(no_reset_password=True)
            .create(
                {
                    "name": "Ann Admin",
                    "login": "ann.one@example.com",
                    "group_ids": [Command.set([self.env.ref("base.group_system").id])],
                }
            )
        )
        mine = ann.with_user(ann)
        first = mine.action_pan_apps_sign_in()
        again = mine.action_pan_apps_sign_in()
        self.assertEqual(again["url"], first["url"])
        self.assertEqual(self._starts(platform.PERSON_START_PATH), 1)
        # The way back, asked inside the platform's floor, waits once.
        answers = iter(
            [
                (429, {"status": "too_soon"}),
                (200, {"status": "approved", "person_key": PERSON}),
            ]
        )
        real = self.platform.__call__

        def poll(path, body, **kwargs):
            if path == platform.PERSON_POLL_PATH:
                self.platform.calls.append(("POST", path, body, None))
                return next(answers)
            return real(path, body, **kwargs)

        self.request.env = self.env(user=ann)
        with (
            patch.object(link_module.platform, "call", poll),
            patch.object(users_module.time, "sleep", lambda _s: None),
            patch("odoo.addons.pan_apps.controllers.main.request", self.request),
        ):
            PanAppsReturn.pantalytics_person_return.__wrapped__(PanAppsReturn())
        self.assertEqual(ann.sudo().pan_apps_person_key, PERSON)
