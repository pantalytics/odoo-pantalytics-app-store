# SPDX-License-Identifier: LGPL-3.0-or-later
"""Install from Find More Apps when things go wrong: no answer, a slow
host, a page reloaded while the host installs, a refusal that needs a
fresh plan, and every answer of the platform's contract
(pan_apps_store_contract.json, written by the platform's own tests).
"""

import json
import os
from datetime import timedelta
from unittest.mock import patch

import requests

from odoo import SUPERUSER_ID, api, fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from ..models import platform
from ..models.link_store import STORE_REFUSALS
from .test_pan_apps import KEY, PanAppsCase
from .test_store_search import _result, _stand_in

#: platform.call itself, before any test stands in for it.
REAL_CALL = platform.call

CONTRACT = os.path.join(os.path.dirname(__file__), "pan_apps_store_contract.json")

#: Every status the store routes send, and the HTTP code they come with.
STORE_STATUSES = {
    "store_gone": 404,
    "store_confirm": 409,
    "store_plan": 409,
    "store_unavailable": 503,
    "bad_request": 400,
    "too_soon": 429,
    "staging": 403,
    "not_hosted": 409,
    "revoked": 403,
    "wrong_database": 403,
    "limited": 429,
    "busy": 409,
    "host_unreachable": 502,
    "host_refused": 502,
}

#: Refusals about one module's install: the search never sends them.
INSTALL_ONLY = ("store_gone", "store_confirm", "store_plan")


def _contract():
    with open(CONTRACT, encoding="utf-8") as handle:
        return json.load(handle)


class StoreCase(PanAppsCase):
    def setUp(self):
        super().setUp()
        # The marker of an install under way is written in a cursor of its
        # own: here that cursor wraps the test's, so the test sees it.
        self.registry.enter_test_mode(self.cr)
        self.addCleanup(self.registry.leave_test_mode)
        _stand_in(self)
        self.link = self._connect()

    def _pending(self):
        """{module: the row} of every marker, fresh or not."""
        rows = self.env["pan.apps.store.pending"].sudo().search([])
        return {row.module: row for row in rows}

    def _mark(self, module, minutes_ago=0, asked_seconds_ago=None):
        """A marker as an earlier request left it."""
        now = fields.Datetime.now()
        asked = (
            now - timedelta(seconds=asked_seconds_ago)
            if asked_seconds_ago is not None
            else False
        )
        self.env["pan.apps.store.pending"].sudo().create(
            {
                "module": module,
                "started": now - timedelta(minutes=minutes_ago),
                "status_asked": asked,
            }
        )

    def _module_class(self):
        return type(self.env["ir.module.module"])


@tagged("post_install", "-at_install")
class TestNoAnswer(StoreCase):
    """What a person reads when Pantalytics does not answer."""

    def _requests_raise(self, error):
        return (
            patch.object(platform, "call", REAL_CALL),
            patch.object(platform.requests, "request", side_effect=error),
        )

    def test_no_connection_is_a_plain_sentence_and_logged(self):
        raw = "HTTPSConnectionPool(host='x', port=443): Max retries exceeded"
        first, second = self._requests_raise(requests.ConnectionError(raw))
        with first, second, self.assertLogs(platform.__name__, "WARNING") as logs:
            got = self.Link.search_store("queue")
        self.assertEqual(got["message"], platform.NO_ANSWER)
        self.assertNotIn("HTTPSConnectionPool", got["message"])
        self.assertTrue(any("HTTPSConnectionPool" in line for line in logs.output))

    def test_a_timeout_on_the_plan_is_a_plain_sentence(self):
        first, second = self._requests_raise(requests.ReadTimeout("read timed out"))
        with first, second, self.assertRaises(UserError) as caught:
            self.Link.store_plan("queue_job")
        self.assertEqual(caught.exception.args[0], platform.NO_ANSWER)

    def test_the_install_waits_longer_than_other_calls(self):
        seen = {}

        def request(method, url, **kwargs):
            seen[url.rsplit("/api", 1)[1]] = kwargs["timeout"]
            raise requests.ConnectionError("down")

        with (
            patch.object(platform, "call", REAL_CALL),
            patch.object(platform.requests, "request", request),
            patch.object(platform, "server_url", lambda: "https://p.example"),
        ):
            for call in (
                lambda: self.Link.store_plan("queue_job"),
                lambda: self.Link.store_install("queue_job"),
            ):
                with self.assertRaises(UserError):
                    call()
        self.assertEqual(seen["/v1/apps/store/plan"], platform.TIMEOUT)
        self.assertEqual(seen["/v1/apps/store/install"], platform.STORE_INSTALL_TIMEOUT)
        self.assertEqual(platform.STORE_INSTALL_TIMEOUT, 90)

    def test_a_read_timeout_on_the_install_means_it_may_be_under_way(self):
        first, second = self._requests_raise(requests.ReadTimeout("read timed out"))
        with first, second:
            answer = self.Link.store_install("queue_job", unreviewed_ok=True)
        self.assertTrue(answer["installing"])
        self.assertEqual(
            answer["message"],
            "Pantalytics is still adding the app. This page shows Installed "
            "when it is done.",
        )
        self.assertIn("queue_job", self._pending())

    def test_no_connection_on_the_install_offers_install_again(self):
        first, second = self._requests_raise(requests.ConnectTimeout("no route"))
        with first, second, self.assertRaises(UserError) as caught:
            self.Link.store_install("queue_job")
        self.assertEqual(caught.exception.args[0], platform.NO_ANSWER)
        self.assertNotIn("queue_job", self._pending())


