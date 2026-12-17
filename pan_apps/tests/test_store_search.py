# SPDX-License-Identifier: LGPL-3.0-or-later
"""Apps > Find More Apps: the search route of the open store, asked with
the key, its answer as the screen shows it, and every refusal a sentence.

The platform is stood in for at `platform.call`, as in test_pan_apps.
"""

from unittest.mock import patch

from odoo import release
from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, tagged

from ..models import platform
from ..models.link import REFUSALS, SEARCH_CONNECT
from ..models.link_store import REPLAN, STORE_REFUSALS
from .test_pan_apps import KEY, FakePlatform, PanAppsCase


def _result(module, name, **over):
    row = {
        "module": module,
        "name": name,
        "summary": "",
        "author": "",
        "source": "oca",
        "label": "OCA",
        "recommended": False,
        "license": "LGPL-3",
        "version": "19.0.1.0.0",
        "price": "Free",
        "url": f"https://github.com/OCA/queue/tree/19.0/{module}",
        "repo": "https://github.com/OCA/queue",
        "branch": "19.0",
        "status": "",
        "installed": False,
        "installable": True,
        "note": "",
    }
    row.update(over)
    return row


class SearchPlatform(FakePlatform):
    """The stand-in, with the search route: `queue` finds Job Queue, any
    other text Mail Pro (as `base`, so the test Odoo has it installed)."""

    def __init__(self, case):
        super().__init__(case)
        self.found = {
            "queue": [_result("queue_job", "Job Queue")],
            "": [
                _result(
                    "base",
                    "Mail Pro",
                    source="ours",
                    label="Pantalytics",
                    recommended=True,
                )
            ],
        }
        # What the search says about installing here; None leaves it out,
        # as an older platform does.
        self.can_install = None
        self.install_answer = {"status": "ok", "installing": True}
        # How the host's install goes (the status route).
        self.status_answer = (200, {"state": "attaching", "reason": ""})
        # The plan's name; the platform sends the technical name when its
        # index has none.
        self.plan_name = "Job Queue"

    def plan(self, module):
        return {
            "result": _result(module, self.plan_name),
            "plan": {
                "ok": True,
                "install": [module],
                "missing": [],
                "enterprise": [],
                "conflicts": [],
                "unverified": [],
                "note": "",
            },
            "adds": [
                {
                    "repo": "https://github.com/OCA/queue",
                    "branch": "19.0",
                    "modules": [module],
                    "short": "OCA/queue",
                }
            ],
            "edition": "community",
            "unreviewed": True,
            "paid": False,
            "can_install": True,
        }

    def __call__(self, path, body, key=None, method="POST", timeout=None):
        stored = (
            platform.SEARCH_PATH,
            platform.STORE_PLAN_PATH,
            platform.STORE_INSTALL_PATH,
            platform.STORE_STATUS_PATH,
        )
        if path not in stored or path in self.answers:
            return super().__call__(path, body, key=key, method=method)
        self.calls.append((method, path, body, key))
        if path == platform.STORE_PLAN_PATH:
            return 200, self.plan(body["module"])
        if path == platform.STORE_INSTALL_PATH:
            return 200, self.install_answer
        if path == platform.STORE_STATUS_PATH:
            return self.status_answer
        answer = {"results": self.found.get(body["q"], self.found[""])}
        if self.can_install is not None:
            answer["can_install"] = self.can_install
        return 200, answer


def _stand_in(case):
    case.platform = SearchPlatform(case)
    for target, value in (
        ("odoo.addons.pan_apps.models.platform.call", case.platform),
        (
            "odoo.addons.pan_apps.models.platform.public_key",
            lambda: case.platform.public,
        ),
    ):
        patcher = patch(target, value)
        patcher.start()
        case.addCleanup(patcher.stop)


