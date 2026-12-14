# SPDX-License-Identifier: LGPL-3.0-or-later
"""Apps > Find more apps: the search route of the open store, asked with
the key, its answer as the screen shows it, and every refusal a sentence.

The platform is stood in for at `platform.call`, as in test_pan_apps.
"""

from unittest.mock import patch

from odoo import release
from odoo.exceptions import AccessError
from odoo.tests import HttpCase, tagged

from ..models import platform
from ..models.link import REFUSALS, SEARCH_CONNECT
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

    def __call__(self, path, body, key=None, method="POST", timeout=None):
        if path != platform.SEARCH_PATH or path in self.answers:
            return super().__call__(path, body, key=key, method=method)
        self.calls.append((method, path, body, key))
        return 200, {"results": self.found.get(body["q"], self.found[""])}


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
            (500, {}, "Pantalytics answered HTTP 500."),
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
        # As for every store call: the refusal is undone with the call.
        self.assertEqual(link.status, "active")

    def test_no_answer_is_a_sentence(self):
        self._connect()

        def down(*args, **kwargs):
            raise platform.PlatformError("Pantalytics did not answer: timeout")

        with patch("odoo.addons.pan_apps.models.platform.call", down):
            got = self.Link.search_store("queue")
        self.assertEqual(got["message"], "Pantalytics did not answer: timeout")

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
        with self.assertRaises(AccessError):
            self.Link.with_user(user).search_store("queue")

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
class TestStoreSearchTour(HttpCase):
    def setUp(self):
        super().setUp()
        _stand_in(self)
        self.env["pan.apps.link"].accept_key(KEY)

    def test_find_more_apps(self):
        self.start_tour("/odoo/find-apps", "pan_apps_store_search", login="admin")
