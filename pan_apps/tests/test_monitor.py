# SPDX-License-Identifier: LGPL-3.0-or-later
"""The version check pushes `up` when code and database agree, `down` with
the drifting modules when they do not, and nothing without a push URL."""

import importlib.util
import os
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import requests

from odoo import release
from odoo.modules.neutralize import get_neutralization_queries
from odoo.tests import TransactionCase, tagged

from ..models import monitor

URL = "https://kuma.example.test/api/push/abc123?status=up&msg=OK&ping="


class _Response:
    def raise_for_status(self):
        return None


@tagged("post_install", "-at_install")
class TestMonitor(TransactionCase):
    def setUp(self):
        super().setUp()
        self.Module = self.env["ir.module.module"]
        self.params = self.env["ir.config_parameter"].sudo()
        self.calls = []

        def get(url, timeout=None):
            self.calls.append(url)
            return _Response()

        patcher = patch.object(monitor.requests, "get", side_effect=get)
        self.get = patcher.start()
        self.addCleanup(patcher.stop)

    def _pushed(self):
        self.assertEqual(len(self.calls), 1)
        parts = urlsplit(self.calls[0])
        query = parse_qs(parts.query, keep_blank_values=True)
        self.assertEqual(parts.path, "/api/push/abc123")
        return query["status"], query["msg"]

    def _no_drift(self):
        return patch.object(type(self.Module), "_pan_version_drift", return_value=[])

    def test_equal_versions_push_up(self):
        self.params.set_param(monitor.MONITOR_PUSH_URL_PARAM, URL)
        with self._no_drift():
            self.assertTrue(self.Module._cron_pan_monitor())
        self.assertEqual(self._pushed(), (["up"], ["ok"]))

    def test_a_database_behind_its_code_pushes_down_with_the_module(self):
        self.params.set_param(monitor.MONITOR_PUSH_URL_PARAM, URL)
        base = self.Module.search([("name", "=", "base")])
        code = base.latest_version
        base.latest_version = f"{release.series}.0.0.0.1"
        drift = self.Module._pan_version_drift()
        self.assertIn(("base", f"{release.series}.0.0.0.1", code), drift)
        with self.assertLogs(monitor.__name__, "ERROR"):
            self.Module._cron_pan_monitor()
        status, message = self._pushed()
        self.assertEqual(status, ["down"])
        self.assertIn(f"base {release.series}.0.0.0.1->{code}", message[0])
        self.assertTrue(message[0].startswith("drift: "))

    def test_code_gone_from_disk_is_drift_and_no_database_version_is_not(self):
        gone = self.Module.create(
            {
                "name": "pan_gone_test",
                "state": "installed",
                "latest_version": "19.0.1.0",
            }
        )
        self.Module.create({"name": "pan_studio_like_test", "state": "installed"})
        drift = self.Module._pan_version_drift()
        self.assertIn((gone.name, "19.0.1.0", ""), drift)
        self.assertNotIn("pan_studio_like_test", [name for name, *_ in drift])
        self.assertIn("pan_gone_test 19.0.1.0->missing", monitor.drift_message(drift))

    def test_a_neutralized_copy_forgets_the_monitor_of_production(self):
        keys = (monitor.MONITOR_PUSH_URL_PARAM, monitor.OLD_MONITOR_PUSH_URL_PARAM)
        for key in keys:
            self.params.set_param(key, URL)
        self.env.flush_all()
        queries = list(get_neutralization_queries(["pan_apps"]))
        self.assertEqual(len(queries), 1)
        self.env.cr.execute(queries[0])
        self.env.invalidate_all()
        self.env.registry.clear_cache()
        self.assertFalse(self.params.search([("key", "in", keys)]))
        self.assertFalse(self.Module._cron_pan_monitor())
        self.assertEqual(self.calls, [])

    def test_a_url_that_is_not_http_is_ignored(self):
        self.params.set_param(monitor.MONITOR_PUSH_URL_PARAM, "file:///etc/passwd")
        with self._no_drift():
            self.assertFalse(self.Module._cron_pan_monitor())
        self.assertEqual(self.calls, [])

    def test_installed_modules_agree_in_a_fresh_database(self):
        self.assertEqual(self.Module._pan_version_drift(), [])

    def test_no_url_pushes_nothing(self):
        self.params.set_param(monitor.MONITOR_PUSH_URL_PARAM, "")
        self.assertFalse(self.Module._cron_pan_monitor())
        self.assertEqual(self.calls, [])

    def test_a_failed_push_does_not_raise(self):
        self.params.set_param(monitor.MONITOR_PUSH_URL_PARAM, URL)
        self.get.side_effect = requests.ConnectionError("down")
        with self._no_drift():
            self.assertFalse(self.Module._cron_pan_monitor())

    def test_self_learnings_url_is_used_when_ours_is_empty(self):
        self.params.set_param(monitor.MONITOR_PUSH_URL_PARAM, "")
        self.params.set_param(monitor.OLD_MONITOR_PUSH_URL_PARAM, URL)
        with self._no_drift():
            self.Module._cron_pan_monitor()
        self.assertEqual(self._pushed(), (["up"], ["ok"]))

    def _old_cron(self):
        cron = self.env["ir.cron"].create(
            {
                "name": "Odoo Self Learning: Monitor",
                "model_id": self.env.ref("base.model_ir_module_module").id,
                "state": "code",
                "code": "model",
                "interval_number": 5,
                "interval_type": "minutes",
            }
        )
        module, name = monitor.OLD_MONITOR_CRON.split(".")
        self.env["ir.model.data"].create(
            {"module": module, "name": name, "model": "ir.cron", "res_id": cron.id}
        )
        return cron

    def test_no_push_while_self_learning_still_pushes(self):
        self.params.set_param(monitor.MONITOR_PUSH_URL_PARAM, URL)
        old = self._old_cron()
        # Stand in for Self Learning's model: the registry has it.
        self.patch(monitor, "OLD_MONITOR_MODEL", "ir.cron")
        with self._no_drift():
            self.assertFalse(self.Module._cron_pan_monitor())
            self.assertEqual(self.calls, [])
            old.active = False
            self.assertTrue(self.Module._cron_pan_monitor())
        self.assertEqual(self._pushed(), (["up"], ["ok"]))

    def test_a_cron_left_without_its_code_does_not_stop_the_push(self):
        self.params.set_param(monitor.MONITOR_PUSH_URL_PARAM, URL)
        self._old_cron()
        with self._no_drift():
            self.assertTrue(self.Module._cron_pan_monitor())
        self.assertEqual(self._pushed(), (["up"], ["ok"]))

    def test_a_check_that_fails_pushes_down(self):
        self.params.set_param(monitor.MONITOR_PUSH_URL_PARAM, URL)
        with patch.object(
            type(self.Module), "_pan_version_drift", side_effect=KeyError("x")
        ):
            self.Module._cron_pan_monitor()
        self.assertEqual(self._pushed(), (["down"], ["check failed: KeyError"]))

    def test_a_long_drift_list_fits_kumas_message(self):
        drift = [(f"module_{i}", "19.0.1.0", "19.0.1.1") for i in range(50)]
        self.assertLessEqual(len(monitor.drift_message(drift)), monitor.MAX_MESSAGE)

    def test_the_cron_is_there_every_five_minutes(self):
        cron = self.env.ref("pan_apps.cron_monitor")
        self.assertTrue(cron.active)
        self.assertEqual((cron.interval_number, cron.interval_type), (5, "minutes"))


