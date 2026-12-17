# SPDX-License-Identifier: LGPL-3.0-or-later
"""What a person reads when something goes wrong: a sentence in Odoo's own
warning, never an HTTP code, an exception's text or the error dialog with
a traceback."""

import os
import tempfile
from unittest.mock import patch

import requests

from odoo.exceptions import UserError
from odoo.http.dispatcher import serialize_exception
from odoo.tests import tagged

from ..models import platform, self_install
from ..models.ir_module_module_self import Busy
from ..models.link import NOT_NOW, TOO_MANY, NoAnswerInTime, StoreRefused
from .test_pan_apps import PanAppsCase


@tagged("post_install", "-at_install")
class TestPlainErrors(PanAppsCase):
    def test_our_refusals_open_odoos_warning_not_the_error_dialog(self):
        """The web client shows a warning only for Odoo's own class names,
        or the one `context["exception_class"]` names."""
        for error in (
            StoreRefused("No.", "busy"),
            NoAnswerInTime("Late."),
            Busy("Wait."),
        ):
            sent = serialize_exception(error)
            self.assertEqual(
                sent["context"].get("exception_class"), "odoo.exceptions.UserError"
            )
            self.assertIsInstance(error, UserError)

    def test_a_refusal_without_a_sentence_says_try_again(self):
        link = self._connect()
        self.platform.answers[platform.STATE_PATH] = (502, {})
        with self.assertLogs("odoo.addons.pan_apps.models.link", "WARNING") as logs:
            with self.assertRaises(StoreRefused) as caught:
                link.store_call(platform.STATE_PATH, {})
        self.assertEqual(caught.exception.args[0], NOT_NOW)
        self.assertTrue(any("502" in line for line in logs.output))

    def test_connect_never_shows_a_code(self):
        start = platform.LINK_PREFIX + "/start"
        for code, sentence in ((502, NOT_NOW), (429, TOO_MANY)):
            self.platform.answers[start] = (code, {"status": "too_many"})
            with self.assertRaises(UserError) as caught:
                self.Link.action_connect()
            self.assertEqual(caught.exception.args[0], sentence)

    def test_a_heartbeat_inside_the_minute_is_no_news(self):
        link = self._connect()
        valid = link.valid_until
        self.platform.answers[platform.HEARTBEAT_PATH] = (429, {"status": "too_soon"})
        link._heartbeat_guarded()
        self.assertFalse(link.last_error)
        self.assertEqual((link.status, link.valid_until), ("active", valid))

    def test_a_failed_heartbeat_reads_as_a_sentence(self):
        link = self._connect()
        self.platform.answers[platform.HEARTBEAT_PATH] = (502, {})
        link._heartbeat_guarded()
        self.assertEqual(link.last_error, NOT_NOW)

    def test_a_download_that_fails_says_what_to_do(self):
        raw = "HTTPSConnectionPool(host='codeload.github.com', port=443): SSLError"

        class Session:
            def get(self, *args, **kwargs):
                raise requests.ConnectionError(raw)

        target = os.path.join(tempfile.mkdtemp(), "a.zip")
        with self.assertLogs("odoo.addons.pan_apps.models.self_install", "WARNING"):
            with self.assertRaises(self_install.SelfInstallError) as caught:
                self_install.download(
                    "pantalytics", "odoo-mail-pro", "a" * 40, target, session=Session()
                )
        message = str(caught.exception)
        self.assertNotIn("HTTPSConnectionPool", message)
        self.assertIn("github.com", message)

    def test_a_missing_archive_does_not_blame_the_network(self):
        class Answer:
            status_code = 404
            headers = {}

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        class Session:
            def get(self, *args, **kwargs):
                return Answer()

        target = os.path.join(tempfile.mkdtemp(), "a.zip")
        with patch.object(self_install._logger, "warning"):
            with self.assertRaises(self_install.SelfInstallError) as caught:
                self_install.download(
                    "pantalytics", "odoo-mail-pro", "a" * 40, target, session=Session()
                )
        self.assertNotIn("HTTP", str(caught.exception))
        self.assertEqual(str(caught.exception), self_install.NOT_ON_GITHUB)
        self.assertNotIn("reach github.com", str(caught.exception))
