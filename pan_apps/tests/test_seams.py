# SPDX-License-Identifier: LGPL-3.0-or-later
"""Where this Odoo meets the platform and the answer is not the one the
screen expected: a gateway page between deploys, a web page at the
platform's address, a key revoked during the day, a second pairing on a
connected Odoo, two tabs reading Ideas at once. Each case keeps what this
Odoo had, or says plainly what changed."""

import json
from types import SimpleNamespace
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from ..controllers.main import PanAppsReturn
from ..models import link as link_module
from ..models import platform
from .test_ideas import IdeasPlatform, _idea
from .test_pan_apps import KEY, PanAppsCase

START = platform.LINK_PREFIX + "/start"
POLL = platform.LINK_PREFIX + "/poll"

HTML_200 = (200, {})  # what platform.call makes of a 200 that is no JSON


@tagged("post_install", "-at_install")
class TestPairingSurvivesTheWayBack(PanAppsCase):
    """The return from the approval page while the platform is between
    deploys: the approval stays to be collected."""

    def setUp(self):
        super().setUp()
        self.session = {}
        self.request = SimpleNamespace(
            session=self.session,
            env=self.env,
            httprequest=SimpleNamespace(referrer=False, host="odoo.test"),
            redirect=lambda url: url,
        )
        patcher = patch.object(link_module, "request", self.request)
        patcher.start()
        self.addCleanup(patcher.stop)
        sleeper = patch.object(link_module.time, "sleep", lambda _s: None)
        sleeper.start()
        self.addCleanup(sleeper.stop)

    def _return(self):
        with patch("odoo.addons.pan_apps.controllers.main.request", self.request):
            return PanAppsReturn.pantalytics_return.__wrapped__(PanAppsReturn())

    def _pending(self):
        self.Link.action_connect()
        link = self.Link.current()
        self.assertEqual(link.status, "pending")
        return link

    def test_a_gateway_page_keeps_the_pairing(self):
        link = self._pending()
        self.platform.answers[POLL] = (502, {})
        self.assertFalse(link.action_check_approval())
        self.assertEqual(link.status, "pending")
        self.assertTrue(link.sudo().device_token)

    def test_no_answer_on_the_way_back_lands_on_odoo_with_the_sentence(self):
        self._pending()
        self.session[link_module.CONNECT_BACK_KEY] = "/odoo/settings"

        def down(path, body, **kwargs):
            if path == POLL:
                raise platform.PlatformError("Pantalytics did not answer.")
            return self.platform(path, body, **kwargs)

        with patch("odoo.addons.pan_apps.models.platform.call", down):
            landed = self._return()
        self.assertEqual(landed, "/odoo/settings")
        self.assertEqual(self.Link.current().status, "pending")
        notice = self.session[link_module.NOTICE_KEY]
        self.assertEqual(notice["type"], "warning")
        self.assertIn("did not answer", notice["message"])

    def test_a_collected_approval_says_so(self):
        link = self._pending()
        self.platform.answers[POLL] = (409, {"status": "collected"})
        self.assertFalse(link.action_check_approval())
        self.assertEqual(link.status, "not_connected")
        self.assertEqual(self.session[link_module.NOTICE_KEY]["type"], "warning")

    def test_an_expired_approval_still_ends_the_pairing(self):
        link = self._pending()
        self.platform.answers[POLL] = (410, {"status": "expired"})
        link.action_check_approval()
        self.assertEqual(link.status, "not_connected")

    def test_connect_on_a_connected_odoo_starts_nothing(self):
        link = self._connect()
        self.platform.calls.clear()
        action = self.Link.action_connect()
        self.assertEqual(action["tag"], "reload")
        self.assertEqual(link.status, "active")
        self.assertNotIn(START, self.platform.paths())