@tagged("post_install", "-at_install")
class TestInstallingIsRemembered(StoreCase):
    """An install the host is doing shows as Installing after a reload."""

    def test_an_install_under_way_shows_in_the_search(self):
        self.Link.store_install("queue_job", unreviewed_ok=True)
        self.assertIn("queue_job", self._pending())
        (row,) = self.Link.search_store("queue")["results"]
        self.assertTrue(row["installing"])

    def test_a_second_install_asks_the_platform_again(self):
        """The marker is for the screen only: the platform's busy decides."""
        self.Link.store_install("queue_job", unreviewed_ok=True)
        before = len(self.platform.calls)
        self.assertTrue(self.Link.store_install("queue_job")["installing"])
        self.assertEqual(len(self.platform.calls), before + 1)
        self.platform.answers[platform.STORE_INSTALL_PATH] = (409, {"status": "busy"})
        with self.assertRaises(UserError) as caught:
            self.Link.store_install("queue_job")
        self.assertEqual(caught.exception.args[0], STORE_REFUSALS["busy"])
        self.assertEqual(list(self._pending()), ["queue_job"])

    def test_an_old_or_finished_install_is_not_shown(self):
        self._mark("queue_job", minutes_ago=21)
        self._mark("base")
        self.platform.found["x"] = [_result("queue_job", "Job Queue")]
        self.platform.found["y"] = [_result("base", "Base")]
        self.assertFalse(self.Link.search_store("x")["results"][0]["installing"])
        self.assertFalse(self.Link.search_store("y")["results"][0]["installing"])
        self.assertEqual(
            self.Link.store_install_state("queue_job"), {"state": "", "pending": False}
        )

    def test_reading_never_writes(self):
        """The search and the poll leave the markers alone: only a write
        clears the old ones."""
        self._mark("queue_job", minutes_ago=21)
        self._mark("base")
        self.platform.found["x"] = [_result("queue_job", "Job Queue")]
        self.Link.search_store("x")
        self.Link.store_install_state("queue_job")
        self.Link.store_install_state("base")
        self.assertEqual(sorted(self._pending()), ["base", "queue_job"])
        self.Link.store_install("web_timeline")
        self.assertEqual(sorted(self._pending()), ["web_timeline"])

    def test_a_local_install_is_not_remembered(self):
        self.platform.install_answer = {"status": "ok", "local": True}
        Module = self._module_class()
        with patch.object(
            Module, "button_immediate_install", lambda records: {"type": "x"}
        ):
            self.Link.store_install("crm")
        self.assertEqual(self._pending(), {})


