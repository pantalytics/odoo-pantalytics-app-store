# SPDX-License-Identifier: LGPL-3.0-or-later
"""The module against the platform's golden contract
(pan_apps_contract.json, written by the platform's own tests in
odoo-mcp-pro-admin, tests/test_pan_apps_contract.py, byte for byte the same).

What the module sends is checked against each `request`; each `answer` is
what the real route answered, signed with the key the file names, and the
module must read it: Connect, the poll and its key, the heartbeat with Mail
Pro's section and both entitlements, the store's state, Disconnect, Ideas.
"""

import copy
import json
import os
from unittest.mock import patch

from odoo import release
from odoo.tests import tagged

from ..models import platform
from .test_pan_apps import PanAppsCase

HERE = os.path.dirname(__file__)
CONTRACT = os.path.join(HERE, "pan_apps_contract.json")
#: The platform's fixtures directory, when tools/ci_test.sh found the
#: checkout beside this one and mounted it.
PLATFORM_FIXTURES = "PAN_APPS_PLATFORM_FIXTURES"
COPIES = ("pan_apps_contract.json", "pan_apps_store_contract.json")


def _contract():
    with open(CONTRACT, encoding="utf-8") as handle:
        return json.load(handle)


def _on_this_series(example):
    """The example as the platform answers this series: the contract was
    written on 19.0, so each app's commits are keyed 19.0. The module offers
    an app only where its source has a commit for the series it runs."""
    example = copy.deepcopy(example)
    for app in example["body"].get("apps") or []:
        commits = (app.get("source") or {}).get("commits")
        if commits and "19.0" in commits:
            commits[release.major_version] = commits.pop("19.0")
    return example


