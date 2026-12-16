# SPDX-License-Identifier: LGPL-3.0-or-later
"""Settings' card and Apps > Add an Unlisted App.

Settings keeps Automatic Updates and Anonymous Usage; GitHub is each
administrator's own (test_person). Add from GitHub: the address is checked
here, the platform is asked with it trimmed, the store is read again, and
a refusal says the platform's own sentence. The platform is stood in for at `platform.call`, as in
test_pan_apps.
"""

from odoo.exceptions import UserError
from odoo.tests import tagged

from ..models import platform
from ..models.link import REFUSALS
from ..models.repo_add import REPO_REFUSALS
from .test_pan_apps import KEY, PanAppsCase

REPO = "https://github.com/acme/odoo-addons"


@tagged("post_install", "-at_install")
class TestSettingsCard(PanAppsCase):
    """Settings, Pantalytics Apps keeps the two switches. The workspace and
    GitHub are each administrator's own: Preferences, tab Pantalytics
    (test_person)."""

    def test_the_card_has_the_switches_and_no_connection_rows(self):
        arch = self.env["res.config.settings"].get_views([(False, "form")])["views"][
            "form"
        ]["arch"]
        self.assertIn("o_pan_apps_auto_update", arch)
        self.assertIn("o_pan_apps_anonymous_usage", arch)
        for gone in ("action_pan_apps_workspace", "action_pan_apps_github"):
            self.assertNotIn(gone, arch)
        self.assertNotIn("Pantalytics Workspace", arch)
        self.assertIn("action_pan_apps_preferences", arch)
        self.assertIn(
            "Sign in to Pantalytics and connect GitHub under Preferences, tab Pantalytics.",
            arch,
        )

    def test_the_line_opens_preferences_on_the_tab(self):
        action = (
            self.env["res.config.settings"].create({}).action_pan_apps_preferences()
        )
        self.assertEqual(
            action["views"],
            [(self.env.ref("pan_apps.view_users_form_pan_apps").id, "form")],
        )


@tagged("post_install", "-at_install")
class TestRepoAdd(PanAppsCase):
    def _wizard(self, url):
        return self.env["pan.apps.repo.add"].create({"url": url})

    def test_add_sends_the_trimmed_address_and_reads_the_store(self):
        self._connect()
        self.platform.answers[platform.REPO_ADD_PATH] = (
            200,
            {"ok": True, "repo": REPO, "modules": ["acme_sale"], "started": True},
        )
        self.platform.calls.clear()
        action = self._wizard(f"  {REPO}  ").action_add()
        method, path, body, key = self.platform.calls[0]
        self.assertEqual(
            (method, path, body, key),
            ("POST", platform.REPO_ADD_PATH, {"db_uuid": self.uuid, "repo": REPO}, KEY),
        )
        self.assertIn(platform.STATE_PATH, self.platform.paths()[1:])
        self.assertEqual(action["tag"], "display_notification")
        self.assertEqual(
            action["params"]["message"],
            "Added acme/odoo-addons. Its apps are in Find More Apps.",
        )
        self.assertEqual(
            action["params"]["next"], {"type": "ir.actions.act_window_close"}
        )

    def test_a_refusal_says_the_platforms_sentence(self):
        self._connect()
        said = "GitHub shows no repository acme/odoo-addons with a branch 19.0."
        self.platform.answers[platform.REPO_ADD_PATH] = (
            404,
            {
                "ok": False,
                "code": "github_missing",
                "status": "github_missing",
                "message": said,
            },
        )
        with self.assertRaisesRegex(UserError, "^GitHub shows no repository"):
            self._wizard(REPO).action_add()
        self.assertNotIn(platform.STATE_PATH, self.platform.paths()[2:])

    def test_a_refused_key_says_connect_again(self):
        self._connect()
        self.platform.answers[platform.REPO_ADD_PATH] = (
            401,
            {"status": "invalid", "message": "Unknown key"},
        )
        with self.assertRaises(UserError) as caught:
            self._wizard(REPO).action_add()
        self.assertEqual(str(caught.exception.args[0]), REFUSALS["invalid"])

    def test_already_attached_is_still_added(self):
        self._connect()
        self.platform.answers[platform.REPO_ADD_PATH] = (
            200,
            {"ok": True, "repo": REPO, "modules": [], "started": False},
        )
        action = self._wizard(REPO).action_add()
        self.assertEqual(action["params"]["type"], "success")

    def test_door_refusals_keep_their_own_sentences(self):
        self._connect()
        for code, status, said in (
            (429, "too_soon", REFUSALS["too_soon"]),
            (400, "bad_request", REPO_REFUSALS["bad_request"]),
            (403, "wrong_database", REFUSALS["wrong_database"]),
        ):
            self.platform.answers[platform.REPO_ADD_PATH] = (code, {"status": status})
            with self.assertRaises(UserError) as caught:
                self._wizard(REPO).action_add()
            self.assertEqual(str(caught.exception.args[0]), said, status)

    def test_an_address_not_on_github_is_refused_without_a_call(self):
        self._connect()
        self.platform.calls.clear()
        for url in (
            "https://gitlab.com/acme/addons",
            "http://github.com/acme/addons",
            "github.com/acme/addons",
            "https://github.com/",
            "https://github.com/acme/my addons",
        ):
            with self.assertRaises(UserError, msg=url):
                self._wizard(url).action_add()
        self.assertEqual(self.platform.calls, [])

    def test_not_connected_says_connect_first(self):
        with self.assertRaisesRegex(UserError, "Connect this Odoo to Pantalytics"):
            self._wizard(REPO).action_add()
        self.assertNotIn(platform.REPO_ADD_PATH, self.platform.paths())

    def test_a_copy_adds_nothing(self):
        self._connect()
        self.params.set_param("database.is_neutralized", True)
        self.platform.calls.clear()
        with self.assertRaisesRegex(UserError, "copy"):
            self._wizard(REPO).action_add()
        self.assertEqual(self.platform.calls, [])


@tagged("post_install", "-at_install")
class TestAppsButton(PanAppsCase):
    def test_apps_always_shows_add_an_unlisted_app(self):
        arch = self.env["ir.module.module"].get_views([(False, "kanban")])["views"][
            "kanban"
        ]["arch"]
        self.assertIn("Add an Unlisted App", arch)
        self.assertIn('display="always"', arch)