@tagged("post_install", "-at_install")
class TestEveryStatusIsASentence(StoreCase):
    """No refusal of the store routes reaches the screen as an HTTP code."""

    def _message(self, call):
        try:
            answer = call()
        except UserError as error:
            return error.args[0]
        return answer["message"]

    def _check(self, statuses):
        for status, code in statuses.items():
            for path, call in (
                (platform.SEARCH_PATH, lambda: self.Link.search_store("queue")),
                (platform.STORE_PLAN_PATH, lambda: self.Link.store_plan("queue_job")),
                (
                    platform.STORE_INSTALL_PATH,
                    lambda: self.Link.store_install("queue_job"),
                ),
            ):
                if path == platform.SEARCH_PATH and status in INSTALL_ONLY:
                    continue
                self.link.status = "active"
                self.platform.answers = {path: (code, {"status": status})}
                message = self._message(call)
                self.assertTrue(message, (status, path))
                self.assertNotIn("answered HTTP", message, (status, path))
                self.assertNotIn("—", message)

    def test_every_store_status(self):
        self._check(STORE_STATUSES)

    def test_every_status_of_the_contract(self):
        self._check(_contract()["refusals"])

    def test_store_unavailable_says_so(self):
        self.platform.answers[platform.STORE_PLAN_PATH] = (
            503,
            {"status": "store_unavailable"},
        )
        with self.assertRaises(UserError) as caught:
            self.Link.store_plan("queue_job")
        self.assertEqual(
            caught.exception.args[0],
            "The store is not available right now. Try again in a few minutes.",
        )

    def test_a_busy_search_is_not_about_one_app(self):
        for status in ("busy", "limited"):
            self.platform.answers[platform.SEARCH_PATH] = (409, {"status": status})
            message = self.Link.search_store("queue")["message"]
            self.assertNotIn("this app", message)


@tagged("post_install", "-at_install")
class TestReplan(StoreCase):
    """A refusal of the install that needs a fresh plan says so, with its
    status, instead of failing."""

    def test_the_install_answers_replan(self):
        for status, code in (
            ("store_plan", 409),
            ("store_gone", 404),
            ("store_confirm", 409),
        ):
            self.platform.answers[platform.STORE_INSTALL_PATH] = (
                code,
                {"status": status},
            )
            answer = self.Link.store_install("queue_job")
            self.assertTrue(answer["replan"], status)
            self.assertEqual(answer["status"], status)
            self.assertTrue(answer["message"])
        self.assertEqual(self._pending(), {})

    def test_other_refusals_still_raise(self):
        self.platform.answers[platform.STORE_INSTALL_PATH] = (409, {"status": "busy"})
        with self.assertRaises(UserError) as caught:
            self.Link.store_install("queue_job")
        self.assertEqual(caught.exception.args[0], STORE_REFUSALS["busy"])


@tagged("post_install", "-at_install")
class TestLocalInstall(StoreCase):
    """The code is on the addons path: Odoo installs it here."""

    def setUp(self):
        super().setUp()
        self.platform.install_answer = {"status": "ok", "local": True}
        self.Module = self._module_class()

    def test_a_known_module_skips_update_list_and_comes_back_here(self):
        done = []
        with (
            patch.object(self.Module, "update_list", autospec=True) as update_list,
            patch.object(
                self.Module,
                "button_immediate_install",
                lambda records: done.append(records.name) or {"tag": "reload"},
            ),
        ):
            action = self.Link.store_install("crm")
        update_list.assert_not_called()
        self.assertEqual(done, ["crm"])
        find_apps = self.env.ref("pan_apps.action_pan_apps_store_search")
        self.assertEqual(
            action,
            {
                "type": "ir.actions.client",
                "tag": "reload",
                "params": {"action_id": find_apps.id},
            },
        )

    def test_an_unknown_module_updates_the_list_first(self):
        with (
            patch.object(self.Module, "update_list", autospec=True) as update_list,
            patch.object(self.Module, "button_immediate_install") as install,
            self.assertRaises(UserError) as caught,
        ):
            self.Link.store_install("pan_no_such_module")
        update_list.assert_called_once()
        install.assert_not_called()
        self.assertEqual(
            caught.exception.args[0],
            "The app's code is still being added to this Odoo. Wait a few "
            "minutes, then press Install again.",
        )

    def test_an_uninstallable_module_updates_the_list_first(self):
        crm = self.env["ir.module.module"].search([("name", "=", "crm")])
        crm.state = "uninstallable"
        with (
            patch.object(self.Module, "update_list", autospec=True) as update_list,
            patch.object(self.Module, "button_immediate_install") as install,
            self.assertRaisesRegex(UserError, "support@pantalytics.com"),
        ):
            self.Link.store_install("crm")
        update_list.assert_called_once()
        install.assert_not_called()


