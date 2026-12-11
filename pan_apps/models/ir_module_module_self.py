# SPDX-License-Identifier: AGPL-3.0-or-later
"""Installing and updating our apps on an Odoo we do not host.

**Which path** (`_pan_path`). An Odoo the platform says it hosts
(`pan_apps.hosted`) installs through the platform. Once hosted, it stays
on that path until the platform, while connected, explicitly says
`hosted: false` and the code of our apps is not on another addons path
(`code_elsewhere`). An Odoo whose link exists but is no longer active
(revoked, refused, another database) installs nothing: it is told to
connect again. A connected Odoo the platform has not said anything about
yet (the first read of the store failed) waits: the cron reads the store
again before it installs. Any other Odoo, not connected and never hosted
or connected and not hosted, installs the app itself: the code of the
commit the catalog names comes from GitHub, lands in Odoo's own addons
folder (see `self_install`) and Odoo installs it the way it installs any
module. A free app needs no connection; a paid one connects first.

**In the cron process, one at a time.** Activate and Update only queue the
work (`pan_apps.queued.<module>`, the card says Installing or Updating)
and wake the store's cron. The work itself (download, pip, the swap, the
module install or upgrade) runs right after that cron job, in the same
process, once Odoo released the job's lock on its ir_cron row
(`run_after_job`, a post-commit of the cron's cursor): an install inside
the job would wait on that row, since installing a module can rewrite
every ir_cron row (AI Pro does). It holds the lock of the shared addons
folder (`self_install.locked`). Nothing long runs in a request, or in the
transaction that accepts a key. Before it touches Odoo's modules it checks,
as Odoo does, that no other module operation is pending and no scheduled
action is running; if one is, the work waits for the next run.

A failure puts the old code back (`.pan_old`), leaves the app as it was and
says why on its card (`pan_store_state` failed, `pan_store_error`).

**Updates.** An app we installed here (`<module>/.pan_commit`) whose commit
is not the catalog's for this series shows Update. With Automatic updates
on, the cron runs it: the same download and swap, then the module upgrade,
the old code back when it fails.

**Several databases, one folder.** The databases of a server share
`<data_dir>/addons/<series>`. Each database keeps the commit it installed
or upgraded each of our modules at (`pan_apps.db_commit.<module>`). When
the commit on disk is another one, another database updated the shared
code: the cron upgrades this database's modules to it, whatever its
Automatic updates switch says, since its code already changed. A failure
is on the card. Every process loads the new Python (see `fresh_code`).

Odoo.sh builds from the project's git repository, so code put next to it is
gone at the next build: there the app is not installed, and the person is
told to add its repository as a submodule. Odoo.sh is known by
`ODOO_STAGE` (dev, staging or production) or its layout (`/home/odoo/src/odoo`
next to `/home/odoo/data`).

After an install or update an anonymous ping counts it (`PING_PATH`): a
random id of this database, the app, its version and the series. Settings
has the off switch (`pan_apps.anonymous_usage`).
"""

import importlib
import logging
import os
import shutil
import uuid

import psycopg2

import odoo
from odoo import SUPERUSER_ID, _, api, models, release, tools
from odoo.exceptions import UserError
from odoo.modules.module import Manifest, adapt_version

from . import fresh_code, platform, self_install

_logger = logging.getLogger(__name__)

HOSTED_PARAM = "pan_apps.hosted"
USAGE_PARAM = "pan_apps.anonymous_usage"
USAGE_ID_PARAM = "pan_apps.anonymous_id"
FAILED_UPDATE_PARAM = "pan_apps.failed_update.%s"
DB_COMMIT_PARAM = "pan_apps.db_commit.%s"
FAILED_SHARED_PARAM = "pan_apps.failed_shared.%s"
QUEUE_PARAM = "pan_apps.queued.%s"
QUEUE_PREFIX = "pan_apps.queued."
PING_TIMEOUT = 5
ODOO_SH_PATHS = ("/home/odoo/src/odoo", "/home/odoo/data")
CONNECT_MESSAGE = "Connect this Odoo to Pantalytics first: Settings, Pantalytics Apps."
MODULE_OPERATIONS = ("to install", "to upgrade", "to remove")

