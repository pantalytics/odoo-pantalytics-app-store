# SPDX-License-Identifier: AGPL-3.0-or-later
"""Self-hosted: an app installed from its code on GitHub.

GitHub is stood in for at `requests.get` with archives built here, Odoo's
addons folder and data folder are folders of the test's own, and Odoo's own
install and upgrade (which commit and reload the registry) are stood in for
at `_pan_odoo_install` / `_pan_odoo_upgrade`.
"""

import io
import os
import shutil
import stat
import tempfile
import zipfile
from unittest.mock import patch

import odoo
from odoo.exceptions import UserError
from odoo.modules.module import Manifest
from odoo.tests import tagged

from ..models import ir_module_module_self, platform, self_install
from .test_pan_apps import KEY, PanAppsCase, _app

SERIES = odoo.release.series
APP_SHA = "a" * 40
OLD_SHA = "0" * 40
OCA_SHA = "b" * 40
APP_REPO = "https://github.com/pantalytics/odoo-style-pro"
OCA_REPO = "https://github.com/OCA/sign"


def manifest(name, depends=("base",), version=None):
    return repr(
        {
            "name": name,
            "version": version or f"{SERIES}.1.0.0",
            "depends": list(depends),
            "author": "Test",
            "license": "AGPL-3",
            "installable": True,
        }
    )


def archive(repo, commit, files, top=None, link=None):
    """A GitHub archive of `repo` at `commit`: {path: text} under
    `<repo>-<commit>/`."""
    top = top or f"{repo}-{commit}"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zipped:
        zipped.writestr(top + "/", "")
        for path, text in files.items():
            zipped.writestr(f"{top}/{path}", text)
        if link:
            info = zipfile.ZipInfo(f"{top}/{link}")
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zipped.writestr(info, "/etc/passwd")
    return buffer.getvalue()


def app_files(version=None, marker="new"):
    return {
        "pan_style_pro_test/__manifest__.py": manifest(
            "Style Pro", ("base", "pan_dep_a_test"), version
        ),
        "pan_style_pro_test/__init__.py": "",
        "pan_style_pro_test/marker.txt": marker,
        "pan_unused_test/__manifest__.py": manifest("Unused"),
        "README.md": "the repository's own files stay out",
    }


def oca_files():
    return {
        "pan_dep_a_test/__manifest__.py": manifest("Dep A", ("pan_dep_b_test",)),
        "pan_dep_a_test/__init__.py": "",
        "pan_dep_b_test/__manifest__.py": manifest("Dep B", ("base_setup",)),
        "pan_dep_b_test/__init__.py": "",
        "pan_other_test/__manifest__.py": manifest("Other"),
    }


def source(app_sha=APP_SHA, python=()):
    return {
        "repo": APP_REPO,
        "commits": {SERIES: app_sha},
        "requires": [{"repo": OCA_REPO, "commits": {SERIES: OCA_SHA}}],
        "python": list(python),
    }


class FakeResponse:
    def __init__(self, status, body=b""):
        self.status_code = status
        self.body = body
        self.headers = {"Content-Length": str(len(body))}

    def iter_content(self, chunk_size):
        for start in range(0, len(self.body), chunk_size):
            yield self.body[start : start + chunk_size]

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


class FakeGitHub:
    def __init__(self):
        self.archives = {}
        self.urls = []

    def add(self, repo_url, commit, body):
        owner, repo = self_install.parse_repo(repo_url)
        url = self_install.CODELOAD.format(owner=owner, repo=repo, commit=commit)
        self.archives[url] = body

    def get(self, url, **_kwargs):
        self.urls.append(url)
        if url in self.archives:
            return FakeResponse(200, self.archives[url])
        return FakeResponse(404)


