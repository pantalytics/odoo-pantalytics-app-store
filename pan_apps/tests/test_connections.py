# SPDX-License-Identifier: LGPL-3.0-or-later
"""Settings' card and Apps > Add from GitHub.

Settings has what is the company's: the connection to Pantalytics, GitHub
(its states: test_person) and the two switches. Add from GitHub: the address is checked
here, the platform is asked with it trimmed, the store is read again, and
a refusal says the platform's own sentence. The platform is stood in for at `platform.call`, as in
test_pan_apps.
"""

import json
from types import SimpleNamespace
from unittest.mock import patch

from lxml import etree

from odoo.exceptions import RedirectWarning, UserError
from odoo.tests import Form, tagged
from odoo.tools import file_open

from ..models import link as link_module
from ..models import platform
from ..models.link import REFUSALS
from ..models.repo_add import REPO_ADD_OFF, REPO_ADD_OFF_OTHER, REPO_REFUSALS
from ..models.res_config_settings import SECTION
from .test_pan_apps import KEY, PanAppsCase

REPO = "https://github.com/acme/odoo-addons"


@tagged("post_install", "-at_install")
class TestSettingsCard(PanAppsCase):
    """Settings, Pantalytics Apps: Pantalytics and GitHub, then the switches."""

    def _settings(self):
        return self.env["res.config.settings"].create({})

    def _carry(self, workspace_name):
        """Another app here whose signed answer names the workspace."""
        self.env["pan.apps.entitlement"].sudo().create(
            {
                "code": "mail_pro",
                "entitlement_json": json.dumps({"workspace_name": workspace_name}),
            }
        )

    def test_the_card_has_the_connections_above_the_switches(self):
        arch = self.env["res.config.settings"].get_views([(False, "form")])["views"][
            "form"
        ]["arch"]
        places = [
            arch.index(row)
            for row in (
                "o_pan_apps_connect",
                "o_pan_apps_workspace",
                "o_pan_apps_github",
                "o_pan_apps_anonymous_usage",
            )
        ]
        self.assertEqual(places, sorted(places))
        self.assertNotIn("action_pan_apps_preferences", arch)
        self.assertNotIn("under Preferences", arch)
        # updates are always on, and the page only names what it sets
        self.assertNotIn("auto_update", arch)
        self.assertNotIn("random number", arch)

    def test_the_card_has_a_section_of_its_own(self):
        """Settings lists Apps on the left, right under General Settings, and
        everything of ours is in it: General Settings has none of it."""
        arch = etree.fromstring(
            self.env["res.config.settings"].get_views([(False, "form")])["views"][
                "form"
            ]["arch"]
        )
        names = [app.get("name") for app in arch.iter("app")]
        self.assertEqual(names[:2], ["general_settings", SECTION])
        (section,) = arch.xpath(f"//app[@name='{SECTION}']")
        self.assertEqual(section.get("string"), "Apps")
        rows = arch.xpath("//*[contains(@class, 'o_pan_apps_row')]")
        self.assertTrue(rows)
        self.assertEqual(
            rows, section.xpath(".//*[contains(@class, 'o_pan_apps_row')]")
        )

    def test_the_approval_lands_back_on_the_section(self):
        session = {}
        fake = SimpleNamespace(session=session, httprequest=None)
        with patch.object(link_module, "request", fake):
            self._settings().action_pan_apps_connect()
        back = session[link_module.CONNECT_BACK_KEY]
        self.assertEqual(back, "/odoo/settings#pan_apps")
        self.assertEqual(link_module.safe_back(back), back)

    def test_not_connected_the_row_starts_the_pairing(self):
        settings = self._settings()
        self.assertFalse(settings.pan_apps_connected)
        self.assertEqual(settings.pan_apps_workspace, "Not Connected")
        self.assertEqual(settings.pan_apps_github, "Not Connected")
        action = settings.action_pan_apps_connect()
        self.assertEqual(action["type"], "ir.actions.act_url")
        link = self.Link.current()
        self.assertEqual(link.status, "pending")
        self.assertEqual(link.person_user_id, self.env.user)

    def test_waiting_the_row_collects_the_approval_or_opens_it_again(self):
        self._settings().action_pan_apps_connect()
        poll = platform.LINK_PREFIX + "/poll"
        self.platform.answers[poll] = (200, {"status": "pending"})
        action = self._settings().action_pan_apps_connect()
        self.assertEqual(action["type"], "ir.actions.act_url")
        self.platform.answers[poll] = (200, {"status": "linked", "key": KEY})
        self.assertEqual(self._settings().action_pan_apps_connect()["tag"], "reload")
        self.assertTrue(self._settings().pan_apps_connected)

    def test_connected_the_row_names_the_workspace(self):
        self._carry("Acme B.V.")
        self.assertEqual(self._settings().pan_apps_workspace, "Not Connected")
        self._connect()
        self.assertEqual(self._settings().pan_apps_workspace, "Acme B.V.")

    def test_a_workspace_nobody_named_is_connected(self):
        self._connect()
        self.assertEqual(self._settings().pan_apps_workspace, "Connected")
        self._carry(None)
        self.assertEqual(self._settings().pan_apps_workspace, "Connected")


