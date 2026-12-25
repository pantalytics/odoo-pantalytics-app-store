# SPDX-License-Identifier: LGPL-3.0-or-later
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
import subprocess
import sys
import tempfile
import threading
import time
import types
import zipfile
from unittest.mock import patch

import psycopg2

import odoo
from odoo.exceptions import RedirectWarning, UserError
from odoo.modules.module import _get_manifest_cached, get_manifest, get_module_path
from odoo.tests import tagged

from ..models import fresh_code, ir_cron, ir_module_module_self, platform, self_install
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


class FakePip:
    """`subprocess.Popen` for `start_pip`: pip is done at once, with `code`;
    a success leaves a package in pip's target folder."""

    def __init__(self, code=0, log=""):
        self.code, self.log = code, log
        self.runs = []

    @property
    def commands(self):
        return [run[1] for run in self.runs]

    def __call__(self, args, **kwargs):
        job, command = args[4], args[6:]
        with open(
            command[command.index("-r") + 1] if "-r" in command else os.devnull
        ) as handle:
            requirements = handle.read()
        self.runs.append((args[:3], command, requirements, kwargs))
        target = command[command.index("--target") + 1]
        if self.code == 0:
            os.makedirs(os.path.join(target, "pan_fake_pkg_test"))
        with open(os.path.join(job, self_install.PIP_LOG), "w") as handle:
            handle.write(self.log)
        with open(os.path.join(job, self_install.PIP_EXIT), "w") as handle:
            handle.write(str(self.code))
        return types.SimpleNamespace(pid=os.getpid(), poll=lambda: self.code)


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
        self.addCleanup(_get_manifest_cached.cache_clear)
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

    def _no_automatic_updates(self):
        """Only what Update asks for: the cron's own updates stay out."""
        self.patch(type(self.Module), "_pan_auto_update", lambda _self: None)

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
        self.assertEqual(self.params.get_param("pan_apps.hosted"), "0")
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
        self.params.set_param("pan_apps.catalog_read", False)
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

    def test_only_github_repositories(self):
        for url in (
            "https://example.com/a/b",
            "http://github.com/a/b",
            "github.com/a/b",
        ):
            with self.assertRaises(self_install.SelfInstallError):
                self_install.parse_repo(url)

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
        with self.assertRaisesRegex(UserError, "staging database"):
            record.button_immediate_install()
        self.assertEqual(self.github.urls, [])

    # --- a data_dir other databases use too ---

    def _neighbour(self, name="neighbour"):
        os.makedirs(os.path.join(self.root, "filestore", name))

    def _disk(self):
        """Every file under the data_dir, with its content."""
        found = {}
        for folder, _dirs, files in os.walk(self.root):
            for name in files:
                path = os.path.join(folder, name)
                with open(path) as handle:
                    found[os.path.relpath(path, self.root)] = handle.read()
        found.pop(
            os.path.join("pan_apps_staging", SERIES, self_install.LOCK_FILE), None
        )
        return found

    def test_an_install_is_refused_where_another_database_uses_the_data_dir(self):
        record = self._catalog()
        self._neighbour()
        before = self._disk()
        logger = "odoo.addons.pan_apps.models.ir_module_module_self"
        with (
            self.assertLogs(logger, "WARNING") as logs,
            self.assertRaisesRegex(UserError, "Other databases use the same") as caught,
        ):
            record.button_immediate_install()
        self.assertIn(self.root, str(caught.exception))
        # the neighbour can be another customer's: its name is in the log only
        self.assertNotIn("neighbour", str(caught.exception))
        self.assertIn("neighbour", "".join(logs.output))
        self.Module._cron_sync()
        self.assertEqual(self.github.urls, [])
        self.assertEqual(self.installs, [])
        self.assertEqual(self._disk(), before)

    def test_a_paid_app_is_refused_before_it_connects(self):
        self.platform.apps = [_app(paid=True, source=source())]
        record = self._catalog()
        self._neighbour()
        with self.assertRaisesRegex(UserError, "Other databases"):
            record.button_immediate_install()
        self.assertNotIn(platform.LINK_PREFIX + "/start", self.platform.paths())

    def test_a_database_that_joined_after_the_click_stops_the_install(self):
        record = self._catalog()
        record.button_immediate_install()
        self._neighbour()
        self.Module._cron_sync()
        self.assertEqual(record.pan_store_state, "failed")
        self.assertIn("Other databases", record.pan_store_error)
        self.assertEqual(self.github.urls, [])
        self.assertFalse(self._here("pan_style_pro_test"))

    def test_python_packages_stay_out_of_a_shared_data_dir(self):
        self._site()
        record, _folder = self._python_app()
        record.button_immediate_install()
        self._neighbour()
        self.Module._cron_sync()
        self.assertIn("Other databases", record.pan_store_error)
        self.assertFalse(os.path.isdir(self_install.python_dir(self.root, SERIES)))

    def test_update_is_refused_where_another_database_uses_the_data_dir(self):
        self._no_automatic_updates()
        self._place_installed()
        record = self._catalog()
        self.assertTrue(record.pan_update_available)
        self._neighbour()
        before = self._disk()
        with self.assertRaisesRegex(UserError, "Other databases"):
            record.action_pan_update()
        self.assertTrue(record.pan_update_available)
        self.assertFalse(record.pan_updating)
        self.assertEqual(self._disk(), before)

    def test_automatic_updates_stop_on_the_card_until_the_data_dir_is_its_own(self):
        self._place_installed()
        self._neighbour()
        before = self._disk()
        record = self._catalog()
        self.assertEqual(record.pan_store_state, "failed")
        self.assertIn("Other databases", record.pan_store_error)
        self.assertTrue(record.pan_update_available)
        self.assertEqual(self.upgrades, [])
        self.assertEqual(self._disk(), before)
        # the data_dir is this database's own again: the next sync updates
        shutil.rmtree(os.path.join(self.root, "filestore", "neighbour"))
        self.params.set_param("pan_apps.catalog_read", False)
        self.Module._cron_sync()
        self.assertEqual(self._commit("pan_style_pro_test"), APP_SHA)
        self.assertEqual(record.pan_store_state, "installed")
        self.assertFalse(record.pan_store_error)

    def test_a_hosted_odoo_leaves_its_copies_in_a_shared_data_dir(self):
        self._place_installed(sha=APP_SHA)
        self._neighbour()
        provider = os.path.join(self.root, "provider", "pan_style_pro_test")
        os.makedirs(provider)
        with open(os.path.join(provider, "__manifest__.py"), "w") as handle:
            handle.write(manifest("Style Pro"))
        with patch.object(
            odoo.addons, "__path__", [*odoo.addons.__path__, os.path.dirname(provider)]
        ):
            self._connect()
            self.assertEqual(self.Module._pan_path(), "hosted")
        self.assertTrue(self._here("pan_style_pro_test"))

    def test_this_database_alone_is_not_shared(self):
        self._neighbour(self.env.cr.dbname)  # its own filestore
        self._neighbour("lost+found")  # a disk mounted on it
        with open(os.path.join(self.root, "filestore", "a_file"), "w"):
            pass
        record = self._catalog()
        self._activate(record)
        self.assertEqual(record.pan_store_state, "installed")

    def test_a_filestore_that_cannot_be_read_refuses(self):
        record = self._catalog()
        error = PermissionError(13, "Permission denied")
        with (
            patch.object(self_install, "filestore_databases", side_effect=error),
            self.assertRaisesRegex(UserError, "Cannot check.*Permission denied"),
        ):
            record.button_immediate_install()
        self.assertEqual(self.github.urls, [])

    def test_the_databases_this_process_runs(self):
        own = self.env.cr.dbname

        def served(*names):
            with patch.object(
                ir_module_module_self, "cron_database_list", lambda: list(names)
            ):
                return ir_module_module_self.served_databases(self.env.cr)

        self.assertEqual(served(own), [])
        # in db_name, but PostgreSQL does not have it
        self.assertEqual(served(own, "pan_apps_no_such_database"), [])
        # a database without Odoo in it, such as the PostgreSQL image's own
        self.assertEqual(served(own, "postgres"), [])
        # Odoo lists nothing when the listing failed
        with self.assertRaises(LookupError):
            served()

        real = ir_module_module_self.connection_info_for
        connect = patch.object(
            ir_module_module_self, "connection_info_for", lambda _name: real(own)
        )
        with connect:  # "postgres" answers as an Odoo database
            self.assertEqual(served(own, "postgres"), ["postgres"])
        refused = patch.object(
            ir_module_module_self.psycopg2,
            "connect",
            side_effect=psycopg2.OperationalError("no"),
        )
        with refused, self.assertRaises(psycopg2.OperationalError):
            served(own, "postgres")

    def test_the_databases_odoo_18_runs_cron_for(self):
        """Odoo 18 has no `cron_database_list`: ours reads what its cron
        workers read, a comma separated `db_name` or the whole list."""

        def listed(db_name):
            with (
                patch.dict(odoo.tools.config.options, {"db_name": db_name}),
                patch.object(
                    ir_module_module_self, "list_dbs", lambda force: ["x", "y"]
                ),
            ):
                return ir_module_module_self.cron_database_list()

        self.assertEqual(listed("one"), ["one"])
        self.assertEqual(listed("one, two"), ["one", "two"])
        for unset in (False, None, "", " , "):
            self.assertEqual(listed(unset), ["x", "y"])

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

    def test_update_before_the_automatic_one(self):
        self._no_automatic_updates()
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
        self._no_automatic_updates()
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
        self._activate(self._catalog())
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

    # --- which path ---

    def test_once_hosted_a_not_connected_odoo_does_not_install_itself(self):
        record = self._catalog()
        self.params.set_param("pan_apps.hosted", "1")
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
        with self.assertRaisesRegex(RedirectWarning, "Not connected"):
            record.button_immediate_install()
        self.Module._cron_sync()
        self.assertEqual(self.github.urls, [])
        self.assertEqual(self.installs, [])

    def test_hosted_stays_while_another_addons_path_has_our_apps(self):
        self.params.set_param("pan_apps.hosted", "1")
        elsewhere = os.path.join(self.root, "provider")
        os.makedirs(os.path.join(elsewhere, "pan_style_pro_test"))
        with open(
            os.path.join(elsewhere, "pan_style_pro_test", "__manifest__.py"), "w"
        ) as handle:
            handle.write(manifest("Style Pro"))
        self.platform.hosted = False
        with patch.object(odoo.addons, "__path__", [*odoo.addons.__path__, elsewhere]):
            self._connect()
        self.assertEqual(self.params.get_param("pan_apps.hosted"), "1")
        # without code elsewhere, an explicit false is taken
        self.Module._pan_sync()
        self.assertEqual(self.params.get_param("pan_apps.hosted"), "0")

    def test_a_connected_odoo_not_told_its_hosting_takes_the_hosted_path(self):
        # a platform that does not say `hosted` yet: the path of 19.0.1.5.0
        self.platform.answers[platform.STATE_PATH] = (200, {"apps": self.platform.apps})
        self._connect()
        self.assertFalse(self.params.get_param("pan_apps.hosted"))
        self.assertEqual(self.Module._pan_path(), "hosted")
        record = self._record()
        record.button_immediate_install()
        self.assertEqual(self.platform.paths()[-1], platform.INSTALL_PATH)
        self.assertEqual(self.github.urls, [])
        self.assertEqual(record.pan_store_state, "installing")
        self.assertFalse(record.pan_store_error)
        # a self-hosted one: the platform refuses, the card says why, and
        # the next sync's `hosted: false` puts it on its own path
        self.platform.answers[platform.INSTALL_PATH] = (409, {"status": "not_hosted"})
        record.pan_store_state = "available"
        with self.assertRaisesRegex(UserError, "not hosted by Pantalytics"):
            record.button_immediate_install()
        del self.platform.answers[platform.INSTALL_PATH]
        self.platform.answers[platform.STATE_PATH] = (
            200,
            {"apps": self.platform.apps, "hosted": False},
        )
        self.Module._pan_sync()
        self.assertEqual(self.Module._pan_path(), "self")
        self._activate(self._record())
        self.assertEqual(self.installs, [["pan_style_pro_test"]])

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
        with self.assertRaisesRegex(
            self_install.SelfInstallError, "is not a repository of"
        ):
            self_install.parse_repo("https://github.com/someone/odoo-style-pro")
        self.platform.apps = [
            _app(source={**source(), "repo": "https://github.com/someone/x"})
        ]
        record = self._catalog()
        self._activate(record)
        self.assertEqual(record.pan_store_state, "failed")
        self.assertEqual(self.github.urls, [])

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
        self.assertIn("Waiting for another install", record.pan_store_error)
        self.assertNotIn(other.name, record.pan_store_error)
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
        self._no_automatic_updates()
        self._place_installed(sha=APP_SHA)
        self._catalog()
        param = "pan_apps.db_commit.pan_style_pro_test"
        self.assertEqual(self.params.get_param(param), APP_SHA)
        self.assertEqual(self.upgrades, [])
        # another database put another commit on disk
        newer = "c" * 40
        self._set_disk_commit("pan_style_pro_test", newer)
        self.Module._cron_sync()
        self.assertEqual(self.upgrades, [["pan_style_pro_test"]])
        self.assertEqual(self.params.get_param(param), newer)
        self.Module._cron_sync()
        self.assertEqual(len(self.upgrades), 1)

    def test_a_failed_catch_up_is_on_the_card_and_not_retried(self):
        self._no_automatic_updates()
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

    # --- code the host pulled ---

    def _host_pulled(self, database="1.0.0", code="1.2.0"):
        """The app in a git checkout of the host, its code newer than this
        database, with a module of its own and somebody else's beside it."""
        host = os.path.join(self.root, "host")
        names = ["pan_style_pro_test", "pan_beside_test", "other_beside_test"]
        for name in names:
            os.makedirs(os.path.join(host, name))
            with open(os.path.join(host, name, "__manifest__.py"), "w") as handle:
                handle.write(manifest(name, version=f"{SERIES}.{code}"))
            with open(os.path.join(host, name, "__init__.py"), "w"):
                pass
        patcher = patch.object(odoo.addons, "__path__", [*odoo.addons.__path__, host])
        patcher.start()
        self.addCleanup(patcher.stop)
        ir_module_module_self.reload_code_caches(self.addons)
        self.Module.sudo().update_list()
        modules = self.Module.search([("name", "in", names)])
        modules.write({"state": "installed", "latest_version": f"{SERIES}.{database}"})
        self.env.flush_all()
        return modules

    def _wait_for_the_host(self, restarted=True):
        started = time.time() + (60 if restarted else -60)
        self.patch(ir_module_module_self, "server_started", lambda: started)
        for param in self.params.search([("key", "=like", "pan_apps.host_since.%")]):
            version, _sep, seen = param.value.partition(" ")
            param.value = f"{version} {int(seen) - ir_module_module_self.HOST_WAIT}"

    def test_an_upgrade_the_host_left_undone_is_finished_once(self):
        self._no_automatic_updates()
        modules = self._host_pulled()
        self._catalog()
        self.Module._cron_sync()
        self.assertEqual(self.upgrades, [], "the host gets its time first")
        self._wait_for_the_host()
        self.Module._cron_sync()
        self.assertEqual(self.upgrades, [["pan_beside_test", "pan_style_pro_test"]])
        modules.write({"latest_version": f"{SERIES}.1.2.0"})
        self.Module._cron_sync()
        self.assertEqual(len(self.upgrades), 1)

    def test_an_upgrade_the_host_finished_is_left_alone(self):
        self._no_automatic_updates()
        modules = self._host_pulled()
        self._catalog()
        self.Module._cron_sync()
        modules.write({"latest_version": f"{SERIES}.1.2.0"})
        self._wait_for_the_host()
        self.Module._cron_sync()
        self.assertEqual(self.upgrades, [])
        since = self.params.search([("key", "=like", "pan_apps.host_since.%")])
        self.assertFalse(any(since.mapped("value")))

    def test_older_code_of_the_host_is_not_an_upgrade(self):
        self._no_automatic_updates()
        self._host_pulled(database="1.3.0")
        self._catalog()
        self._wait_for_the_host()
        self.assertEqual(self.Module._pan_host_unfinished(), {})

    def test_a_failed_finish_is_on_the_card_and_waits_for_the_next_version(self):
        self._no_automatic_updates()
        self._host_pulled()
        record = self._catalog()
        self.Module._cron_sync()
        self._wait_for_the_host()
        self.install_error = Exception("a view does not validate")
        logger = "odoo.addons.pan_apps.models.ir_module_module_self"
        with self.assertLogs(logger, "ERROR") as logs:
            self.Module._cron_sync()
        self.assertIn("a view does not validate", "".join(logs.output))
        self.assertEqual(record.pan_store_state, "failed")
        self.assertIn("a view does not validate", record.pan_store_error)
        self.Module._cron_sync()
        self.assertEqual(len(self.upgrades), 1)
        # the host brings the next version up itself: the failure is over
        record.latest_version = f"{SERIES}.1.2.0"
        self.Module._cron_sync()
        self.assertEqual(record.pan_store_state, "installed")
        self.assertFalse(record.pan_store_error)

    def test_code_the_server_did_not_restart_on_waits(self):
        self._no_automatic_updates()
        self._host_pulled()
        self._catalog()
        self.Module._cron_sync()
        self._wait_for_the_host(restarted=False)
        self.Module._cron_sync()
        self.assertEqual(self.upgrades, [])

    def test_a_stopped_finish_is_tried_again_a_few_times(self):
        self._no_automatic_updates()
        self._host_pulled()
        self._catalog()
        self.Module._cron_sync()
        self._wait_for_the_host()
        # the stand-in upgrade leaves the versions as they were, as a
        # process stopped half way does
        for _run in range(ir_module_module_self.MAX_ATTEMPTS + 2):
            self.Module._cron_sync()
        self.assertEqual(len(self.upgrades), ir_module_module_self.MAX_ATTEMPTS)

    def test_one_folder_at_a_time(self):
        self._no_automatic_updates()
        self._host_pulled()
        self._catalog()
        self.Module._cron_sync()
        self._wait_for_the_host()
        rows = self.Module._pan_host_modules()
        rows["pan_beside_test"] = (
            *rows["pan_beside_test"][:2],
            "/zz",
            rows["pan_beside_test"][3],
        )
        self.patch(type(self.Module), "_pan_host_modules", lambda _self: rows)
        self.assertEqual(
            list(self.Module._pan_host_unfinished()), ["pan_style_pro_test"]
        )

    def test_a_busy_odoo_finishes_the_host_upgrade_later(self):
        self._no_automatic_updates()
        self._host_pulled()
        self._catalog()
        self.Module._cron_sync()
        self._wait_for_the_host()
        self.install_error = ir_module_module_self.Busy("busy")
        self.Module._cron_sync()
        self.install_error = None
        self.Module._cron_sync()
        self.assertEqual(len(self.upgrades), 2)

    def test_the_platform_host_upgrades_by_itself(self):
        self._host_pulled()
        self._connect()
        self.assertEqual(self.Module._pan_path(), "hosted")
        self.assertEqual(self.Module._pan_host_unfinished(), {})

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
        get_manifest("pan_not_here_test")
        self.assertGreater(_get_manifest_cached.cache_info().currsize, 0)
        names = fresh_code.before_registry_build(self.addons, loaded, modules)
        self.assertEqual(names, ["pan_style_pro_test"])
        self.assertEqual(list(modules), ["odoo.addons.pan_style_pro_testing"])
        self.assertEqual(loaded, {"pan_style_pro_test": OLD_SHA})
        # the manifest cache forgot its misses
        self.assertEqual(_get_manifest_cached.cache_info().currsize, 0)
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

        self.assertTrue(getattr(Registry.__dict__["new"].__func__, fresh_code.MARK))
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
            self.params.get_param("pan_apps.db_commit.pan_style_pro_test"), APP_SHA
        )

    # --- the work runs after the cron job, not in it ---

    def test_a_cron_job_leaves_the_work_for_after_it(self):
        dbname = self.env.cr.dbname
        self.addCleanup(ir_module_module_self.AFTER_JOB.pop, dbname, None)
        record = self._catalog()
        Model = self.registry["ir.module.module"]
        with (
            patch.object(odoo.modules.module, "current_test", None),
            patch.object(Model, "_pan_self_work") as work,
        ):
            # nothing to do: nothing asked for after the job
            self.Module.with_context(cron_id=1)._pan_self_work_soon(auto_update=True)
            self.assertNotIn(dbname, ir_module_module_self.AFTER_JOB)
            record._pan_queue("install")
            self.Module.with_context(cron_id=1)._pan_self_work_soon(auto_update=True)
            self.Module.with_context(cron_id=1)._pan_self_work_soon()
        work.assert_not_called()
        self.assertIs(ir_module_module_self.AFTER_JOB[dbname], True)

        from odoo.addons.base.models.ir_cron import ir_cron as BaseCron

        order = []
        cursor = types.SimpleNamespace(dbname=dbname)
        with (
            patch.object(
                BaseCron,
                "_process_job",
                classmethod(lambda cls, db, cron_cr, job: order.append("commit")),
            ),
            patch.object(
                ir_module_module_self,
                "run_after_job",
                lambda *args: order.append(("work", args)),
            ),
        ):
            self.env["ir.cron"]._process_job(None, cursor, {})
            # nothing asked any more: nothing after the next job
            self.env["ir.cron"]._process_job(None, cursor, {})
        # Odoo 18 commits the job's cursor inside _process_job: the work
        # comes after it.
        self.assertEqual(order, ["commit", ("work", (dbname, True)), "commit"])
        self.assertNotIn(dbname, ir_module_module_self.AFTER_JOB)

    def test_run_manually_leaves_the_work_for_the_next_cron_run(self):
        dbname = self.env.cr.dbname
        self.addCleanup(ir_module_module_self.AFTER_JOB.pop, dbname, None)
        from odoo.addons.base.models.ir_cron import ir_cron as BaseCron

        record = self._catalog()
        record._pan_queue("install")
        Model = self.registry["ir.module.module"]
        seen = []

        # Odoo 18 runs the job's action itself, without `cron_id` in the
        # context and without `_process_job`.
        def direct(records):
            seen.append(ir_cron.run_by_hand())
            self.Module._pan_self_work_soon(auto_update=True)
            return True

        cron = self.env.ref("pan_apps.cron_sync")
        with (
            patch.object(odoo.modules.module, "current_test", None),
            patch.object(Model, "_pan_self_work") as work,
            patch.object(BaseCron, "method_direct_trigger", direct),
        ):
            cron.method_direct_trigger()
            work.assert_not_called()
            self.assertEqual(seen, [True])
            self.assertNotIn(dbname, ir_module_module_self.AFTER_JOB)
            self.assertFalse(ir_cron.run_by_hand())
            # outside "Run manually" and outside a cron job: at once
            self.Module._pan_self_work_soon(auto_update=True)
            work.assert_called_once()

        # a job that asked for work while run by hand leaves it
        order = []
        cursor = types.SimpleNamespace(dbname=dbname)

        def job_asking_for_work(cls, db, cron_cr, job):
            ir_module_module_self.AFTER_JOB[dbname] = False

        with (
            patch.object(BaseCron, "_process_job", classmethod(job_asking_for_work)),
            patch.object(
                ir_module_module_self,
                "run_after_job",
                lambda *args: order.append(args),
            ),
        ):
            ir_module_module_self.BY_HAND.on = True
            try:
                self.env["ir.cron"]._process_job(None, cursor, {})
            finally:
                ir_module_module_self.BY_HAND.on = False
            self.assertEqual(order, [])
            self.assertNotIn(dbname, ir_module_module_self.AFTER_JOB)
            # a cron worker's run of the same job does it after the job
            self.env["ir.cron"]._process_job(None, cursor, {})
        self.assertEqual(order, [(dbname, False)])

    def test_odoos_module_check_puts_an_interrupted_operation_back_first(self):
        from odoo.addons.base.models.ir_cron import ir_cron as BaseCron

        # a classmethod on Odoo 18
        check = BaseCron.__dict__["_check_modules_state"].__func__
        self.assertTrue(getattr(check, ir_cron.MARK))
        self.assertFalse(ir_cron.install_reset_first())
        order = []
        wrapped = ir_cron.reset_first(
            lambda cls, cr, jobs: order.append(("odoo", jobs))
        )
        with patch.object(
            ir_cron, "reset_interrupted_locked", lambda cr: order.append("ours")
        ):
            wrapped(BaseCron, self.env.cr, [1])
        self.assertEqual(order, ["ours", ("odoo", [1])])
        # a failure of ours never stops Odoo's check
        order.clear()
        with (
            patch.object(ir_cron, "reset_interrupted_locked", side_effect=OSError),
            patch.object(self.env.cr, "rollback", lambda: order.append("rollback")),
        ):
            wrapped(BaseCron, self.env.cr, [])
        self.assertEqual(order, ["rollback", ("odoo", [])])

    # --- under the cron worker's time limit ---

    def test_the_queue_entry_stays_until_the_work_is_done(self):
        record = self._catalog()
        record.button_immediate_install()
        seen = []
        case = self

        def odoo_install(records):
            seen.append(
                (
                    case.params.get_param("pan_apps.queued.pan_style_pro_test"),
                    case.params.get_param("pan_apps.attempts.pan_style_pro_test"),
                )
            )
            return True

        with patch.object(
            self.registry["ir.module.module"], "_pan_odoo_install", odoo_install
        ):
            self.Module._cron_sync()
        # during the work: still queued, the attempt counted
        self.assertEqual(seen, [("install", "1")])
        self.assertEqual(self.Module._pan_queued(), {})
        self.assertFalse(self.params.get_param("pan_apps.attempts.pan_style_pro_test"))

    def test_after_three_stopped_attempts_the_card_says_why(self):
        record = self._catalog()
        record.button_immediate_install()
        # three earlier runs were stopped in the work, before they finished
        self.params.set_param("pan_apps.attempts.pan_style_pro_test", "3")
        self.Module._cron_sync()
        self.assertEqual(self.installs, [])
        self.assertEqual(record.pan_store_state, "failed")
        self.assertIn("stopped 3 times", record.pan_store_error)
        self.assertIn("limit_time_real_cron", record.pan_store_error)
        self.assertEqual(self.Module._pan_queued(), {})
        # Activate again starts over
        record.button_immediate_install()
        self.assertFalse(self.params.get_param("pan_apps.attempts.pan_style_pro_test"))
        self.Module._cron_sync()
        self.assertEqual(self.installs, [["pan_style_pro_test"]])

    def test_a_stopped_attempt_is_tried_again(self):
        record = self._catalog()
        record.button_immediate_install()
        self.params.set_param("pan_apps.attempts.pan_style_pro_test", "1")
        self.Module._cron_sync()
        self.assertEqual(self.installs, [["pan_style_pro_test"]])
        self.assertEqual(record.pan_store_state, "installed")

    def test_modules_an_interrupted_operation_marked_are_put_back(self):
        self._place_installed(sha=APP_SHA)
        names = ["pan_dep_a_test", "pan_dep_b_test", "pan_style_pro_test"]
        modules = self.Module.search([("name", "in", names)])
        modules.filtered(lambda m: m.name == "pan_style_pro_test").state = "to upgrade"
        modules.filtered(lambda m: m.name == "pan_dep_a_test").state = "to install"
        self.env.flush_all()
        ir_module_module_self.set_operation(
            self.env.cr,
            {
                "pan_style_pro_test": "installed",
                "pan_dep_a_test": "uninstalled",
                "pan_dep_b_test": "installed",
            },
        )
        self.assertTrue(self.Module._pan_has_self_work())
        self.Module._pan_self_work()
        states = dict((m.name, m.state) for m in modules)
        self.assertEqual(
            states,
            {
                "pan_dep_a_test": "uninstalled",
                "pan_dep_b_test": "installed",
                "pan_style_pro_test": "installed",
            },
        )
        self.assertEqual(ir_module_module_self.get_operation(self.env.cr), {})
        # nothing written down: nothing put back
        self.assertEqual(ir_module_module_self.reset_interrupted(self.env.cr), [])

    def test_the_module_operation_writes_down_what_it_marks(self):
        record = self._catalog()
        self._place_installed(sha=APP_SHA)
        record = self._record()
        dep = self.Module.search([("name", "=", "pan_dep_a_test")])
        dep.state = "uninstalled"
        seen = []
        cr = self.env.cr

        def registry_new(db_name, update_module=False):
            seen.append(ir_module_module_self.get_operation(cr))
            raise Exception("stopped")

        def mark(records):
            records.write({"state": "to upgrade"})
            dep.write({"state": "to install"})

        Registry = odoo.modules.registry.Registry
        with (
            patch.object(cr, "commit", lambda: None),
            patch.object(Registry, "new", registry_new),
            self.assertRaisesRegex(Exception, "stopped"),
        ):
            record._pan_module_operation(mark)
        self.assertEqual(
            seen,
            [{"pan_style_pro_test": "installed", "pan_dep_a_test": "uninstalled"}],
        )
        # the operation ended (Odoo puts the states back): nothing written down
        self.assertEqual(ir_module_module_self.get_operation(cr), {})

    # --- a hosted Odoo and its own copies ---

    def test_a_hosted_odoo_drops_its_own_copy_the_provider_also_has(self):
        self._place_installed(sha=APP_SHA)
        mine = os.path.join(self.addons, "not_placed_by_us_test")
        os.makedirs(mine)
        with open(os.path.join(mine, ".pan_commit"), "w") as handle:
            handle.write(APP_SHA)  # no .pan_source: not ours to remove
        provider = os.path.join(self.root, "provider")
        for name in ("pan_style_pro_test", "not_placed_by_us_test"):
            os.makedirs(os.path.join(provider, name))
            with open(os.path.join(provider, name, "__manifest__.py"), "w") as handle:
                handle.write(manifest(name))
        self.params.set_param("pan_apps.db_commit.pan_style_pro_test", APP_SHA)
        with patch.object(odoo.addons, "__path__", [*odoo.addons.__path__, provider]):
            self._connect()  # hosted: the platform says so
            self.assertEqual(self.Module._pan_path(), "hosted")
            # the next registry load takes the provider's code
            self.assertEqual(
                get_module_path("pan_style_pro_test", display_warning=False),
                os.path.join(provider, "pan_style_pro_test"),
            )
        self.assertFalse(self._here("pan_style_pro_test"))
        self.assertTrue(self._here("pan_dep_a_test"))  # the provider lacks it
        self.assertTrue(os.path.isdir(mine))
        self.assertFalse(self.params.get_param("pan_apps.db_commit.pan_style_pro_test"))
        stage = self_install.staging_dir(self.root, SERIES)
        self.assertEqual(os.listdir(stage), [self_install.LOCK_FILE])

    def test_a_not_hosted_odoo_keeps_its_copies(self):
        self._place_installed(sha=APP_SHA)
        self.assertEqual(
            self.Module._pan_drop_shadowed_copies(), [], "nothing elsewhere"
        )
        self.platform.hosted = False
        provider = os.path.join(self.root, "provider")
        os.makedirs(os.path.join(provider, "pan_dep_b_test"))
        with open(
            os.path.join(provider, "pan_dep_b_test", "__manifest__.py"), "w"
        ) as f:
            f.write(manifest("Dep B"))
        self._connect()
        self.assertTrue(self._here("pan_dep_b_test"))

    # --- Python packages: pip apart, active from Python's start ---

    def _python_app(self, lines=None, lock=True):
        lines = LOCK if lines is None else lines
        python = {SERIES: lines} if lock else lines
        self.platform.apps = [_app(source=source(python=python, python_lock=lock))]
        record = self._catalog()
        if not lock:
            return record, None
        key = self_install.lock_key(self_install.parse_lock(lines))
        return record, self_install.packages_dir(self.root, SERIES, key)

    def _site(self):
        site_dir = os.path.join(self.root, "home", ".local", "site-packages")
        for name, value in (
            ("user_site", (site_dir, None)),
            ("pip_available", True),
            # this test process is Odoo, but with another data_dir
            ("pth_applies", True),
        ):
            patcher = patch.object(self_install, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        return site_dir

    def _wanted(self, database, apps):
        """What the apps of another database of this server need."""
        self_install.write_wanted(self.root, SERIES, database, apps)

    def test_python_packages_install_in_steps_and_wait_for_a_restart(self):
        site_dir = self._site()
        record, folder = self._python_app()
        pip = FakePip()
        path_before = list(sys.path)
        with patch.object(self_install.subprocess, "Popen", pip):
            record.button_immediate_install()
            # 1. pip starts, apart from Odoo; the app waits
            self.Module._cron_sync()
            self.assertEqual(len(pip.commands), 1)
            self.assertEqual(record.pan_store_state, "installing")
            self.assertIn("Installing the Python packages", record.pan_store_error)
            self.assertEqual(self.github.urls, [])
            # 2. pip is done: its packages go to their folder, the .pth names it
            self.Module._cron_sync()
            self.assertTrue(self_install.packages_installed(folder))
            self.assertTrue(os.path.isdir(os.path.join(folder, "pan_fake_pkg_test")))
            pth = self_install.pth_path(site_dir, SERIES, self.root)
            with open(pth) as handle:
                self.assertEqual(
                    handle.read(), self_install.pth_line(folder, self.root)
                )
            self.assertEqual(
                self_install.pth_folder(site_dir, SERIES, self.root), folder
            )
            # this database wrote down what its app needs
            self.assertEqual(
                self_install.read_wanted(self.root, SERIES),
                [(self.env.cr.dbname, {"pan_style_pro_test": LOCK})],
            )
            self.assertEqual(record.pan_store_state, "installing")
            self.assertEqual(
                record.pan_store_error,
                "Restart Odoo to finish installing Style Pro.",
            )
            # 3. this process did not start with them: it keeps waiting
            self.Module._cron_sync()
            self.assertEqual(self.installs, [])
            self.assertIn("Restart Odoo", record.pan_store_error)
            self.assertEqual(
                self.Module._pan_queued(), {"pan_style_pro_test": "install"}
            )
            self.assertFalse(
                self.params.get_param("pan_apps.attempts.pan_style_pro_test")
            )
            # the store's read keeps the reason on the card
            self.params.set_param("pan_apps.catalog_read", False)
            self.Module._cron_sync()
            self.assertIn("Restart Odoo", record.pan_store_error)
        # nothing of this process's own Python changed
        self.assertEqual(sys.path, path_before)
        self.assertEqual(len(pip.commands), 1)
        # 4. after the restart the folder is first on sys.path: it installs
        with patch.object(self_install.sys, "path", [folder, *path_before]):
            self.Module._cron_sync()
        self.assertEqual(self.installs, [["pan_style_pro_test"]])
        self.assertEqual(record.pan_store_state, "installed")
        self.assertFalse(record.pan_store_error)
        self.assertEqual(self.Module._pan_queued(), {})

    def test_the_lock_goes_to_pip_exactly_with_its_hashes(self):
        self._site()
        record, folder = self._python_app()
        pip = FakePip()
        with patch.object(self_install.subprocess, "Popen", pip):
            self._activate(record)
        ((runner, command, requirements, kwargs),) = pip.runs
        self.assertEqual(runner[:3], [sys.executable, "-I", "-c"])
        self.assertTrue(kwargs["start_new_session"])
        self.assertEqual(command[:5], [sys.executable, "-I", "-m", "pip", "install"])
        for option in ("--no-deps", "--only-binary=:all:", "--require-hashes"):
            self.assertIn(option, command)
        self.assertEqual(
            os.path.dirname(command[command.index("--target") + 1]),
            os.path.dirname(command[command.index("-r") + 1]),
        )
        self.assertNotIn(LOCK[0], command)  # the lines go in the file, not argv
        self.assertEqual(requirements, "".join(line + "\n" for line in LOCK))

    def test_packages_that_are_not_a_lock_are_refused(self):
        self._site()
        pins = ["pydantic-ai-slim[openai,mcp]==2.31.1", "markdown2==2.5.4"]
        for lines, lock in ((pins, False), ({SERIES: LOCK}, False)):
            self.platform.apps = [_app(source=source(python=lines, python_lock=lock))]
            record = self._catalog()
            record.write({"pan_store_state": False, "pan_store_error": False})
            pip = FakePip()
            with patch.object(self_install.subprocess, "Popen", pip):
                self._activate(record)
            self.assertEqual(pip.runs, [])
            self.assertEqual(self.github.urls, [])
            self.assertEqual(record.pan_store_state, "failed")
            self.assertIn("not fully pinned", record.pan_store_error)
            self.assertEqual(self.Module._pan_queued(), {})

    def test_pip_failing_is_on_the_card(self):
        self._site()
        record, folder = self._python_app()
        pip = FakePip(
            code=1,
            log="Collecting markdown2\nERROR: No matching distribution found for markdown2==2.5.4",
        )
        with patch.object(self_install.subprocess, "Popen", pip):
            self._activate(record)
            self.Module._cron_sync()
        self.assertEqual(record.pan_store_state, "failed")
        self.assertIn("No matching distribution", record.pan_store_error)
        self.assertEqual(self.installs, [])
        self.assertFalse(os.path.exists(folder))
        self.assertEqual(self.Module._pan_queued(), {})

    def test_no_pip_is_said_plainly(self):
        record, _folder = self._python_app()
        with patch.object(self_install, "pip_available", return_value=False):
            self._activate(record)
        self.assertEqual(record.pan_store_state, "failed")
        self.assertIn("Install pip for", record.pan_store_error)

    def test_without_user_site_packages_the_card_names_pythonpath(self):
        self._site()
        record, folder = self._python_app()
        with (
            patch.object(self_install.subprocess, "Popen", FakePip()),
            patch.object(
                self_install, "user_site", return_value=(None, "Odoo runs as root")
            ),
        ):
            self._activate(record)
            self.Module._cron_sync()
        self.assertEqual(record.pan_store_state, "failed")
        self.assertIn("Odoo runs as root", record.pan_store_error)
        self.assertIn(f"PYTHONPATH={folder}", record.pan_store_error)
        # pip ran: with PYTHONPATH set and Odoo restarted, Activate installs
        self.assertTrue(self_install.packages_installed(folder))
        with patch.object(self_install.sys, "path", [folder, *sys.path]):
            self._activate(record)
        self.assertEqual(self.installs, [["pan_style_pro_test"]])

    def test_a_new_lock_gets_a_folder_of_its_own(self):
        site_dir = self._site()
        _record, folder = self._python_app()
        # (the store is read once: the app keeps the first lock)
        _record, other = self._python_app(LOCK[:1])
        self.assertNotEqual(folder, other)
        self.assertEqual(os.path.dirname(folder), os.path.dirname(other))
        named = os.path.join(os.path.dirname(folder), "f" * 16)
        for path in (folder, other, other + self_install.NEW_SUFFIX, named):
            os.makedirs(path)
        open(os.path.join(folder, self_install.LOCK_MARK), "w").close()  # noqa: SIM115
        # a .pth names another set for the next start: it is still in use
        self_install.write_pth(site_dir, SERIES, self.root, named)
        # once Odoo runs on the new set, the sets nothing uses go
        with patch.object(self_install.sys, "path", [folder, *sys.path]):
            self.assertTrue(self._record()._pan_python_ready("install") is None)
        self.assertEqual(
            sorted(os.listdir(os.path.dirname(folder))),
            sorted([os.path.basename(folder), os.path.basename(named), "wanted"]),
        )

    def test_the_apps_of_a_server_share_one_set_of_packages(self):
        self._site()
        other_hash = "9" * 64
        self._wanted(
            "other_db",
            {
                "pan_other_app_test": [
                    "requests==2.34.2 --hash=sha256:" + "4" * 64,
                    "markdown2==2.5.4 --hash=sha256:" + other_hash,
                ],
                # its code is shared: this database's lines replace these
                "pan_style_pro_test": ["markdown2==1.0 --hash=sha256:" + "5" * 64],
            },
        )
        record, _folder = self._python_app()
        pip = FakePip()
        with patch.object(self_install.subprocess, "Popen", pip):
            self._activate(record)
        ((_runner, _command, requirements, _kwargs),) = pip.runs
        self.assertEqual(
            requirements.splitlines(),
            [
                f"markdown2==2.5.4 --hash=sha256:{'1' * 64} --hash=sha256:{other_hash}",
                "requests==2.34.2 --hash=sha256:" + "4" * 64,
                LOCK[1],
            ],
        )
        self.assertIn("Installing the Python packages", record.pan_store_error)
        union = self_install.parse_lock(requirements.splitlines())
        self.assertIn(
            self_install.lock_key(union),
            pip.runs[0][1][pip.runs[0][1].index("--target") + 1],
        )
        # each database writes down its own apps; the set is their union
        self.assertEqual(
            dict(self_install.read_wanted(self.root, SERIES))[self.env.cr.dbname],
            {"pan_style_pro_test": LOCK},
        )

    def test_a_package_pinned_at_another_version_on_the_server_is_refused(self):
        self._site()
        self._wanted(
            "other_db",
            {"pan_other_app_test": ["markdown2==2.5.3 --hash=sha256:" + "4" * 64]},
        )
        record, folder = self._python_app()
        pip = FakePip()
        with patch.object(self_install.subprocess, "Popen", pip):
            self._activate(record)
        self.assertEqual(pip.runs, [])
        self.assertEqual(self.github.urls, [])
        self.assertEqual(record.pan_store_state, "failed")
        self.assertIn("markdown2==2.5.4", record.pan_store_error)
        self.assertIn("pan_other_app_test", record.pan_store_error)
        self.assertIn("markdown2==2.5.3", record.pan_store_error)
        self.assertFalse(os.path.exists(folder))
        # nothing written down for the refused app
        self.assertNotIn(
            self.env.cr.dbname, dict(self_install.read_wanted(self.root, SERIES))
        )
        # a queued app that clashes is left out, not the app at hand
        union = self_install.union_lock(
            "Style Pro",
            self_install.parse_lock(LOCK),
            [
                (
                    "queued_test",
                    self_install.parse_lock(
                        ["markdown2==1.0 --hash=sha256:" + "6" * 64]
                    ),
                    False,
                )
            ],
        )
        self.assertEqual([line for _n, _v, line in union], LOCK)

    def test_a_pth_that_would_not_act_in_this_odoo_asks_for_pythonpath(self):
        site_dir = self._site()
        record, folder = self._python_app()
        with (
            patch.object(self_install.subprocess, "Popen", FakePip()),
            patch.object(self_install, "pth_applies", return_value=False),
        ):
            self._activate(record)
            self.Module._cron_sync()
        self.assertEqual(record.pan_store_state, "failed")
        self.assertIn(f"PYTHONPATH={folder}", record.pan_store_error)
        self.assertIn("python -m odoo", record.pan_store_error)
        self.assertFalse(
            os.path.exists(self_install.pth_path(site_dir, SERIES, self.root))
        )

    def test_a_hosted_odoo_removes_the_python_packages_it_installed(self):
        site_dir = self._site()
        root = self_install.python_dir(self.root, SERIES)
        active, unused = (os.path.join(root, key) for key in ("a" * 16, "b" * 16))
        for path in (active, unused):
            os.makedirs(path)
        self_install.write_pth(site_dir, SERIES, self.root, unused)
        self._wanted(self.env.cr.dbname, {"pan_style_pro_test": LOCK})
        # another database of this server still installs apps itself: kept
        self._wanted("other_db", {"pan_other_app_test": LOCK[:1]})
        self._connect()  # hosted: the platform says so
        pth = self_install.pth_path(site_dir, SERIES, self.root)
        self.assertTrue(os.path.exists(pth))
        self.assertEqual(
            [db for db, _apps in self_install.read_wanted(self.root, SERIES)],
            ["other_db"],
        )
        self._wanted("other_db", {})
        with (
            patch.object(self_install.sys, "path", [active, *sys.path]),
            self.assertLogs(ir_module_module_self._logger, "WARNING") as logs,
        ):
            self.Module._pan_sync()
        self.assertFalse(os.path.exists(pth))
        self.assertFalse(os.path.exists(os.path.join(site_dir, "pan_apps_pth.py")))
        self.assertFalse(os.path.exists(unused))
        self.assertTrue(os.path.exists(active))  # in use until the restart
        self.assertIn("Restart Odoo", "\n".join(logs.output))
        # after the restart, the rest goes
        self.Module._pan_sync()
        self.assertFalse(os.path.exists(active))

    def test_packages_are_active_only_from_the_start(self):
        folder = os.path.join(self.root, "python", "set")
        os.makedirs(os.path.join(folder, "cryptography"))
        os.makedirs(os.path.join(folder, "cryptography-51.0.1.dist-info"))
        for name in (
            "typing_extensions.py",
            "_cffi_backend.cpython-312-x86_64-linux-gnu.so",
        ):
            open(os.path.join(folder, name), "w").close()  # noqa: SIM115
        self.assertEqual(
            self_install.provided(folder),
            ["_cffi_backend", "cryptography", "typing_extensions"],
        )
        debian = "/usr/lib/python3/dist-packages"

        def loaded(where):
            return types.SimpleNamespace(__file__=where)

        ours = {"cryptography": loaded(os.path.join(folder, "cryptography", "x.py"))}
        theirs = {"cryptography": loaded(f"{debian}/cryptography/__init__.py")}
        path = [folder, debian]
        # pip has not finished: not active
        self.assertFalse(self_install.packages_active(folder, path, ours))
        open(os.path.join(folder, self_install.LOCK_MARK), "w").close()  # noqa: SIM115
        self.assertTrue(self_install.packages_active(folder, path, ours))
        # Odoo imported cryptography from elsewhere first: not active
        self.assertFalse(self_install.packages_active(folder, path, theirs))
        # not on sys.path: not active
        self.assertFalse(self_install.packages_active(folder, [debian], ours))

    def test_the_pth_puts_the_folder_first_in_the_odoo_of_its_data_dir(self):
        site_dir = os.path.join(self.root, "site")
        data = os.path.join(self.root, "data")
        folder = self_install.packages_dir(data, SERIES, "0" * 16)
        pth = self_install.write_pth(site_dir, SERIES, data, folder)
        digest = self_install.hashlib.sha256(data.encode()).hexdigest()[:12]
        self.assertEqual(os.path.basename(pth), f"pan_apps-{SERIES}-{digest}.pth")
        self.assertNotEqual(pth, self_install.pth_path(site_dir, SERIES, self.root))
        home = os.path.join(self.root, "home")
        os.makedirs(os.path.join(home, ".local", "share"))
        bin_dir = os.path.join(self.root, "bin")
        os.makedirs(bin_dir)
        # Python runs the .pth lines of a folder site.addsitedir adds, as at
        # start for the user site-packages.
        script = (
            "import os, site, sys; site.addsitedir(os.environ['PAN_TEST_SITE']); "
            "print(os.environ['PAN_TEST_FOLDER'] in sys.path[:1])\n"
        )
        for name in ("odoo", "odoo-bin", "other"):
            with open(os.path.join(bin_dir, name), "w") as handle:
                handle.write(script)
        environ = {
            key: value
            for key, value in os.environ.items()
            if key not in ("ODOO_RC", "OPENERP_SERVER", "XDG_DATA_HOME")
        }
        environ.update(HOME=home, PAN_TEST_SITE=site_dir, PAN_TEST_FOLDER=folder)

        def run(name, *args, **extra):
            result = subprocess.run(
                [sys.executable, "-I", os.path.join(bin_dir, name), *args],
                capture_output=True,
                text=True,
                check=True,
                env={**environ, **extra},
            )
            self.assertEqual(result.stderr, "")
            return result.stdout.strip() == "True"

        # a missing folder does nothing
        self.assertFalse(run("odoo", "-D", data))
        os.makedirs(folder)
        self.assertTrue(run("odoo", "-D", data))
        self.assertTrue(run("odoo-bin", "--data-dir=" + data))
        self.assertTrue(run("odoo", "shell", "-d", "db", "--data-dir", data))
        # not Odoo, or an Odoo of another data_dir: nothing
        self.assertFalse(run("other", "-D", data))
        self.assertFalse(run("odoo", "-D", os.path.join(self.root, "elsewhere")))
        # the data_dir of its config file
        config = os.path.join(self.root, "odoo.conf")
        with open(config, "w") as handle:
            handle.write(f"[options]\ndata_dir = {data}\n")
        self.assertTrue(run("odoo", "-c", config))
        self.assertTrue(run("odoo", ODOO_RC=config))
        self.assertFalse(run("odoo", "-c", config, "-D", self.root))
        # Odoo's default, ~/.local/share/Odoo
        self.assertFalse(run("odoo"))
        os.symlink(data, os.path.join(home, ".local", "share", "Odoo"))
        self.assertTrue(run("odoo"))
        # a data_dir that cannot be told: the folder goes first
        with open(config, "w") as handle:
            handle.write("not a config file")
        self.assertTrue(run("odoo", "-c", config, ODOO_RC=config))
        # the helper gone: nothing, and no error
        os.remove(os.path.join(site_dir, "pan_apps_pth.py"))
        self.assertFalse(run("odoo", "-D", data))
        helper = self_install.pth_helper()
        for argv, odoo_process in (
            (["python3", "-m", "odoo", "server"], True),
            (["python3", "/srv/odoo/odoo/__main__.py", "gevent"], True),
            (["/usr/bin/python3", "-X", "dev", "/usr/bin/odoo"], True),
            (["python3", "-m", "pip", "install"], False),
            (["python3", "-c", "odoo"], False),
            (["python3"], False),
        ):
            self.assertEqual(helper["is_odoo"](argv), odoo_process, argv)
        # this test process: Odoo, with another data_dir than the test's
        self.assertFalse(self_install.pth_applies(data))

    def test_python_reads_the_user_site_packages_or_says_why_not(self):
        import site

        with (
            patch.dict(os.environ, {"PYTHONNOUSERSITE": "1"}),
        ):
            self.assertEqual(
                self_install.user_site(), (None, "PYTHONNOUSERSITE is set for Odoo")
            )
        os.environ.pop("PYTHONNOUSERSITE", None)
        with patch.object(site, "ENABLE_USER_SITE", False):
            self.assertIsNone(self_install.user_site()[0])
        with (
            patch.object(site, "ENABLE_USER_SITE", True),
            patch.object(self_install.os, "geteuid", return_value=0),
        ):
            self.assertEqual(self_install.user_site(), (None, "Odoo runs as root"))
        with (
            patch.object(site, "ENABLE_USER_SITE", True),
            patch.object(self_install.os, "geteuid", return_value=1000),
            patch.object(site, "getusersitepackages", return_value="/home/o/site"),
        ):
            self.assertEqual(self_install.user_site(), ("/home/o/site", None))

    def test_the_pip_runner_writes_its_exit_code_and_output(self):
        job = os.path.join(self.root, "job")
        os.makedirs(job)
        self.assertEqual(
            self_install.pip_status(job), ("failed", "pip stopped without a result")
        )
        self.assertEqual(
            self_install.pip_status(os.path.join(self.root, "none")), ("none", "")
        )
        for code, text, expect in (
            (3, "first\\nboom", ("failed", "first boom")),
            (0, "fine", ("done", "")),
        ):
            for name in (self_install.PIP_EXIT, self_install.PIP_LOG):
                if os.path.exists(os.path.join(job, name)):
                    os.remove(os.path.join(job, name))
            command = [
                sys.executable,
                "-c",
                f"print('{text}'); raise SystemExit({code})",
            ]
            subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-c",
                    self_install.PIP_RUNNER,
                    job,
                    "60",
                    *command,
                ],
                check=True,
            )
            self.assertEqual(self_install.pip_status(job), expect)

    def test_a_running_pip_is_waited_for(self):
        job = os.path.join(self.root, "job")
        os.makedirs(job)
        with open(os.path.join(job, self_install.PIP_PID), "w") as handle:
            handle.write(str(os.getpid()))
        self.assertEqual(self_install.pip_status(job), ("running", ""))
        self._site()
        record, folder = self._python_app()
        stage = self_install.staging_dir(self.root, SERIES)
        key = os.path.basename(folder)
        running = self_install.pip_job(stage, key)
        os.makedirs(running)
        with open(os.path.join(running, self_install.PIP_PID), "w") as handle:
            handle.write(str(os.getpid()))
        pip = FakePip()
        with patch.object(self_install.subprocess, "Popen", pip):
            self._activate(record)
        self.assertEqual(pip.runs, [])  # not started twice
        self.assertIn("Installing the Python packages", record.pan_store_error)
        self.assertEqual(record.pan_store_state, "installing")

    def test_pan_apps_loading_leaves_sys_path_alone(self):
        from odoo.addons import pan_apps

        before = list(sys.path)
        modules = set(sys.modules)
        pan_apps._at_load()
        self.assertEqual(sys.path, before)
        self.assertLessEqual(set(sys.modules) - modules, set())
