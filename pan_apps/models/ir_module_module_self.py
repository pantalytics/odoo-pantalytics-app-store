# SPDX-License-Identifier: AGPL-3.0-or-later
"""Installing and updating our apps on an Odoo we do not host.

An Odoo that is not connected, or connected but not hosted by a provider
of ours (the state answer's `hosted` is false), installs an app itself:
the code of the commit the catalog names comes from GitHub, lands in
Odoo's own addons folder (see `self_install`) and Odoo installs it the way
it installs any module. A free app needs no connection; a paid one
connects first and then installs the same way.

A failure puts the old code back (`.pan_old`), leaves the app as it was and
says why on its card (`pan_store_state` failed, `pan_store_error`).

Updates: an app we installed here (`<module>/.pan_commit`) whose commit is
not the catalog's for this series shows Update. With Automatic updates on,
the store's cron runs it: the same download and swap, then the module
upgrade, the old code back when it fails.

Odoo.sh (`ODOO_STAGE` set) builds from the project's git repository, so
code put next to it is gone at the next build: there the app is not
installed, and the person is told to add its repository as a submodule.

After an install or update an anonymous ping counts it (`PING_PATH`): a
random id of this database, the app, its version and the series. Settings
has the off switch (`pan_apps.anonymous_usage`).
"""

import importlib
import logging
import os
import shutil
import sys
import uuid

import odoo
from odoo import _, api, models, release, tools
from odoo.exceptions import UserError
from odoo.modules.module import (
    _get_manifest_cached,
    adapt_version,
    get_manifest,
    get_module_path,
)

from . import platform, self_install

_logger = logging.getLogger(__name__)

HOSTED_PARAM = "pan_apps.hosted"
USAGE_PARAM = "pan_apps.anonymous_usage"
USAGE_ID_PARAM = "pan_apps.anonymous_id"
FAILED_UPDATE_PARAM = "pan_apps.failed_update.%s"
PING_TIMEOUT = 5


def series():
    return release.series


def addons_dir():
    return tools.config.addons_data_dir


def data_dir():
    return tools.config["data_dir"]


def on_odoo_sh():
    return bool(os.environ.get("ODOO_STAGE"))


def module_known(name):
    """Whether Odoo has this module's code on one of its addons paths."""
    if not get_module_path(name, display_warning=False):
        return False
    return bool(get_manifest(name))


def reload_code_caches(path):
    """Make Odoo see the folders just placed or taken away."""
    if path not in odoo.addons.__path__:
        odoo.addons.__path__.append(path)
    _get_manifest_cached.cache_clear()
    importlib.invalidate_caches()


def purge_python(names):
    """Forget the Python of these modules in this process, so the registry
    reload imports the code now on disk (an update). Other workers load it
    when they restart."""
    from odoo.http import Controller
    from odoo.models import MetaModel

    for name in names:
        prefix = f"odoo.addons.{name}"
        for key in [
            k for k in sys.modules if k == prefix or k.startswith(prefix + ".")
        ]:
            del sys.modules[key]
        MetaModel.module_to_models.pop(name, None)
        Controller.children_classes.pop(name, None)


