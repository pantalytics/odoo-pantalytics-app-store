# SPDX-License-Identifier: LGPL-3.0-or-later
"""An install waits a while for a scheduled action that is running, instead
of giving up at once (#36): an action that runs every minute could otherwise
keep an install waiting for ever."""

import threading
import time
from unittest.mock import patch

from odoo.sql_db import db_connect
from odoo.tests import TransactionCase, tagged

from ..models import ir_module_module_self
from ..models.ir_module_module_self import Busy


@tagged("post_install", "-at_install")
class TestBusy(TransactionCase):
    def _running_action(self):
        """A scheduled action in progress: its row locked by another
        connection, as Odoo's cron runner holds it."""
        other = db_connect(self.env.cr.dbname).cursor()
        self.addCleanup(other.close)
        other.execute("SELECT id FROM ir_cron ORDER BY id LIMIT 1 FOR UPDATE")
        return other

    def _check(self):
        self.env["ir.module.module"]._pan_refuse_when_busy()

    def test_a_short_action_is_waited_for(self):
        other = self._running_action()
        threading.Timer(1.0, other.rollback).start()
        start = time.monotonic()
        with patch.object(ir_module_module_self, "BUSY_WAIT", "20s"):
            self._check()
        self.assertGreaterEqual(time.monotonic() - start, 0.9)
        # the transaction's own lock timeout is as it was
        self.env.cr.execute("SHOW lock_timeout")
        self.assertNotEqual(self.env.cr.fetchone()[0], "20s")

    def test_a_long_action_is_refused_after_the_wait(self):
        self._running_action()
        with (
            patch.object(ir_module_module_self, "BUSY_WAIT", "1s"),
            self.assertRaises(Busy),
        ):
            self._check()
