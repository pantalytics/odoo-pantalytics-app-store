# SPDX-License-Identifier: LGPL-3.0-or-later
"""A database restored somewhere else says where it runs; the connected one
says nothing, whatever address it is opened at (models/link_address.py)."""

from types import SimpleNamespace
from unittest.mock import patch

from odoo.tests import tagged

from ..models import link_address, platform
from ..models.link import NOT_ENDED
from .test_pan_apps import PanAppsCase

OLD = "https://erp.example.com"
NEW = "https://new.example.com"


def _browser(origin=None, root=NEW + "/"):
    headers = {"Origin": origin} if origin else {}
    return SimpleNamespace(
        session=SimpleNamespace(uid=2),
        httprequest=SimpleNamespace(headers=headers, url_root=root),
    )


@tagged("post_install", "-at_install")
class TestAddress(PanAppsCase):
    def setUp(self):
        super().setUp()
        self.params.set_param("web.base.url", OLD)
        self.link = self._connect()

    def _restore(self):
        """The same rows in another database."""
        self.params.set_param(link_address.HOME_PARAM, "1:1")

    def _said(self):
        self.platform.addresses.clear()
        self.link._heartbeat()
        return self.platform.addresses[-1]

    def test_the_connected_database_says_no_address(self):
        self.params.set_param("web.base.url", NEW)
        self.assertIsNone(self._said())

    def test_a_restored_database_says_where_it_runs(self):
        self._restore()
        self.assertEqual(self._said(), OLD)
        with patch.object(link_address, "request", _browser()):
            self.Link._see_address()
        self.assertEqual(self._said(), NEW)

    def test_a_refused_restore_offers_connect_at_its_own_address(self):
        self._restore()
        self.params.set_param(link_address.SEEN_PARAM, NEW)
        self.platform.answers[platform.HEARTBEAT_PATH] = (
            403,
            {"status": "wrong_database"},
        )
        self.link._heartbeat()
        self.assertFalse(self.link.is_connected())
        self.Link.action_connect()
        path, body = self.platform.calls[-1][1:3]
        self.assertEqual(path, platform.LINK_PREFIX + "/start")
        self.assertEqual(body["odoo_url"], NEW)
        # Connected here now: this is the database, it says nothing more.
        del self.platform.answers[platform.HEARTBEAT_PATH]
        self.link = self._connect()
        self.assertIsNone(self._said())

    def test_disconnect_says_the_address_and_a_refusal_is_told(self):
        with patch.object(link_address, "request", _browser(origin=NEW)):
            self.platform.answers[platform.LINK_END_PATH] = (
                403,
                {"status": "wrong_database"},
            )
            self.link.action_disconnect()
        self.assertEqual(self.platform.addresses[-1], NEW)
        self.assertEqual(self.link.last_error, NOT_ENDED)

    def test_a_restore_that_disconnects_is_only_done_with_itself(self):
        self._restore()
        self.platform.answers[platform.LINK_END_PATH] = (
            403,
            {"status": "wrong_database"},
        )
        self.link.action_disconnect()
        self.assertEqual(self.platform.addresses[-1], OLD)
        self.assertFalse(self.link.last_error)

    def test_every_call_goes_with_the_header(self):
        self._restore()
        self.link.store_call(platform.STATE_PATH, {})
        self.assertEqual(self.platform.addresses[-1], OLD)
