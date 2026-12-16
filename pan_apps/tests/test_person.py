# SPDX-License-Identifier: LGPL-3.0-or-later
"""Preferences, tab Pantalytics: each administrator's own Pantalytics
Account and GitHub.

Sign In pairs an Odoo that is not paired yet (the approver is signed in by
the pairing's answer) or adds the person on a paired one (`person/start`,
`person/poll`). Every call made for a signed-in administrator names them
in `X-Pantalytics-Person`; a cron's names nobody. The key is never
readable by anyone but an administrator. The platform is stood in for at
`platform.call`, as in test_pan_apps.
"""

from lxml import etree

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from ..models import platform
from .test_pan_apps import KEY, PanAppsCase

PERSON = "pp_" + "B" * 40
OTHER = "pp_" + "C" * 40
PAGE = "https://mcp.example.com/admin/instance/7/apps/add/github"
REPO = "https://github.com/acme/odoo-addons"


class PersonCase(PanAppsCase):
    def setUp(self):
        super().setUp()
        Users = self.env["res.users"].with_context(no_reset_password=True)
        system = self.env.ref("base.group_system")
        self.ann = Users.create(
            {
                "name": "Ann Admin",
                "login": "ann.admin@example.com",
                "group_ids": [Command.set([system.id])],
            }
        )
        self.bob = Users.create(
            {
                "name": "Bob Admin",
                "login": "bob.admin@example.com",
                "group_ids": [Command.set([system.id])],
            }
        )
        self.eve = Users.create(
            {
                "name": "Eve Employee",
                "login": "eve.employee@example.com",
                "group_ids": [Command.set([self.env.ref("base.group_user").id])],
            }
        )

    def _as(self, user):
        """The user's own record, in their own environment."""
        return user.with_user(user)

    def _sign_in(self, user, key=PERSON, **answer):
        user.sudo().write(
            {
                "pan_apps_person_key": key,
                "pan_apps_person_name": user.name,
                **answer,
            }
        )

    def _state(self, **keys):
        self.platform.answers[platform.STATE_PATH] = (
            200,
            {"apps": self.platform.apps, "hosted": True, **keys},
        )