@tagged("post_install", "-at_install")
class TestPaid(StoreCase):
    def test_the_platforms_paid_is_trusted_over_the_price(self):
        self.platform.found["x"] = [
            _result("said_free", "Said free", price="EUR 20", paid=False),
            _result("said_paid", "Said paid", price="", paid=True),
            _result("no_word", "No word", price="EUR 20"),
        ]
        rows = {
            row["module"]: row["paid"] for row in self.Link.search_store("x")["results"]
        }
        self.assertEqual(rows, {"said_free": False, "said_paid": True, "no_word": True})


@tagged("post_install", "-at_install")
class TestContract(StoreCase):
    """The platform's own examples of every answer, through this module."""

    def setUp(self):
        super().setUp()
        self.contract = _contract()

    def _answer(self, path, name):
        example = self.contract[name]
        self.platform.answers[path] = (example["http"], example["body"])

    def test_search(self):
        self._answer(platform.SEARCH_PATH, "search")
        got = self.Link.search_store("helpdesk")
        self.assertEqual(got["message"], "")
        self.assertTrue(got["can_install"])
        (row,) = got["results"]
        self.assertEqual(
            (row["module"], row["label"], row["paid"], row["installing"]),
            ("helpdesk_mgmt", "Reviewed", False, False),
        )

    def test_plan(self):
        self._answer(platform.STORE_PLAN_PATH, "plan")
        got = self.Link.store_plan("web_timeline")
        self.assertFalse(got["blocked"])
        self.assertEqual(got["plan"]["install"], ["base_tech", "web_timeline"])
        self.assertEqual(got["adds"][0]["short"], "OCA/web")
        self.assertEqual(got["result"]["module"], "web_timeline")

    def test_a_stopped_plan_names_each_blocker(self):
        self._answer(platform.STORE_PLAN_PATH, "plan_stopped")
        got = self.Link.store_plan("web_timeline")
        self.assertTrue(got["blocked"])
        self.assertEqual(got["plan"]["missing"], ["queue_job (needed by web_timeline)"])
        self.assertEqual(got["plan"]["enterprise"], ["account_accountant"])
        self.assertEqual(
            got["plan"]["conflicts"],
            ["web_widget (in OCA/web and OCA/server-tools)"],
        )

    def test_install_installing(self):
        self._answer(platform.STORE_INSTALL_PATH, "install_installing")
        self.assertTrue(self.Link.store_install("web_timeline")["installing"])

    def test_install_local(self):
        self._answer(platform.STORE_INSTALL_PATH, "install_local")
        Module = self._module_class()
        with patch.object(
            Module, "button_immediate_install", lambda records: {"tag": "reload"}
        ):
            action = self.Link.store_install("crm")
        self.assertEqual(action["tag"], "reload")

    def test_status(self):
        """Every state the platform's status route answers: only `failed`
        ends Installing, with the platform's reason."""
        expected = {
            "status_none": {"state": "", "pending": True},
            "status_attaching": {"state": "", "pending": True},
            "status_done": {"state": "", "pending": True},
            "status_failed": {
                "state": "failed",
                "pending": False,
                "message": "The install did not finish: The server could not "
                "add the app. Press Try again to start it again.",
            },
        }
        for name, state in expected.items():
            self._mark("queue_job", asked_seconds_ago=60)
            self._answer(platform.STORE_STATUS_PATH, name)
            self.assertEqual(self.Link.store_install_state("queue_job"), state, name)
            self._pending()["queue_job"].unlink()