@tagged("post_install", "-at_install")
class TestStoreSearch(PanAppsCase):
    def setUp(self):
        super().setUp()
        _stand_in(self)

    def test_not_connected_says_connect_first_and_asks_nothing(self):
        answer = self.Link.search_store("queue")
        self.assertEqual(answer["results"], [])
        self.assertEqual(answer["message"], SEARCH_CONNECT)
        self.assertTrue(answer["connect"])
        self.assertNotIn(platform.SEARCH_PATH, self.platform.paths())

    def test_search_asks_with_the_key_in_the_query(self):
        self._connect()
        answer = self.Link.search_store("  queue ", sources=["oca", 3])
        self.assertEqual(answer["message"], "")
        method, path, body, key = self.platform.calls[-1]
        self.assertEqual((method, path, key), ("GET", platform.SEARCH_PATH, KEY))
        self.assertEqual(
            body,
            {
                "db_uuid": self.uuid,
                "series": release.major_version,
                "q": "queue",
                "limit": 50,
                "source": ["oca"],
            },
        )
        (row,) = answer["results"]
        self.assertEqual(
            (row["module"], row["label"], row["installable"], row["installed"]),
            ("queue_job", "OCA", True, False),
        )
        self.assertTrue(answer["panel_url"].endswith("/admin/instances"))
        # An older platform does not say: then this screen does not install.
        self.assertIs(answer["can_install"], False)

    def test_can_install_is_passed_through(self):
        self._connect()
        for said, got in ((True, True), (False, False), ("yes", False)):
            self.platform.can_install = said
            self.assertIs(self.Link.search_store("queue")["can_install"], got)

    def test_a_priced_result_is_paid(self):
        self._connect()
        self.platform.found["x"] = [
            _result("free_one", "Free one"),
            _result("priced", "Priced", price="EUR 20"),
            _result("flagged", "Flagged", price="", paid=True),
            _result("zero", "Zero", price="EUR 0.00"),
        ]
        rows = {
            row["module"]: row["paid"] for row in self.Link.search_store("x")["results"]
        }
        self.assertEqual(
            rows, {"free_one": False, "priced": True, "flagged": True, "zero": False}
        )

    def test_modules_on_this_odoo_are_marked_installed(self):
        self._connect()
        (row,) = self.Link.search_store("mail")["results"]
        self.assertEqual(row["module"], "base")
        self.assertTrue(row["installed"])
        self.assertTrue(row["recommended"])

    def test_a_link_that_is_not_a_web_page_is_dropped(self):
        self._connect()
        self.platform.found["x"] = [
            _result("evil", 7, url="javascript:alert(1)"),
            {"name": "no module"},
            "not a row",
        ]
        (row,) = self.Link.search_store("x")["results"]
        self.assertEqual((row["url"], row["name"]), ("", "evil"))

    def test_refusals_are_sentences(self):
        link = self._connect()
        for code, answer, sentence in (
            (429, {"status": "too_soon"}, REFUSALS["too_soon"]),
            (403, {"status": "staging"}, REFUSALS["staging"]),
            (
                500,
                {},
                "Pantalytics could not do this right now. Try again in a few minutes.",
            ),
        ):
            self.platform.answers[platform.SEARCH_PATH] = (code, answer)
            got = self.Link.search_store("queue")
            self.assertEqual((got["results"], got["message"]), ([], sentence))
        self.assertEqual(link.status, "active")

    def test_a_refused_key_is_a_sentence_and_marks_the_link(self):
        link = self._connect()
        self.platform.answers[platform.SEARCH_PATH] = (401, {})
        got = self.Link.search_store("queue")
        self.assertEqual(got["message"], REFUSALS["invalid"])
        # The key is dead: Settings offers Connect at once, and so does
        # this screen.
        self.assertTrue(got["connect"])
        self.assertEqual(link.status, "invalid")

    def test_no_answer_is_a_sentence(self):
        self._connect()

        def down(*args, **kwargs):
            raise platform.PlatformError(platform.NO_ANSWER)

        with patch("odoo.addons.pan_apps.models.platform.call", down):
            got = self.Link.search_store("queue")
        self.assertEqual(got["message"], platform.NO_ANSWER)

    def test_a_copy_asks_nothing(self):
        self._connect()
        self.params.set_param("database.is_neutralized", "1")
        got = self.Link.search_store("queue")
        self.assertEqual(got["message"], REFUSALS["staging"])
        self.assertNotIn(platform.SEARCH_PATH, self.platform.paths())

    def test_only_an_administrator_searches(self):
        user = self.env["res.users"].create(
            {
                "name": "Clerk",
                "login": "pan_clerk",
                "groups_id": [(6, 0, [self.env.ref("base.group_user").id])],
            }
        )
        self._connect()
        answer = self.Link.with_user(user).search_store("queue")
        self.assertEqual(answer["message"], "Ask an administrator to add apps.")
        self.assertTrue(answer["final"])  # no Try again
        self.assertNotIn(platform.SEARCH_PATH, self.platform.paths())

    def test_the_screen_is_in_the_backend_bundle(self):
        bundle = self.env["ir.qweb"]._get_asset_bundle("web.assets_backend", css=False)
        (script,) = [
            js
            for js in bundle.javascripts
            if js.url == "/pan_apps/static/src/store_search/store_search.js"
        ]
        self.assertIn('"pan_apps.store_search"', script.content)
        self.assertIn("pan_apps.StoreSearch", bundle.generate_xml_bundle())


