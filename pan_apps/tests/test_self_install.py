# SPDX-License-Identifier: AGPL-3.0-or-later
"""Self-hosted: an app installed from its code on GitHub.

GitHub is stood in for at `requests.get` with archives built here, Odoo's
addons folder and data folder are folders of the test's own, and Odoo's own
install and upgrade (which commit and reload the registry) are stood in for
at `_pan_odoo_install` / `_pan_odoo_upgrade`. Activate and Update queue the
work; the tests then run the store's cron, which does it.
"""

import io
import json
import os
import shutil
import stat
import sys
import tempfile
import threading
import types
import zipfile
from unittest.mock import _patch, patch

import odoo
from odoo.exceptions import UserError
from odoo.modules.module import Manifest
from odoo.tests import tagged

from ..models import fresh_code, ir_module_module_self, platform, self_install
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


LOCK = [
    "markdown2==2.5.4 --hash=sha256:" + "1" * 64,
    "typing-extensions==4.15.0 --hash=sha256:"
    + "2" * 64
    + " --hash=sha256:"
    + "3" * 64,
]


def source(app_sha=APP_SHA, python=(), **extra):
    return {
        "repo": APP_REPO,
        "commits": {SERIES: app_sha},
        "requires": [{"repo": OCA_REPO, "commits": {SERIES: OCA_SHA}}],
        "python": python if isinstance(python, dict) else list(python),
        **extra,
    }