class IrModuleModule(models.Model):
    _inherit = "ir.module.module"

    # ---- which path ----------------------------------------------------

    @api.model
    def _pan_self_path(self):
        """True when this Odoo installs our apps itself: it is not
        connected, or the platform said no provider of ours hosts it. A
        connected Odoo the platform said nothing about keeps the platform's
        path."""
        if not self._pan_connected():
            return True
        hosted = self.env["ir.config_parameter"].sudo().get_param(HOSTED_PARAM)
        return hosted == "0"

    @api.model
    def _pan_auto_update_on(self):
        params = self.env["ir.config_parameter"].sudo()
        return params.get_param("pan_apps.auto_update", "on") != "off"

    def _pan_refuse_on_odoo_sh(self):
        if not on_odoo_sh():
            return
        source = self.pan_source if isinstance(self.pan_source, dict) else {}
        repos = [source.get("repo")] + [
            entry.get("repo")
            for entry in source.get("requires") or []
            if isinstance(entry, dict)
        ]
        repos = ", ".join(r for r in repos if isinstance(r, str)) or _(
            "the app's repository"
        )
        raise UserError(
            _(
                "This Odoo runs on Odoo.sh, which builds every branch from your project's git repository, so an app installed here would be gone at the next build. Add %(repos)s (branch %(series)s) as a git submodule of your project repository and push; Odoo.sh then has %(app)s on every build, and you install it from Apps.",
                repos=repos,
                series=series(),
                app=self.shortdesc or self.name,
            )
        )

    @api.model
    def _pan_series_commit(self, source):
        return self_install.commit_for(source, series())

    def _pan_self_update_available(self, source):
        """An app we installed here whose commit is not the catalog's."""
        self.ensure_one()
        if self.state not in ("installed", "to upgrade"):
            return False
        have = self_install.installed_commit(addons_dir(), self.name)
        want = self._pan_series_commit(source)
        return bool(have and want and have != want)

    # ---- install and update --------------------------------------------

    def _pan_known_for_install(self, name):
        return module_known(name)

    def _pan_known_for_update(self, name):
        """On an update our own folders are taken again; anything else Odoo
        has stays as it is."""
        if self_install.installed_commit(addons_dir(), name):
            return False
        return module_known(name)

    def _pan_place(self, known):
        """Download the app's code, install its Python packages and swap
        its folders in. Returns (swap, {module: manifest})."""
        self.ensure_one()
        source = self.pan_source
        stage = self_install.staging_dir(data_dir(), series())
        work = self_install.workdir(stage)
        try:
            modules = self_install.fetch(source, series(), self.name, work, known)
            python = source.get("python") if isinstance(source, dict) else None
            if python:
                self_install.install_python(
                    python, self_install.python_dir(data_dir(), series())
                )
            swap = self_install.Swap(addons_dir(), stage)
            try:
                swap.place(modules)
            except OSError as error:
                swap.rollback()
                raise self_install.SelfInstallError(
                    _("The app's code could not be put in place: %s", error)
                ) from error
        finally:
            shutil.rmtree(work, ignore_errors=True)
        reload_code_caches(addons_dir())
        return swap, {name: manifest for name, (_p, manifest, _c) in modules.items()}

    def _pan_odoo_install(self):
        """Odoo's own install of these modules: commits, reloads the
        registry. The tests stand in for it."""
        return self.button_immediate_install()

    def _pan_odoo_upgrade(self):
        """Odoo's own upgrade. A cron holds a lock on its own row, which
        button_immediate_upgrade waits on, so the cron marks the modules and
        reloads the registry itself."""
        if not self.env.context.get("pan_apps_cron"):
            return self.button_immediate_upgrade()
        self.button_upgrade()
        self.env.cr.commit()
        odoo.modules.registry.Registry.new(self.env.cr.dbname, update_module=True)
        self.env.cr.commit()
        return True

    @api.model
    def _pan_states(self, names):
        return {
            m.name: (m.state, m.latest_version)
            for m in self.env["ir.module.module"].sudo().search([("name", "in", names)])
        }

    @api.model
    def _pan_finished(self, manifests, before):
        """The modules Odoo finished with the new code before the operation
        failed: it commits module by module, so these are installed at the
        new version and must keep their new code."""
        done = set()
        after = self._pan_states(list(manifests))
        for name, manifest in manifests.items():
            try:
                version = adapt_version(manifest.get("version") or "1.0")
            except ValueError:
                continue
            state, latest = after.get(name, (None, None))
            if state == "installed" and latest == version:
                if before.get(name, (None, None)) != (state, latest):
                    done.add(name)
        return done

    def _pan_undo_transaction(self):
        """After a failed module operation: drop what it left unwritten (a
        module marked to install). Never inside a test, whose cursor must
        not roll back."""
        if odoo.modules.module.current_test:
            return
        self.env.cr.rollback()
        self.env.invalidate_all()

    @api.model
    def _pan_fresh(self, module_id):
        """The record again, through this environment: after Odoo's module
        operation the registry is a new one."""
        return self.env["ir.module.module"].sudo().browse(module_id)

    @api.model
    def _pan_fail(self, module_id, error, new_names=()):
        """Record the failure on the card and say it."""
        lines = [line.strip() for line in str(error).splitlines() if line.strip()]
        message = " ".join(lines[:3])[:500] or _("The install did not go through.")
        Module = self.env["ir.module.module"].sudo()
        # Records Odoo wrote for modules whose code is gone again.
        for orphan in Module.search(
            [
                ("name", "in", list(new_names)),
                ("state", "=", "uninstalled"),
                ("pan_store_key", "=", False),
            ]
        ):
            if not module_known(orphan.name):
                orphan.unlink()
        record = self._pan_fresh(module_id)
        record.write({"pan_store_state": "failed", "pan_store_error": message})
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("%s did not go through", record.shortdesc or record.name),
                "message": message,
                "type": "danger",
                "sticky": True,
                "next": {"type": "ir.actions.client", "tag": "reload"},
            },
        }

    def _pan_self_install(self):
        """Install this app from its code on GitHub. Never raises for the
        install itself: a failure is on the card."""
        self.ensure_one()
        self._pan_refuse_on_copy()
        self._pan_refuse_on_odoo_sh()
        module_id, name, key = self.id, self.name, self.pan_store_key
        before = set(self.sudo().search([]).mapped("name"))
        try:
            swap, manifests = self._pan_place(self._pan_known_for_install)
        except Exception as error:  # noqa: BLE001 - shown on the card
            _logger.warning("[Apps] downloading %s failed: %s", name, error)
            return self._pan_fail(module_id, error)
        new_names = [module for module in manifests if module not in before]
        states = self._pan_states(list(manifests))
        try:
            self.sudo().update_list()
            action = self._pan_odoo_install()
        except Exception as error:  # noqa: BLE001 - shown on the card
            _logger.warning("[Apps] installing %s failed", name, exc_info=True)
            self._pan_undo_transaction()
            swap.rollback(keep=self._pan_finished(manifests, states))
            reload_code_caches(addons_dir())
            return self._pan_fail(module_id, error, new_names)
        swap.finish()
        self._pan_fresh(module_id).write(
            {"pan_store_state": "installed", "pan_store_error": False}
        )
        self._pan_ping(key, "install", manifests[name].get("version"))
        return action

    def _pan_self_update(self):
        """Bring an app we installed here to the catalog's commit. Never
        raises for the update itself: a failure is on the card, and the old
        code is back."""
        self.ensure_one()
        self._pan_refuse_on_copy()
        self._pan_refuse_on_odoo_sh()
        module_id, name, key = self.id, self.name, self.pan_store_key
        params = self.env["ir.config_parameter"].sudo()
        failed_param = FAILED_UPDATE_PARAM % name
        target = self._pan_series_commit(self.pan_source)
        try:
            swap, manifests = self._pan_place(self._pan_known_for_update)
        except Exception as error:  # noqa: BLE001 - shown on the card
            _logger.warning("[Apps] downloading %s failed: %s", name, error)
            params.set_param(failed_param, target or "")
            return self._pan_fail(module_id, error)
        installed = self.sudo().search(
            [("name", "in", list(manifests)), ("state", "=", "installed")]
        )
        names = installed.mapped("name")
        states = self._pan_states(list(manifests))
        try:
            purge_python(names)
            self.sudo().update_list()
            action = installed._pan_odoo_upgrade()
        except Exception as error:  # noqa: BLE001 - shown on the card
            _logger.warning("[Apps] updating %s failed", name, exc_info=True)
            self._pan_undo_transaction()
            swap.rollback(keep=self._pan_finished(manifests, states))
            reload_code_caches(addons_dir())
            purge_python(names)
            params = self.env["ir.config_parameter"].sudo()
            params.set_param(failed_param, target or "")
            return self._pan_fail(module_id, error)
        swap.finish()
        params = self.env["ir.config_parameter"].sudo()
        params.set_param(failed_param, False)
        self._pan_fresh(module_id).write(
            {
                "pan_store_state": "installed",
                "pan_store_error": False,
                "pan_update_available": False,
            }
        )
        self._pan_ping(key, "update", manifests[name].get("version"))
        return action

    @api.model
    def _pan_auto_update(self):
        """With Automatic updates on, update every app we installed here
        that has a newer commit. Once per commit: one that failed waits for
        the next commit, or for Update. Never raises."""
        if not self._pan_auto_update_on() or on_odoo_sh():
            return
        if self.env["pan.apps.link"].is_copy():
            return
        params = self.env["ir.config_parameter"].sudo()
        todo = self.sudo().search(
            [("pan_store_key", "!=", False), ("pan_update_available", "=", True)]
        )
        for module in todo:
            target = self._pan_series_commit(module.pan_source)
            if params.get_param(FAILED_UPDATE_PARAM % module.name) == target:
                continue
            try:
                module.with_context(pan_apps_cron=True)._pan_self_update()
            except Exception as error:  # noqa: BLE001 - logged, never raised
                _logger.warning("[Apps] updating %s failed: %s", module.name, error)

    # ---- anonymous count -----------------------------------------------

    @api.model
    def _pan_ping(self, app, event, version):
        """Count an install or update, anonymously. Never raises."""
        try:
            params = self.env["ir.config_parameter"].sudo()
            if params.get_param(USAGE_PARAM, "on") == "off":
                return
            ident = params.get_param(USAGE_ID_PARAM)
            if not ident:
                ident = str(uuid.uuid4())
                params.set_param(USAGE_ID_PARAM, ident)
            platform.call(
                platform.PING_PATH,
                {
                    "id": ident,
                    "app": app,
                    "version": version or "",
                    "series": series(),
                    "event": event,
                },
                timeout=PING_TIMEOUT,
            )
        except Exception as error:  # noqa: BLE001 - a count is never worth a failure
            _logger.info("[Apps] the anonymous count did not go out: %s", error)
