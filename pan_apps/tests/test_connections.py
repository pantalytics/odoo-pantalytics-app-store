# SPDX-License-Identifier: LGPL-3.0-or-later
"""Settings' card and Apps > Add from GitHub.

Settings keeps Automatic Updates and Anonymous Usage; GitHub is each
administrator's own (test_person). Add from GitHub: the address is checked
here, the platform is asked with it trimmed, the store is read again, and
a refusal says the platform's own sentence. The platform is stood in for at `platform.call`, as in
test_pan_apps.
"""

from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools import file_open

from ..models import platform
from ..models.link import REFUSALS
from ..models.repo_add import REPO_ADD_OFF, REPO_ADD_OFF_OTHER, REPO_REFUSALS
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
        self.params.set_bool("database.is_neutralized", True)
        self.platform.calls.clear()
        with self.assertRaisesRegex(UserError, "copy"):
            self._wizard(REPO).action_add()
        self.assertEqual(self.platform.calls, [])


@tagged("post_install", "-at_install")
class TestAppsButton(PanAppsCase):
    """Add from GitHub shows where the platform lets this Odoo add a
    repository (`repo_add` in the state answer): "on", or not said at all
    by an older platform."""

    def _state(self, **keys):
        self.platform.answers[platform.STATE_PATH] = (
            200,
            {"apps": self.platform.apps, "hosted": True, **keys},
        )

    def _kanban(self):
        return self.Module.get_views([(False, "kanban")])["views"]["kanban"]["arch"]

    def test_apps_shows_add_from_github_when_on(self):
        self._state(repo_add="on")
        self._connect()
        self.assertEqual(self.Link.repo_add_state(), "on")
        self.assertTrue(self.Link.repo_add_on())
        arch = self._kanban()
        self.assertIn("Add from GitHub", arch)
        self.assertIn("o_pan_apps_add_github", arch)
        self.assertIn('display="always"', arch)
        self.assertNotIn("Unlisted", arch)

    def test_an_older_platform_that_does_not_say_keeps_it_on(self):
        self._state()
        self._connect()
        self.assertFalse(self.params.get_str("pan_apps.repo_add"))
        self.assertEqual(self.Link.repo_add_state(), "on")
        self.assertIn("o_pan_apps_add_github", self._kanban())

    def test_an_off_code_hides_it_and_on_brings_it_back(self):
        self._connect()
        for code in ("not_hosted", "no_version", "staging"):
            self._state(repo_add=code, github_url="")
            self.Module._pan_sync()
            self.assertEqual(self.Link.repo_add_state(), code)
            self.assertFalse(self.Link.repo_add_on())
            arch = self._kanban()
            self.assertNotIn("o_pan_apps_add_github", arch, code)
            self.assertNotIn("Add from GitHub", arch, code)
        # the state is part of the view cache's key: no stale arch
        self._state(repo_add="on")
        self.Module._pan_sync()
        self.assertIn("o_pan_apps_add_github", self._kanban())
        # and a platform that stops saying leaves it on
        self._state()
        self.Module._pan_sync()
        self.assertIn("o_pan_apps_add_github", self._kanban())

    def test_a_code_this_odoo_cannot_read_is_off(self):
        self._connect()
        for value in (None, False, 7, "", "<b>", "Maybe Later"):
            self._state(repo_add=value)
            self.Module._pan_sync()
            self.assertFalse(self.Link.repo_add_on(), repr(value))
            self.assertNotIn("o_pan_apps_add_github", self._kanban(), repr(value))
        self._state(repo_add="new_reason")
        self.Module._pan_sync()
        self.assertEqual(self.Link.repo_add_state(), "new_reason")

    def test_an_odoo_we_do_not_host_hides_it(self):
        self.platform.answers[platform.STATE_PATH] = (409, {"status": "not_hosted"})
        self._connect()
        self.assertEqual(self.Link.repo_add_state(), "not_hosted")
        self.assertNotIn("o_pan_apps_add_github", self._kanban())

    def test_not_connected_to_pantalytics_hides_it(self):
        self.params.set_str("pan_apps.repo_add", "on")
        self.assertEqual(self.Link.repo_add_state(), "not_connected")
        self.assertFalse(self.Link.repo_add_on())
        self.assertNotIn("o_pan_apps_add_github", self._kanban())

    def test_only_an_administrator_is_told_it_is_on(self):
        self._state(repo_add="on")
        self._connect()
        user = (
            self.env["res.users"]
            .with_context(no_reset_password=True)
            .create(
                {
                    "name": "Eve Employee",
                    "login": "eve.repo@example.com",
                    "group_ids": [(6, 0, [self.env.ref("base.group_user").id])],
                }
            )
        )
        self.assertFalse(self.Link.with_user(user).repo_add_on())
        self.assertTrue(self.Link.repo_add_on())

    def test_add_refuses_when_off_and_asks_nothing(self):
        self._connect()
        for code, said in (
            ("not_hosted", REPO_ADD_OFF["not_hosted"]),
            ("no_version", REPO_ADD_OFF["no_version"]),
            ("staging", REPO_ADD_OFF["staging"]),
            ("new_reason", REPO_ADD_OFF_OTHER),
        ):
            self._state(repo_add=code)
            self.Module._pan_sync()
            self.platform.calls.clear()
            with self.assertRaises(UserError) as caught:
                self.env["pan.apps.repo.add"].create({"url": REPO}).action_add()
            self.assertEqual(str(caught.exception.args[0]), said, code)
            self.assertNotIn(platform.REPO_ADD_PATH, self.platform.paths())

    def test_add_works_when_on(self):
        self._state(repo_add="on")
        self._connect()
        self.platform.answers[platform.REPO_ADD_PATH] = (
            200,
            {"ok": True, "repo": REPO, "modules": [], "started": True},
        )
        action = self.env["pan.apps.repo.add"].create({"url": REPO}).action_add()
        self.assertEqual(action["params"]["type"], "success")

    def test_find_more_apps_asks_whether_it_is_on(self):
        with file_open("pan_apps/static/src/store_search/store_search.xml") as xml:
            template = xml.read()
        self.assertIn('t-if="this.state.repoAdd"', template)
        self.assertIn(">Add from GitHub</button>", template)
        with file_open("pan_apps/static/src/store_search/store_search.js") as js:
            self.assertIn('"repo_add_on"', js.read())


