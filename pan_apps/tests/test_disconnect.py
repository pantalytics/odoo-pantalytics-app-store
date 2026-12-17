# SPDX-License-Identifier: LGPL-3.0-or-later
"""Disconnect ends the pairing at Pantalytics too, and the Pantalytics row
names the workspace from pan_apps' own signed answer."""

from types import SimpleNamespace
from unittest.mock import patch

from odoo.tests import tagged
from odoo.tools import file_open

from ..models import link as link_module
from ..models import platform
from ..models.link import NOT_ENDED
from .test_pan_apps import KEY, PanAppsCase

END = platform.LINK_END_PATH


@tagged("post_install", "-at_install")
class TestDisconnect(PanAppsCase):
    def _settings(self):
        return self.env["res.config.settings"].create({})

    def _end_calls(self):
        return [call for call in self.platform.calls if call[1] == END]

    def _disconnect(self):
        return self._settings().action_pan_apps_disconnect()

    def test_disconnect_ends_the_pairing_at_pantalytics(self):
        self._connect()
        self.platform.answers[END] = (200, {"status": "ended"})
        action = self._disconnect()
        self.assertEqual(action, {"type": "ir.actions.client", "tag": "reload"})
        ((method, _path, body, key),) = self._end_calls()
        self.assertEqual((method, key), ("POST", KEY))
        self.assertEqual(body, {"db_uuid": self.uuid})
        link = self.Link.current()
        self.assertEqual(link.status, "not_connected")
        self.assertFalse(link.sudo().key)
        self.assertFalse(link.last_error)

    def test_pantalytics_not_reached_still_disconnects_and_says_so(self):
        session = {}
        fake = SimpleNamespace(session=session)
        with patch.object(link_module, "request", fake):
            for answer in (
                platform.PlatformTimeout(platform.NO_ANSWER),
                platform.PlatformError(platform.NO_ANSWER),
                (502, {}),
                (429, {"status": "too_soon"}),
            ):
                with self.subTest(answer=answer):
                    session.clear()
                    self._connect()
                    self.platform.answers[END] = answer
                    action = self._disconnect()
                    link = self.Link.current()
                    self.assertEqual(link.status, "not_connected")
                    self.assertFalse(link.sudo().key)
                    # Said on the screen the reload brings: a notification
                    # shown before a full reload is gone with it.
                    self.assertEqual(action["tag"], "reload")
                    notice = session[link_module.NOTICE_KEY]
                    self.assertEqual(notice["message"], NOT_ENDED)
                    self.assertEqual(notice["type"], "warning")
                    self.assertNotIn("\u2014", NOT_ENDED)

    def test_a_key_already_dead_there_says_nothing_more(self):
        for answer in (
            (403, {"status": "revoked"}),
            (401, {}),
            (403, {"status": "wrong_database"}),
        ):
            with self.subTest(answer=answer):
                self._connect()
                self.platform.answers[END] = answer
                self.assertEqual(self._disconnect()["tag"], "reload")
                self.assertEqual(self.Link.current().status, "not_connected")

    def test_a_copy_with_productions_key_leaves_production_connected(self):
        """Neutralized, and the platform never called it staging: the key
        is production's, and ending it would disconnect production."""
        self._connect()
        self.params.set_bool("database.is_neutralized", True)
        self.assertEqual(self._disconnect()["tag"], "reload")
        self.assertFalse(self._end_calls())
        self.assertEqual(self.Link.current().status, "not_connected")

    def test_a_staging_copy_ends_its_own_pairing(self):
        self.platform.staging = True
        self._connect()
        self.params.set_bool("database.is_neutralized", True)
        self.platform.answers[END] = (200, {"status": "ended"})
        self._disconnect()
        self.assertEqual(len(self._end_calls()), 1)

    def test_not_connected_asks_nothing(self):
        self.Link.sudo().create({})
        self.Link.current().action_disconnect()
        self.assertFalse(self._end_calls())


@tagged("post_install", "-at_install")
class TestWorkspaceName(PanAppsCase):
    def test_the_row_names_the_workspace_pan_apps_answer_names(self):
        self.platform.workspace_name = "Acme BV"
        self._connect()
        settings = self.env["res.config.settings"].create({})
        self.assertEqual(settings.pan_apps_workspace, "Acme BV")

    def test_no_workspace_in_the_answer_reads_connected(self):
        for name in (None, "", "   "):
            with self.subTest(name=name):
                self.platform.workspace_name = name
                self._connect()
                settings = self.env["res.config.settings"].create({})
                self.assertEqual(settings.pan_apps_workspace, "Connected")


@tagged("post_install", "-at_install")
class TestInstallHint(PanAppsCase):
    def test_the_install_hint_shows_above_results_only(self):
        """ "To install, open this Odoo in your Pantalytics account." above
        an empty page or "No apps match your search." is about nothing."""
        with file_open("pan_apps/static/src/store_search/store_search.js") as js:
            script = js.read()
        getter = script[script.index("get showPanelHint()") :]
        getter = getter[: getter.index("}")]
        self.assertIn("this.state.results.length > 0", getter)
        with file_open("pan_apps/static/src/store_search/store_search.xml") as xml:
            self.assertIn('t-if="this.showPanelHint"', xml.read())
