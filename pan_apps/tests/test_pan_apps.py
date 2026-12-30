# SPDX-License-Identifier: LGPL-3.0-or-later
"""Apps in a real Odoo: the store's records, Activate through the platform,
Update, Automatic Updates, the signed check and copies.

The platform is stood in for at `platform.call`, the one door every call
goes through, and signs with a key made here.
"""

import base64
from types import SimpleNamespace
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from ..models import platform
from ..models.ir_module_module import NOT_HOSTED_BEFORE
from ..models.link import REFUSALS

KEY = "mp_" + "A" * 52
ICON = "https://mcp.example.com/admin/static/apps/pan_style_pro.png?v=1"


def _app(**over):
    row = {
        "key": "style_pro",
        "module": "pan_style_pro_test",
        "name": "Style Pro",
        "summary": "A modern look for Odoo",
        "icon": ICON,
        "price": "Free",
        "state": "available",
        "error": "",
        "update_available": False,
        "updating": False,
    }
    row.update(over)
    return row


class FakePlatform:
    def __init__(self, case):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

        self.case = case
        self.private = Ed25519PrivateKey.generate()
        raw = self.private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        self.public = base64.b64encode(raw).decode()
        self.calls = []
        #: The person key each call named (X-Pantalytics-Person), beside
        #: `calls`: None for a call made for nobody.
        self.persons = []
        #: The address each call said (X-Pantalytics-Odoo-Url), None for none.
        self.addresses = []
        self.apps = [_app()]
        self.auto_update = None
        # The platform hosts this Odoo, unless a test says otherwise.
        self.hosted = True
        self.staging = False
        #: The workspace pan_apps' own signed answer names, when set.
        self.workspace_name = None
        self.answers = {}

    def entitlement(self, db_uuid):
        payload = {
            "app": "pan_apps",
            "db_uuid": db_uuid,
            "status": "active",
            "staging": self.staging,
            "valid_until": "2099-01-01T00:00:00+00:00",
        }
        if self.workspace_name is not None:
            payload["workspace_name"] = self.workspace_name
        signature = base64.b64encode(
            self.private.sign(platform.canonical_json(payload))
        ).decode()
        return {"entitlement": payload, "signature": signature}

    def __call__(
        self,
        path,
        body,
        key=None,
        method="POST",
        timeout=None,
        person=None,
        address=None,
    ):
        self.calls.append((method, path, body, key))
        self.persons.append(person)
        self.addresses.append(address)
        if path in self.answers:
            answer = self.answers[path]
            if isinstance(answer, Exception):
                raise answer
            return answer
        if path == platform.HEARTBEAT_PATH:
            return 200, self.entitlement(body["db_uuid"])
        if path == platform.STATE_PATH:
            return 200, {
                "apps": self.apps,
                "auto_update": self.auto_update,
                "hosted": self.hosted,
            }
        if path == platform.LINK_END_PATH:
            return 200, {"status": "ended"}
        if path == platform.CATALOG_PATH:
            return 200, {"apps": self.apps, "listings": {}}
        if path == platform.LINK_PREFIX + "/start":
            return 200, {
                "status": "started",
                "user_code": "ABCD-1234",
                "verify_url": "https://mcp.example.com/admin/link",
                "verify_url_complete": "https://mcp.example.com/admin/link?code=ABCD-1234",
                "device_token": "token",
            }
        if path == platform.PERSON_START_PATH:
            return 200, {
                "status": "started",
                "user_code": "WXYZ-5678",
                "device_token": "person-token",
                "verify_url": "https://mcp.example.com/admin/person",
                "verify_url_complete": "https://mcp.example.com/admin/person?code=WXYZ-5678",
                "expires_at": "2099-01-01T00:00:00+00:00",
                "interval_seconds": 5,
            }
        if path == platform.PERSON_POLL_PATH:
            return 200, {"status": "pending"}
        return 200, {"status": "ok"}

    def person_of(self, path):
        """The person key the last call to `path` named."""
        for (_m, called, _b, _k), person in zip(
            reversed(self.calls), reversed(self.persons), strict=True
        ):
            if called == path:
                return person
        raise AssertionError(f"{path} was not called")

    def paths(self):
        return [path for _m, path, _b, _k in self.calls]


