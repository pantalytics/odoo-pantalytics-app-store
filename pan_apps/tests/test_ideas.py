# SPDX-License-Identifier: AGPL-3.0-or-later
"""Apps > Ideas in a real Odoo: the list read from the platform, Propose
with the similar round trip, Vote and the sentence a refusal shows, and a
copy that reads and never writes.

The platform is stood in for at `platform.call`, as in test_pan_apps.
"""

from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from ..models import platform
from .test_pan_apps import KEY, FakePlatform


def _idea(idea_id, title, **over):
    row = {
        "idea_id": idea_id,
        "title": title,
        "problem": "Part-time contracts need their own payslip.",
        "state": "voting",
        "votes": 2,
        "answer": None,
        "answer_due": "2026-12-31",
        "spec": None,
        "decline_reason": None,
        "proposed_at": "2026-12-03",
        "proposed_by_your_workspace": False,
    }
    row.update(over)
    return row


class IdeasPlatform(FakePlatform):
    """The store's stand-in, with the four idea routes."""

    def __init__(self, case):
        super().__init__(case)
        self.apps = []
        self.ideas = [_idea(1, "Payslips for part-timers")]
        self.voted = None

    def __call__(self, path, body, key=None, method="POST"):
        if path in self.answers or not path.startswith("/api/v1/apps/ideas/"):
            return super().__call__(path, body, key=key, method=method)
        self.calls.append((method, path, body, key))
        if path == platform.IDEAS_LIST_PATH:
            return 200, {"ideas": self.ideas, "voted_this_week_for": self.voted}
        if path == platform.IDEAS_VOTE_PATH:
            self.voted = body["idea_id"]
            return 200, {"voted": True, "idea": {"idea_id": body["idea_id"]}}
        if path == platform.IDEAS_PROPOSE_PATH:
            close = [i for i in self.ideas if "payslip" in body["title"].lower()]
            if close and not body["even_if_similar"]:
                return 200, {"proposed": False, "idea": None, "similar": close}
            new = _idea(
                len(self.ideas) + 1,
                body["title"],
                problem=body["problem"],
                state="proposed",
                votes=0,
                proposed_by_your_workspace=True,
                about=body.get("about"),
            )
            self.ideas.append(new)
            return 200, {"proposed": True, "idea": new, "similar": close}
        return 404, {}


