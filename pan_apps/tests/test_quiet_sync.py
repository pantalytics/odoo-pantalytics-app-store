# SPDX-License-Identifier: LGPL-3.0-or-later
"""The store sync next to an upgrade: an answer that changed nothing
updates no module row, and a refusal is not asked again every minute."""

from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import tagged

from ..models import platform
from .test_listing import LISTING
from .test_pan_apps import PanAppsCase, _app


@tagged("post_install", "-at_install")
class TestQuietSync(PanAppsCase):
    def _writes(self, sync):
        """The ir.module.module writes `sync` makes."""
        Module = type(self.Module)
        original = Module.write
        written = []

        def spy(records, vals):
            written.append((records.mapped("name"), sorted(vals)))
            return original(records, vals)

        with patch.object(Module, "write", spy):
            sync()
        return written

    def test_the_same_answer_twice_writes_no_module_row(self):
        self.platform.apps = [_app(listing=LISTING)]
        self._connect()
        self.assertEqual(self._writes(self.Module._pan_sync), [])

    def test_a_change_writes_only_what_changed(self):
        self._connect()
        self.platform.apps = [_app(update_available=True)]
        self.assertEqual(
            self._writes(self.Module._pan_sync),
            [(["pan_style_pro_test"], ["pan_update_available"])],
        )
        self.assertTrue(self._record().pan_update_available)

    def test_odoos_own_listings_are_not_written_again(self):
        Module = self.Module
        Module._pan_apply_listings({"base_setup": LISTING})
        self.assertEqual(
            self._writes(lambda: Module._pan_apply_listings({"base_setup": LISTING})),
            [],
        )

    def test_a_refusal_is_asked_again_an_hour_later_not_every_minute(self):
        link = self._connect()
        link.last_sync = fields.Datetime.now() - timedelta(hours=2)
        self.platform.answers[platform.STATE_PATH] = (403, {"status": "staging"})
        self.Module._cron_sync()
        self.Module._cron_sync()
        self.assertEqual(self.platform.paths().count(platform.STATE_PATH), 2)
