# SPDX-License-Identifier: LGPL-3.0-or-later
"""A server that works on one app: the next waits its turn and is installed
after it, and a busy server is not an error on any screen."""

from types import SimpleNamespace

from odoo.exceptions import RedirectWarning
from odoo.tests import tagged

from ..models import link as link_module
from ..models import platform
from .test_pan_apps import PanAppsCase, _app

BUSY = (409, {"status": "busy"})


@tagged("post_install", "-at_install")
class TestWaitTurn(PanAppsCase):
    def setUp(self):
        super().setUp()
        second = {**_app(), "key": "second_pro", "module": "pan_second_test"}
        second["name"] = "Second Pro"
        self.platform.apps = [_app(), second]
        self.link = self._connect()
        self.first = self._record()
        self.second = self.Module.search([("name", "=", "pan_second_test")])

    def _asked(self):
        return [
            body["app"]
            for _m, path, body, _k in self.platform.calls
            if path == platform.INSTALL_PATH
        ]

    def test_an_install_on_a_busy_server_waits_and_then_goes(self):
        self.platform.answers[platform.INSTALL_PATH] = BUSY
        self.second.button_immediate_install()
        self.assertEqual(self.second.pan_store_state, "installing")
        self.Module._pan_run_queued("pan_second_test", "install")
        self.assertEqual(self.Module._pan_queued(), {"pan_second_test": "install"})
        self.assertEqual(self.second.pan_store_state, "installing")
        del self.platform.answers[platform.INSTALL_PATH]
        self.Module._pan_run_queued("pan_second_test", "install")
        self.assertFalse(self.Module._pan_queued())
        self.assertEqual(self.second.pan_store_state, "installing")
        self.assertEqual(self._asked(), ["second_pro"] * 3)

    def test_waiting_is_never_given_up(self):
        self.platform.answers[platform.INSTALL_PATH] = BUSY
        self.second.button_immediate_install()
        for _run in range(6):
            self.Module._pan_run_queued("pan_second_test", "install")
        self.assertEqual(self.second.pan_store_state, "installing")
        self.assertTrue(self.Module._pan_queued())

    def test_two_ticked_at_once_are_both_asked(self):
        call = self.platform.__class__.__call__
        asked = []

        def one_at_a_time(fake, path, body, **kw):
            if path == platform.INSTALL_PATH:
                asked.append(body["app"])
                if len(asked) == 2:
                    return BUSY
            return call(fake, path, body, **kw)

        self.patch(self.platform.__class__, "__call__", one_at_a_time)
        both = self.first | self.second
        both.button_immediate_install()
        self.assertEqual(set(both.mapped("pan_store_state")), {"installing"})
        self.assertEqual(sorted(asked), ["second_pro", "style_pro"])
        self.assertEqual(len(self.Module._pan_queued()), 1)

    def test_two_ticked_where_this_odoo_installs_are_both_queued(self):
        self.platform.hosted = False
        self.Module._pan_sync()
        (self.first | self.second).button_immediate_install()
        self.assertEqual(
            self.Module._pan_queued(),
            {"pan_style_pro_test": "install", "pan_second_test": "install"},
        )

    def _with_odoos_own(self, chosen):
        """Activate on `chosen` and an app of Odoo's; Odoo's install, which
        no test can run, is stood in for: `self.order` has what it got and
        what the platform was asked before it."""
        self.order = []

        def odoo_installs(records, function):
            self.order.append(records.mapped("name"))
            self.order.append(self._asked())
            return {"type": "ir.actions.client", "tag": "reload"}

        self.patch(type(self.Module), "_button_immediate_function", odoo_installs)
        own = self.Module.search(
            [("state", "=", "uninstalled"), ("pan_store_key", "=", False)], limit=1
        )
        return own, (chosen | own).button_immediate_install()

    def test_odoos_app_and_ours_together_are_both_installed(self):
        session = {}
        self.patch(link_module, "request", SimpleNamespace(session=session))
        own, action = self._with_odoos_own(self.first | self.second)
        self.assertEqual(self.order, [own.mapped("name"), []], "Odoo's part goes first")
        self.assertEqual(sorted(self._asked()), ["second_pro", "style_pro"])
        self.assertEqual(self.first.pan_store_state, "installing")
        # Odoo's own reload, for the menus that came; it says ours are coming.
        self.assertEqual(action["tag"], "reload")
        self.assertIn("Installing", session[link_module.NOTICE_KEY]["title"])

    def test_together_where_ours_cannot_go_nothing_is_installed(self):
        self.link.sudo().write({"status": "revoked"})
        with self.assertRaises(RedirectWarning):
            self._with_odoos_own(self.first)
        self.assertFalse(self.order + self._asked())
        self.assertEqual(self.first.pan_store_state, "available")

    def test_a_busy_server_leaves_no_error(self):
        self.platform.answers[platform.STATE_PATH] = BUSY
        self.assertTrue(self.Module._pan_sync_guarded())
        self.assertFalse(self.link.last_error)
        self.platform.answers[platform.STATE_PATH] = (429, {"status": "too_soon"})
        self.assertFalse(self.Module._pan_sync_guarded())
        self.assertFalse(self.link.last_error)