@tagged("post_install", "-at_install")
class TestInstallState(StoreCase):
    """What the screen polls: the module's state, and whether its install
    is still under way here."""

    def test_the_state_and_the_install_under_way(self):
        self.assertEqual(
            self.Link.store_install_state("queue_job"),
            {"state": "", "pending": False},
        )
        self.Link.store_install("queue_job", unreviewed_ok=True)
        self.assertEqual(
            self.Link.store_install_state("queue_job"),
            {"state": "", "pending": True},
        )
        self.assertEqual(
            self.Link.store_install_state("base"),
            {"state": "installed", "pending": False},
        )

    def test_adds_that_are_not_a_list_are_none(self):
        answer = self.platform.plan("queue_job")
        answer["adds"] = {"repo": "https://github.com/OCA/queue"}
        self.platform.answers[platform.STORE_PLAN_PATH] = (200, answer)
        self.assertEqual(self.Link.store_plan("queue_job")["adds"], [])


FAILED = (
    "The install did not finish: The repository could not be cloned. "
    "Press Try again to start it again."
)


@tagged("post_install", "-at_install")
class TestInstallStatus(StoreCase):
    """While a module is Installing, the poll asks the platform how the
    install goes, at most every STATUS_EVERY seconds, and stops on a
    failure."""

    def _ask_again(self, module, seconds=31):
        """As if the platform was last asked `seconds` ago."""
        row = self._pending()[module]
        row.status_asked = fields.Datetime.now() - timedelta(seconds=seconds)
        row.flush_recordset()

    def _status_calls(self):
        return [
            (method, body, key)
            for method, path, body, key in self.platform.calls
            if path == platform.STORE_STATUS_PATH
        ]

    def test_a_failed_install_ends_installing(self):
        self.Link.store_install("queue_job", unreviewed_ok=True)
        self._ask_again("queue_job")
        self.platform.status_answer = (
            200,
            {"state": "failed", "reason": "The repository could not be cloned."},
        )
        failed = {"state": "failed", "pending": False, "message": FAILED}
        self.assertEqual(self.Link.store_install_state("queue_job"), failed)
        self.assertEqual(
            self._status_calls(),
            [("GET", {"db_uuid": self.uuid, "module": "queue_job"}, KEY)],
        )
        (row,) = self.Link.search_store("queue")["results"]
        self.assertFalse(row["installing"])
        self.assertEqual(row["failure"], FAILED)
        # Another tab polls: it says the same, without asking again.
        self.assertEqual(self.Link.store_install_state("queue_job"), failed)
        self.assertEqual(len(self._status_calls()), 1)
        # Install again: Installing again, the failure forgotten.
        self.assertTrue(self.Link.store_install("queue_job")["installing"])
        self.assertEqual(
            self.Link.store_install_state("queue_job"), {"state": "", "pending": True}
        )
        (row,) = self.Link.search_store("queue")["results"]
        self.assertTrue(row["installing"])
        self.assertEqual(row["failure"], "")

    def test_a_fresh_install_is_not_asked_about_at_once(self):
        """An earlier attempt's failure is not taken for this one's: the
        platform is first asked STATUS_EVERY seconds after Install."""
        self.platform.status_answer = (200, {"state": "failed", "reason": "Old."})
        self.Link.store_install("queue_job", unreviewed_ok=True)
        self.assertEqual(
            self.Link.store_install_state("queue_job"), {"state": "", "pending": True}
        )
        self.assertEqual(self._status_calls(), [])

    def test_a_failure_of_an_earlier_attempt_spares_a_new_install(self):
        """Install pressed again while the platform was asked about the
        attempt before: that answer's failure is not written on the new
        attempt."""
        self._mark("queue_job", minutes_ago=2, asked_seconds_ago=60)
        earlier = self._pending()["queue_job"].started
        pending = self.env["pan.apps.store.pending"]
        pending._mark("queue_job")
        self.assertFalse(pending._fail("queue_job", "Old.", earlier))
        row = self._pending()["queue_job"]
        self.assertFalse(row.failure)
        self.assertTrue(pending._fail("queue_job", "New.", row.started))
        self.assertEqual(self._pending()["queue_job"].failure, "New.")

    def test_a_copy_asks_nothing(self):
        self._mark("queue_job")
        self.params.set_param("database.is_neutralized", "1")
        self.assertEqual(
            self.Link.store_install_state("queue_job"), {"state": "", "pending": True}
        )
        self.assertEqual(self._status_calls(), [])

    def test_a_failure_without_a_reason_is_a_sentence(self):
        self._mark("queue_job")
        self.platform.status_answer = (200, {"state": "failed", "reason": 7})
        self.assertEqual(
            self.Link.store_install_state("queue_job")["message"],
            "The install did not finish. Press Try again to start it again.",
        )

    def test_attaching_keeps_installing_and_asks_every_30_seconds(self):
        self._mark("queue_job")
        for _ in range(3):
            self.assertEqual(
                self.Link.store_install_state("queue_job"),
                {"state": "", "pending": True},
            )
        self.assertEqual(len(self._status_calls()), 1)
        self._ask_again("queue_job")
        self.Link.store_install_state("queue_job")
        self.assertEqual(len(self._status_calls()), 2)

    def test_an_older_platform_or_no_answer_keeps_polling(self):
        for answer in (
            (404, {}),
            (503, {"status": "store_unavailable"}),
            (200, {"state": "weird"}),
            (200, {}),
        ):
            self._mark("queue_job", asked_seconds_ago=60)
            self.platform.answers[platform.STORE_STATUS_PATH] = answer
            self.assertEqual(
                self.Link.store_install_state("queue_job"),
                {"state": "", "pending": True},
                answer,
            )
            self._pending()["queue_job"].unlink()
        self._mark("queue_job")
        for error in (requests.ReadTimeout("slow"), requests.ConnectionError("down")):
            self._ask_again("queue_job", seconds=60)
            with (
                patch.object(platform, "call", REAL_CALL),
                patch.object(platform.requests, "request", side_effect=error),
            ):
                self.assertEqual(
                    self.Link.store_install_state("queue_job"),
                    {"state": "", "pending": True},
                )
        self.assertEqual(self.link.status, "active")

    def test_nothing_under_way_asks_nothing(self):
        self.Link.store_install_state("queue_job")
        self.Link.store_install_state("base")
        self.assertEqual(self._status_calls(), [])