@tagged("post_install", "-at_install")
class TestMonitorMigration(TransactionCase):
    def _migrate(self):
        path = os.path.join(
            os.path.dirname(os.path.dirname(__file__)),
            "migrations",
            f"{release.series}.1.20.0",
            "post-migrate.py",
        )
        spec = importlib.util.spec_from_file_location("pan_apps_monitor_mig", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.migrate(self.env.cr, f"{release.series}.1.19.2")
        self.env.invalidate_all()

    def setUp(self):
        super().setUp()
        self.params = self.env["ir.config_parameter"].sudo()
        self.params.search([("key", "=", monitor.MONITOR_PUSH_URL_PARAM)]).unlink()

    def test_the_old_url_is_taken_over(self):
        self.params.set_param(monitor.OLD_MONITOR_PUSH_URL_PARAM, URL)
        self._migrate()
        self.assertEqual(self.params.get_param(monitor.MONITOR_PUSH_URL_PARAM), URL)

    def test_a_url_set_here_wins(self):
        self.params.set_param(monitor.OLD_MONITOR_PUSH_URL_PARAM, URL)
        self.params.set_param(monitor.MONITOR_PUSH_URL_PARAM, "https://other.test/p")
        self._migrate()
        self.assertEqual(
            self.params.get_param(monitor.MONITOR_PUSH_URL_PARAM),
            "https://other.test/p",
        )

    def test_no_old_url_sets_nothing(self):
        self.params.search([("key", "=", monitor.OLD_MONITOR_PUSH_URL_PARAM)]).unlink()
        self._migrate()
        self.assertFalse(self.params.get_param(monitor.MONITOR_PUSH_URL_PARAM))