@tagged("post_install", "-at_install")
class TestSignIn(PersonCase):
    def test_sign_in_on_an_odoo_not_paired_runs_the_pairing(self):
        action = self._as(self.ann).action_pan_apps_sign_in()
        self.assertEqual(action["type"], "ir.actions.act_url")
        self.assertIn("code=ABCD-1234", action["url"])
        link = self.Link.current()
        self.assertEqual(link.status, "pending")
        self.assertEqual(link.person_user_id, self.ann)
        self.assertNotIn(platform.PERSON_START_PATH, self.platform.paths())

    def test_the_pairing_answer_signs_in_the_approver(self):
        self._as(self.ann).action_pan_apps_sign_in()
        self._state(
            person={"name": "Ann at Pantalytics", "email": "ann@example.com"},
            github="not_connected",
            github_url=PAGE,
        )
        self.platform.answers[platform.LINK_PREFIX + "/poll"] = (
            200,
            {
                "status": "linked",
                "key": KEY,
                "person_key": PERSON,
                "name": "Ann",
                "email": "ann@example.com",
            },
        )
        # Ann comes back on the return route: the link is collected as her.
        self.assertTrue(self.Link.current().with_user(self.ann).action_check_approval())
        link = self.Link.current()
        self.assertEqual(link.status, "active")
        self.assertFalse(link.person_user_id)
        ann = self.ann.sudo()
        self.assertEqual(ann.pan_apps_person_key, PERSON)
        self.assertEqual(ann.pan_apps_person_email, "ann@example.com")
        # the first sync is already hers: her name and GitHub come back
        self.assertEqual(self.platform.person_of(platform.STATE_PATH), PERSON)
        self.assertEqual(ann.pan_apps_person_name, "Ann at Pantalytics")
        self.assertEqual(
            (ann.pan_apps_github, ann.pan_apps_github_url), ("not_connected", PAGE)
        )

    def test_the_approver_is_signed_in_whoever_collects(self):
        self._as(self.ann).action_pan_apps_sign_in()
        self.platform.answers[platform.LINK_PREFIX + "/poll"] = (
            200,
            {"status": "linked", "key": KEY, "person_key": PERSON, "name": "Ann"},
        )
        self.Link.current().with_user(self.bob).action_check_approval()
        self.assertEqual(self.ann.sudo().pan_apps_person_key, PERSON)
        self.assertFalse(self.bob.sudo().pan_apps_person_key)

    def test_a_pairing_without_a_person_signs_in_nobody(self):
        self._as(self.ann).action_pan_apps_sign_in()
        self.platform.answers[platform.LINK_PREFIX + "/poll"] = (
            200,
            {"status": "linked", "key": KEY},
        )
        self.Link.current().with_user(self.ann).action_check_approval()
        self.assertEqual(self.Link.current().status, "active")
        self.assertFalse(self.ann.sudo().pan_apps_person_key)

    def test_sign_in_on_a_paired_odoo_adds_the_person(self):
        self._connect()
        self.platform.calls.clear()
        self.platform.persons.clear()
        action = self._as(self.ann).action_pan_apps_sign_in()
        self.assertEqual(
            (action["type"], action["url"], action["target"]),
            (
                "ir.actions.act_url",
                "https://mcp.example.com/admin/person?code=WXYZ-5678",
                "self",
            ),
        )
        method, path, body, key = self.platform.calls[-1]
        self.assertEqual((method, path, key), ("POST", platform.PERSON_START_PATH, KEY))
        self.assertEqual(body["db_uuid"], self.uuid)
        self.assertIn("module_version", body)
        self.assertIsNone(self.platform.persons[-1])
        self.assertEqual(self.ann.sudo().pan_apps_person_token, "person-token")
        # not approved yet: the way back finds nothing to collect
        self.assertFalse(self._as(self.ann)._pan_apps_person_poll())
        self.assertEqual(self.platform.calls[-1][2]["device_token"], "person-token")
        self.assertFalse(self.ann.sudo().pan_apps_person_key)
        # approved: the key is Ann's, and the store is read for her
        self.platform.answers[platform.PERSON_POLL_PATH] = (
            200,
            {
                "status": "approved",
                "person_key": PERSON,
                "name": "Ann",
                "email": "ann@example.com",
            },
        )
        self._state(
            person={"name": "Ann", "email": "ann@example.com"},
            github="connected",
            github_url=PAGE,
        )
        self.assertTrue(self._as(self.ann)._pan_apps_person_poll())
        ann = self.ann.sudo()
        self.assertEqual(
            (
                ann.pan_apps_person_key,
                ann.pan_apps_person_name,
                ann.pan_apps_person_token,
            ),
            (PERSON, "Ann", False),
        )
        self.assertEqual(self.platform.person_of(platform.STATE_PATH), PERSON)
        self.assertEqual(ann.pan_apps_github, "connected")
        self.assertEqual(self._as(self.ann).pan_apps_account_status, "Ann")
        self.assertEqual(self._as(self.ann).pan_apps_github_status, "Connected")
        self.assertFalse(self.bob.sudo().pan_apps_person_key)

    def test_an_expired_sign_in_ends(self):
        self._connect()
        self._as(self.ann).action_pan_apps_sign_in()
        self.platform.answers[platform.PERSON_POLL_PATH] = (
            410,
            {"status": "expired"},
        )
        self.assertFalse(self._as(self.ann)._pan_apps_person_poll())
        self.assertFalse(self.ann.sudo().pan_apps_person_token)
        self.assertEqual(self.Link.current().status, "active")

    def test_only_an_administrator_signs_in_for_themselves(self):
        self._connect()
        with self.assertRaises(AccessError):
            self._as(self.eve).action_pan_apps_sign_in()
        with self.assertRaises(AccessError):
            self.bob.with_user(self.ann).action_pan_apps_sign_in()
        with self.assertRaises(AccessError):
            self.env["res.users"].with_user(self.eve).action_pan_apps_preferences()

    def test_not_signed_in_shows_so(self):
        ann = self._as(self.ann)
        self.assertFalse(ann.pan_apps_signed_in)
        self.assertEqual(ann.pan_apps_account_status, "Not Signed In")
        self.assertEqual(ann.pan_apps_github_status, "Not Connected")