@tagged("post_install", "-at_install")
class TestPendingInItsOwnCursor(TransactionCase):
    """The marker is written in a transaction of its own, committed at once:
    an install request that holds its snapshot while the platform works
    never conflicts with another tab or poll writing a marker meanwhile.
    Real cursors here, not the test's."""

    MODULES = ("pan_test_one", "pan_test_two")

    def setUp(self):
        super().setUp()
        self.addCleanup(self._clean)

    def _clean(self):
        with self.registry.cursor() as cr:
            cr.execute(
                "DELETE FROM pan_apps_store_pending WHERE module IN %s",
                [self.MODULES],
            )

    def _link(self, cr):
        return api.Environment(cr, SUPERUSER_ID, {})["pan.apps.link"]

    def _snapshot(self, cr):
        # What an install request has done before it waits on the platform.
        cr.execute("SELECT count(*) FROM ir_config_parameter")

    def test_a_marker_written_while_an_install_waits(self):
        with self.registry.cursor() as install, self.registry.cursor() as other:
            self._snapshot(install)
            self._snapshot(other)
            self._link(other)._store_pending_add(self.MODULES[1])
            other.commit()
            self._link(install)._store_pending_add(self.MODULES[0])
            install.commit()
        with self.registry.cursor() as cr:
            cr.execute(
                "SELECT module FROM pan_apps_store_pending WHERE module IN %s "
                "ORDER BY module",
                [self.MODULES],
            )
            self.assertEqual([row[0] for row in cr.fetchall()], list(self.MODULES))

    def test_two_tabs_mark_the_same_module(self):
        with self.registry.cursor() as one, self.registry.cursor() as two:
            self._snapshot(one)
            self._snapshot(two)
            self._link(one)._store_pending_add(self.MODULES[0])
            self._link(two)._store_pending_add(self.MODULES[0])
            one.commit()
            two.commit()
        with self.registry.cursor() as cr:
            cr.execute(
                "SELECT count(*) FROM pan_apps_store_pending WHERE module = %s",
                [self.MODULES[0]],
            )
            self.assertEqual(cr.fetchone()[0], 1)