def write_commit(folder, commit, app=None, repo=None):
    with open(os.path.join(folder, ".pan_commit"), "w") as handle:
        handle.write(commit)
    if app:
        with open(os.path.join(folder, ".pan_source"), "w") as handle:
            json.dump(
                {"repo": repo, "series": SERIES, "app": app, "commit": commit}, handle
            )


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

    def _activate(self, record):
        """Activate, then the cron that does the work."""
        action = record.button_immediate_install()
        self.Module._cron_sync()
        return action

    def _update(self, record):
        action = record.action_pan_update()
        self.Module._cron_sync()
        return action

    def _set_disk_commit(self, name, commit):
        with open(os.path.join(self.addons, name, ".pan_commit"), "w") as handle:
            handle.write(commit)

    def _here(self, name):
        return os.path.isdir(os.path.join(self.addons, name))

    def _commit(self, name):
        return self_install.installed_commit(self.addons, name)

    def _pings(self):
        return [c[2] for c in self.platform.calls if c[1] == platform.PING_PATH]

    def _place_installed(self, sha=OLD_SHA, marker="old", dep_app="pan_style_pro_test"):
        """The app as an earlier install left it: its folders and commits
        here, the module installed."""
        for name, files, commit, repo, app in (
            (
                "pan_style_pro_test",
                app_files(marker=marker),
                sha,
                "pantalytics/odoo-style-pro",
                "pan_style_pro_test",
            ),
            ("pan_dep_a_test", oca_files(), OCA_SHA, "OCA/sign", dep_app),
            ("pan_dep_b_test", oca_files(), OCA_SHA, "OCA/sign", dep_app),
        ):
            folder = os.path.join(self.addons, name)
            os.makedirs(folder)
            for path, text in files.items():
                if path.startswith(name + "/"):
                    with open(os.path.join(self.addons, path), "w") as handle:
                        handle.write(text)
            write_commit(folder, commit, app, repo)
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
        # the click only queues: the cron does the work
        self.assertEqual(action["params"]["title"], "Installing Style Pro")
        self.assertEqual(record.pan_store_state, "installing")
        self.assertEqual(self.github.urls, [])
        self.assertEqual(self.installs, [])
        self.Module._cron_sync()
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
        self.assertEqual(os.listdir(stage), [self_install.LOCK_FILE])
        # where the code came from is known
        self.assertEqual(
            self_install.placement(self.addons, "pan_dep_a_test"),
            {
                "repo": "OCA/sign",
                "series": SERIES,
                "app": "pan_style_pro_test",
                "commit": OCA_SHA,
            },
        )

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
        self.assertEqual(self.params.get_str("pan_apps.hosted"), "0")
        # accepting the key only queues the install: nothing long runs in it
        self.assertEqual(self.installs, [])
        self.assertEqual(self.github.urls, [])
        self.assertEqual(self._record().pan_store_state, "installing")
        self.Module._cron_sync()
        self.assertNotIn(platform.INSTALL_PATH, self.platform.paths())
        self.assertEqual(self.installs, [["pan_style_pro_test"]])
        self.assertEqual(self._commit("pan_style_pro_test"), APP_SHA)

    def test_a_hosted_odoo_keeps_the_platforms_path(self):
        self.platform.answers[platform.STATE_PATH] = (
            200,
            {"apps": self.platform.apps, "hosted": True},
        )
        self._connect()
        self.assertEqual(self.params.get_str("pan_apps.hosted"), "1")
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
        self._activate(self._record())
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
        self._activate(record)
        self.assertEqual(record.pan_store_state, "failed")
        self.assertIn("is not commit", record.pan_store_error)
        self.assertFalse(self._here("pan_style_pro_test"))
        self.assertEqual(self.installs, [])
        # the next read of the catalog keeps the reason on the card
        self.params.set_str("pan_apps.catalog_read", False)
        self.Module._cron_sync()
        self.assertEqual(record.pan_store_state, "failed")
        self.assertIn("is not commit", record.pan_store_error)

    def test_a_path_out_of_the_archive_is_refused(self):
        files = app_files()
        files["../../evil.py"] = "print('out')"
        self.github.add(APP_REPO, APP_SHA, archive("odoo-style-pro", APP_SHA, files))
        record = self._catalog()
        self._activate(record)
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
        self._activate(record)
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
        self.params.set_bool("database.is_neutralized", True)
        with self.assertRaisesRegex(UserError, "is a copy"):
            record.button_immediate_install()
        self.assertEqual(self.github.urls, [])

    # --- a failed install leaves nothing behind ---

    def test_a_failed_install_takes_its_code_away(self):
        self.install_error = Exception("pan_dep_b_test: a view does not validate")
        record = self._catalog()
        self._activate(record)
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
            self._activate(record)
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
            self._activate(record)
            command = run.call_args.args[0]
            self.assertEqual(self_install.sys.path[0], target)
            self.assertEqual(self_install.sys.path.count(target), 1)
            self_install.put_first_on_path(target)
            self.assertEqual(self_install.sys.path.count(target), 1)
        self.assertEqual(command[1:4], ["-m", "pip", "install"])
        self.assertEqual(command[command.index("--target") + 1], target)
        self.assertIn("only-if-needed", command)
        self.assertIn("--only-binary=:all:", command)
        self.assertNotIn("--no-deps", command)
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
            self._activate(record)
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
            self._activate(record)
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
        self.params.set_str("pan_apps.auto_update", "off")
        self._place_installed()
        record = self._catalog()
        self.assertTrue(record.pan_update_available)
        self.assertEqual(self.upgrades, [])
        record.action_pan_update()
        self.assertTrue(record.pan_updating)
        self.assertEqual(self.upgrades, [])
        self.Module._cron_sync()
        self.assertEqual(len(self.upgrades), 1)
        self.assertFalse(record.pan_updating)
        self.assertEqual(self._commit("pan_style_pro_test"), APP_SHA)
        self.assertNotIn(platform.UPDATE_PATH, self.platform.paths())

    def test_a_failed_update_puts_the_old_code_back(self):
        self.params.set_str("pan_apps.auto_update", "off")
        self._place_installed()
        record = self._catalog()
        self.install_error = Exception("the upgrade broke")
        self._update(record)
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
        self.params.set_str("pan_apps.catalog_read", False)
        self.Module._cron_sync()
        self.assertEqual(len(self.upgrades), 1)

    def test_an_app_at_the_catalogs_commit_has_no_update(self):
        self._place_installed(sha=APP_SHA)
        record = self._catalog()
        self.assertFalse(record.pan_update_available)
        self.assertEqual(self.upgrades, [])

    # --- the anonymous count ---

    def test_an_install_is_counted_anonymously(self):
        self._activate(self._catalog())
        (ping,) = self._pings()
        ident = self.params.get_str("pan_apps.anonymous_id")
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
        self.assertEqual(self.params.get_str("pan_apps.anonymous_usage"), "off")
        self._activate(self._catalog())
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
            self._activate(record)
        self.assertEqual(record.pan_store_state, "installed")

    def test_automatic_updates_off_needs_no_connection_here(self):
        settings = self.env["res.config.settings"].create(
            {"pan_apps_auto_update": False}
        )
        settings.execute()
        self.assertEqual(self.params.get_str("pan_apps.auto_update"), "off")
        self.assertNotIn(platform.AUTO_UPDATE_PATH, self.platform.paths())

    # --- which path ---

    def test_once_hosted_a_not_connected_odoo_does_not_install_itself(self):
        record = self._catalog()
        self.params.set_str("pan_apps.hosted", "1")
        action = record.button_immediate_install()
        self.assertEqual(action["type"], "ir.actions.act_url")
        self.Module._cron_sync()
        self.assertEqual(self.github.urls, [])
        self.assertEqual(self.installs, [])

    def test_a_link_that_is_not_active_installs_nothing(self):
        record = self._catalog()
        self.platform.hosted = False
        link = self._connect()
        link.status = "invalid"
        with self.assertRaisesRegex(UserError, "Connect this Odoo"):
            record.button_immediate_install()
        self.Module._cron_sync()
        self.assertEqual(self.github.urls, [])
        self.assertEqual(self.installs, [])

    def test_hosted_stays_while_another_addons_path_has_our_apps(self):
        self.params.set_str("pan_apps.hosted", "1")
        elsewhere = os.path.join(self.root, "provider")
        os.makedirs(os.path.join(elsewhere, "pan_style_pro_test"))
        with open(
            os.path.join(elsewhere, "pan_style_pro_test", "__manifest__.py"), "w"
        ) as handle:
            handle.write(manifest("Style Pro"))
        self.platform.hosted = False
        with patch.object(odoo.addons, "__path__", [*odoo.addons.__path__, elsewhere]):
            self._connect()
        self.assertEqual(self.params.get_str("pan_apps.hosted"), "1")
        # without code elsewhere, an explicit false is taken
        self.Module._pan_sync()
        self.assertEqual(self.params.get_str("pan_apps.hosted"), "0")

    def test_an_unknown_hosting_waits_for_the_store_before_installing(self):
        record = self._catalog()
        self.platform.answers[platform.STATE_PATH] = (500, {})
        self._connect()
        self.assertFalse(self.params.get_str("pan_apps.hosted"))
        record.button_immediate_install()
        self.Module._cron_sync()
        self.assertEqual(self.github.urls, [])
        self.assertNotIn(platform.INSTALL_PATH, self.platform.paths())
        self.assertEqual(record.pan_store_state, "installing")
        self.assertIn("Waiting for Pantalytics", record.pan_store_error)
        # the store answers again: this Odoo is not hosted, so it installs
        self.platform.answers[platform.STATE_PATH] = (
            200,
            {"apps": self.platform.apps, "hosted": False},
        )
        self.Module._cron_sync()
        self.assertEqual(self.installs, [["pan_style_pro_test"]])
        self.assertEqual(record.pan_store_state, "installed")

    def test_odoo_sh_is_known_by_its_layout(self):
        first = os.path.join(self.root, "src-odoo")
        second = os.path.join(self.root, "data")
        os.makedirs(first)
        with patch.object(ir_module_module_self, "ODOO_SH_PATHS", (first, second)):
            self.assertFalse(ir_module_module_self.on_odoo_sh())
            os.makedirs(second)
            self.assertTrue(ir_module_module_self.on_odoo_sh())

    # --- what the catalog may ask ---

    def test_only_repositories_of_pantalytics_and_the_oca(self):
        self.assertEqual(
            self_install.parse_repo("https://github.com/OCA/sign"), ("OCA", "sign")
        )
        self.assertEqual(
            self_install.parse_repo("https://github.com/pantalytics/x.git"),
            ("pantalytics", "x"),
        )
        with self.assertRaisesRegex(self_install.SelfInstallError, "takes no code"):
            self_install.parse_repo("https://github.com/someone/odoo-style-pro")
        self.platform.apps = [
            _app(source={**source(), "repo": "https://github.com/someone/x"})
        ]
        record = self._catalog()
        self._activate(record)
        self.assertEqual(record.pan_store_state, "failed")
        self.assertEqual(self.github.urls, [])

    def test_a_full_lock_is_installed_exactly_with_its_hashes(self):
        seen = []

        class Done:
            returncode = 0
            stdout = stderr = ""

        def run(command, **_kwargs):
            requirements = command[command.index("-r") + 1]
            with open(requirements) as handle:
                seen.append((command, handle.read()))
            return Done()

        target = os.path.join(self.root, "py")
        with patch.object(self_install, "pip_available", return_value=True):
            done = self_install.install_python(LOCK, target, run=run, lock=True)
        ((command, requirements),) = seen
        self.assertEqual(done, ["markdown2==2.5.4", "typing-extensions==4.15.0"])
        for option in ("--no-deps", "--only-binary=:all:", "--require-hashes"):
            self.assertIn(option, command)
        self.assertEqual(command[command.index("--target") + 1], target)
        self.assertNotIn(LOCK[0], command)  # the lines go in the file, not argv
        self.assertEqual(requirements, "".join(line + "\n" for line in LOCK))
        self.assertFalse(os.path.exists(command[command.index("-r") + 1]))

    def test_a_lock_line_without_a_hash_is_refused(self):
        for line in (
            "markdown2==2.5.4",
            "markdown2==2.5.4 --hash=md5:" + "a" * 32,
            "markdown2==2.5.4 --hash=sha256:" + "a" * 63,
            "markdown2>=2 --hash=sha256:" + "a" * 64,
            "markdown2==2.5.4 --hash=sha256:" + "a" * 64 + " --index-url=x",
            "-r other.txt",
        ):
            with self.assertRaises(self_install.SelfInstallError, msg=line):
                self_install.parse_lock([line])

    def test_the_catalogs_python_per_series(self):
        lines, lock = self_install.python_for(
            {"python": {SERIES: LOCK, "99.0": ["x==1"]}, "python_lock": True}, SERIES
        )
        self.assertEqual((lines, lock), (LOCK, True))
        self.assertEqual(
            self_install.python_for({"python": {"99.0": LOCK}}, SERIES), ([], False)
        )
        self.assertEqual(self_install.python_for({"python": {}}, SERIES), ([], False))
        self.assertEqual(
            self_install.python_for({"python": ["markdown2==2.5.4"]}, SERIES),
            (["markdown2==2.5.4"], False),
        )

    def test_the_catalogs_lock_reaches_pip(self):
        self.platform.apps = [
            _app(source=source(python={SERIES: LOCK}, python_lock=True))
        ]
        record = self._catalog()
        with patch.object(self_install, "install_python", return_value=[]) as pip:
            self._activate(record)
        self.assertEqual(pip.call_args.args[0], LOCK)
        self.assertTrue(pip.call_args.kwargs["lock"])
        self.assertEqual(record.pan_store_state, "installed")

    # --- one at a time, and Odoo's own checks ---

    def test_the_work_waits_while_another_process_holds_the_lock(self):
        record = self._catalog()
        stage = self_install.staging_dir(self.root, SERIES)
        with self_install.locked(stage) as held:
            self.assertTrue(held)
            with self_install.locked(stage) as again:
                self.assertFalse(again)
            self._activate(record)
            self.assertEqual(self.github.urls, [])
            self.assertEqual(record.pan_store_state, "installing")
        self.Module._cron_sync()
        self.assertEqual(self.installs, [["pan_style_pro_test"]])

    def test_another_module_operation_pending_makes_the_install_wait(self):
        record = self._catalog()
        other = self.Module.search(
            [("state", "=", "uninstalled"), ("name", "!=", "pan_style_pro_test")],
            limit=1,
        )
        other.state = "to install"
        self._activate(record)
        self.assertEqual(self.installs, [])
        self.assertEqual(record.pan_store_state, "installing")
        self.assertIn("another module operation", record.pan_store_error)
        other.state = "uninstalled"
        self.Module._cron_sync()
        self.assertEqual(self.installs, [["pan_style_pro_test"]])

    # --- an interrupted swap ---

    def test_a_swap_a_killed_process_left_is_put_right(self):
        stage = self_install.staging_dir(self.root, SERIES)
        os.makedirs(stage, exist_ok=True)

        def module(path):
            os.makedirs(path)
            with open(os.path.join(path, "__manifest__.py"), "w") as handle:
                handle.write(manifest("x"))

        # gone: its old folder goes back
        module(os.path.join(stage, "pan_gone_test.pan_old"))
        # broken (no manifest): its old folder goes back
        module(os.path.join(stage, "pan_broken_test.pan_old"))
        os.makedirs(os.path.join(self.addons, "pan_broken_test"))
        # swapped in whole: the old folder is not needed
        module(os.path.join(stage, "pan_fine_test.pan_old"))
        module(os.path.join(self.addons, "pan_fine_test"))
        os.makedirs(os.path.join(stage, "pan_fine_test.pan_new"))
        os.makedirs(os.path.join(stage, "download-x"))
        restored = self_install.recover(self.addons, stage)
        self.assertEqual(restored, ["pan_broken_test", "pan_gone_test"])
        for name in ("pan_gone_test", "pan_broken_test", "pan_fine_test"):
            self.assertTrue(
                os.path.isfile(os.path.join(self.addons, name, "__manifest__.py"))
            )
        self.assertEqual(os.listdir(stage), [])

    # --- several databases, one folder ---

    def test_code_another_database_updated_is_upgraded_here(self):
        self.params.set_str("pan_apps.auto_update", "off")
        self._place_installed(sha=APP_SHA)
        self._catalog()
        param = "pan_apps.db_commit.pan_style_pro_test"
        self.assertEqual(self.params.get_str(param), APP_SHA)
        self.assertEqual(self.upgrades, [])
        # another database put another commit on disk
        newer = "c" * 40
        self._set_disk_commit("pan_style_pro_test", newer)
        self.Module._cron_sync()
        self.assertEqual(self.upgrades, [["pan_style_pro_test"]])
        self.assertEqual(self.params.get_str(param), newer)
        self.Module._cron_sync()
        self.assertEqual(len(self.upgrades), 1)

    def test_a_failed_catch_up_is_on_the_card_and_not_retried(self):
        self.params.set_str("pan_apps.auto_update", "off")
        self._place_installed(sha=APP_SHA)
        record = self._catalog()
        self.install_error = Exception("a view does not validate")
        self._set_disk_commit("pan_style_pro_test", "c" * 40)
        self.Module._cron_sync()
        self.assertEqual(len(self.upgrades), 1)
        self.assertEqual(record.pan_store_state, "failed")
        self.assertIn("Another database", record.pan_store_error)
        self.assertIn("a view does not validate", record.pan_store_error)
        self.Module._cron_sync()
        self.assertEqual(len(self.upgrades), 1)

    # --- shared dependencies ---

    def test_a_dependency_another_app_placed_is_kept(self):
        self._place_installed(dep_app="pan_other_app_test")
        self._set_disk_commit("pan_dep_a_test", "d" * 40)
        self._catalog()
        self.assertEqual(self._commit("pan_style_pro_test"), APP_SHA)
        self.assertEqual(self._commit("pan_dep_a_test"), "d" * 40)
        self.assertEqual(self.upgrades, [["pan_dep_b_test", "pan_style_pro_test"]])

    def test_a_dependency_the_app_placed_moves_with_it(self):
        self._place_installed()
        self._set_disk_commit("pan_dep_a_test", "d" * 40)
        self._catalog()
        self.assertEqual(self._commit("pan_dep_a_test"), OCA_SHA)

    def test_to_place_skips_what_is_already_there(self):
        self._place_installed(sha=APP_SHA)
        entry = ("/x", {}, APP_SHA, "pantalytics/odoo-style-pro")
        place, kept = self_install.to_place(
            {"pan_style_pro_test": entry}, self.addons, "pan_style_pro_test"
        )
        self.assertEqual((place, kept), ({}, []))

    # --- the Python of a failed install ---

    def test_a_failed_install_forgets_the_python_it_loaded(self):
        case = self

        def imported_then_failed(records):
            case.installs.append(records.mapped("name"))
            sys.modules["odoo.addons.pan_dep_b_test"] = types.ModuleType("x")
            sys.modules["odoo.addons.pan_dep_b_test.models"] = types.ModuleType("y")
            raise Exception("pan_dep_b_test: broken")

        record = self._catalog()
        with patch.object(
            self.registry["ir.module.module"], "_pan_odoo_install", imported_then_failed
        ):
            self._activate(record)
        self.assertEqual(record.pan_store_state, "failed")
        self.assertNotIn("odoo.addons.pan_dep_b_test", sys.modules)
        self.assertNotIn("odoo.addons.pan_dep_b_test.models", sys.modules)

    # --- every process loads the new code ---

    def test_new_code_on_disk_is_forgotten_before_a_registry_build(self):
        folder = os.path.join(self.addons, "pan_style_pro_test")
        os.makedirs(folder)
        write_commit(folder, APP_SHA)
        loaded = {}
        modules = {
            "odoo.addons.pan_style_pro_test": types.SimpleNamespace(
                __file__=os.path.join(folder, "__init__.py")
            ),
            "odoo.addons.pan_style_pro_test.models": types.ModuleType("m"),
            "odoo.addons.pan_style_pro_testing": types.ModuleType("other"),
        }
        # first seen: taken as loaded at the commit on disk
        self.assertEqual(fresh_code.stale(self.addons, loaded, modules), [])
        self.assertEqual(loaded, {"pan_style_pro_test": APP_SHA})
        write_commit(folder, OLD_SHA)
        Manifest.for_addon("pan_not_here_test", display_warning=False)
        self.assertGreater(Manifest._get_manifest_from_addons.cache_info().currsize, 0)
        names = fresh_code.before_registry_build(self.addons, loaded, modules)
        self.assertEqual(names, ["pan_style_pro_test"])
        self.assertEqual(list(modules), ["odoo.addons.pan_style_pro_testing"])
        self.assertEqual(loaded, {"pan_style_pro_test": OLD_SHA})
        # the manifest cache forgot its misses
        self.assertEqual(Manifest._get_manifest_from_addons.cache_info().currsize, 0)
        # the same commit again: nothing to forget
        self.assertEqual(fresh_code.before_registry_build(self.addons, loaded, {}), [])

    def test_a_module_loaded_from_elsewhere_is_not_forgotten(self):
        folder = os.path.join(self.addons, "pan_style_pro_test")
        os.makedirs(folder)
        write_commit(folder, OLD_SHA)
        loaded = {"pan_style_pro_test": APP_SHA}
        modules = {
            "odoo.addons.pan_style_pro_test": types.SimpleNamespace(
                __file__="/somewhere/else/pan_style_pro_test/__init__.py"
            )
        }
        self.assertEqual(fresh_code.stale(self.addons, loaded, modules), [])

    def test_the_registry_build_is_wrapped_once_and_never_broken(self):
        from odoo.modules.registry import Registry

        # Odoo 20's test cases patch Registry.new with a function that
        # refuses; the one this process wrapped is underneath.
        (real,) = [
            patcher.temp_original
            for patcher in _patch._active_patches
            if isinstance(patcher, _patch)
            and patcher.getter() is Registry
            and patcher.attribute == "new"
        ] or [Registry.__dict__["new"]]
        self.assertTrue(getattr(real.__func__, fresh_code.MARK))
        self.assertFalse(fresh_code.install(lambda: self.addons))

        class Fake:
            _lock = threading.RLock()

        def original(cls, db_name, **kwargs):
            return (cls, db_name, kwargs)

        new = fresh_code.wrap(original, lambda: self.addons)
        with patch.object(fresh_code, "before_registry_build", side_effect=OSError):
            self.assertEqual(
                new(Fake, "db", update_module=True),
                (Fake, "db", {"update_module": True}),
            )
        with patch.object(fresh_code, "before_registry_build") as before:
            new(Fake, "db")
        before.assert_called_once_with(self.addons)

    # --- the apps' Python packages win over Odoo's ---

    def test_packages_odoo_imported_from_elsewhere_are_forgotten(self):
        target = os.path.join(self.root, "python")
        os.makedirs(os.path.join(target, "cryptography"))
        os.makedirs(os.path.join(target, "cryptography-51.0.1.dist-info"))
        os.makedirs(os.path.join(target, "mine"))
        for name in (
            "typing_extensions.py",
            "_cffi_backend.cpython-312-x86_64-linux-gnu.so",
        ):
            open(os.path.join(target, name), "w").close()  # noqa: SIM115
        debian = "/usr/lib/python3/dist-packages"

        def loaded(where):
            return types.SimpleNamespace(__file__=where)

        modules = {
            "typing_extensions": loaded(f"{debian}/typing_extensions.py"),
            "cryptography": loaded(f"{debian}/cryptography/__init__.py"),
            "cryptography.hazmat": loaded(f"{debian}/cryptography/hazmat/__init__.py"),
            "_cffi_backend": loaded(f"{debian}/_cffi_backend.so"),
            "mine": loaded(os.path.join(target, "mine", "__init__.py")),
            "requests": loaded(f"{debian}/requests/__init__.py"),
        }
        self.assertEqual(
            self_install.provided(target),
            ["_cffi_backend", "cryptography", "mine", "typing_extensions"],
        )
        names = self_install.use_our_packages(target, modules)
        self.assertEqual(names, ["_cffi_backend", "cryptography", "typing_extensions"])
        self.assertEqual(sorted(modules), ["mine", "requests"])
        # an empty folder forgets nothing
        empty = os.path.join(self.root, "empty")
        os.makedirs(empty)
        self.assertEqual(self_install.use_our_packages(empty, {"requests": 1}), [])

    def test_the_packages_win_when_pan_apps_loads(self):
        with (
            patch.object(self_install, "use_our_packages") as use,
            patch.object(self_install.sys, "path", list(self_install.sys.path)),
        ):
            path = self_install.add_python_path(self.root, SERIES)
            self.assertEqual(self_install.sys.path[0], path)
        use.assert_called_once_with(path)

    def test_an_install_records_this_databases_commit(self):
        def installed(records):
            records.write({"state": "installed"})
            return True

        record = self._catalog()
        with patch.object(
            self.registry["ir.module.module"], "_pan_odoo_install", installed
        ):
            self._activate(record)
        self.assertEqual(
            self.params.get_str("pan_apps.db_commit.pan_style_pro_test"), APP_SHA
        )

    # --- the work runs after the cron job, not in it ---

    def test_a_cron_job_leaves_the_work_for_after_it(self):
        dbname = self.env.cr.dbname
        self.addCleanup(ir_module_module_self.AFTER_JOB.pop, dbname, None)
        with (
            patch.object(odoo.modules.module, "current_test", None),
            patch.object(self.registry["ir.module.module"], "_pan_self_work") as work,
        ):
            self.Module.with_context(cron_id=1)._pan_self_work_soon(auto_update=True)
            self.Module.with_context(cron_id=1)._pan_self_work_soon()
        work.assert_not_called()
        self.assertIs(ir_module_module_self.AFTER_JOB[dbname], True)

        from odoo.addons.base.models.ir_cron import IrCron as BaseCron

        added = []
        cursor = types.SimpleNamespace(
            dbname=dbname, postcommit=types.SimpleNamespace(add=added.append)
        )
        with patch.object(
            BaseCron, "_process_job", classmethod(lambda cls, cron_cr, job: None)
        ):
            self.env["ir.cron"]._process_job(cursor, {})
            # nothing asked any more: nothing after the next job
            self.env["ir.cron"]._process_job(cursor, {})
        (after,) = added
        self.assertIs(after.func, ir_module_module_self.run_after_job)
        self.assertEqual(after.args, (dbname, True))
        self.assertNotIn(dbname, ir_module_module_self.AFTER_JOB)