@tagged("post_install", "-at_install")
class TestRepoAdd(PanAppsCase):
    def _wizard(self, url):
        return self.env["pan.apps.repo.add"].create({"url": url})

    def test_add_sends_the_trimmed_address_and_answers_before_the_restart(self):
        """The server fetches the code and restarts this Odoo within a
        second: a second call in the same request would lose the answer."""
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
        self.assertEqual(self.platform.paths(), [platform.REPO_ADD_PATH])
        self.assertEqual(action["tag"], "display_notification")
        self.assertEqual(
            action["params"]["message"],
            "acme/odoo-addons added. Its apps are in Find More Apps.",
        )
        self.assertEqual(
            action["params"]["next"], {"type": "ir.actions.act_window_close"}
        )

    def _list(self, code=200, **answer):
        self.platform.answers[platform.REPO_BRANCHES_PATH] = (code, answer)

    def test_the_branch_is_chosen_from_githubs_list(self):
        self._connect()
        self._list(ok=True, repo=REPO, branches=["19.0", "dev"], branch="19.0")
        self.platform.answers[platform.REPO_ADD_PATH] = (
            200,
            {"ok": True, "repo": REPO, "modules": [], "started": True},
        )
        with Form(self.env["pan.apps.repo.add"]) as form:
            form.url = REPO
            self.assertEqual(form.branch_id.name, "19.0")
            rows = self.env["pan.apps.repo.branch"].search([("url", "=", REPO)])
            self.assertEqual(rows.mapped("name"), ["19.0", "dev"])
            form.branch_id = rows[1]
        self.platform.calls.clear()
        form.record.action_add()
        self.assertEqual(
            self.platform.calls[0][2],
            {"db_uuid": self.uuid, "repo": REPO, "branch": "dev"},
        )

    def test_no_branch_for_this_odoo_has_to_be_chosen(self):
        self._connect()
        self._list(ok=True, repo=REPO, branches=["main"], branch="")
        form = Form(self.env["pan.apps.repo.add"])
        form.url = REPO
        self.assertFalse(form.branch_id)
        with self.assertRaisesRegex(AssertionError, "branch_id is a required"):
            form.save()

    def test_without_a_list_there_is_no_branch_to_choose(self):
        self._connect()
        for code, answer in (
            (404, {}),  # a platform from before the list
            (409, {"status": "github_not_connected", "message": "Private?"}),
            (200, {"ok": True, "branches": None}),
        ):
            self._list(code, **answer)
            form = Form(self.env["pan.apps.repo.add"])
            form.url = REPO
            self.assertFalse(form.has_branches, answer)
            form.save()

    def test_an_address_still_being_typed_asks_nothing(self):
        self._connect()
        self.platform.calls.clear()
        Form(self.env["pan.apps.repo.add"]).url = "https://github.com/"
        self.assertNotIn(platform.REPO_BRANCHES_PATH, self.platform.paths())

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
        with self.assertRaisesRegex(RedirectWarning, "Not connected"):
            self._wizard(REPO).action_add()
        self._connect().status = "revoked"
        with self.assertRaisesRegex(RedirectWarning, "Not connected"):
            self._wizard(REPO).action_add()
        self.assertNotIn(platform.REPO_ADD_PATH, self.platform.paths())

    def test_a_copy_adds_nothing(self):
        self._connect()
        self.params.set_bool("database.is_neutralized", True)
        self.platform.calls.clear()
        with self.assertRaisesRegex(UserError, "staging database"):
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
        self.assertIn("GitHub: Not Connected", arch)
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
            "GitHub: Connected as acme, acme-labs",
        )

    def test_not_connected_has_no_connected_line(self):
        self._connect()
        wizard = self.env["pan.apps.repo.add"].create({})
        self.assertEqual(wizard.github_state, "not_connected")
        self.assertFalse(wizard.github_note)