@tagged("post_install", "-at_install")
class TestStoreInstall(PanAppsCase):
    """Install from Find More Apps: the plan, the install, the poll."""

    def setUp(self):
        super().setUp()
        # The marker of an install under way is written in a cursor of its
        # own: here that cursor wraps the test's, so nothing is committed.
        self.registry.enter_test_mode(self.cr)
        self.addCleanup(self.registry.leave_test_mode)
        _stand_in(self)

    def _module_class(self):
        return type(self.env["ir.module.module"])

    def test_the_plan_is_asked_with_the_key_and_sent_as_text(self):
        self._connect()
        answer = self.Link.store_plan("queue_job")
        method, path, body, key = self.platform.calls[-1]
        self.assertEqual(
            (method, path, body, key),
            (
                "POST",
                platform.STORE_PLAN_PATH,
                {"db_uuid": self.uuid, "module": "queue_job"},
                KEY,
            ),
        )
        self.assertEqual(answer["module"], "queue_job")
        self.assertEqual(answer["plan"]["install"], ["queue_job"])
        self.assertEqual(
            answer["adds"],
            [
                {
                    "repo": "https://github.com/OCA/queue",
                    "branch": "19.0",
                    "modules": ["queue_job"],
                    "short": "OCA/queue",
                }
            ],
        )
        self.assertEqual(answer["result"]["name"], "Job Queue")
        self.assertTrue(answer["unreviewed"])
        self.assertTrue(answer["can_install"])
        self.assertFalse(answer["blocked"])
        self.assertEqual(answer["state"], "")

    def test_the_plan_is_sanitized(self):
        self._connect()
        self.platform.answers[platform.STORE_PLAN_PATH] = (
            200,
            {
                "result": {"module": "x", "name": "X", "url": "javascript:alert(1)"},
                "plan": {
                    "ok": "yes",
                    "install": ["x", 3, {"module": "y"}, None],
                    "missing": [{"name": "gone"}],
                    "enterprise": "account_accountant",
                    "conflicts": [],
                    "unverified": [],
                    "note": 42,
                    "extra": "<script>",
                },
                "adds": [
                    {"repo": "file:///etc/passwd", "branch": "19.0", "short": "evil"},
                    {"repo": "javascript:alert(1)"},
                    "not an add",
                ],
                "edition": ["community"],
                "unreviewed": "true",
                "paid": 1,
                "can_install": "true",
            },
        )
        answer = self.Link.store_plan("x")
        self.assertEqual(
            answer["plan"],
            {
                "ok": False,
                "install": ["x", "y"],
                "missing": ["gone"],
                "enterprise": [],
                "conflicts": [],
                "unverified": [],
                "note": "",
            },
        )
        self.assertEqual(
            answer["adds"],
            [{"repo": "", "branch": "19.0", "modules": [], "short": "evil"}],
        )
        self.assertEqual(answer["result"]["url"], "")
        self.assertEqual(
            (answer["edition"], answer["unreviewed"], answer["paid"]),
            ("", False, False),
        )
        self.assertFalse(answer["can_install"])
        self.assertTrue(answer["blocked"])

    def test_a_plan_with_a_blocker_is_blocked(self):
        self._connect()
        for blocker in ("missing", "enterprise", "conflicts"):
            answer = self.platform.plan("queue_job")
            answer["plan"][blocker] = ["something"]
            self.platform.answers[platform.STORE_PLAN_PATH] = (200, answer)
            self.assertTrue(self.Link.store_plan("queue_job")["blocked"], blocker)

    def test_an_unreadable_plan_is_a_sentence(self):
        self._connect()
        self.platform.answers[platform.STORE_PLAN_PATH] = (200, {"plan": "no"})
        with self.assertRaisesRegex(UserError, "cannot read"):
            self.Link.store_plan("queue_job")

    def test_a_bad_module_name_asks_nothing(self):
        self._connect()
        for name in ("", "queue job", "../etc", "a" * 65, None, 7, "queue-job"):
            with self.assertRaises(UserError):
                self.Link.store_plan(name)
            with self.assertRaises(UserError):
                self.Link.store_install(name)
            with self.assertRaises(UserError):
                self.Link.store_module_state(name)
        self.assertNotIn(platform.STORE_PLAN_PATH, self.platform.paths())
        self.assertNotIn(platform.STORE_INSTALL_PATH, self.platform.paths())
        # Upper case is a module name all the same.
        self.Link.store_plan("Queue_Job")

    def test_refusals_are_the_screens_sentences(self):
        self._connect()
        cases = (
            (404, {"status": "store_gone"}, STORE_REFUSALS["store_gone"]),
            (400, {"status": "bad_request"}, STORE_REFUSALS["bad_request"]),
            (429, {"status": "too_soon"}, REFUSALS["too_soon"]),
            (403, {"status": "staging"}, REFUSALS["staging"]),
            (403, {"status": "not_hosted"}, REFUSALS["not_hosted"]),
            (409, {"status": "store_confirm"}, STORE_REFUSALS["store_confirm"]),
            (409, {"status": "store_plan"}, STORE_REFUSALS["store_plan"]),
            (429, {"status": "limited"}, STORE_REFUSALS["limited"]),
            (409, {"status": "busy"}, STORE_REFUSALS["busy"]),
            (502, {"status": "host_error"}, REFUSALS["host_error"]),
            (502, {"status": "host_refused"}, REFUSALS["host_refused"]),
            (
                500,
                {},
                "Pantalytics could not do this right now. Try again in a few minutes.",
            ),
        )
        for code, answer, sentence in cases:
            if answer.get("status") in REPLAN:
                # The install answers these with a fresh plan (test_store_robust).
                self.platform.answers[platform.STORE_PLAN_PATH] = (code, answer)
                with self.assertRaises(UserError) as caught:
                    self.Link.store_plan("queue_job")
                self.assertEqual(caught.exception.args[0], sentence)
                continue
            for path, call in (
                (platform.STORE_PLAN_PATH, lambda: self.Link.store_plan("queue_job")),
                (
                    platform.STORE_INSTALL_PATH,
                    lambda: self.Link.store_install("queue_job"),
                ),
            ):
                self.platform.answers[path] = (code, answer)
                with self.assertRaises(UserError) as caught:
                    call()
                self.assertEqual(caught.exception.args[0], sentence)
        for sentence in STORE_REFUSALS.values():
            self.assertNotIn("\u2014", sentence)

    def test_not_connected_or_a_copy_asks_nothing(self):
        with self.assertRaisesRegex(UserError, "Connect this Odoo"):
            self.Link.store_plan("queue_job")
        self._connect()
        self.params.set_param("database.is_neutralized", "1")
        with self.assertRaises(UserError) as caught:
            self.Link.store_install("queue_job")
        self.assertEqual(caught.exception.args[0], REFUSALS["staging"])
        self.assertNotIn(platform.STORE_INSTALL_PATH, self.platform.paths())

    def test_the_host_installs_and_the_screen_waits(self):
        self._connect()
        answer = self.Link.store_install("queue_job", unreviewed_ok=True)
        self.assertTrue(answer["installing"])
        self.assertIn("Installed", answer["message"])
        _m, path, body, key = self.platform.calls[-1]
        self.assertEqual(
            (path, body, key),
            (
                platform.STORE_INSTALL_PATH,
                {"db_uuid": self.uuid, "module": "queue_job", "unreviewed_ok": True},
                KEY,
            ),
        )
        self.Link.store_install("queue_job", unreviewed_ok="yes")
        self.assertIs(self.platform.calls[-1][2]["unreviewed_ok"], False)

    def test_code_on_the_addons_path_is_installed_here(self):
        self._connect()
        self.platform.install_answer = {"status": "ok", "local": True}
        Module = self._module_class()
        done = []

        def install(records):
            done.append(records.mapped("name"))
            return {"type": "ir.actions.client", "tag": "reload"}

        with (
            patch.object(Module, "update_list", autospec=True) as update_list,
            patch.object(Module, "button_immediate_install", install),
        ):
            action = self.Link.store_install("crm")
        # Odoo knows crm: no Update Apps List (test_store_robust).
        update_list.assert_not_called()
        self.assertEqual(done, [["crm"]])
        self.assertEqual(action["tag"], "reload")

    def test_code_odoo_cannot_find_is_a_sentence(self):
        self._connect()
        self.platform.install_answer = {"status": "ok", "local": True}
        Module = self._module_class()
        with (
            patch.object(Module, "update_list", autospec=True),
            patch.object(Module, "button_immediate_install") as install,
            self.assertRaisesRegex(UserError, "still being added"),
        ):
            self.Link.store_install("pan_no_such_module")
        install.assert_not_called()

    def test_an_installed_module_is_not_installed_again(self):
        self._connect()
        self.platform.install_answer = {"status": "ok", "local": True}
        Module = self._module_class()
        with (
            patch.object(Module, "update_list", autospec=True),
            patch.object(Module, "button_immediate_install") as install,
        ):
            action = self.Link.store_install("base")
        install.assert_not_called()
        self.assertEqual(action["tag"], "reload")

    def test_an_answer_that_says_neither_is_a_sentence(self):
        self._connect()
        self.platform.install_answer = {"status": "ok"}
        with self.assertRaisesRegex(UserError, "cannot read"):
            self.Link.store_install("queue_job")

    def test_the_module_state_is_polled(self):
        self.assertEqual(self.Link.store_module_state("base"), "installed")
        self.assertEqual(self.Link.store_module_state("pan_no_such_module"), "")

    def test_only_an_administrator_installs(self):
        self._connect()
        user = self.env["res.users"].create(
            {
                "name": "Clerk",
                "login": "pan_clerk_install",
                "groups_id": [(6, 0, [self.env.ref("base.group_user").id])],
            }
        )
        Link = self.Link.with_user(user)
        for call in (
            lambda: Link.store_plan("queue_job"),
            lambda: Link.store_install("queue_job"),
            lambda: Link.store_module_state("base"),
        ):
            with self.assertRaises(AccessError):
                call()
        self.assertNotIn(platform.STORE_PLAN_PATH, self.platform.paths())
        self.assertNotIn(platform.STORE_INSTALL_PATH, self.platform.paths())


@tagged("post_install", "-at_install")
class TestStoreSearchTour(HttpCase):
    def setUp(self):
        super().setUp()
        _stand_in(self)
        self.env["pan.apps.link"].accept_key(KEY)

    def test_find_more_apps(self):
        self.start_tour("/odoo/find-apps", "pan_apps_store_search", login="admin")

    def test_install_from_find_more_apps(self):
        self.platform.can_install = True
        # The dialog says the name the row showed, not the plan's module name.
        self.platform.plan_name = "queue_job"
        self.start_tour("/odoo/find-apps", "pan_apps_store_install", login="admin")
        self.assertIn(
            (
                "POST",
                platform.STORE_INSTALL_PATH,
                {
                    "db_uuid": self.env["pan.apps.link"]._db_uuid(),
                    "module": "queue_job",
                    "unreviewed_ok": True,
                },
                KEY,
            ),
            self.platform.calls,
        )
        # The first Install, before the box was ticked, sent nothing.
        self.assertEqual(self.platform.paths().count(platform.STORE_INSTALL_PATH), 1)