@tagged("post_install", "-at_install")
class TestContract(PanAppsCase):
    def setUp(self):
        super().setUp()
        self.c = _contract()
        self.platform.public = self.c["signing_public_key"]
        self.params.set_param("database.uuid", self.c["db_uuid"])
        self.params.set_param(
            "web.base.url", self.c["link_start"]["request"]["odoo_url"]
        )
        self.uuid = self.c["db_uuid"]

    def _answer(self, path, example):
        self.platform.answers[path] = (example["http"], example["body"])

    def _sent(self, path):
        bodies = [b for _m, p, b, _k in self.platform.calls if p == path]
        self.assertTrue(bodies, f"{path} was not called")
        return bodies[-1]

    def _same_keys(self, sent, request):
        self.assertEqual(sorted(sent), sorted(request))
        for key, value in request.items():
            self.assertIsInstance(sent[key], type(value), key)

    def _carry_mail_pro(self):
        section = self.c["heartbeat"]["request"]["apps"]["mail_pro"]
        Carried = type(self.env["pan.apps.carried"])
        patcher = patch.object(
            Carried, "_pan_apps_sections", lambda self: {"mail_pro": dict(section)}
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def _paired(self, heartbeat="answer"):
        self._answer(platform.HEARTBEAT_PATH, self.c["heartbeat"][heartbeat])
        self._answer(platform.STATE_PATH, self.c["state"]["answer_hosted"])
        self.Link.accept_key(self.c["link_poll"]["answers"]["linked"]["body"]["key"])
        return self.Link.current()

    # --- the pairing ------------------------------------------------------

    def test_connect_sends_the_start_and_reads_its_answer(self):
        start = self.c["link_start"]
        self._answer(platform.LINK_PREFIX + "/start", start["answer"])
        self.Link.action_connect()
        sent = self._sent(platform.LINK_PREFIX + "/start")
        self._same_keys(sent, start["request"])
        self.assertEqual(sent["db_uuid"], self.uuid)
        self.assertEqual(sent["odoo_url"], start["request"]["odoo_url"])
        link = self.Link.current()
        body = start["answer"]["body"]
        self.assertEqual(link.status, "pending")
        self.assertEqual(link.sudo().device_token, body["device_token"])
        self.assertEqual(link.verify_url, body["verify_url_complete"])
        self.assertTrue(link.pairing_expires)

    def test_the_poll_sends_the_token_and_takes_key_and_person(self):
        # A person key is only for an administrator (`res.users`).
        admin = self.env.ref("base.user_admin")
        self.Link = self.Link.with_user(admin)
        self._answer(platform.LINK_PREFIX + "/start", self.c["link_start"]["answer"])
        self.Link.action_connect()
        poll = self.c["link_poll"]
        # The approval page's button brought it, as its hash said.
        self.Link.take_confirm(poll["request"]["confirm"])
        self._answer(platform.LINK_PREFIX + "/poll", poll["answers"]["linked"])
        self._answer(platform.HEARTBEAT_PATH, self.c["heartbeat"]["answer"])
        self._answer(platform.STATE_PATH, self.c["state"]["answer_hosted"])
        link = self.Link.current()
        self.assertTrue(link.action_check_approval())
        self.assertEqual(self._sent(platform.LINK_PREFIX + "/poll"), poll["request"])
        linked = poll["answers"]["linked"]["body"]
        self.assertEqual(link.sudo().key, linked["key"])
        self.assertEqual(link.status, "active")
        # The approver is signed in before the first sync, which names them
        # (that golden state answer was for a call that named nobody, so
        # its `person: null` signs them out again afterwards).
        self.assertEqual(
            self.platform.person_of(platform.STATE_PATH), linked["person_key"]
        )
        self.assertEqual(self.Link.workspace_name(), "Acme BV")

    def test_every_other_poll_answer_is_read(self):
        poll = self.c["link_poll"]["answers"]
        for status, after in (
            ("pending", "pending"),
            ("collected", "not_connected"),
            ("expired", "not_connected"),
        ):
            self.platform.answers.clear()
            self.Link.current().sudo().write({"status": "not_connected"})
            start = self.c["link_start"]["answer"]
            self._answer(platform.LINK_PREFIX + "/start", start)
            self.Link.current().sudo().write({"pairing_expires": False})
            self.Link.action_connect()
            self._answer(platform.LINK_PREFIX + "/poll", poll[status])
            link = self.Link.current()
            self.assertFalse(link.action_check_approval())
            self.assertEqual(link.status, after, status)

    # --- the heartbeat, carrying Mail Pro ---------------------------------

    def test_the_heartbeat_sends_the_golden_body_and_takes_both_answers(self):
        self._carry_mail_pro()
        link = self._paired()
        request = self.c["heartbeat"]["request"]
        sent = self._sent(platform.HEARTBEAT_PATH)
        self._same_keys(sent, request)
        self.assertEqual(sent["db_uuid"], self.uuid)
        self.assertEqual(sent["apps"], request["apps"])
        self.assertEqual(link.status, "active")
        self.assertFalse(link.last_error)
        body = self.c["heartbeat"]["answer"]["body"]
        self.assertEqual(json.loads(link.entitlement_json), body["entitlement"])
        self.assertEqual(self.Link.app_status("mail_pro"), "active")
        row = self.env["pan.apps.entitlement"].search([("code", "=", "mail_pro")])
        self.assertEqual(
            json.loads(row.entitlement_json), body["apps"]["mail_pro"]["entitlement"]
        )
        self.assertFalse(row.last_error)

    def test_a_mail_pro_revoked_on_the_panel_drops_its_entitlement(self):
        self._carry_mail_pro()
        link = self._paired()
        self._answer(
            platform.HEARTBEAT_PATH, self.c["heartbeat"]["answer_mail_pro_revoked"]
        )
        link._heartbeat()
        self.assertEqual(link.status, "active")
        row = self.env["pan.apps.entitlement"].search([("code", "=", "mail_pro")])
        self.assertEqual(row.status, "revoked")
        self.assertFalse(row.entitlement_json)

    def test_a_refused_mail_pro_section_keeps_the_last_entitlement(self):
        """A key Mail Pro sends that the platform does not know is refused
        (`bad_request`, the platform validates with extra="forbid"): a
        transient answer, the last signed entitlement stands."""
        self._carry_mail_pro()
        link = self._paired()
        self._answer(
            platform.HEARTBEAT_PATH, self.c["heartbeat"]["answer_mail_pro_unknown_key"]
        )
        link._heartbeat()
        row = self.env["pan.apps.entitlement"].search([("code", "=", "mail_pro")])
        self.assertEqual(row.status, "bad_request")
        self.assertTrue(row.entitlement_json)
        self.assertEqual(link.status, "active")

    def test_the_heartbeats_refusals_are_read(self):
        for status, after in (
            ("invalid", "invalid"),
            ("wrong_database", "invalid"),
        ):
            link = self._paired()
            self._answer(
                platform.HEARTBEAT_PATH, self.c["heartbeat"]["refusals"][status]
            )
            link._heartbeat()
            self.assertEqual(link.status, after, status)
            self.assertTrue(link.last_error)

    # --- the store's state ------------------------------------------------

    def test_the_state_answers_are_read(self):
        for name in ("answer_hosted", "answer_not_hosted"):
            self._paired()
            self.assertEqual(
                self._sent(platform.STATE_PATH), self.c["state"]["request"]
            )
            self._answer(platform.STATE_PATH, _on_this_series(self.c["state"][name]))
            self.Module._pan_sync()
            module = self.Module.search([("pan_store_key", "=", "mail_pro")])
            self.assertEqual(module.name, "pan_mail_pro", name)
            self.assertFalse(self.Link.current().last_error, name)

    # --- Disconnect -------------------------------------------------------

    def test_disconnect_ends_the_pairing_at_the_platform(self):
        link = self._paired()
        self._answer(platform.LINK_END_PATH, self.c["link_end"]["answer"])
        link.action_disconnect()
        self.assertEqual(
            self._sent(platform.LINK_END_PATH), self.c["link_end"]["request"]
        )
        self.assertEqual(link.status, "not_connected")
        self.assertFalse(link.last_error)

    # --- Ideas ------------------------------------------------------------

    def test_the_idea_list_and_a_proposal(self):
        self._paired()
        listed = self.c["ideas_list"]
        self._answer(platform.IDEAS_LIST_PATH, listed["answer"])
        Idea = self.env["pan.apps.idea"]
        Idea._pan_sync()
        self.assertEqual(self._sent(platform.IDEAS_LIST_PATH), listed["request"])
        first = listed["answer"]["body"]["ideas"][0]
        self.assertEqual(
            Idea.search([("idea_id", "=", first["idea_id"])]).title, first["title"]
        )
        proposed = self.c["ideas_propose"]
        idea = proposed["answer"]["body"]["idea"]
        after = json.loads(json.dumps(listed["answer"]))
        after["body"]["ideas"].append(idea)
        self._answer(platform.IDEAS_LIST_PATH, after)
        self._answer(platform.IDEAS_PROPOSE_PATH, proposed["answer"])
        request = proposed["request"]
        wizard = self.env["pan.apps.idea.propose"].create(
            {
                "about": request["about"],
                "title": request["title"],
                "problem": request["problem"],
            }
        )
        action = wizard.action_propose()
        self._same_keys(self._sent(platform.IDEAS_PROPOSE_PATH), request)
        self.assertEqual(Idea.browse(action["res_id"]).idea_id, idea["idea_id"], action)

    # --- the copies -------------------------------------------------------

    def test_the_copies_are_byte_identical_to_the_platforms(self):
        where = os.environ.get(PLATFORM_FIXTURES, "")
        if not where or not os.path.isdir(where):
            self.skipTest(
                f"{PLATFORM_FIXTURES} names no odoo-mcp-pro-admin tests/fixtures "
                "(tools/ci_test.sh mounts it when the checkout is beside this one)"
            )
        for name in COPIES:
            with open(os.path.join(where, name), "rb") as theirs:
                with open(os.path.join(HERE, name), "rb") as ours:
                    self.assertEqual(ours.read(), theirs.read(), name)