@tagged("post_install", "-at_install")
class TestSignOut(PersonCase):
    def test_sign_out_revokes_the_key_and_clears(self):
        self._connect()
        self._sign_in(self.ann, pan_apps_github="connected", pan_apps_github_url=PAGE)
        action = self._as(self.ann).action_pan_apps_sign_out()
        self.assertEqual(action["tag"], "reload")
        self.assertEqual(self.platform.paths()[-1], platform.PERSON_SIGN_OUT_PATH)
        self.assertEqual(self.platform.persons[-1], PERSON)
        ann = self.ann.sudo()
        for field in (
            "pan_apps_person_key",
            "pan_apps_person_name",
            "pan_apps_person_email",
            "pan_apps_github",
            "pan_apps_github_url",
        ):
            self.assertFalse(ann[field], field)
        self.assertFalse(self._as(self.ann).pan_apps_signed_in)

    def test_sign_out_clears_even_when_the_platform_does_not_answer(self):
        self._connect()
        self._sign_in(self.ann)
        self.platform.answers[platform.PERSON_SIGN_OUT_PATH] = (503, {})
        self._as(self.ann).action_pan_apps_sign_out()
        self.assertFalse(self.ann.sudo().pan_apps_person_key)
        self.assertEqual(self.Link.current().status, "active")

    def test_a_key_the_platform_no_longer_knows_signs_out(self):
        self._connect()
        self._sign_in(self.ann, pan_apps_github="connected")
        self._state(person=None, github="not_connected")
        self.Module.with_user(self.ann)._pan_sync()
        self.assertFalse(self.ann.sudo().pan_apps_person_key)

    def test_an_older_platform_leaves_the_person(self):
        self._connect()
        self._sign_in(self.ann, pan_apps_github="connected", pan_apps_github_url=PAGE)
        self._state()  # says nothing about people
        self.Module.with_user(self.ann)._pan_sync()
        ann = self.ann.sudo()
        self.assertEqual(
            (ann.pan_apps_person_key, ann.pan_apps_github), (PERSON, "connected")
        )