purge_python = fresh_code.purge_python
# {database: auto_update} of work a cron job of this process asked for: it
# runs once the job released its row (`ir.cron._process_job`).
AFTER_JOB = {}


def series():
    return release.series


def addons_dir():
    return tools.config.addons_data_dir


def data_dir():
    return tools.config["data_dir"]


def on_odoo_sh():
    """Odoo.sh sets ODOO_STAGE (dev, staging, production) and keeps Odoo in
    /home/odoo/src/odoo next to its data in /home/odoo/data."""
    if os.environ.get("ODOO_STAGE"):
        return True
    return all(os.path.isdir(path) for path in ODOO_SH_PATHS)


def reload_code_caches(path):
    """Make Odoo see the folders just placed or taken away."""
    if path not in odoo.addons.__path__:
        odoo.addons.__path__.append(path)
    Manifest._get_manifest_from_addons.cache_clear()
    importlib.invalidate_caches()


def code_elsewhere(names, own, paths):
    """The modules of `names` whose code is on an addons path other than our
    own folder `own`: a provider of ours put it there."""
    own = os.path.realpath(own)
    found = []
    for name in names:
        if not isinstance(name, str) or not self_install.MODULE_RE.match(name):
            continue
        for path in paths:
            if os.path.realpath(path) == own:
                continue
            if os.path.isfile(os.path.join(path, name, "__manifest__.py")):
                found.append(name)
                break
    return found


def run_after_job(dbname, auto_update):
    """The store's work, after the cron job, with a cursor of its own.
    Never raises: it runs in Odoo's cron loop."""
    try:
        from odoo.modules.registry import Registry  # noqa: PLC0415

        # Odoo 20 checks the signaling when the environment is made: a
        # registry another process changed is rebuilt there.
        with Registry(dbname).cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            env["ir.module.module"]._pan_self_work(auto_update=auto_update)
    except Exception:  # noqa: BLE001 - never in the way of the cron loop
        _logger.exception("[Apps] the work on the apps' code failed")


class Busy(UserError):
    """Another module operation is pending: try again at the next run."""