@tagged("post_install", "-at_install")
class TestRepoAddWizard(PanAppsCase):
    def _form(self):
        return self.env["pan.apps.repo.add"].get_views([(False, "form")])["views"][
            "form"
        ]["arch"]

    def test_the_wizard_says_add_from_github(self):
        arch = self._form()
        self.assertIn('string="Add from GitHub"', arch)
        self.assertIn('placeholder="https://github.com/..."', arch)
        self.assertIn("For a private repository, connect GitHub first.", arch)
        self.assertIn('string="Connect GitHub"', arch)
        footer = arch[arch.index("<footer") :]
        # Odoo 20 names the dialog's cancel button "Discard".
        self.assertLess(footer.index('string="Add"'), footer.index('string="Discard"'))
        self.assertNotIn("Cancel", footer)
        self.assertEqual(
            self.env["pan.apps.repo.add"]._fields["url"].string, "Repository"
        )
        action = self.env.ref("pan_apps.action_pan_apps_repo_add")
        self.assertEqual(action.name, "Add from GitHub")

    def test_connected_names_the_accounts(self):
        self.platform.answers[platform.STATE_PATH] = (
            200,
            {
                "apps": self.platform.apps,
                "hosted": True,
                "github": "connected",
                "github_accounts": ["acme", "acme-labs"],
                "github_url": "https://mcp.example.com/admin/github",
            },
        )
        self._connect()
        wizard = self.env["pan.apps.repo.add"].create({})
        self.assertEqual(
            wizard.github_note,
            "GitHub connected as acme, acme-labs. Private repositories work too.",
        )

    def test_not_connected_has_no_connected_line(self):
        self._connect()
        wizard = self.env["pan.apps.repo.add"].create({})
        self.assertEqual(wizard.github_state, "not_connected")
        self.assertFalse(wizard.github_note)