@tagged("post_install", "-at_install")
class TestPersonHeader(PersonCase):
    def test_a_call_names_the_acting_administrator_only(self):
        self._connect()
        self._sign_in(self.ann)
        self._sign_in(self.bob, key=OTHER)
        self.Module.with_user(self.ann)._pan_sync()
        self.assertEqual(self.platform.person_of(platform.STATE_PATH), PERSON)
        self.Module.with_user(self.bob)._pan_sync()
        self.assertEqual(self.platform.person_of(platform.STATE_PATH), OTHER)
        self.bob.sudo().pan_apps_person_key = False
        self.Module.with_user(self.bob)._pan_sync()
        self.assertIsNone(self.platform.person_of(platform.STATE_PATH))

    def test_a_cron_names_nobody(self):
        self._connect()
        self._sign_in(self.ann, pan_apps_github="connected", pan_apps_github_url=PAGE)
        self.Link.current().last_sync = False
        self.platform.calls.clear()
        self.platform.persons.clear()
        self._state(person=None, github="not_connected")
        self.Module.with_user(self.ann)._cron_sync()
        self.assertIn(platform.STATE_PATH, self.platform.paths())
        self.assertEqual(set(self.platform.persons), {None})
        # what the platform says for nobody changes nobody
        ann = self.ann.sudo()
        self.assertEqual(
            (ann.pan_apps_person_key, ann.pan_apps_github), (PERSON, "connected")
        )
        self.Link.with_user(self.ann)._cron_heartbeat()
        self.assertEqual(self.platform.paths()[-1], platform.HEARTBEAT_PATH)
        self.assertIsNone(self.platform.persons[-1])

    def test_repo_add_and_the_store_name_the_person(self):
        self._connect()
        self._sign_in(self.ann)
        self.platform.answers[platform.REPO_ADD_PATH] = (
            200,
            {"ok": True, "repo": REPO, "modules": [], "started": True},
        )
        self.env["pan.apps.repo.add"].with_user(self.ann).create(
            {"url": REPO}
        ).action_add()
        self.assertEqual(self.platform.person_of(platform.REPO_ADD_PATH), PERSON)
        self.platform.answers[platform.STORE_PLAN_PATH] = (
            200,
            {"plan": {"ok": True}, "result": {"module": "acme_sale"}},
        )
        self.Link.with_user(self.ann).store_plan("acme_sale")
        self.assertEqual(self.platform.person_of(platform.STORE_PLAN_PATH), PERSON)


@tagged("post_install", "-at_install")
class TestTheKeyStaysWithAdministrators(PersonCase):
    def test_a_non_administrator_cannot_read_a_key(self):
        self._sign_in(self.ann)
        for user in (self.ann, self.eve):
            with self.assertRaises(AccessError):
                user.with_user(self.eve).read(["pan_apps_person_key"])
        Users = self.env["res.users"].with_user(self.eve)
        self.assertFalse(
            Users._has_field_access(Users._fields["pan_apps_person_key"], "read")
        )

    def test_the_preferences_form_reads_no_key(self):
        view = self.env.ref("base.view_users_form_simple_modif")

        def fields_of(user):
            views = self.env["res.users"].with_user(user).get_views([(view.id, "form")])
            arch = etree.fromstring(views["views"]["form"]["arch"])
            return {node.get("name") for node in arch.iter("field")}

        # an employee's own Preferences: no tab, nothing of ours to read
        eve_fields = fields_of(self.eve)
        self.assertFalse({name for name in eve_fields if name.startswith("pan_apps")})
        Users = self.env["res.users"].with_user(self.eve)
        readable = [
            name
            for name in eve_fields
            if name in Users._fields
            and Users._has_field_access(Users._fields[name], "read")
        ]
        self.eve.with_user(self.eve).read(readable)
        # an administrator's: the tab, and still never the key
        ann_fields = fields_of(self.ann)
        self.assertIn("pan_apps_signed_in", ann_fields)
        self.assertIn("pan_apps_account_status", ann_fields)
        self.assertNotIn("pan_apps_person_key", ann_fields)
        self.assertNotIn("pan_apps_person_token", ann_fields)

    def test_the_tab_has_the_two_rows(self):
        arch = (
            self.env["res.users"]
            .with_user(self.ann)
            .get_views(
                [(self.env.ref("base.view_users_form_simple_modif").id, "form")]
            )["views"]["form"]["arch"]
        )
        for part in (
            'name="pan_apps"',
            "Pantalytics Account",
            "Not Signed In",
            "action_pan_apps_sign_in",
            "action_pan_apps_sign_out",
            "action_pan_apps_github",
        ):
            self.assertIn(part, arch)

    def test_preferences_open_on_the_tab(self):
        action = self.env["res.users"].with_user(self.ann).action_pan_apps_preferences()
        view = self.env.ref("pan_apps.view_users_form_pan_apps")
        self.assertEqual(
            (action["res_model"], action["res_id"]), ("res.users", self.ann.id)
        )
        self.assertEqual(action["views"], [(view.id, "form")])
        arch = (
            self.env["res.users"]
            .with_user(self.ann)
            .get_views([(view.id, "form")])["views"]["form"]["arch"]
        )
        self.assertRegex(
            arch,
            r'<page[^>]*name="pan_apps"[^>]*autofocus|<page[^>]*autofocus[^>]*name="pan_apps"',
        )