class IrModuleModule(models.Model):
    _inherit = "ir.module.module"

    # ---- which path ----------------------------------------------------

    @api.model
    def _pan_path(self):
        """hosted: the platform installs. self: this Odoo installs. unknown:
        connected, the platform has not said yet. blocked: the link exists
        but is not active."""
        link = self.env["pan.apps.link"].current()
        status = link.status if link else "not_connected"
        hosted = self.env["ir.config_parameter"].sudo().get_str(HOSTED_PARAM)
        if status == "active":
            return {"1": "hosted", "0": "self"}.get(hosted, "unknown")
        if status in ("revoked", "invalid"):
            return "blocked"
        return "hosted" if hosted == "1" else "self"

    @api.model
    def _pan_self_path(self):
        """True when this Odoo installs our apps itself."""
        return self._pan_path() == "self"

    @api.model
    def _pan_set_hosted(self, hosted, names):
        """What the platform said about hosting this Odoo. Once hosted, a
        `false` is taken only when no other addons path has our apps."""
        if not isinstance(hosted, bool):
            return
        params = self.env["ir.config_parameter"].sudo()
        if hosted:
            params.set_str(HOSTED_PARAM, "1")
            return
        if params.get_str(HOSTED_PARAM) == "1":
            elsewhere = code_elsewhere(names, addons_dir(), odoo.addons.__path__)
            if elsewhere:
                _logger.warning(
                    "[Apps] Pantalytics says this Odoo is not hosted, but %s come from another addons path: it stays on the hosted path.",
                    ", ".join(elsewhere),
                )
                return
        params.set_str(HOSTED_PARAM, "0")

    @api.model
    def _pan_auto_update_on(self):
        params = self.env["ir.config_parameter"].sudo()
        return params.get_str("pan_apps.auto_update", "on") != "off"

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

    # ---- the queue -----------------------------------------------------

    def _pan_queue(self, operation):
        """Queue an install or update of these apps for the cron, show it
        on their cards and wake the cron."""
        params = self.env["ir.config_parameter"].sudo()
        for module in self:
            params.set_str(QUEUE_PARAM % module.name, operation)
            if operation == "install":
                vals = {"pan_store_state": "installing", "pan_store_error": False}
            else:
                vals = {"pan_updating": True, "pan_update_available": False}
            module.sudo().write(vals)
        self.env.ref("pan_apps.cron_sync")._trigger()

    @api.model
    def _pan_queued(self):
        """{module: "install" | "update"} waiting for the cron."""
        rows = (
            self.env["ir.config_parameter"]
            .sudo()
            .search([("key", "=like", QUEUE_PREFIX + "%")])
        )
        return {
            row.key[len(QUEUE_PREFIX) :]: row.value
            for row in rows
            if row.value in ("install", "update")
        }

    @api.model
    def _pan_dequeue(self, name):
        self.env["ir.config_parameter"].sudo().set_str(QUEUE_PARAM % name, False)

    @api.model
    def _pan_commit(self):
        """Commit what the cron did so far. Never inside a test."""
        if not odoo.modules.module.current_test:
            self.env.cr.commit()

    @api.model
    def _pan_other_operations(self, exclude=()):
        """Modules some other operation left to install, upgrade or remove."""
        return (
            self.env["ir.module.module"]
            .sudo()
            .search(
                [("state", "in", MODULE_OPERATIONS), ("name", "not in", list(exclude))]
            )
            .mapped("name")
        )

    @api.model
    def _pan_refuse_when_busy(self, exclude=()):
        """As Odoo before a module operation: none other pending, and no
        scheduled action running (an install may rewrite its row)."""
        others = self._pan_other_operations(exclude)
        if others:
            raise Busy(
                _(
                    "Odoo is processing another module operation (%s); it is tried again in a minute.",
                    ", ".join(others[:5]),
                )
            )
        try:
            with self.env.cr.savepoint():
                self.env.cr.execute("SELECT id FROM ir_cron FOR UPDATE NOWAIT")
        except psycopg2.OperationalError as error:
            raise Busy(
                _("A scheduled action is running; it is tried again in a minute.")
            ) from error

    @api.model
    def _pan_self_work_soon(self, auto_update=False):
        """`_pan_self_work` after this cron job when called from one (see
        `run_after_job`), else now."""
        if self.env.context.get("cron_id") and not odoo.modules.module.current_test:
            dbname = self.env.cr.dbname
            AFTER_JOB[dbname] = AFTER_JOB.get(dbname, False) or auto_update
            return
        self._pan_self_work(auto_update=auto_update)

    @api.model
    def _pan_run_queued(self, name, operation):
        """Run one queued install or update. Never raises."""
        Module = self.sudo()
        record = Module.search([("name", "=", name), ("pan_store_key", "!=", False)])
        if not record:
            self._pan_dequeue(name)
            return
        path = self._pan_path()
        if path == "unknown":
            link = self.env["pan.apps.link"].current()
            reason = _(
                "Waiting for Pantalytics to say how this Odoo is hosted; tried again every minute."
            )
            if link and link.last_error:
                reason = f"{reason} {link.last_error}"
            record.write({"pan_store_error": reason[:500]})
            return
        try:
            self._pan_refuse_when_busy(exclude=[name])
        except Busy as error:
            record.write({"pan_store_error": str(error)[:500]})
            return
        self._pan_dequeue(name)
        self._pan_commit()
        try:
            if path == "blocked":
                raise UserError(_(CONNECT_MESSAGE))
            if path == "hosted":
                if operation == "install":
                    record._pan_install_hosted()
                else:
                    record._pan_update_hosted()
            elif operation == "install":
                record._pan_self_install()
            else:
                record._pan_self_update()
        except Exception as error:  # noqa: BLE001 - shown on the card
            _logger.warning("[Apps] %s of %s failed: %s", operation, name, error)
            self._pan_undo_transaction()
            self._pan_fail(record.id, error)
        self._pan_commit()

    # ---- several databases, one folder ---------------------------------

    @api.model
    def _pan_record_db_commits(self, names):
        """This database is at the commit on disk for these modules, where
        they are installed."""
        params = self.env["ir.config_parameter"].sudo()
        installed = self.sudo().search(
            [("name", "in", list(names)), ("state", "=", "installed")]
        )
        for name in installed.mapped("name"):
            commit = self_install.installed_commit(addons_dir(), name)
            if commit:
                params.set_str(DB_COMMIT_PARAM % name, commit)
                params.set_str(FAILED_SHARED_PARAM % name, False)

    @api.model
    def _pan_db_behind(self):
        """{module: commit on disk} of our installed modules whose code
        another database changed. A module this database never recorded is
        taken as at the commit on disk; one whose upgrade to that commit
        failed waits for the next commit."""
        placed = self_install.placed_commits(addons_dir())
        if not placed:
            return {}
        params = self.env["ir.config_parameter"].sudo()
        installed = self.sudo().search(
            [("name", "in", list(placed)), ("state", "=", "installed")]
        )
        behind = {}
        for name in installed.mapped("name"):
            mine = params.get_str(DB_COMMIT_PARAM % name)
            if not mine:
                params.set_str(DB_COMMIT_PARAM % name, placed[name])
            elif mine != placed[name]:
                if params.get_str(FAILED_SHARED_PARAM % name) != placed[name]:
                    behind[name] = placed[name]
        return behind

    @api.model
    def _pan_catch_up(self, behind):
        """Upgrade this database's modules to the code another database put
        on disk. A failure is on the cards of our apps it touches."""
        modules = self.sudo().search([("name", "in", list(behind))])
        names = modules.mapped("name")
        params = self.env["ir.config_parameter"].sudo()
        try:
            self._pan_refuse_when_busy(exclude=names)
        except Busy as error:
            _logger.info("[Apps] catching up later: %s", error)
            return
        try:
            purge_python(names)
            modules._pan_odoo_upgrade()
        except Exception as error:  # noqa: BLE001 - shown on the card
            _logger.warning(
                "[Apps] upgrading %s to the code on disk failed",
                ", ".join(names),
                exc_info=True,
            )
            self._pan_undo_transaction()
            for name, commit in behind.items():
                params.set_str(FAILED_SHARED_PARAM % name, commit)
            touched = modules | modules.downstream_dependencies()
            message = _(
                "Another database on this server updated the code of %(names)s; upgrading this database to it failed: %(error)s",
                names=", ".join(names),
                error=" ".join(str(error).split())[:300],
            )
            for app in self.sudo().search(
                [("id", "in", touched.ids), ("pan_store_key", "!=", False)]
            ):
                app.write(
                    {"pan_store_state": "failed", "pan_store_error": message[:500]}
                )
            self._pan_commit()
            return
        self._pan_record_db_commits(names)
        self._pan_commit()

    # ---- the cron's work -------------------------------------------------

    @api.model
    def _pan_self_work(self, auto_update=False):
        """Everything that puts code on disk or runs a module operation for
        our apps, holding the lock of the shared addons folder: catch up
        with code another database updated, the queued installs and updates,
        and (`auto_update`) Automatic updates. Without the lock, nothing:
        the next run does it."""
        queued = self._pan_queued()
        behind = self._pan_db_behind()
        auto = auto_update and self._pan_self_path() and self._pan_auto_update_on()
        if not (queued or behind or auto):
            return
        stage = self_install.staging_dir(data_dir(), series())
        with self_install.locked(stage) as held:
            if not held:
                _logger.info(
                    "[Apps] another process works on the apps' code; next run."
                )
                return
            self_install.recover(addons_dir(), stage)
            reload_code_caches(addons_dir())
            behind = self._pan_db_behind()
            if behind:
                self._pan_catch_up(behind)
            for name, operation in self._pan_queued().items():
                self._pan_run_queued(name, operation)
            if auto:
                self._pan_auto_update()

    # ---- install and update --------------------------------------------

    def _pan_known_for_install(self, name):
        return bool(Manifest.for_addon(name, display_warning=False))

    def _pan_known_for_update(self, name):
        """On an update our own folders are taken again; anything else Odoo
        has stays as it is."""
        if self_install.installed_commit(addons_dir(), name):
            return False
        return bool(Manifest.for_addon(name, display_warning=False))

    def _pan_place(self, known):
        """Download the app's code, install its Python packages and swap
        its folders in (with the lock held). Returns (swap, {module:
        manifest}, the pins pip installed)."""
        self.ensure_one()
        source = self.pan_source
        stage = self_install.staging_dir(data_dir(), series())
        work = self_install.workdir(stage)
        pins = []
        try:
            modules = self_install.fetch(source, series(), self.name, work, known)
            place, kept = self_install.to_place(modules, addons_dir(), self.name)
            for name in kept:
                modules.pop(name)
            python, lock = self_install.python_for(source, series())
            if python:
                pins = self_install.install_python(
                    python, self_install.python_dir(data_dir(), series()), lock=lock
                )
            swap = self_install.Swap(addons_dir(), stage)
            try:
                swap.place(place, app=self.name, series=series())
            except OSError as error:
                swap.rollback()
                raise self_install.SelfInstallError(
                    _("The app's code could not be put in place: %s", error)
                ) from error
        finally:
            shutil.rmtree(work, ignore_errors=True)
        reload_code_caches(addons_dir())
        manifests = {name: entry[1] for name, entry in modules.items()}
        return swap, manifests, pins

    def _pan_odoo_install(self):
        """Odoo's own install of these modules: commits, reloads the
        registry. The tests stand in for it."""
        return self._pan_module_operation(lambda modules: modules.button_install())

    def _pan_odoo_upgrade(self):
        """Odoo's own upgrade. The tests stand in for it."""
        return self._pan_module_operation(lambda modules: modules.button_upgrade())

    def _pan_module_operation(self, function):
        """Odoo's `_button_immediate_function`, for the work after a cron
        job: the same checks (no other module operation pending, the table
        and ir_cron locked, a lock timeout). Commits and builds the new
        registry."""
        cr = self.env.cr
        cr.execute("SET LOCAL lock_timeout = '3s'")
        self._pan_refuse_when_busy(exclude=self.mapped("name"))
        try:
            # Odoo 20: no registry being loaded with an update right now.
            cr.execute(
                "SELECT pg_advisory_xact_lock_shared(hashtext('registry_loading')) NOWAIT"
            )
            cr.execute("LOCK ir_module_module IN EXCLUSIVE MODE")
            cr.execute("SELECT FROM ir_cron FOR UPDATE")
        except psycopg2.OperationalError as error:
            cr.rollback()
            raise Busy(
                _(
                    "Odoo is processing another module operation or a scheduled action; try again in a minute."
                )
            ) from error
        function(self)
        cr.commit()
        odoo.modules.registry.Registry.new(cr.dbname, update_module=True)
        cr.commit()
        return {"type": "ir.actions.client", "tag": "reload"}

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
            if not Manifest.for_addon(orphan.name, display_warning=False):
                orphan.unlink()
        record = self._pan_fresh(module_id)
        record.write(
            {
                "pan_store_state": "failed",
                "pan_store_error": message,
                "pan_updating": False,
            }
        )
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

    @api.model
    def _pan_after_failure(self, swap, manifests, states, placed, pins):
        """Put the old code back after a failed module operation, except
        what Odoo finished, and forget the Python of what was placed."""
        self._pan_undo_transaction()
        finished = self._pan_finished(manifests, states)
        swap.rollback(keep=finished)
        reload_code_caches(addons_dir())
        purge_python(placed)
        self._pan_record_db_commits(finished)
        if pins:
            _logger.info(
                "[Apps] the Python packages %s pip installed stay in %s; without the app they are not used.",
                ", ".join(pins),
                self_install.python_dir(data_dir(), series()),
            )

    def _pan_self_install(self):
        """Install this app from its code on GitHub, in the cron with the
        lock held. Never raises for the install itself: a failure is on the
        card."""
        self.ensure_one()
        self._pan_refuse_on_copy()
        self._pan_refuse_on_odoo_sh()
        module_id, name, key = self.id, self.name, self.pan_store_key
        before = set(self.sudo().search([]).mapped("name"))
        try:
            swap, manifests, pins = self._pan_place(self._pan_known_for_install)
        except Exception as error:  # noqa: BLE001 - shown on the card
            _logger.warning("[Apps] downloading %s failed: %s", name, error)
            return self._pan_fail(module_id, error)
        placed = [module for module, _had in swap.placed]
        new_names = [module for module in manifests if module not in before]
        states = self._pan_states(list(manifests))
        try:
            self.sudo().update_list()
            action = self._pan_odoo_install()
        except Exception as error:  # noqa: BLE001 - shown on the card
            _logger.warning("[Apps] installing %s failed", name, exc_info=True)
            self._pan_after_failure(swap, manifests, states, placed, pins)
            return self._pan_fail(module_id, error, new_names)
        swap.finish()
        self._pan_record_db_commits(manifests)
        self._pan_fresh(module_id).write(
            {"pan_store_state": "installed", "pan_store_error": False}
        )
        self._pan_ping(key, "install", manifests[name].get("version"))
        return action

    def _pan_self_update(self):
        """Bring an app we installed here to the catalog's commit, in the
        cron with the lock held. Never raises for the update itself: a
        failure is on the card, and the old code is back."""
        self.ensure_one()
        self._pan_refuse_on_copy()
        self._pan_refuse_on_odoo_sh()
        module_id, name, key = self.id, self.name, self.pan_store_key
        params = self.env["ir.config_parameter"].sudo()
        failed_param = FAILED_UPDATE_PARAM % name
        target = self._pan_series_commit(self.pan_source)
        try:
            swap, manifests, pins = self._pan_place(self._pan_known_for_update)
        except Exception as error:  # noqa: BLE001 - shown on the card
            _logger.warning("[Apps] downloading %s failed: %s", name, error)
            params.set_str(failed_param, target or "")
            return self._pan_fail(module_id, error)
        placed = [module for module, _had in swap.placed]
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
            self._pan_after_failure(swap, manifests, states, placed, pins)
            purge_python(names)
            params = self.env["ir.config_parameter"].sudo()
            params.set_str(failed_param, target or "")
            action = self._pan_fail(module_id, error)
            record = self._pan_fresh(module_id)
            record.write(
                {
                    "pan_update_available": record._pan_self_update_available(
                        record.pan_source
                    )
                }
            )
            return action
        swap.finish()
        self._pan_record_db_commits(manifests)
        params = self.env["ir.config_parameter"].sudo()
        params.set_str(failed_param, False)
        self._pan_fresh(module_id).write(
            {
                "pan_store_state": "installed",
                "pan_store_error": False,
                "pan_update_available": False,
                "pan_updating": False,
            }
        )
        self._pan_ping(key, "update", manifests[name].get("version"))
        return action

    @api.model
    def _pan_auto_update(self):
        """With Automatic updates on, update every app we installed here
        that has a newer commit, in the cron with the lock held. Once per
        commit: one that failed waits for the next commit, or for Update.
        Never raises."""
        if not self._pan_auto_update_on() or on_odoo_sh():
            return
        if not self._pan_self_path() or self.env["pan.apps.link"].is_copy():
            return
        params = self.env["ir.config_parameter"].sudo()
        todo = self.sudo().search(
            [("pan_store_key", "!=", False), ("pan_update_available", "=", True)]
        )
        for module in todo:
            target = self._pan_series_commit(module.pan_source)
            if params.get_str(FAILED_UPDATE_PARAM % module.name) == target:
                continue
            try:
                module._pan_self_update()
            except Exception as error:  # noqa: BLE001 - logged, never raised
                _logger.warning("[Apps] updating %s failed: %s", module.name, error)
                self._pan_undo_transaction()
            self._pan_commit()

    # ---- anonymous count -----------------------------------------------

    @api.model
    def _pan_ping(self, app, event, version):
        """Count an install or update, anonymously. Never raises."""
        try:
            params = self.env["ir.config_parameter"].sudo()
            if params.get_str(USAGE_PARAM, "on") == "off":
                return
            ident = params.get_str(USAGE_ID_PARAM)
            if not ident:
                ident = str(uuid.uuid4())
                params.set_str(USAGE_ID_PARAM, ident)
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