@tagged("post_install", "-at_install")
class TestIdeas(TransactionCase):
    def setUp(self):
        super().setUp()
        self.platform = IdeasPlatform(self)
        for target, value in (
            ("odoo.addons.pan_apps.models.platform.call", self.platform),
            (
                "odoo.addons.pan_apps.models.platform.public_key",
                lambda: self.platform.public,
            ),
        ):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.Idea = self.env["pan.apps.idea"]
        self.uuid = self.env["ir.config_parameter"].sudo().get_param("database.uuid")
        self.env["pan.apps.link"].accept_key(KEY)

    def _last(self):
        return self.platform.calls[-1]

    # --- the list ---

    def test_opening_ideas_reads_the_list_from_the_platform(self):
        self.platform.ideas.append(
            _idea(2, "Helpdesk merge", state="declined", decline_reason="Odoo has it.")
        )
        action = self.Idea.action_open()
        self.assertEqual(action["res_model"], "pan.apps.idea")
        _m, path, body, key = self._last()
        self.assertEqual(
            (path, body, key), (platform.IDEAS_LIST_PATH, {"db_uuid": self.uuid}, KEY)
        )
        ideas = self.Idea.search([])
        self.assertEqual(ideas.mapped("idea_id"), [1, 2])
        self.assertEqual(ideas[1].decline_reason, "Odoo has it.")
        self.assertTrue(ideas[0].can_vote)
        self.assertFalse(ideas[1].can_vote)

    def test_an_idea_the_platform_no_longer_lists_leaves_the_screen(self):
        self.Idea.action_open()
        self.platform.ideas = []
        self.Idea.action_open()
        self.assertFalse(self.Idea.search([]))

    def test_not_connected_asks_to_connect(self):
        self.env["pan.apps.link"].current().action_disconnect()
        with self.assertRaisesRegex(UserError, "Connect this Odoo"):
            self.Idea.action_open()

    def test_the_menu_is_for_administrators(self):
        menu = self.env.ref("pan_apps.menu_pan_apps_ideas")
        self.assertEqual(menu.group_ids, self.env.ref("base.group_system"))

    # --- voting ---

    def test_vote_sends_the_idea_and_the_login_and_marks_it(self):
        self.Idea.action_open()
        idea = self.Idea.search([("idea_id", "=", 1)])
        action = idea.action_vote()
        _m, path, body, key = self.platform.calls[-2]
        self.assertEqual(path, platform.IDEAS_VOTE_PATH)
        self.assertEqual(
            body, {"db_uuid": self.uuid, "idea_id": 1, "login": self.env.user.login}
        )
        self.assertEqual(self._last()[1], platform.IDEAS_LIST_PATH)
        self.assertTrue(idea.voted_for)
        self.assertEqual(action["params"]["type"], "success")

    def test_a_refused_vote_shows_the_sentence(self):
        self.Idea.action_open()
        idea = self.Idea.search([("idea_id", "=", 1)])
        for status, code, sentence in (
            ("voted_this_week", 409, "already voted this week"),
            ("not_paying", 403, "paid plan"),
            ("closed", 409, "has closed"),
            ("staging", 403, "is a copy"),
            ("steward_unconfigured", 503, "not taking ideas"),
        ):
            self.platform.answers[platform.IDEAS_VOTE_PATH] = (code, {"status": status})
            with self.assertRaisesRegex(UserError, sentence):
                idea.action_vote()

    # --- proposing ---

    def test_propose_makes_the_idea_and_opens_it(self):
        self.Idea.action_open()
        wizard = self.env["pan.apps.idea.propose"].create(
            {
                "about": "new_app",
                "title": "Dutch payroll export",
                "problem": "For the accountant.",
            }
        )
        action = wizard.action_propose()
        _m, path, body, _k = self.platform.calls[-2]
        self.assertEqual(path, platform.IDEAS_PROPOSE_PATH)
        self.assertEqual(body["login"], self.env.user.login)
        self.assertFalse(body["even_if_similar"])
        new = self.Idea.browse(action["res_id"])
        self.assertEqual((new.title, new.state), ("Dutch payroll export", "proposed"))
        self.assertTrue(new.proposed_here)

    def test_a_close_idea_is_shown_and_asked_about_before_anything_is_made(self):
        self.Idea.action_open()
        wizard = self.env["pan.apps.idea.propose"].create(
            {
                "about": "new_app",
                "title": "Payslips for part timers",
                "problem": "Ours.",
            }
        )
        action = wizard.action_propose()
        self.assertEqual(
            (action["res_model"], action["res_id"]), (wizard._name, wizard.id)
        )
        self.assertTrue(wizard.asked)
        self.assertEqual(wizard.similar_ids.mapped("idea_id"), [1])
        self.assertEqual(len(self.platform.ideas), 1)
        action = wizard.action_propose_anyway()
        self.assertTrue(self._last_propose()["even_if_similar"])
        self.assertEqual(len(self.platform.ideas), 2)
        self.assertEqual(self.Idea.browse(action["res_id"]).idea_id, 2)

    def _last_propose(self):
        return [
            b
            for _m, p, b, _k in self.platform.calls
            if p == platform.IDEAS_PROPOSE_PATH
        ][-1]

    def test_a_refused_proposal_shows_the_sentence(self):
        self.platform.answers[platform.IDEAS_PROPOSE_PATH] = (422, {"status": "title"})
        wizard = self.env["pan.apps.idea.propose"].create(
            {"about": "new_app", "title": "Pay", "problem": "x"}
        )
        with self.assertRaisesRegex(UserError, "5 to 120 characters"):
            wizard.action_propose()

    # --- a copy ---

    def test_a_copy_reads_but_never_proposes_or_votes(self):
        self.Idea.action_open()
        self.env["ir.config_parameter"].sudo().set_param(
            "database.is_neutralized", True
        )
        idea = self.Idea.search([("idea_id", "=", 1)])
        calls = len(self.platform.calls)
        with self.assertRaisesRegex(UserError, "is a copy"):
            idea.action_vote()
        with self.assertRaisesRegex(UserError, "is a copy"):
            self.Idea.action_propose()
        self.assertEqual(len(self.platform.calls), calls)
        self.Idea.action_open()
        self.assertEqual(self._last()[1], platform.IDEAS_LIST_PATH)

    # --- what an idea is about ---

    def _store_app(self, state="installed"):
        """A Pantalytics app the store installed here."""
        return self.env["ir.module.module"].create(
            {
                "name": "pan_style_pro_test",
                "shortdesc": "Style Pro",
                "state": state,
                "pan_store_key": "style_pro",
            }
        )

    def test_about_offers_installed_store_apps_something_new_and_odoo(self):
        self._store_app()
        self.env["ir.module.module"].create(
            {
                "name": "pan_not_here_test",
                "shortdesc": "Not here",
                "state": "uninstalled",
                "pan_store_key": "not_here",
            }
        )
        Wizard = self.env["pan.apps.idea.propose"]
        choices = Wizard._fields["about"]._description_selection(self.env)
        self.assertEqual(
            choices,
            [
                ("style_pro", "Style Pro"),
                ("new_app", "Something new"),
                ("odoo_community", "Odoo itself"),
            ],
        )

    def test_propose_sends_about(self):
        self._store_app()
        self.Idea.action_open()
        wizard = self.env["pan.apps.idea.propose"].create(
            {"about": "style_pro", "title": "Darker sidebar", "problem": "Too bright."}
        )
        wizard.action_propose()
        self.assertEqual(self._last_propose()["about"], "style_pro")
        new = self.Idea.search([("title", "=", "Darker sidebar")])
        self.assertEqual(new.about, "style_pro")

    def test_the_list_shows_about_and_not_sorted_for_older_ideas(self):
        self.platform.ideas += [
            _idea(2, "Faster kanban", about="odoo_community"),
            _idea(3, "Fleet tyres", about="new_app", about_label="A new app"),
            _idea(
                4,
                "Upstream thing",
                about="odoo_community",
                about_label="Odoo Community",
                answer="upstream",
                upstream_url="https://github.com/odoo/odoo/issues/1",
            ),
        ]
        self.Idea.action_open()
        by_id = {i.idea_id: i for i in self.Idea.search([])}
        self.assertEqual(by_id[1].about_label, "Not sorted")
        self.assertFalse(by_id[1].about)
        self.assertEqual(by_id[2].about_label, "Odoo itself")
        # The platform's own words for these two give way to the filters'.
        self.assertEqual(by_id[3].about_label, "Something new")
        self.assertEqual(by_id[4].about_label, "Odoo itself")
        self.assertEqual(by_id[4].answer, "upstream")
        self.assertEqual(by_id[4].upstream_url, "https://github.com/odoo/odoo/issues/1")

    def test_the_list_filters_and_groups_by_about(self):
        self.platform.ideas += [
            _idea(2, "Faster kanban", about="odoo_community"),
            _idea(3, "Darker sidebar", about="style_pro", about_label="Style Pro"),
        ]
        self.Idea.action_open()
        search = self.env.ref("pan_apps.pan_apps_idea_view_search")
        arch = search.arch
        for name in ("about_app", "about_new", "about_odoo", "about_none", "by_about"):
            self.assertIn(f'name="{name}"', arch)
        self.assertIn(
            'name="about_label"', self.env.ref("pan_apps.pan_apps_idea_view_list").arch
        )
        odoo = self.Idea.search([("about", "=", "odoo_community")])
        self.assertEqual(odoo.mapped("idea_id"), [2])
        apps = self.Idea.search(
            [("about", "!=", False), ("about", "not in", ("new_app", "odoo_community"))]
        )
        self.assertEqual(apps.mapped("idea_id"), [3])
        self.assertEqual(
            self.Idea.search([("about", "=", False)]).mapped("idea_id"), [1]
        )
        groups = self.Idea._read_group([], ["about_label"], ["__count"])
        self.assertEqual(
            sorted(label for label, _count in groups),
            ["Not sorted", "Odoo itself", "Style Pro"],
        )

    def test_suggest_an_idea_on_a_store_app_opens_the_dialog_prefilled(self):
        module = self._store_app()
        action = module.action_pan_suggest_idea()
        self.assertEqual(action["res_model"], "pan.apps.idea.propose")
        self.assertEqual(action["context"]["default_about"], "style_pro")
        wizard = (
            self.env["pan.apps.idea.propose"]
            .with_context(**action["context"])
            .create({"title": "Darker sidebar", "problem": "Too bright."})
        )
        self.assertEqual(wizard.about, "style_pro")
        form = self.env.ref("pan_apps.module_form").arch
        self.assertIn('name="action_pan_suggest_idea"', form)
        self.assertIn("Suggest an idea", form)