@tagged("post_install", "-at_install")
class TestGithubRow(PersonCase):
    def test_not_signed_in_the_row_signs_in(self):
        self._connect()
        action = self._as(self.ann).action_pan_apps_github()
        self.assertEqual(action["type"], "ir.actions.act_url")
        self.assertEqual(self.platform.paths()[-1], platform.PERSON_START_PATH)

    def test_signed_in_the_row_opens_the_platforms_page(self):
        self._connect()
        self._sign_in(
            self.ann, pan_apps_github="not_connected", pan_apps_github_url=PAGE
        )
        action = self._as(self.ann).action_pan_apps_github()
        self.assertEqual(
            (action["type"], action["url"], action["target"]),
            ("ir.actions.act_url", PAGE, "new"),
        )

    def test_a_page_not_known_yet_is_asked_for(self):
        self._connect()
        self._sign_in(self.ann)
        self._state(person={"name": "Ann"}, github="not_connected", github_url=PAGE)
        action = self._as(self.ann).action_pan_apps_github()
        self.assertEqual(action["url"], PAGE)

    def test_an_answer_that_is_not_an_address_is_no_page(self):
        self._connect()
        self._sign_in(self.ann)
        self._state(github="connected", github_url="javascript:alert(1)")
        self.Module.with_user(self.ann)._pan_sync()
        self.assertFalse(self.ann.sudo().pan_apps_github_url)
        with self.assertRaises(UserError):
            self._as(self.ann).action_pan_apps_github()


@tagged("post_install", "-at_install")
class TestRepoAddGithub(PersonCase):
    def _wizard(self, user):
        return self.env["pan.apps.repo.add"].with_user(user).create({"url": REPO})

    def test_github_is_the_acting_administrators_own(self):
        self._connect()
        self._sign_in(self.ann, pan_apps_github="connected", pan_apps_github_url=PAGE)
        self.assertEqual(self._wizard(self.ann).github_state, "connected")
        self.assertEqual(self._wizard(self.bob).github_state, "not_connected")

    def test_not_signed_in_connect_github_opens_preferences(self):
        self._connect()
        action = self._wizard(self.bob).action_connect_github()
        self.assertEqual(
            (action["res_model"], action["res_id"]), ("res.users", self.bob.id)
        )
        self.assertEqual(
            action["views"],
            [(self.env.ref("pan_apps.view_users_form_pan_apps").id, "form")],
        )

    def test_connect_github_works_before_an_address_is_typed(self):
        self._connect()
        wizard = self.env["pan.apps.repo.add"].with_user(self.bob).create({})
        self.assertEqual(wizard.action_connect_github()["res_model"], "res.users")
        with self.assertRaises(UserError):
            wizard.action_add()

    def test_a_known_page_is_opened_in_a_new_tab(self):
        self._connect()
        self._sign_in(
            self.ann, pan_apps_github="not_connected", pan_apps_github_url=PAGE
        )
        action = self._wizard(self.ann).action_connect_github()
        self.assertEqual(
            (action["type"], action["url"], action["target"]),
            ("ir.actions.act_url", PAGE, "new"),
        )

    def test_github_not_connected_says_the_platforms_sentence(self):
        self._connect()
        said = "This repository is private. Connect GitHub in Odoo: Preferences, tab Pantalytics."
        self.platform.answers[platform.REPO_ADD_PATH] = (
            403,
            {"ok": False, "status": "github_not_connected", "message": said},
        )
        with self.assertRaises(UserError) as caught:
            self._wizard(self.ann).action_add()
        self.assertEqual(str(caught.exception.args[0]), said)
