# SPDX-License-Identifier: LGPL-3.0-or-later
"""Settings' card of connections and Apps > Add an Unlisted App.

GitHub: the state answer's `github` and `github_url` are kept by each sync
and read by Settings; without them there is no GitHub row. Add from
GitHub: the address is checked here, the platform is asked with it
trimmed, the store is read again, and a refusal says the platform's own
sentence. The platform is stood in for at `platform.call`, as in
test_pan_apps.
"""

from odoo.exceptions import UserError
from odoo.tests import tagged

from ..models import platform
from ..models.link import REFUSALS
from ..models.link_github import GITHUB_PARAM, GITHUB_URL_PARAM
from ..models.repo_add import REPO_REFUSALS
from .test_pan_apps import KEY, PanAppsCase

PAGE = "https://mcp.example.com/admin/instance/7/apps/add/github"
REPO = "https://github.com/acme/odoo-addons"


@tagged("post_install", "-at_install")
class TestGithubRow(PanAppsCase):
    def _settings(self):
        return self.env["res.config.settings"].create({})

    def _state(self, **keys):
        answer = {"apps": self.platform.apps, "hosted": True, **keys}
        self.platform.answers[platform.STATE_PATH] = (200, answer)

    def test_the_state_answer_shows_github_in_settings(self):
        self._state(github="not_connected", github_url=PAGE)
        self._connect()
        settings = self._settings()
        self.assertEqual(settings.pan_apps_github, "Not Connected")
        self.assertEqual(settings.pan_apps_github_url, PAGE)
        action = settings.action_pan_apps_github()
        self.assertEqual(
            (action["type"], action["url"], action["target"]),
            ("ir.actions.act_url", PAGE, "new"),
        )
        self._state(github="connected", github_url=PAGE)
        self.Module._pan_sync()
        self.assertEqual(self._settings().pan_apps_github, "Connected")

    def test_an_older_platform_hides_the_row(self):
        self._state(github="connected", github_url=PAGE)
        self._connect()
        self._state()  # an older platform says nothing about GitHub
        self.Module._pan_sync()
        settings = self._settings()
        self.assertFalse(settings.pan_apps_github)
        self.assertFalse(settings.pan_apps_github_url)
        self.assertFalse(self.params.get_param(GITHUB_PARAM))

    def test_an_answer_that_is_not_an_address_hides_the_row(self):
        for state, url in (
            ("connected", ""),
            ("not_connected", ""),
            ("connected", "javascript:alert(1)"),
            ("maybe", PAGE),
        ):
            self._state(github=state, github_url=url)
            self._connect()
            self.assertFalse(self._settings().pan_apps_github_url, (state, url))

    def test_not_connected_to_pantalytics_hides_the_row(self):
        self.params.set_param(GITHUB_PARAM, "connected")
        self.params.set_param(GITHUB_URL_PARAM, PAGE)
        settings = self._settings()
        self.assertFalse(settings.pan_apps_github)
        self.assertFalse(settings.pan_apps_github_url)
        with self.assertRaises(UserError):
            settings.action_pan_apps_github()

    def test_an_odoo_we_do_not_host_has_no_row(self):
        self.platform.answers[platform.STATE_PATH] = (409, {"status": "not_hosted"})
        self.params.set_param(GITHUB_PARAM, "connected")
        self.params.set_param(GITHUB_URL_PARAM, PAGE)
        self._connect()
        self.assertFalse(self._settings().pan_apps_github_url)

    def test_the_workspace_row_does_what_the_state_needs(self):
        settings = self._settings()
        action = settings.action_pan_apps_workspace()
        self.assertEqual(action["type"], "ir.actions.act_url")
        self.assertEqual(self.Link.current().status, "pending")
        self.assertIn(platform.LINK_PREFIX + "/start", self.platform.paths())
        self.platform.answers[platform.LINK_PREFIX + "/poll"] = (
            200,
            {"status": "linked", "key": KEY},
        )
        self.assertEqual(settings.action_pan_apps_workspace()["tag"], "reload")
        self.assertEqual(self.Link.current().status, "active")
        self.platform.calls.clear()
        self.assertEqual(settings.action_pan_apps_workspace()["tag"], "reload")
        self.assertIn(platform.STATE_PATH, self.platform.paths())


@tagged("post_install", "-at_install")
class TestRepoAdd(PanAppsCase):
    def _wizard(self, url):
        return self.env["pan.apps.repo.add"].create({"url": url})

    def test_the_dialog_links_to_where_github_is_connected(self):
        answer = {
            "apps": self.platform.apps,
            "hosted": True,
            "github": "not_connected",
            "github_url": PAGE,
        }
        self.platform.answers[platform.STATE_PATH] = (200, answer)
        self._connect()
        wizard = self._wizard(REPO)
        self.assertEqual(
            (wizard.github_state, wizard.github_url), ("not_connected", PAGE)
        )
        action = wizard.action_connect_github()
        self.assertEqual(
            (action["type"], action["url"], action["target"]),
            ("ir.actions.act_url", PAGE, "new"),
        )

    def test_without_a_github_page_the_dialog_sends_nowhere(self):
        self._connect()
        wizard = self._wizard(REPO)
        self.assertFalse(wizard.github_state)
        with self.assertRaises(UserError):
            wizard.action_connect_github()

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
