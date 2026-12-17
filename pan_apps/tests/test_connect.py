# SPDX-License-Identifier: LGPL-3.0-or-later
"""Connect to Pantalytics: what the start says, and where the way back lands.

A copy says `staging: true` on the start, so the approval page asks which
production it is a copy of; a production never sends the key at all. The
screen Connect was pressed on is kept in the session and the return route
pops it once, so an app that starts the pairing (Mail Pro's Inbox) gets its
person back where they were.
"""

from types import SimpleNamespace
from unittest.mock import patch

from odoo import http
from odoo.tests import HttpCase, tagged

from ..controllers.main import PanAppsReturn
from ..models import link as link_module
from ..models import platform
from .test_pan_apps import PanAppsCase

START = platform.LINK_PREFIX + "/start"


class _Session(dict):
    pass


def _started():
    return 200, {
        "status": "started",
        "user_code": "ABCD-EFGH",
        "device_token": "dev",
        "verify_url": "https://apps.test/link",
        "verify_url_complete": "https://apps.test/link?code=ABCD-EFGH",
    }


@tagged("post_install", "-at_install")
class TestConnect(PanAppsCase):
    def setUp(self):
        super().setUp()
        self.platform.answers[START] = _started()
        self.session = _Session()
        self.request = SimpleNamespace(
            session=self.session,
            httprequest=SimpleNamespace(
                referrer="http://odoo.test/odoo/action-mail_pro_inbox?x=1",
                host="odoo.test",
            ),
        )
        patcher = patch.object(link_module, "request", self.request)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _start_body(self):
        return next(body for _m, path, body, _k in self.platform.calls if path == START)

    def test_a_production_sends_no_staging_at_all(self):
        self.params.set_param("database.is_neutralized", False)
        with patch.dict("os.environ", {"ODOO_STAGE": "production"}):
            action = self.Link.action_connect()
        self.assertEqual(action["url"], "https://apps.test/link?code=ABCD-EFGH")
        self.assertNotIn("staging", self._start_body())

    def test_a_neutralized_copy_says_staging(self):
        self.params.set_param("database.is_neutralized", True)
        self.Link.action_connect()
        self.assertIs(self._start_body()["staging"], True)

    def test_an_odoo_sh_staging_branch_says_staging(self):
        self.params.set_param("database.is_neutralized", False)
        with patch.dict("os.environ", {"ODOO_STAGE": "staging"}):
            self.Link.action_connect()
        self.assertIs(self._start_body()["staging"], True)

    def test_the_screen_connect_was_pressed_on_is_kept(self):
        self.Link.action_connect()
        self.assertEqual(
            self.session[link_module.CONNECT_BACK_KEY],
            "/odoo/action-mail_pro_inbox?x=1",
        )

    def test_a_caller_names_the_way_back_itself(self):
        self.Link.with_context(pan_apps_back="/odoo/mail").action_connect()
        self.assertEqual(self.session[link_module.CONNECT_BACK_KEY], "/odoo/mail")

    def test_another_host_s_referer_is_not_kept(self):
        self.request.httprequest.referrer = "https://evil.test/odoo"
        self.Link.action_connect()
        self.assertFalse(self.session[link_module.CONNECT_BACK_KEY])

    def test_the_way_back_is_a_path_on_this_odoo_or_apps(self):
        safe = link_module.safe_back
        self.assertEqual(safe("/odoo/mail"), "/odoo/mail")
        for bad in (
            None,
            False,
            "",
            "https://evil.test",
            "//evil.test",
            "/\\evil.test",
        ):
            self.assertEqual(safe(bad), "/odoo/apps", bad)

    def test_the_return_route_lands_there_once(self):
        self.Link.with_context(pan_apps_back="/odoo/mail").action_connect()
        redirects = []
        fake = SimpleNamespace(
            session=self.session,
            env=self.env,
            redirect=lambda url: redirects.append(url) or url,
        )
        with patch("odoo.addons.pan_apps.controllers.main.request", fake):
            PanAppsReturn.pantalytics_return.__wrapped__(PanAppsReturn())
            PanAppsReturn.pantalytics_return.__wrapped__(PanAppsReturn())
        self.assertEqual(redirects, ["/odoo/mail", "/odoo/apps"])

    def test_find_more_apps_connects_at_once_and_comes_back(self):
        """Connect on Find More Apps opens the approval page, as Activate on
        a paid app does, never the Preferences dialog, and the way back
        lands on Find More Apps again."""
        from pathlib import Path

        from odoo.modules.module import get_module_path

        static = Path(get_module_path("pan_apps")) / "static/src/store_search"
        script = (static / "store_search.js").read_text()
        self.assertIn('"pan.apps.link", "action_sign_in"', script)
        self.assertNotIn("action_pan_apps_preferences", script)
        self.assertIn(
            't-on-click="connect">Connect<', (static / "store_search.xml").read_text()
        )
        path = self.env.ref("pan_apps.action_pan_apps_store_search").path
        self.assertIn(f'STORE_SEARCH_PATH = "/odoo/{path}"', script)
        action = self.Link.with_context(pan_apps_back=f"/odoo/{path}").action_sign_in()
        self.assertEqual(action["type"], "ir.actions.act_url")
        self.assertEqual(self.session[link_module.CONNECT_BACK_KEY], f"/odoo/{path}")

    # --- the line the approval leaves for the screen it lands on ---

    def _activate_then_approve(self):
        from .test_pan_apps import KEY, _app

        self.platform.apps = [_app(paid=True)]
        self.env["ir.module.module"]._cron_sync()
        record = self.env["ir.module.module"].search(
            [("name", "=", "pan_style_pro_test")]
        )
        record.button_immediate_install()
        self.Link.accept_key(KEY)

    def test_an_install_started_by_the_approval_says_so_once(self):
        self._activate_then_approve()
        notice = self.session[link_module.NOTICE_KEY]
        self.assertEqual(notice["title"], "Installing Style Pro")
        self.assertIn("few minutes", notice["message"])
        self.assertEqual(notice["type"], "info")

    def test_an_install_the_approval_could_not_start_says_why(self):
        self.platform.answers[platform.INSTALL_PATH] = (429, {"status": "limited"})
        self._activate_then_approve()
        notice = self.session[link_module.NOTICE_KEY]
        self.assertEqual(notice["title"], "Style Pro did not start")
        self.assertIn("Too many tries", notice["message"])
        self.assertEqual(notice["type"], "danger")

    def test_an_approval_with_nothing_to_install_leaves_no_line(self):
        from .test_pan_apps import KEY

        self.Link.accept_key(KEY)
        self.assertNotIn(link_module.NOTICE_KEY, self.session)


@tagged("post_install", "-at_install")
class TestNoticeReachesTheScreen(HttpCase):
    def test_the_web_client_gets_the_line_once(self):
        session = self.authenticate("admin", "admin")
        session[link_module.NOTICE_KEY] = {
            "title": "Installing Mail Pro",
            "message": "This takes a few minutes.",
            "type": "info",
        }
        http.root.session_store.save(session)
        first = self.url_open("/odoo").text
        self.assertIn("Installing Mail Pro", first)
        second = self.url_open("/odoo").text
        self.assertNotIn("Installing Mail Pro", second)