class PanAppsCase(TransactionCase):
    """A connected-to-nothing Odoo with the platform stood in for."""

    def setUp(self):
        super().setUp()
        self.platform = FakePlatform(self)
        for target, value in (
            ("odoo.addons.pan_apps.models.platform.call", self.platform),
            (
                "odoo.addons.pan_apps.models.platform.public_key",
                lambda: self.platform.public,
            ),
        ):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.Link = self.env["pan.apps.link"]
        self.Module = self.env["ir.module.module"]
        self.params = self.env["ir.config_parameter"].sudo()
        self.uuid = self.params.get_param("database.uuid")

    def _connect(self):
        self.Link.accept_key(KEY)
        return self.Link.current()

    def _record(self):
        return self.Module.search([("name", "=", "pan_style_pro_test")])


@tagged("post_install", "-at_install")
class TestPanApps(PanAppsCase):
    # --- pairing and the signed check ---

    def test_the_key_from_the_build_connects_and_reads_the_store(self):
        link = self._connect()
        self.assertEqual(link.status, "active")
        self.assertFalse(link.staging)
        self.assertEqual(
            self.platform.paths(), [platform.HEARTBEAT_PATH, platform.STATE_PATH]
        )
        _m, _p, body, key = self.platform.calls[1]
        self.assertEqual((body, key), ({"db_uuid": self.uuid}, KEY))

    def test_something_that_is_not_a_key_is_refused(self):
        with self.assertRaises(UserError):
            self.Link.accept_key("not-a-key")

    def test_an_answer_not_signed_by_pantalytics_is_not_taken(self):
        self.platform.answers[platform.HEARTBEAT_PATH] = (
            200,
            {
                "entitlement": {
                    "app": "pan_apps",
                    "db_uuid": self.uuid,
                    "staging": True,
                },
                "signature": "AAAA",
            },
        )
        link = self._connect()
        self.assertFalse(link.staging)
        self.assertIn("not signed", link.last_error)

    def test_a_copy_is_told_so_by_the_platform(self):
        self.platform.staging = True
        self._connect()
        self.assertTrue(self.Link.is_copy())

    def test_a_neutralized_database_is_a_copy(self):
        self._connect()
        self.assertFalse(self.Link.is_copy())
        self.params.set_param("database.is_neutralized", True)
        self.assertTrue(self.Link.is_copy())

    # --- the store in Apps ---

    def test_an_app_not_here_shows_in_apps_with_the_platforms_words(self):
        self._connect()
        record = self._record()
        self.assertEqual(record.state, "uninstalled")
        self.assertEqual(record.shortdesc, "Style Pro")
        self.assertEqual(record.summary, "A modern look for Odoo")
        self.assertEqual(record.icon, ICON)
        self.assertTrue(record.application)
        self.assertEqual(
            (record.pan_store_key, record.pan_store_state), ("style_pro", "available")
        )

    def test_an_app_not_here_reads_like_apps_does(self):
        """Apps reads the icon picture of every card: the platform's URL,
        with its ?v= cache key, must not break the list."""
        self.Module._cron_sync()
        self.assertTrue(self._record().icon.startswith("https://"))
        rows = self.Module.with_context(pan_apps_store=1).web_search_read(
            [("name", "=", "pan_style_pro_test")],
            {"icon": {}, "icon_image": {}, "icon_flag": {}, "pan_card_line": {}},
        )
        self.assertEqual(rows["length"], 1)
        self.assertFalse(rows["records"][0]["icon_image"])

    def test_a_module_that_is_here_keeps_its_own_record(self):
        self.platform.apps = [_app(key="mine", module="base_setup", state="installed")]
        self._connect()
        base_setup = self.Module.search([("name", "=", "base_setup")])
        self.assertEqual(base_setup.state, "installed")
        self.assertNotEqual(base_setup.shortdesc, "Style Pro")
        self.assertEqual(base_setup.pan_store_state, "installed")

    def test_an_app_the_store_dropped_leaves_apps(self):
        self._connect()
        self.platform.apps = []
        self.Module._pan_sync()
        self.assertFalse(self._record())

    def test_a_failed_install_shows_why(self):
        self.platform.apps = [_app(state="failed", error="not in the repository")]
        self._connect()
        record = self._record()
        self.assertEqual(record.pan_store_state, "failed")
        self.assertEqual(record.pan_store_error, "not in the repository")

    # --- Activate ---

    def test_activate_asks_the_platform_and_shows_installing(self):
        self._connect()
        record = self._record()
        action = record.button_immediate_install()
        method, path, body, key = self.platform.calls[-1]
        self.assertEqual((method, path, key), ("POST", platform.INSTALL_PATH, KEY))
        self.assertEqual(
            body, {"db_uuid": self.uuid, "app": "style_pro", "auto_update": True}
        )
        self.assertEqual(record.state, "uninstalled")
        self.assertEqual(record.pan_store_state, "installing")
        self.assertEqual(action["tag"], "display_notification")

    def test_a_refusal_reads_as_what_it_means(self):
        self._connect()
        self.platform.answers[platform.INSTALL_PATH] = (429, {"status": "limited"})
        with self.assertRaisesRegex(UserError, "Hourly limit"):
            self._record().button_immediate_install()

    def test_a_copy_installs_nothing(self):
        self._connect()
        self.params.set_param("database.is_neutralized", True)
        calls = len(self.platform.calls)
        with self.assertRaisesRegex(UserError, "staging database"):
            self._record().button_immediate_install()
        self.assertEqual(len(self.platform.calls), calls)

    def test_odoo_never_marks_a_module_without_code_to_install(self):
        self._connect()
        with self.assertRaises(UserError):
            self._record().button_install()
        self.assertEqual(self._record().state, "uninstalled")

    # --- an app whose code came with another app's repository ---

    def _code_here(self, **depends):
        """Only these modules have code here, each with what it needs."""
        found = {name: {"depends": needs} for name, needs in depends.items()}
        return patch(
            "odoo.addons.pan_apps.models.ir_module_module.Manifest.for_addon",
            lambda name, **_kw: found.get(name),
        )

    def test_code_here_without_what_it_needs_goes_through_the_platform(self):
        """2026-12-24, a new hosted Odoo: Dutch bookkeeping came with Open
        Accounting's repository, and Activate said that a module it depends on
        "is not available in your system"."""
        self._connect()
        record = self._record()
        with self._code_here(pan_style_pro_test=["between"], between=["oca_module"]):
            record.button_immediate_install()
        self.assertEqual(self.platform.calls[-1][1], platform.INSTALL_PATH)
        self.assertEqual(record.pan_store_state, "installing")

    def test_code_here_with_all_it_needs_is_odoo_s_own_install(self):
        self._connect()
        record = self._record()
        with self._code_here(pan_style_pro_test=["base"], base=[]):
            self.assertFalse(record._pan_from_store())

    def test_an_odoo_of_your_own_asks_the_platform_nothing_for_it(self):
        self._connect()
        record = self._record()
        self.params.set_param("pan_apps.hosted", "0")
        with self._code_here(pan_style_pro_test=["oca_module"]):
            self.assertFalse(record._pan_from_store())

    # --- before the Odoo is connected: the public catalog ---

    def test_not_connected_shows_our_apps_from_the_public_catalog(self):
        self.Module._cron_sync()
        self.assertEqual(
            self.platform.calls, [("GET", platform.CATALOG_PATH, None, None)]
        )
        record = self._record()
        self.assertEqual(record.shortdesc, "Style Pro")
        self.assertEqual(record.pan_store_key, "style_pro")
        self.assertEqual(record.pan_store_state, "available")
        self.assertEqual(record.module_type, "pantalytics")

    def test_an_app_that_is_not_here_yet_sits_in_its_own_category(self):
        def store(**over):
            self.Module._pan_apply_store({"apps": [_app(**over)]}, catalog=True)
            return self._record().category_id

        field_service = self.env.ref("base.module_category_services_field_service")
        self.assertEqual(store(category="Services/Field Service"), field_service)
        self.assertEqual(field_service.parent_id.name, "Services")
        # Moves when the store says so, and stays when it says nothing usable.
        services = self.env.ref("base.module_category_services")
        self.assertEqual(store(category="Services"), services)
        for unread in (None, "", "/", ["Sales"], 3):
            self.assertEqual(store(category=unread), services)

    def test_the_same_category_again_writes_nothing(self):
        # Odoo's own Sign category has no parent, so its path never matches
        # the manifest's: compare the category, not the path.
        apps = {"apps": [_app(category="Sales/Sign")]}
        self.Module._pan_apply_store(apps, catalog=True)
        record = self._record()
        self.assertEqual(
            record.category_id, self.env.ref("base.module_category_sales_sign")
        )
        with patch.object(type(self.Module), "write") as write:
            self.Module._pan_apply_store(apps, catalog=True)
        write.assert_not_called()

    def test_the_catalog_is_read_once_an_hour(self):
        self.Module._cron_sync()
        self.Module._cron_sync()
        self.assertEqual(self.platform.paths(), [platform.CATALOG_PATH])

    def test_a_catalog_that_does_not_answer_breaks_nothing(self):
        self.platform.answers[platform.CATALOG_PATH] = (503, {})
        self.Module._cron_sync()
        self.assertFalse(self._record())

    def test_the_catalog_is_read_at_install(self):
        """Apps shows our cards from its first visit, not after the cron's
        first run a minute or more later."""
        from odoo.addons import pan_apps

        with patch.object(
            pan_apps, "tools", SimpleNamespace(config={"test_enable": False})
        ):
            pan_apps.post_init_hook(self.env)
        self.assertEqual(self._record().pan_store_state, "available")
        self.assertTrue(self.params.get_param("pan_apps.catalog_read"))
        # the cron does not read it again within the hour
        self.Module._cron_sync()
        self.assertEqual(self.platform.paths(), [platform.CATALOG_PATH])

    def test_a_catalog_that_does_not_answer_at_install_is_left_to_the_cron(self):
        from odoo.addons import pan_apps

        self.platform.answers[platform.CATALOG_PATH] = (503, {})
        with patch.object(
            pan_apps, "tools", SimpleNamespace(config={"test_enable": False})
        ):
            pan_apps.post_init_hook(self.env)
        self.assertFalse(self._record())
        self.assertFalse(self.params.get_param("pan_apps.catalog_read"))
        self.platform.answers.pop(platform.CATALOG_PATH)
        self.Module._cron_sync()
        self.assertTrue(self._record())

    def test_a_test_run_reads_no_catalog_at_install(self):
        from odoo.addons import pan_apps

        with patch.object(
            pan_apps, "tools", SimpleNamespace(config={"test_enable": True})
        ):
            pan_apps.post_init_hook(self.env)
        self.assertEqual(self.platform.calls, [])

    def test_install_when_not_connected_connects_then_installs(self):
        # A paid app: a free one installs itself (test_self_install).
        self.platform.apps = [_app(paid=True)]
        self.Module._cron_sync()
        Link = type(self.Link)
        connect, backs = Link.action_connect, []

        def remember(link):
            backs.append(link.env.context.get("pan_apps_back"))
            return connect(link)

        with patch.object(Link, "action_connect", remember):
            action = self._record().button_immediate_install()
        self.assertEqual(action["type"], "ir.actions.act_url")
        self.assertIn("code=ABCD-1234", action["url"])
        # back on the app's own page after the approval, where it installs
        self.assertEqual(backs, [f"/odoo/apps/{self._record().id}"])
        self.assertNotIn(platform.INSTALL_PATH, self.platform.paths())
        # the person approves; the key comes back and the install runs
        self.Link.accept_key(KEY)
        install = [c for c in self.platform.calls if c[1] == platform.INSTALL_PATH]
        self.assertEqual(len(install), 1)
        self.assertEqual(install[0][2]["app"], "style_pro")
        self.assertEqual(self._record().pan_store_state, "installing")
        # asked once: a second connection installs nothing more
        self.Link.accept_key(KEY)
        install = [c for c in self.platform.calls if c[1] == platform.INSTALL_PATH]
        self.assertEqual(len(install), 1)

    def _ask_install_then_connect(self):
        self.platform.apps = [_app(paid=True)]
        self.Module._cron_sync()
        with patch.object(type(self.Link), "action_connect", lambda link: {}):
            self._record().button_immediate_install()

    def test_no_state_on_connect_installs_nothing_and_says_so(self):
        """#34: without the state this Odoo cannot tell whether Pantalytics
        hosts it, so the install waits for the person instead of guessing."""
        self._ask_install_then_connect()
        self.platform.answers[platform.STATE_PATH] = platform.PlatformError(
            platform.NO_ANSWER
        )
        self.Link.accept_key(KEY)
        self.assertNotIn(platform.INSTALL_PATH, self.platform.paths())
        self.assertEqual(
            self.Link.current().last_error,
            "Style Pro was not installed: Pantalytics did not answer. "
            "Try again in a minute.",
        )

    def test_the_state_is_asked_once_more_before_the_install(self):
        self._ask_install_then_connect()
        sync, tries = type(self.Module)._pan_sync_guarded, []

        def first_fails(module):
            tries.append(1)
            return False if len(tries) == 1 else sync(module)

        with patch.object(type(self.Module), "_pan_sync_guarded", first_fails):
            self.Link.accept_key(KEY)
        self.assertEqual(len(tries), 2)
        self.assertIn(platform.INSTALL_PATH, self.platform.paths())

    # --- Update, and updates by themselves ---

    def test_update_asks_the_platform(self):
        self.platform.apps = [
            _app(
                key="mine",
                module="base_setup",
                state="installed",
                update_available=True,
            )
        ]
        self._connect()
        base_setup = self.Module.search([("name", "=", "base_setup")])
        self.assertTrue(base_setup.pan_update_available)
        base_setup.action_pan_update()
        _m, path, body, _k = self.platform.calls[-1]
        self.assertEqual((path, body["app"]), (platform.UPDATE_PATH, "mine"))
        self.assertTrue(base_setup.pan_updating)

    def test_updates_switched_off_before_are_turned_on_again(self):
        self.platform.auto_update = False
        self._connect()
        self.Module._pan_sync()
        method, path, body, _k = [
            call for call in self.platform.calls if call[1] == platform.AUTO_UPDATE_PATH
        ][-1]
        self.assertEqual((method, body["enabled"]), ("PUT", True))

    def test_a_server_that_does_not_take_it_does_not_stop_the_sync(self):
        self.platform.auto_update = False
        self.platform.answers[platform.AUTO_UPDATE_PATH] = (
            502,
            {"status": "host_error"},
        )
        self._connect()
        self.Module._pan_sync()
        self.assertIn(platform.AUTO_UPDATE_PATH, self.platform.paths())
        self.assertTrue(self._record())

    def test_updates_that_are_on_are_left_alone(self):
        self.platform.auto_update = True
        self._connect()
        self.Module._pan_sync()
        self.assertNotIn(platform.AUTO_UPDATE_PATH, self.platform.paths())

    def test_the_sync_cron_runs_while_something_installs(self):
        self._connect()
        self._record().button_immediate_install()
        before = len(self.platform.calls)
        self.Module._cron_sync()
        self.assertEqual(self.platform.paths()[before:], [platform.STATE_PATH])
        self.Module._cron_sync()
        # the platform said available again: nothing under way, synced just now
        self.assertEqual(len(self.platform.calls), before + 1)


@tagged("post_install", "-at_install")
class TestNotHosted(PanAppsCase):
    """An Odoo Pantalytics does not host (Odoo.sh, Cloudpepper, self-hosted)
    is connected like any other. The store answering `not_hosted` is what
    such an Odoo is, not something that went wrong: Settings must not show
    it in red, and the apps still come from the catalog. Found by the
    end-to-end run against the real platform, 2026-12-11."""

    def setUp(self):
        super().setUp()
        self.platform.answers[platform.STATE_PATH] = (409, {"status": "not_hosted"})

    def test_connecting_an_odoo_we_do_not_host_shows_no_error(self):
        link = self._connect()
        self.assertEqual(link.status, "active")
        self.assertFalse(link.last_error)
        self.assertTrue(self._record())

    def test_a_stale_not_hosted_error_is_cleared_by_the_next_sync(self):
        link = self._connect()
        for stored in (REFUSALS["not_hosted"], NOT_HOSTED_BEFORE):
            link.sudo().last_error = stored
            self.Module._pan_sync_guarded()
            self.assertFalse(link.last_error, stored)
