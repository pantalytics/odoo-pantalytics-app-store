# SPDX-License-Identifier: LGPL-3.0-or-later
"""Apps > Ideas in a real Odoo: the list read from the platform, Propose
with the similar round trip, Vote and the sentence a refusal shows, and a
copy that reads and never writes.

The platform is stood in for at `platform.call`, as in test_pan_apps.
"""

from unittest.mock import patch

from odoo.exceptions import RedirectWarning, UserError
from odoo.service.model import call_kw
from odoo.tests import TransactionCase, tagged

from ..models import platform
from .test_pan_apps import KEY, FakePlatform, _app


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

    def __call__(self, path, body, key=None, method="POST", timeout=None, address=None):
        if path in self.answers or not path.startswith("/api/v1/apps/ideas/"):
            return super().__call__(path, body, key=key, method=method)
        self.calls.append((method, path, body, key))
        if path == platform.IDEAS_LIST_PATH:
            return 200, {"ideas": self.ideas, "voted_this_week_for": self.voted}
        if path == platform.IDEAS_VOTE_PATH:
            if self.voted is not None:
                return 409, {"status": "voted_this_week"}
            self.voted = body["idea_id"]
            return 200, {"voted": True, "idea": {"idea_id": body["idea_id"]}}
        if path == platform.IDEAS_PROPOSE_PATH:
            # The platform's rule (apps/idea_about.py): an app key from the
            # store, `new_app` or `odoo_community`, else 422 `about`.
            keys = {a["key"] for a in self.apps} | {"new_app", "odoo_community"}
            if body.get("about") not in keys:
                return 422, {"status": "about"}
            title = body["title"].strip().casefold()
            close = [
                i
                for i in self.ideas
                if "payslip" in title or i["title"].strip().casefold() == title
            ]
            if close and not body["even_if_similar"]:
                return 200, {"proposed": False, "idea": None, "similar": close}
            new = _idea(
                len(self.ideas) + 1,
                body["title"],
                problem=body["problem"],
                state="proposed",
                votes=0,
                proposed_by_your_workspace=True,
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

    def test_not_connected_opens_the_list_that_says_to_connect(self):
        self.env["pan.apps.link"].current().action_disconnect()
        calls = len(self.platform.calls)
        action = self.Idea.action_open()
        self.assertEqual(action["res_model"], "pan.apps.idea")
        self.assertIn("Not Connected", action["help"])
        self.assertEqual(len(self.platform.calls), calls)
        with self.assertRaisesRegex(RedirectWarning, "Not connected"):
            self.Idea.action_propose()

    def test_no_answer_still_opens_the_list_it_has(self):
        self.Idea.action_open()
        self.platform.answers[platform.IDEAS_LIST_PATH] = (502, {})
        action = self.Idea.action_open()
        self.assertEqual(action["tag"], "display_notification")
        self.assertEqual(action["params"]["type"], "warning")
        self.assertEqual(action["params"]["next"]["res_model"], "pan.apps.idea")
        self.assertEqual(self.Idea.search([]).mapped("idea_id"), [1])

    def test_reading_the_same_list_again_writes_nothing(self):
        self.Idea.action_open()
        Model = type(self.Idea)
        with patch.object(Model, "write", autospec=True) as write:
            self.Idea.action_open()
        write.assert_not_called()
        self.platform.ideas[0]["votes"] = 3
        self.Idea.action_open()
        self.assertEqual(self.Idea.search([]).votes, 3)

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

    def test_a_vote_odoo_sends_again_reads_as_counted(self):
        """Odoo replays a request that met another tab's write: the vote of
        the first try counted, so the second must not say it was refused."""
        self.Idea.action_open()
        idea = self.Idea.search([("idea_id", "=", 1)])
        idea.action_vote()
        action = idea.action_vote()
        self.assertEqual(action["params"]["type"], "success")
        self.platform.ideas.append(_idea(2, "Helpdesk merge"))
        self.Idea.action_open()
        other = self.Idea.search([("idea_id", "=", 2)])
        with self.assertRaisesRegex(UserError, "Already voted this week"):
            other.action_vote()

    def test_a_refused_vote_shows_the_sentence(self):
        self.Idea.action_open()
        idea = self.Idea.search([("idea_id", "=", 1)])
        for status, code, sentence in (
            ("voted_this_week", 409, "Already voted this week"),
            ("not_paying", 403, "paid plan"),
            ("closed", 409, "is closed"),
            ("staging", 403, "staging database"),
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
        self.assertEqual(body["about"], "new_app")
        self.assertEqual(body["login"], self.env.user.login)
        self.assertFalse(body["even_if_similar"])
        new = self.Idea.browse(action["res_id"])
        self.assertEqual((new.title, new.state), ("Dutch payroll export", "proposed"))
        self.assertTrue(new.proposed_here)

    def test_a_close_idea_is_shown_and_asked_about_before_anything_is_made(self):
        self.Idea.action_open()
        wizard = self.env["pan.apps.idea.propose"].create(
            {
                "about": "odoo_community",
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

    def test_a_proposal_odoo_sends_again_opens_the_idea_it_made(self):
        self.Idea.action_open()
        values = {
            "about": "new_app",
            "title": "Dutch payroll export",
            "problem": "For the accountant.",
        }
        Propose = self.env["pan.apps.idea.propose"]
        first = Propose.create(values).action_propose()
        again = Propose.create(values).action_propose()
        self.assertEqual(again["res_model"], "pan.apps.idea")
        self.assertEqual(again["res_id"], first["res_id"])
        self.assertEqual(len(self.platform.ideas), 2)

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
        for status, code, sentence in (
            ("about", 422, "Fill in About"),
            ("steward_unconfigured", 503, "not available yet"),
        ):
            self.platform.answers[platform.IDEAS_PROPOSE_PATH] = (
                code,
                {"status": status},
            )
            with self.assertRaisesRegex(UserError, sentence):
                wizard.action_propose()

    def test_about_offers_our_apps_then_a_new_app_and_odoo(self):
        self.platform.apps = [_app()]
        self.env["ir.module.module"]._pan_sync()
        Propose = self.env["pan.apps.idea.propose"]
        keys = [key for key, _label in Propose._about_choices()]
        self.assertIn("style_pro", keys)
        self.assertEqual(keys[-2:], ["new_app", "odoo_community"])
        self.Idea.action_open()
        wizard = Propose.create(
            {"about": "style_pro", "title": "Darker sidebar", "problem": "Too bright."}
        )
        wizard.action_propose()
        self.assertEqual(self._last_propose()["about"], "style_pro")

    def test_the_header_buttons_work_as_buttons(self):
        """A list header button sends the selection as `ids`, like Odoo's
        call_button: Propose must take it."""
        action = call_kw(self.Idea, "action_propose", [[]], {})
        self.assertEqual(action["res_model"], "pan.apps.idea.propose")
        self.Idea.action_open()
        action = call_kw(self.Idea, "action_refresh", [[]], {})
        self.assertEqual(action["tag"], "reload")

    # --- a copy ---

    def test_a_copy_reads_but_never_proposes_or_votes(self):
        self.Idea.action_open()
        self.env["ir.config_parameter"].sudo().set_param(
            "database.is_neutralized", True
        )
        idea = self.Idea.search([("idea_id", "=", 1)])
        calls = len(self.platform.calls)
        with self.assertRaisesRegex(UserError, "staging database"):
            idea.action_vote()
        with self.assertRaisesRegex(UserError, "staging database"):
            self.Idea.action_propose()
        self.assertEqual(len(self.platform.calls), calls)
        self.Idea.action_open()
        self.assertEqual(self._last()[1], platform.IDEAS_LIST_PATH)