@tagged("post_install", "-at_install")
class TestAnswersThatAreNotTheStore(PanAppsCase):
    def test_a_new_key_drops_the_old_databases_answer(self):
        """A restore connects again; the heartbeat after it does not come
        back. The new key still counts as connected."""
        link = self.Link.sudo().create(
            {
                "status": "invalid",
                "entitlement_json": json.dumps({"db_uuid": "another-database"}),
                "staging": True,
            }
        )
        Rows = self.env["pan.apps.entitlement"].sudo()
        old = Rows.create(
            {
                "code": "mail_pro",
                "entitlement_json": json.dumps({"db_uuid": "another-database"}),
            }
        )
        self.platform.answers[platform.HEARTBEAT_PATH] = (503, {})
        self.Link.accept_key(KEY)
        self.assertTrue(link.is_connected())
        self.assertFalse(link.staging)
        self.assertFalse(old.entitlement_json)

    def test_a_web_page_at_the_platform_address_changes_nothing(self):
        link = self._connect()
        ours = self.Module.search([("pan_store_key", "!=", False)])
        self.assertTrue(ours)
        self.platform.answers[platform.STATE_PATH] = HTML_200
        with self.assertRaises(UserError):
            self.Module._pan_sync()
        self.Module._pan_sync_guarded()
        self.assertEqual(self.Module.search([("pan_store_key", "!=", False)]), ours)
        self.assertTrue(link.last_error)

    def test_a_web_page_for_the_catalog_changes_nothing(self):
        self.platform.answers[platform.CATALOG_PATH] = HTML_200
        with self.assertRaises(UserError):
            self.Module._pan_read_catalog()

    def test_a_revoked_key_reaches_settings_at_once(self):
        """The search's savepoint undid the write; Settings must still say
        Not Connected, not after the daily check."""
        link = self._connect()
        self.platform.answers[platform.SEARCH_PATH] = (403, {"status": "revoked"})
        answer = self.Link.search_store("crm")
        self.assertTrue(answer.get("connect"))
        self.assertEqual(link.status, "revoked")

    def test_a_revoked_key_on_refresh_says_not_connected(self):
        link = self._connect()
        self.platform.answers[platform.STATE_PATH] = (403, {"status": "revoked"})
        action = self.Module.action_pan_retry_sync()
        self.assertEqual(action["tag"], "display_notification")
        self.assertEqual(link.status, "revoked")

    def test_the_sync_keeps_a_revoked_key(self):
        link = self._connect()
        self.platform.answers[platform.STATE_PATH] = (401, {"status": "revoked"})
        self.Module._pan_sync_guarded()
        self.assertEqual(link.status, "revoked")

    def test_one_persons_unknown_sign_in_keeps_the_odoo_connected(self):
        """401 `unknown` from person/poll is about one sign-in."""
        link = self._connect()
        self.platform.answers[platform.PERSON_POLL_PATH] = (401, {"status": "unknown"})
        with self.assertRaises(UserError) as caught:
            link.store_call(platform.PERSON_POLL_PATH, {"device_token": "x"})
        self.assertEqual(caught.exception.status, "unknown")
        self.assertEqual(link.status, "active")

    def test_activate_keeps_the_search(self):
        record = self.Module.search([("pan_store_key", "!=", False)], limit=1)
        action = record._pan_installing()
        self.assertEqual(action["params"]["next"]["tag"], "soft_reload")


@tagged("post_install", "-at_install")
class TestIdeasAnswers(PanAppsCase):
    def setUp(self):
        super().setUp()
        self.platform = IdeasPlatform(self)
        patcher = patch("odoo.addons.pan_apps.models.platform.call", self.platform)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.Idea = self.env["pan.apps.idea"]
        self._connect()

    def test_a_web_page_keeps_the_ideas(self):
        self.Idea._pan_sync()
        rows = self.Idea.search([])
        self.assertTrue(rows)
        self.platform.answers[platform.IDEAS_LIST_PATH] = HTML_200
        self.assertTrue(self.Idea._pan_sync_quietly())
        self.assertEqual(self.Idea.search([]), rows)

    def test_an_idea_written_meanwhile_is_no_error(self):
        """Another tab inserted the same idea between our look and our
        insert: its row stands and the list reads on."""
        self.platform.ideas.append(_idea(2, "Split a delivery"))
        Idea = type(self.Idea)
        original = Idea.search
        state = {"raced": False}

        def search(records, domain, *args, **kwargs):
            if domain == [("idea_id", "=", 2)] and not state["raced"]:
                state["raced"] = True
                records.env.cr.execute(
                    "INSERT INTO pan_apps_idea (idea_id, title, state, votes)"
                    " VALUES (2, 'Split a delivery', 'voting', 0)"
                )
                return records.browse()
            return original(records, domain, *args, **kwargs)

        with (
            patch.object(Idea, "search", search),
            self.assertLogs("odoo.sql_db", "ERROR"),
        ):
            self.Idea._pan_sync()
        self.assertEqual(self.Idea.search_count([("idea_id", "=", 2)]), 1)


@tagged("post_install", "-at_install")
class TestSettingsWhenNotConnected(PanAppsCase):
    def test_github_waits_for_the_connection(self):
        settings = self.env["res.config.settings"].create({})
        self.assertFalse(settings.pan_apps_github_shown)