@tagged("post_install", "-at_install")
class TestSelfInstall(PanAppsCase):
    def setUp(self):
        super().setUp()
        self.root = tempfile.mkdtemp(prefix="pan-apps-test-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.addons = os.path.join(self.root, "addons", SERIES)
        os.makedirs(self.addons)
        self.github = FakeGitHub()
        self.github.add(
            APP_REPO, APP_SHA, archive("odoo-style-pro", APP_SHA, app_files())
        )
        self.github.add(OCA_REPO, OCA_SHA, archive("sign", OCA_SHA, oca_files()))
        self.installs, self.upgrades = [], []
        Model = self.registry["ir.module.module"]
        case = self

        def odoo_install(records):
            case.installs.append(records.mapped("name"))
            if case.install_error:
                raise case.install_error
            return {"type": "ir.actions.client", "tag": "reload"}

        def odoo_upgrade(records):
            case.upgrades.append(sorted(records.mapped("name")))
            if case.install_error:
                raise case.install_error
            return True

        self.install_error = None
        for patcher in (
            patch.object(ir_module_module_self, "addons_dir", lambda: self.addons),
            patch.object(ir_module_module_self, "data_dir", lambda: self.root),
            patch.object(self_install.requests, "get", self.github.get),
            patch.object(Model, "_pan_odoo_install", odoo_install),
            patch.object(Model, "_pan_odoo_upgrade", odoo_upgrade),
            patch.object(odoo.addons, "__path__", list(odoo.addons.__path__)),
            patch.dict(os.environ, {}, clear=False),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop("ODOO_STAGE", None)
        self.addCleanup(Manifest._get_manifest_from_addons.cache_clear)
        self.platform.apps = [_app(source=source())]

    # --- helpers ---

    def _catalog(self):
        self.Module._cron_sync()
        return self._record()

    def _here(self, name):
        return os.path.isdir(os.path.join(self.addons, name))

    def _commit(self, name):
        return self_install.installed_commit(self.addons, name)

    def _pings(self):
        return [c[2] for c in self.platform.calls if c[1] == platform.PING_PATH]

    def _place_installed(self, sha=OLD_SHA, marker="old"):
        """The app as an earlier install left it: its folders and commits
        here, the module installed."""
        for name, files, commit in (
            ("pan_style_pro_test", app_files(marker=marker), sha),
            ("pan_dep_a_test", oca_files(), OCA_SHA),
            ("pan_dep_b_test", oca_files(), OCA_SHA),
        ):
            folder = os.path.join(self.addons, name)
            os.makedirs(folder)
            for path, text in files.items():
                if path.startswith(name + "/"):
                    with open(os.path.join(self.addons, path), "w") as handle:
                        handle.write(text)
            with open(os.path.join(folder, ".pan_commit"), "w") as handle:
                handle.write(commit)
        ir_module_module_self.reload_code_caches(self.addons)
        self.Module.sudo().update_list()
        self.Module.search(
            [("name", "in", ["pan_style_pro_test", "pan_dep_a_test", "pan_dep_b_test"])]
        ).write({"state": "installed"})

    # --- free, paid, hosted ---

    def test_a_free_app_installs_without_connecting(self):
        record = self._catalog()
        self.assertFalse(record.pan_paid)
        self.assertEqual(record.pan_source["commits"][SERIES], APP_SHA)
        action = record.button_immediate_install()
        self.assertEqual(action, {"type": "ir.actions.client", "tag": "reload"})
        paths = self.platform.paths()
        self.assertNotIn(platform.LINK_PREFIX + "/start", paths)
        self.assertNotIn(platform.INSTALL_PATH, paths)
        self.assertEqual(self.installs, [["pan_style_pro_test"]])
        self.assertEqual(self._commit("pan_style_pro_test"), APP_SHA)
        self.assertEqual(self._commit("pan_dep_a_test"), OCA_SHA)
        self.assertEqual(self._commit("pan_dep_b_test"), OCA_SHA)
        # only the depends closure: not the other modules of the repositories
        self.assertFalse(self._here("pan_unused_test"))
        self.assertFalse(self._here("pan_other_test"))
        self.assertFalse(self._here("README.md"))
        # Odoo knows the dependencies now, from their own code
        dep = self.Module.search([("name", "=", "pan_dep_a_test")])
        self.assertEqual(dep.state, "uninstalled")
        self.assertEqual(dep.dependencies_id.mapped("name"), ["pan_dep_b_test"])
        self.assertEqual(record.pan_store_state, "installed")
        self.assertFalse(record.pan_store_error)
        # nothing left over in the staging folder
        stage = self_install.staging_dir(self.root, SERIES)
        self.assertEqual(os.listdir(stage), [])

    def test_a_paid_app_connects_first_then_installs_itself(self):
        self.platform.apps = [_app(paid=True, source=source())]
        record = self._catalog()
        action = record.button_immediate_install()
        self.assertEqual(action["type"], "ir.actions.act_url")
        self.assertEqual(self.github.urls, [])
        self.assertEqual(self.installs, [])
        # the platform does not host this Odoo: after the approval it installs itself
        self.platform.answers[platform.STATE_PATH] = (
            200,
            {"apps": self.platform.apps, "hosted": False},
        )
        self.Link.accept_key(KEY)
        self.assertEqual(self.params.get_param("pan_apps.hosted"), "0")
        self.assertNotIn(platform.INSTALL_PATH, self.platform.paths())
        self.assertEqual(self.installs, [["pan_style_pro_test"]])
        self.assertEqual(self._commit("pan_style_pro_test"), APP_SHA)

    def test_a_hosted_odoo_keeps_the_platforms_path(self):
        self.platform.answers[platform.STATE_PATH] = (
            200,
            {"apps": self.platform.apps, "hosted": True},
        )
        self._connect()
        self.assertEqual(self.params.get_param("pan_apps.hosted"), "1")
        self._record().button_immediate_install()
        self.assertEqual(self.platform.paths()[-1], platform.INSTALL_PATH)
        self.assertEqual(self.github.urls, [])
        self.assertEqual(self.installs, [])
        self.assertEqual(self._record().pan_store_state, "installing")

    def test_a_connected_odoo_that_is_not_hosted_installs_itself(self):
        self.platform.answers[platform.STATE_PATH] = (
            200,
            {"apps": self.platform.apps, "hosted": False},
        )
        self._connect()
        self._record().button_immediate_install()
        self.assertNotIn(platform.INSTALL_PATH, self.platform.paths())
        self.assertEqual(self.installs, [["pan_style_pro_test"]])

    # --- what is refused ---

    def test_an_archive_that_is_not_the_commit_is_refused(self):
        self.github.add(
            APP_REPO,
            APP_SHA,
            archive("odoo-style-pro", APP_SHA, app_files(), top="odoo-style-pro-main"),
        )
        record = self._catalog()
        record.button_immediate_install()
        self.assertEqual(record.pan_store_state, "failed")
        self.assertIn("is not commit", record.pan_store_error)
        self.assertFalse(self._here("pan_style_pro_test"))
        self.assertEqual(self.installs, [])
        # the next read of the catalog keeps the reason on the card
        self.params.set_param("pan_apps.catalog_read", False)
        self.Module._cron_sync()
        self.assertEqual(record.pan_store_state, "failed")
        self.assertIn("is not commit", record.pan_store_error)

    def test_a_path_out_of_the_archive_is_refused(self):
        files = app_files()
        files["../../evil.py"] = "print('out')"
        self.github.add(APP_REPO, APP_SHA, archive("odoo-style-pro", APP_SHA, files))
        record = self._catalog()
        record.button_immediate_install()
        self.assertEqual(record.pan_store_state, "failed")
        self.assertIn("unsafe path", record.pan_store_error)
        self.assertFalse(os.path.exists(os.path.join(self.root, "evil.py")))
        self.assertEqual(self.installs, [])

    def test_a_link_in_the_archive_is_refused(self):
        self.github.add(
            APP_REPO,
            APP_SHA,
            archive(
                "odoo-style-pro", APP_SHA, app_files(), link="pan_style_pro_test/x"
            ),
        )
        record = self._catalog()
        record.button_immediate_install()
        self.assertIn("link", record.pan_store_error)
        self.assertEqual(self.installs, [])

    def test_a_dependency_in_no_repository_is_refused(self):
        found = {"app": ("/x", {"depends": ["base", "missing_mod"]})}
        with self.assertRaisesRegex(self_install.SelfInstallError, "missing_mod"):
            self_install.closure("app", found, lambda name: name == "base")

    def test_only_github_repositories_and_pinned_packages(self):
        for url in (
            "https://example.com/a/b",
            "http://github.com/a/b",
            "github.com/a/b",
        ):
            with self.assertRaises(self_install.SelfInstallError):
                self_install.parse_repo(url)
        for pin in ("markdown2", "markdown2>=2", "--index-url=x", "a==1; rm"):
            with self.assertRaises(self_install.SelfInstallError):
                self_install.parse_pins([pin])
        self.assertEqual(
            self_install.parse_pins(["pydantic-ai-slim[openai]==1.0.2"]),
            [("pydantic-ai-slim", "1.0.2", "pydantic-ai-slim[openai]==1.0.2")],
        )

    def test_odoo_sh_explains_the_submodule(self):
        record = self._catalog()
        with (
            patch.dict(os.environ, {"ODOO_STAGE": "production"}),
            self.assertRaisesRegex(UserError, "submodule") as caught,
        ):
            record.button_immediate_install()
        self.assertIn(APP_REPO, str(caught.exception))
        self.assertIn(OCA_REPO, str(caught.exception))
        self.assertIn(f"branch {SERIES}", str(caught.exception))
        self.assertEqual(self.github.urls, [])

    def test_a_copy_installs_nothing_itself(self):
        record = self._catalog()
        self.params.set_param("database.is_neutralized", True)
        with self.assertRaisesRegex(UserError, "is a copy"):
            record.button_immediate_install()
        self.assertEqual(self.github.urls, [])

    # --- a failed install leaves nothing behind ---

    def test_a_failed_install_takes_its_code_away(self):
        self.install_error = Exception("pan_dep_b_test: a view does not validate")
        record = self._catalog()
        action = record.button_immediate_install()
        self.assertEqual(action["params"]["type"], "danger")
        self.assertEqual(record.pan_store_state, "failed")
        self.assertIn("does not validate", record.pan_store_error)
        for name in ("pan_style_pro_test", "pan_dep_a_test", "pan_dep_b_test"):
            self.assertFalse(self._here(name), name)
        # the records Odoo wrote for the dependencies are gone with their code
        self.assertFalse(self.Module.search([("name", "=", "pan_dep_a_test")]))
        # the card is ours again
        self.assertTrue(record.exists())
        self.assertEqual(record._pan_from_store(), record)
        self.assertEqual(self._pings(), [])

    def test_a_dependency_odoo_finished_keeps_its_code(self):
        """Odoo commits module by module: a dependency it installed before
        the app failed is installed, and its code stays."""
        case = self

        def half_done(records):
            case.installs.append(records.mapped("name"))
            dep = case.Module.search([("name", "=", "pan_dep_b_test")])
            dep.write({"state": "installed", "latest_version": f"{SERIES}.1.0.0"})
            raise Exception("pan_style_pro_test: a view does not validate")

        record = self._catalog()
        with patch.object(
            self.registry["ir.module.module"], "_pan_odoo_install", half_done
        ):
            record.button_immediate_install()
        self.assertEqual(record.pan_store_state, "failed")
        self.assertTrue(self._here("pan_dep_b_test"))
        self.assertEqual(self._commit("pan_dep_b_test"), OCA_SHA)
        self.assertFalse(self._here("pan_dep_a_test"))
        self.assertFalse(self._here("pan_style_pro_test"))
        self.assertTrue(self.Module.search([("name", "=", "pan_dep_b_test")]))
        self.assertFalse(self.Module.search([("name", "=", "pan_dep_a_test")]))

    # --- Python packages ---

    def test_pins_go_to_pip_as_given_and_our_folder_is_first(self):
        # Pins may override a package Odoo already has (AI Pro's newer
        # cryptography and pyOpenSSL): nothing is refused, pip gets them as
        # the platform wrote them, and our folder is the first on sys.path.
        pins = [
            "pydantic-ai-slim[openai,mcp]==2.31.1",
            "markdown2==2.5.4",
            "cryptography==51.0.1",
            "pyOpenSSL==26.5.1",
        ]
        self.platform.apps = [_app(source=source(python=pins))]
        record = self._catalog()
        target = self_install.python_dir(self.root, SERIES)

        class Done:
            returncode = 0
            stdout = stderr = ""

        with (
            patch.object(self_install, "pip_available", return_value=True),
            patch.object(self_install.subprocess, "run", return_value=Done()) as run,
            patch.object(self_install.sys, "path", [*self_install.sys.path, target]),
        ):
            record.button_immediate_install()
            command = run.call_args.args[0]
            self.assertEqual(self_install.sys.path[0], target)
            self.assertEqual(self_install.sys.path.count(target), 1)
            self_install.put_first_on_path(target)
            self.assertEqual(self_install.sys.path.count(target), 1)
        self.assertEqual(command[1:4], ["-m", "pip", "install"])
        self.assertEqual(command[command.index("--target") + 1], target)
        self.assertIn("only-if-needed", command)
        self.assertEqual(command[-len(pins) :], pins)
        self.assertEqual(record.pan_store_state, "installed")
        self.assertEqual(self.installs, [["pan_style_pro_test"]])

    def test_pip_failing_is_on_the_card(self):
        self.platform.apps = [_app(source=source(python=["markdown2==2.5.4"]))]
        record = self._catalog()

        class Failed:
            returncode = 1
            stdout = ""
            stderr = "Collecting markdown2\nERROR: No matching distribution found for markdown2==2.5.4"

        with (
            patch.object(self_install, "pip_available", return_value=True),
            patch.object(self_install.subprocess, "run", return_value=Failed()),
        ):
            record.button_immediate_install()
        self.assertEqual(record.pan_store_state, "failed")
        self.assertIn("No matching distribution", record.pan_store_error)
        self.assertEqual(self.installs, [])

    def test_a_package_imported_before_pip_is_named_for_a_restart(self):
        target = os.path.join(self.root, "stale-check")
        os.makedirs(os.path.join(target, "requests"))
        os.makedirs(os.path.join(target, "pan_not_imported_pkg"))
        os.makedirs(os.path.join(target, "markdown2-2.5.4.dist-info"))
        self.assertEqual(self_install.stale_imports(target), ["requests"])

    def test_no_pip_is_said_plainly(self):
        self.platform.apps = [_app(source=source(python=["markdown2==2.5.3"]))]
        record = self._catalog()
        with patch.object(self_install, "pip_available", return_value=False):
            record.button_immediate_install()
        self.assertIn("pip is not installed", record.pan_store_error)

    # --- updates ---

    def test_a_newer_commit_shows_update_and_automatic_updates_runs_it(self):
        self._place_installed()
        record = self._catalog()
        # the cron read the catalog, saw the newer commit and updated at once
        self.assertEqual(
            self.upgrades, [["pan_dep_a_test", "pan_dep_b_test", "pan_style_pro_test"]]
        )
        self.assertEqual(self._commit("pan_style_pro_test"), APP_SHA)
        with open(os.path.join(self.addons, "pan_style_pro_test", "marker.txt")) as f:
            self.assertEqual(f.read(), "new")
        self.assertFalse(record.pan_update_available)
        self.assertEqual(self._pings()[-1]["event"], "update")

    def test_update_with_automatic_updates_off(self):
        self.params.set_param("pan_apps.auto_update", "off")
        self._place_installed()
        record = self._catalog()
        self.assertTrue(record.pan_update_available)
        self.assertEqual(self.upgrades, [])
        record.action_pan_update()
        self.assertEqual(len(self.upgrades), 1)
        self.assertEqual(self._commit("pan_style_pro_test"), APP_SHA)
        self.assertNotIn(platform.UPDATE_PATH, self.platform.paths())

    def test_a_failed_update_puts_the_old_code_back(self):
        self.params.set_param("pan_apps.auto_update", "off")
        self._place_installed()
        record = self._catalog()
        self.install_error = Exception("the upgrade broke")
        record.action_pan_update()
        self.assertEqual(self._commit("pan_style_pro_test"), OLD_SHA)
        with open(os.path.join(self.addons, "pan_style_pro_test", "marker.txt")) as f:
            self.assertEqual(f.read(), "old")
        self.assertEqual(record.pan_store_state, "failed")
        self.assertIn("the upgrade broke", record.pan_store_error)
        self.assertTrue(record.pan_update_available)

    def test_a_failed_automatic_update_is_not_retried_for_the_same_commit(self):
        self.install_error = Exception("the upgrade broke")
        self._place_installed()
        self._catalog()
        self.assertEqual(len(self.upgrades), 1)
        self.params.set_param("pan_apps.catalog_read", False)
        self.Module._cron_sync()
        self.assertEqual(len(self.upgrades), 1)

    def test_an_app_at_the_catalogs_commit_has_no_update(self):
        self._place_installed(sha=APP_SHA)
        record = self._catalog()
        self.assertFalse(record.pan_update_available)
        self.assertEqual(self.upgrades, [])

    # --- the anonymous count ---

    def test_an_install_is_counted_anonymously(self):
        self._catalog().button_immediate_install()
        (ping,) = self._pings()
        ident = self.params.get_param("pan_apps.anonymous_id")
        self.assertEqual(
            ping,
            {
                "id": ident,
                "app": "style_pro",
                "version": f"{SERIES}.1.0.0",
                "series": SERIES,
                "event": "install",
            },
        )
        self.assertNotEqual(ident, self.uuid)
        call = [c for c in self.platform.calls if c[1] == platform.PING_PATH][0]
        self.assertIsNone(call[3])  # no key

    def test_the_count_can_be_switched_off(self):
        self.assertTrue(
            self.env["res.config.settings"].create({}).pan_apps_anonymous_usage
        )
        self.env["res.config.settings"].create(
            {"pan_apps_anonymous_usage": False}
        ).execute()
        self.assertEqual(self.params.get_param("pan_apps.anonymous_usage"), "off")
        self._catalog().button_immediate_install()
        self.assertEqual(self.installs, [["pan_style_pro_test"]])
        self.assertEqual(self._pings(), [])

    def test_a_count_that_does_not_go_out_breaks_nothing(self):
        record = self._catalog()
        real = self.platform

        def failing(path, body, **kwargs):
            if path == platform.PING_PATH:
                raise platform.PlatformError("no answer")
            return real(path, body, **kwargs)

        with patch("odoo.addons.pan_apps.models.platform.call", failing):
            record.button_immediate_install()
        self.assertEqual(record.pan_store_state, "installed")

    def test_automatic_updates_off_needs_no_connection_here(self):
        settings = self.env["res.config.settings"].create(
            {"pan_apps_auto_update": False}
        )
        settings.execute()
        self.assertEqual(self.params.get_param("pan_apps.auto_update"), "off")
        self.assertNotIn(platform.AUTO_UPDATE_PATH, self.platform.paths())
