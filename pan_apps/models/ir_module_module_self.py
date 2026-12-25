# SPDX-License-Identifier: LGPL-3.0-or-later
"""Installing and updating our apps on an Odoo we do not host.

**Which path** (`_pan_path`). An Odoo the platform says it hosts
(`pan_apps.hosted`) installs through the platform. Once hosted, it stays
on that path until the platform, while connected, explicitly says
`hosted: false` and the code of our apps is not on another addons path
(`code_elsewhere`). An Odoo whose link exists but is no longer active
(revoked, refused, another database) installs nothing: it is told to
connect again. A connected Odoo the platform has not said anything about
yet takes the hosted path, as before the platform said `hosted` at all (a
platform not updated yet answers a self-hosted one 409 not_hosted, on the
card, until its next sync says `hosted: false`). Any other Odoo, not
connected and never hosted or connected and not hosted, installs the app
itself: the code of the
commit the catalog names comes from GitHub, lands in Odoo's own addons
folder (see `self_install`) and Odoo installs it the way it installs any
module. A free app needs no connection; a paid one connects first. A
hosted Odoo drops the copies of our modules it placed itself earlier that
the provider's repository now also has (`_pan_drop_shadowed_copies`):
ours come first on the addons path and would hide the provider's.

**In the cron process, one at a time.** Activate and Update only queue the
work (`pan_apps.queued.<module>`, the card says Installing or Updating)
and wake the store's cron. The work itself (download, pip, the swap, the
module install or upgrade) runs right after that cron job, in the same
process, once Odoo released the job's lock on its ir_cron row
(`run_after_job`, a post-commit of the cron's cursor): an install inside
the job would wait on that row, since installing a module can rewrite
every ir_cron row (AI Pro does). It holds the lock of the shared addons
folder (`self_install.locked`). Nothing long runs in a request, or in the
transaction that accepts a key, or after "Run manually" of the cron (see
`ir_cron`). Before it touches Odoo's modules it checks, as Odoo does, that
no other module operation is pending and no scheduled action is running; if
one is, the work waits for the next run.

Odoo's time limit on a cron worker may stop the work half way. So the queue
entry stays until the work is done or its failure is on the card, with a
count of attempts (`MAX_ATTEMPTS`, then the card says why it gave up); pip
runs in a process of its own (`self_install.start_pip`); and the modules
our module operation marked to install or upgrade are written down
(`OPERATION_PARAM`), so the next run, and the next cron job before Odoo's
own check, puts them back as they were (`reset_interrupted`).

**Python packages.** An app with packages is installed in two steps: pip
fills the package folder and a `.pth` file makes it active from Python's
start (see `self_install`); the card then asks to restart Odoo. Once the
packages are active in the process that runs the cron, the app installs.
Odoo never switches packages in a running process. Only a full lock is
installed; the folder holds one set for the server, the union of the
locks of its apps (`_pan_python_union`), and an app that pins a package
at another version than an installed app is refused. A hosted Odoo
removes the `.pth` and the sets (`_pan_drop_python_sets`).

A failure puts the old code back (`.pan_old`), leaves the app as it was and
says why on its card (`pan_store_state` failed, `pan_store_error`).

**Updates.** An app we installed here (`<module>/.pan_commit`) whose commit
is not the catalog's for this series shows Update. The cron runs
it: the same download and swap, then the module upgrade, the old code back
when it fails.

**Only a data_dir of its own.** Every Odoo with this data_dir has
`<data_dir>/addons/<series>` first on its addons path, so code placed there
replaces theirs at their next restart, without an upgrade, also when theirs
comes from git. An install or update is refused, before anything is written,
when another database uses the data_dir (`other_databases`) or when that
cannot be told (`_pan_refuse_when_shared`); the hosted path then leaves the
copies there too. A folder per database is no way out: the addons path
belongs to the process, and Odoo needs it before `pan_apps` loads.

**Code another database changed.** An older `pan_apps` did install in a
shared folder, and a database can join a data_dir later. Each database keeps the commit it installed
or upgraded each of our modules at (`pan_apps.db_commit.<module>`). When
the commit on disk is another one, another database updated the shared
code: the cron upgrades this database's modules to it, since its
code already changed. A failure is on the card. Every process loads the new Python (see `fresh_code`).

**Code the host changed.** A host that pulls our code from git (Cloudpepper)
upgrades the database itself, next to the running Odoo, and restarts on the
new code also when that upgrade failed. When the code of one of our apps is
newer than its database for `HOST_WAIT`, the cron upgrades it with Odoo's own
upgrade (`_pan_host_unfinished`), once per version, one repository per run.
Only after a restart on that code: every process then runs it. A failure is
on the card and in the log.

Odoo.sh builds from the project's git repository, so code put next to it is
gone at the next build: there the app is not installed, and the person is
told to add its repository as a submodule. Odoo.sh is known by
`ODOO_STAGE` (dev, staging or production) or its layout (`/home/odoo/src/odoo`
next to `/home/odoo/data`).

After an install or update an anonymous ping counts it (`PING_PATH`): a
random id of this database, the app, its version and the series. Settings
has the off switch (`pan_apps.anonymous_usage`).
"""

import contextlib
import importlib
import json
import logging
import os
import re
import shutil
import threading
import time
import uuid

import psutil
import psycopg2

import odoo
from odoo import SUPERUSER_ID, _, api, models, release, tools
from odoo.exceptions import UserError
from odoo.modules.module import (
    _get_manifest_cached,
    adapt_version,
    get_manifest,
    get_module_path,
)
from odoo.service.db import list_dbs
from odoo.sql_db import connection_info_for
from odoo.tools.parse_version import parse_version

from . import fresh_code, platform, self_install
from .link import Refusal

_logger = logging.getLogger(__name__)

HOSTED_PARAM = "pan_apps.hosted"
#: How long an install waits for a running scheduled action before it
#: tries again at the next run (`_pan_refuse_when_busy`, #36).
BUSY_WAIT = "30s"
USAGE_PARAM = "pan_apps.anonymous_usage"
USAGE_ID_PARAM = "pan_apps.anonymous_id"
FAILED_UPDATE_PARAM = "pan_apps.failed_update.%s"
DB_COMMIT_PARAM = "pan_apps.db_commit.%s"
FAILED_SHARED_PARAM = "pan_apps.failed_shared.%s"
# Code newer than its database: since when ("<version> <timestamp>"), and the
# version this Odoo already tried to upgrade to: "<version> <attempt>" while
# it runs (left there by a stopped process), "<version>" once it failed.
HOST_SINCE_PARAM = "pan_apps.host_since.%s"
HOST_TRIED_PARAM = "pan_apps.host_tried.%s"
#: How long the host has to upgrade the database after it changed the code.
HOST_WAIT = 180
QUEUE_PARAM = "pan_apps.queued.%s"
QUEUE_PREFIX = "pan_apps.queued."
ATTEMPTS_PARAM = "pan_apps.attempts.%s"
MAX_ATTEMPTS = 3
# {module: state before} of the modules our module operation marked to
# install or upgrade, while it runs. Read and written in SQL only.
OPERATION_PARAM = "pan_apps.operation"
INTERRUPTED_STATES = ("to install", "to upgrade")
# What the install or update of an app returns while it waits (pip, a
# restart): its queue entry stays.
PENDING = "pending"
PING_TIMEOUT = 5
# What `other_databases` raises when it cannot tell.
CANNOT_TELL = (OSError, LookupError, psycopg2.Error)
ODOO_SH_PATHS = ("/home/odoo/src/odoo", "/home/odoo/data")
CONNECT_MESSAGE = "Not connected. Connect under Settings > Apps."
MODULE_OPERATIONS = ("to install", "to upgrade", "to remove")

purge_python = fresh_code.purge_python
# {database: auto_update} of work a cron job of this process asked for: it
# runs once the job released its row (`ir.cron._process_job`).
AFTER_JOB = {}
# Set while "Run manually" (`ir.cron.method_direct_trigger`) runs a job: on
# Odoo 18 that runs the job's action without `cron_id` in the context.
BY_HAND = threading.local()


def series():
    return release.series


def addons_dir():
    return tools.config.addons_data_dir


def data_dir():
    return tools.config["data_dir"]


def server_started():
    """When this Odoo server started. With workers a cron process is younger
    than the server it was forked from: the parent's start then."""
    process = psutil.Process()
    if tools.config["workers"]:
        process = process.parent() or process
    return process.create_time()


def on_odoo_sh():
    """Odoo.sh sets ODOO_STAGE (dev, staging, production) and keeps Odoo in
    /home/odoo/src/odoo next to its data in /home/odoo/data."""
    if os.environ.get("ODOO_STAGE"):
        return True
    return all(os.path.isdir(path) for path in ODOO_SH_PATHS)


def module_known(name):
    """Whether Odoo has this module's code on one of its addons paths."""
    if not get_module_path(name, display_warning=False):
        return False
    return bool(get_manifest(name))


def cron_database_list():
    """The databases Odoo's cron runs in this process. Odoo has this
    function itself from 19 on; on 18 `db_name` is one comma separated
    string and the cron workers split it
    (`odoo.service.server.WorkerCron._db_list`)."""
    names = [name.strip() for name in (tools.config["db_name"] or "").split(",")]
    return [name for name in names if name] or list_dbs(True)


def served_databases(cr):
    """The other Odoo databases this process runs: `db_name`, else every
    database of its PostgreSQL user (as Odoo's cron does). They load the
    code this one does, whether they have a filestore or not. Raises one of
    CANNOT_TELL when they cannot be listed or read."""
    listed = cron_database_list()
    if cr.dbname not in listed:
        # Odoo answers an empty list when the listing failed.
        raise LookupError("Odoo does not list its own database")
    names = [name for name in listed if name != cr.dbname]
    if not names:
        return []
    cr.execute(
        "SELECT datname FROM pg_database WHERE datname = ANY(%s) ORDER BY datname",
        [names],
    )
    found = []
    for (name,) in cr.fetchall():
        # Not Odoo's pool: this database is none of this transaction's.
        _name, info = connection_info_for(name)
        with (
            contextlib.closing(psycopg2.connect(**info)) as connection,
            connection.cursor() as other,
        ):
            other.execute("SELECT to_regclass('ir_module_module') IS NOT NULL")
            if other.fetchone()[0]:
                found.append(name)
    return found


def other_databases(cr):
    """The other databases that load the code in our addons folder. Raises
    one of CANNOT_TELL when that cannot be told."""
    return sorted(
        {
            *self_install.filestore_databases(data_dir(), cr.dbname),
            *served_databases(cr),
        }
    )


def reload_code_caches(path):
    """Make Odoo see the folders just placed or taken away."""
    if path not in odoo.addons.__path__:
        odoo.addons.__path__.append(path)
    _get_manifest_cached.cache_clear()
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

        registry = Registry(dbname).check_signaling()
        with registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            env["ir.module.module"]._pan_self_work(auto_update=auto_update)
    except Exception:  # noqa: BLE001 - never in the way of the cron loop
        _logger.exception("[Apps] the work on the apps' code failed")


def get_operation(cr):
    """{module: state before} our module operation in progress marked."""
    cr.execute(
        "SELECT value FROM ir_config_parameter WHERE key = %s", [OPERATION_PARAM]
    )
    row = cr.fetchone()
    try:
        value = json.loads(row[0]) if row and row[0] else {}
    except ValueError:
        value = {}
    return value if isinstance(value, dict) else {}


def set_operation(cr, states):
    """Write down (or, empty, forget) what our module operation marked."""
    cr.execute("DELETE FROM ir_config_parameter WHERE key = %s", [OPERATION_PARAM])
    if states:
        cr.execute(
            "INSERT INTO ir_config_parameter (key, value) VALUES (%s, %s)",
            [OPERATION_PARAM, json.dumps(states)],
        )


def reset_interrupted(cr):
    """Put back what a module operation of ours left marked when its
    process was stopped (Odoo's time limit, a restart): modules still to
    install or to upgrade get their state from before. Call with the lock
    of the addons folder held: then no operation of ours is running."""
    states = get_operation(cr)
    reset = []
    for name, state in sorted(states.items()):
        if not isinstance(state, str) or state in MODULE_OPERATIONS:
            continue
        cr.execute(
            "UPDATE ir_module_module SET state = %s WHERE name = %s AND state IN %s RETURNING name",
            [state, name, INTERRUPTED_STATES],
        )
        reset += [row[0] for row in cr.fetchall()]
    if states:
        set_operation(cr, None)
    if reset:
        _logger.warning(
            "[Apps] an interrupted install or update left %s marked; put back as they were.",
            ", ".join(reset),
        )
    return reset


def reset_interrupted_locked(cr):
    """`reset_interrupted` for any cursor, when no process of ours works on
    the apps' code. Commits what it put back."""
    if not get_operation(cr):
        return []
    with self_install.locked(self_install.staging_dir(data_dir(), series())) as held:
        if not held:
            return []
        reset = reset_interrupted(cr)
        cr.commit()
        return reset


class Busy(Refusal):
    """Another module operation is pending: try again at the next run."""


class IrModuleModule(models.Model):
    _inherit = "ir.module.module"

    # ---- which path ----------------------------------------------------

    @api.model
    def _pan_path(self):
        """hosted: the platform installs. self: this Odoo installs.
        blocked: the link exists but is not active. A connected Odoo the
        platform has said nothing about yet is hosted, as it was before the
        platform said: a self-hosted one is told so by the platform (409
        not_hosted) until its next sync says `hosted: false`."""
        link = self.env["pan.apps.link"].current()
        status = link.status if link else "not_connected"
        hosted = self.env["ir.config_parameter"].sudo().get_param(HOSTED_PARAM)
        if status == "active":
            return "self" if hosted == "0" else "hosted"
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
            params.set_param(HOSTED_PARAM, "1")
            return
        if params.get_param(HOSTED_PARAM) == "1":
            elsewhere = code_elsewhere(names, addons_dir(), odoo.addons.__path__)
            if elsewhere:
                _logger.warning(
                    "[Apps] Pantalytics says this Odoo is not hosted, but %s come from another addons path: it stays on the hosted path.",
                    ", ".join(elsewhere),
                )
                return
        params.set_param(HOSTED_PARAM, "0")

    @api.model
    def _pan_drop_shadowed_copies(self):
        """On the hosted path: the folders of our modules this Odoo placed
        itself (an install before it was connected) that another addons
        path, the provider's repository, also has. Ours come first on the
        addons path and would hide the provider's code: they go, and the
        next registry load takes the provider's. The Python packages this
        Odoo installed itself go too (`_pan_drop_python_sets`). Never
        raises."""
        self._pan_drop_python_sets()
        try:
            own = addons_dir()
            names = [
                name
                for name in self_install.placed_commits(own)
                if self_install.placement(own, name)
            ]
            shadowed = code_elsewhere(names, own, odoo.addons.__path__)
            if not shadowed:
                return []
            others = other_databases(self.env.cr)
            if others:
                _logger.warning(
                    "[Apps] this Odoo's own copy of %s in %s hides the provider's code. It stays: the databases %s use that folder too.",
                    ", ".join(shadowed),
                    own,
                    ", ".join(others),
                )
                return []
            stage = self_install.staging_dir(data_dir(), series())
            with self_install.locked(stage) as held:
                if not held:
                    return []
                dropped = self_install.drop_copies(own, stage, shadowed)
            if dropped:
                reload_code_caches(own)
                params = self.env["ir.config_parameter"].sudo()
                for name in dropped:
                    params.set_param(DB_COMMIT_PARAM % name, False)
                    params.set_param(FAILED_SHARED_PARAM % name, False)
                _logger.warning(
                    "[Apps] removed this Odoo's own copy of %s: the provider's repository has it, and it loads from there from the next registry load.",
                    ", ".join(dropped),
                )
            return dropped
        except Exception:  # noqa: BLE001 - never in the way of the sync
            _logger.exception(
                "[Apps] could not check for copies the provider's code replaces"
            )
            return []

    @api.model
    def _pan_drop_python_sets(self):
        """On the hosted path: the `.pth` and the Python package sets this
        Odoo installed itself (an install before it was hosted). They would
        come first on sys.path, over the packages the provider installs.
        The `.pth` goes now, the sets once no process of this Odoo uses
        them (after a restart). Kept while another database of this server
        still installs apps itself. Never raises."""
        try:
            root = self_install.python_dir(data_dir(), series())
            site_dir, _why = self_install.user_site()
            pth = site_dir and self_install.pth_path(site_dir, series(), data_dir())
            if not os.path.isdir(root) and not (pth and os.path.exists(pth)):
                return []
            stage = self_install.staging_dir(data_dir(), series())
            with self_install.locked(stage) as held:
                if not held:
                    return []
                dbname = self.env.cr.dbname
                self_install.write_wanted(data_dir(), series(), dbname, {})
                others = [
                    database
                    for database, apps in self_install.read_wanted(data_dir(), series())
                    if apps
                ]
                if others:
                    return []
                dropped = site_dir and self_install.remove_pth(
                    site_dir, series(), data_dir()
                )
                removed = self_install.remove_other_sets(
                    data_dir(),
                    series(),
                    self_install.referenced_sets(data_dir(), series()),
                )
            if dropped or removed:
                _logger.warning(
                    "[Apps] this Odoo is hosted: removed the Python packages it installed itself (%s%s). Restart Odoo so it runs on the provider's packages only.",
                    "the .pth file, " if dropped else "",
                    ", ".join(removed) or "no unused package sets",
                )
            return removed
        except Exception:  # noqa: BLE001 - never in the way of the sync
            _logger.exception(
                "[Apps] could not remove the Python packages installed here"
            )
            return []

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
                "On Odoo.sh, add %(repos)s (branch %(series)s) as a git submodule of your project and push. Then install %(app)s from Apps.",
                repos=repos,
                series=series(),
                app=self.shortdesc or self.name,
            )
        )

    def _pan_refuse_when_shared(self):
        """Our addons folder is on the path of every Odoo with this
        data_dir: refuse when another database uses it, or when that cannot
        be told. The databases are named in the log only: they can be
        another customer's."""
        app = ", ".join(module.shortdesc or module.name for module in self)
        try:
            others = other_databases(self.env.cr)
        except CANNOT_TELL as error:
            _logger.warning(
                "[Apps] %s refused: cannot tell which databases use the data_dir %s",
                app,
                data_dir(),
                exc_info=True,
            )
            raise UserError(
                _(
                    "%(app)s was not installed or updated. Cannot check which databases use data_dir %(folder)s: %(error)s",
                    app=app,
                    folder=data_dir(),
                    error=" ".join(str(error).split())[:200],
                )
            ) from error
        if not others:
            return
        _logger.warning(
            "[Apps] %s refused: the data_dir %s is also used by the databases %s",
            app,
            data_dir(),
            ", ".join(others),
        )
        raise UserError(
            _(
                "%(app)s was not installed or updated. Other databases use the same data_dir (%(folder)s). Give this database its own db_name and data_dir, with its filestore and addons, and try again.",
                app=app,
                folder=data_dir(),
            )
        )

    def _pan_refuse_here(self):
        """Where this Odoo cannot install our apps itself."""
        self._pan_refuse_on_odoo_sh()
        self._pan_refuse_when_shared()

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

    def _pan_newer_by_hand(self, version):
        """The catalog's version when this installed app is older and its
        folder is not one we placed, else False."""
        self.ensure_one()
        if (
            self.state not in ("installed", "to upgrade")
            or not isinstance(version, str)
            or not re.fullmatch(r"\d+(\.\d+){2,4}", version)
            or not version.startswith(series() + ".")
            or self_install.installed_commit(addons_dir(), self.name)
        ):
            return False
        have = parse_version(self.latest_version or "0")
        return version if have < parse_version(version) else False

    @api.depends("pan_source", "pan_newer_version")
    def _compute_pan_releases_url(self):
        for module in self:
            source = module.pan_source if isinstance(module.pan_source, dict) else {}
            repo = str(source.get("repo") or "")
            module.pan_releases_url = (
                f"{repo.removesuffix('.git')}/releases"
                if module.pan_newer_version and repo.startswith("https://github.com/")
                else False
            )

    # ---- the queue -----------------------------------------------------

    def _pan_queue(self, operation, wake=True):
        """Queue an install or update of these apps for the cron, show it
        on their cards and wake the cron."""
        params = self.env["ir.config_parameter"].sudo()
        for module in self:
            params.set_param(QUEUE_PARAM % module.name, operation)
            params.set_param(ATTEMPTS_PARAM % module.name, False)
            if operation == "install":
                vals = {"pan_store_state": "installing", "pan_store_error": False}
            else:
                vals = {"pan_updating": True, "pan_update_available": False}
            module.sudo().write(vals)
        if wake:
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
        params = self.env["ir.config_parameter"].sudo()
        params.set_param(QUEUE_PARAM % name, False)
        params.set_param(ATTEMPTS_PARAM % name, False)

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
        scheduled action running (an install may rewrite its row).

        A running scheduled action is waited for, up to `BUSY_WAIT`, rather
        than refused at once (#36): the rows already locked keep their
        actions from starting meanwhile, so a short action that runs every
        minute (Mail Pro's fetch) cannot keep an install waiting for ever."""
        others = self._pan_other_operations(exclude)
        if others:
            _logger.info("[Apps] waiting for module operations: %s", others[:5])
            raise Busy(_("Waiting for another install. Next try in a minute."))
        cr = self.env.cr
        cr.execute("SHOW lock_timeout")
        (before,) = cr.fetchone()
        try:
            with cr.savepoint():
                cr.execute("SET LOCAL lock_timeout = %s", [BUSY_WAIT])
                cr.execute("SELECT id FROM ir_cron FOR UPDATE")
                cr.execute("SET LOCAL lock_timeout = %s", [before])
        except psycopg2.OperationalError as error:
            raise Busy(_("Waiting for another task. Next try in a minute.")) from error

    @api.model
    def _pan_auto_update_due(self, auto_update):
        """Automatic Updates have something to do on this run."""
        return bool(
            auto_update
            and self._pan_self_path()
            and self.sudo().search_count(
                [("pan_store_key", "!=", False), ("pan_update_available", "=", True)],
                limit=1,
            )
        )

    @api.model
    def _pan_has_self_work(self, auto_update=False):
        """Anything for `_pan_self_work`: queued work, an interrupted module
        operation of ours, code another database updated, an automatic
        update, an upgrade the host left undone."""
        return bool(
            self._pan_queued()
            or get_operation(self.env.cr)
            or self._pan_db_behind()
            or self._pan_host_unfinished()
            or self._pan_auto_update_due(auto_update)
        )

    @api.model
    def _pan_self_work_soon(self, auto_update=False):
        """`_pan_self_work` after this cron job when called from one (see
        `run_after_job`), else now; "Run manually" leaves it for the next cron
        run. A cron job with nothing to do asks for nothing: no cursor is
        opened after it."""
        if getattr(BY_HAND, "on", False):
            # "Run manually": the web request's time limit, not a cron
            # worker's. The work waits for the next cron run.
            if self._pan_has_self_work(auto_update):
                _logger.info(
                    "[Apps] run by hand: the work on the apps' code waits for the next cron run"
                )
            return
        if self.env.context.get("cron_id") and not odoo.modules.module.current_test:
            if self._pan_has_self_work(auto_update):
                dbname = self.env.cr.dbname
                AFTER_JOB[dbname] = AFTER_JOB.get(dbname, False) or auto_update
            return
        self._pan_self_work(auto_update=auto_update)

    @api.model
    def _pan_run_queued(self, name, operation):
        """Run one queued install or update. Its queue entry stays until it
        is done or its failure is on the card: a process stopped half way
        (Odoo's time limit) leaves it for the next run, `MAX_ATTEMPTS`
        times. Never raises."""
        Module = self.sudo()
        record = Module.search([("name", "=", name), ("pan_store_key", "!=", False)])
        if not record:
            self._pan_dequeue(name)
            return
        path = self._pan_path()
        try:
            self._pan_refuse_when_busy(exclude=[name])
        except Busy as error:
            record.write({"pan_store_error": str(error)[:500]})
            return
        params = self.env["ir.config_parameter"].sudo()
        try:
            attempts = int(params.get_param(ATTEMPTS_PARAM % name) or 0)
        except ValueError:
            attempts = 0
        if attempts >= MAX_ATTEMPTS:
            self._pan_dequeue(name)
            self._pan_fail(record.id, self._pan_gave_up(record, operation, attempts))
            self._pan_commit()
            return
        # Counted before the work, so a process stopped in it counts.
        params.set_param(ATTEMPTS_PARAM % name, str(attempts + 1))
        self._pan_commit()
        result = None
        try:
            if path == "blocked":
                raise UserError(_(CONNECT_MESSAGE))
            if path == "hosted":
                if operation == "update":
                    waiting = record._pan_update_hosted()
                elif record.state == "uninstalled":
                    waiting = record._pan_install_hosted()
                else:
                    waiting = None  # the install before it brought it along
                if waiting:
                    result = PENDING
            elif operation == "install":
                result = record._pan_self_install()
            else:
                result = record._pan_self_update()
        except Exception as error:  # noqa: BLE001 - shown on the card
            _logger.warning("[Apps] %s of %s failed: %s", operation, name, error)
            self._pan_undo_transaction()
            self._pan_fail(record.id, error)
        params = self.env["ir.config_parameter"].sudo()
        if result == PENDING:
            # Waiting (pip, a restart) is not an attempt.
            params.set_param(
                ATTEMPTS_PARAM % name, str(attempts) if attempts else False
            )
        else:
            self._pan_dequeue(name)
            if path == "self":
                self._pan_python_record()
        self._pan_commit()

    @api.model
    def _pan_gave_up(self, record, operation, attempts):
        what = _("Installing") if operation == "install" else _("Updating")
        return _(
            "%(what)s %(app)s was stopped %(times)s times before it finished. Raise limit_time_real_cron (or limit_time_real), restart Odoo and try again.",
            what=what,
            app=record.shortdesc or record.name,
            times=attempts,
        )

    # ---- code another database changed ----------------------------------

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
                params.set_param(DB_COMMIT_PARAM % name, commit)
                params.set_param(FAILED_SHARED_PARAM % name, False)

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
            mine = params.get_param(DB_COMMIT_PARAM % name)
            if not mine:
                params.set_param(DB_COMMIT_PARAM % name, placed[name])
            elif mine != placed[name]:
                if params.get_param(FAILED_SHARED_PARAM % name) != placed[name]:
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
                params.set_param(FAILED_SHARED_PARAM % name, commit)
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

    # ---- code the host changed -------------------------------------------

    @api.model
    def _pan_host_modules(self):
        """Our installed modules whose code the host placed: the store's
        apps, this module, and our modules in the same folder as one of
        them (an app of several modules). {name: (database version, code
        version, folder)}."""
        placed = self_install.placed_commits(addons_dir())
        found, folders = {}, set()
        for module in self.sudo().search(
            [("state", "=", "installed"), ("name", "=like", "pan\\_%")]
        ):
            path = get_module_path(module.name, display_warning=False)
            manifest = path and get_manifest(module.name)
            if not manifest or module.name in placed or not module.latest_version:
                continue
            path = os.path.realpath(path)
            folder = os.path.dirname(path)
            if module.pan_store_key or module.name == "pan_apps":
                folders.add(folder)
            with contextlib.suppress(ValueError):
                code = adapt_version(manifest.get("version") or "1.0")
                found[module.name] = (module.latest_version, code, folder, path)
        return {name: row for name, row in found.items() if row[2] in folders}

    @api.model
    def _pan_host_unfinished(self):
        """{module: version on disk} of our modules in one folder the host
        brought new code for without upgrading this database, `HOST_WAIT`
        after that was first seen and the server restarted on it. A version
        that failed here waits for the next one."""
        if on_odoo_sh() or self._pan_path() == "hosted":
            return {}
        _get_manifest_cached.cache_clear()
        params = self.env["ir.config_parameter"].sudo()
        now, started = int(time.time()), server_started()
        ready = {}
        for name, (database, code, folder, path) in self._pan_host_modules().items():
            since = params.get_param(HOST_SINCE_PARAM % name)
            tried = params.get_param(HOST_TRIED_PARAM % name)
            if parse_version(code) <= parse_version(database):
                if since:
                    params.set_param(HOST_SINCE_PARAM % name, False)
                if tried:
                    params.set_param(HOST_TRIED_PARAM % name, False)
                    self._pan_host_caught_up(name)
                continue
            if tried == code or tried == f"{code} {MAX_ATTEMPTS}":
                continue
            version, _sep, seen = (since or "").partition(" ")
            if version != code or not seen.isdigit():
                params.set_param(HOST_SINCE_PARAM % name, f"{code} {now}")
            elif (
                now - int(seen) >= HOST_WAIT
                and os.path.getmtime(os.path.join(path, "__manifest__.py")) < started
            ):
                ready.setdefault(folder, {})[name] = code
        return ready[min(ready)] if ready else {}

    @api.model
    def _pan_host_caught_up(self, name):
        """The database is level with the code again: the failure on the card
        is over."""
        self.sudo().search(
            [("name", "=", name), ("pan_store_state", "=", "failed")]
        ).write({"pan_store_state": "installed", "pan_store_error": False})

    @api.model
    def _pan_finish_host_upgrade(self, unfinished):
        """Upgrade these modules to the code the host put on disk. The
        attempt is written down first: an upgrade a stopped process left is
        tried `MAX_ATTEMPTS` times, one that failed once."""
        modules = self.sudo().search([("name", "in", list(unfinished))])
        names = modules.mapped("name")
        params = self.env["ir.config_parameter"].sudo()
        try:
            self._pan_refuse_when_busy(exclude=names)
        except Busy as error:
            _logger.info("[Apps] finishing the host's update later: %s", error)
            return
        before = {}
        for name, version in unfinished.items():
            before[name] = params.get_param(HOST_TRIED_PARAM % name)
            done, _sep, attempt = (before[name] or "").partition(" ")
            attempt = int(attempt) + 1 if done == version else 1
            params.set_param(HOST_TRIED_PARAM % name, f"{version} {attempt}")
        self._pan_commit()
        _logger.info(
            "[Apps] the host left the database behind the code of %s: upgrading",
            ", ".join(names),
        )
        try:
            modules._pan_odoo_upgrade()
        except Busy as error:
            _logger.info("[Apps] finishing the host's update later: %s", error)
            self._pan_undo_transaction()
            for name in unfinished:
                params.set_param(HOST_TRIED_PARAM % name, before[name])
        except Exception as error:  # noqa: BLE001 - shown on the card
            _logger.exception(
                "[Apps] upgrading %s to the code on disk failed", ", ".join(names)
            )
            self._pan_undo_transaction()
            for name, version in unfinished.items():
                params.set_param(HOST_TRIED_PARAM % name, version)
            for app in modules.filtered("pan_store_key"):
                self._pan_fail(app.id, error)
        self._pan_commit()

    # ---- the cron's work -------------------------------------------------

    @api.model
    def _pan_self_work(self, auto_update=False):
        """Everything that puts code on disk or runs a module operation for
        our apps, holding the lock of the shared addons folder: catch up
        with code another database updated, the queued installs and updates,
        and (`auto_update`) Automatic Updates. Without the lock, nothing:
        the next run does it."""
        auto = auto_update and self._pan_self_path()
        if not (self._pan_has_self_work(auto_update) or auto):
            return
        stage = self_install.staging_dir(data_dir(), series())
        with self_install.locked(stage) as held:
            if not held:
                _logger.info(
                    "[Apps] another process works on the apps' code; next run."
                )
                return
            self_install.recover(addons_dir(), stage)
            if reset_interrupted(self.env.cr):
                self.env.invalidate_all()
            self._pan_commit()
            reload_code_caches(addons_dir())
            behind = self._pan_db_behind()
            if behind:
                self._pan_catch_up(behind)
            unfinished = self._pan_host_unfinished()
            if unfinished:
                self._pan_finish_host_upgrade(unfinished)
            for name, operation in self._pan_queued().items():
                self._pan_run_queued(name, operation)
            if auto:
                self._pan_auto_update()

    # ---- install and update --------------------------------------------

    def _pan_known_for_install(self, name):
        return module_known(name)

    def _pan_known_for_update(self, name):
        """On an update our own folders are taken again; anything else Odoo
        has stays as it is."""
        if self_install.installed_commit(addons_dir(), name):
            return False
        return module_known(name)

    def _pan_python_ready(self, operation):
        """The app's Python packages, in steps over cron runs: pip in a
        process of its own, then a `.pth` that makes the folder active from
        Python's start, then a restart of Odoo. The folder holds one set for
        the whole server: the union of what every app with packages
        installed or queued here needs (`_pan_python_union`). Returns None
        once that set is active in this process (the app can be installed),
        or why it waits (on the card). Raises what the person must fix."""
        self.ensure_one()
        app = self.shortdesc or self.name
        lines, lock = self_install.python_for(self.pan_source, series())
        if not lines:
            return None
        if not lock:
            raise self_install.SelfInstallError(
                _(
                    "%s was not installed: its Python packages are not fully pinned with hashes. Mail support@pantalytics.com.",
                    app,
                )
            )
        union = self._pan_python_union(self_install.parse_lock(lines))
        key = self_install.lock_key(union)
        folder = self_install.packages_dir(data_dir(), series(), key)
        site_dir, why = self_install.user_site()
        if self_install.packages_active(folder):
            keep = self_install.referenced_sets(data_dir(), series(), site_dir)
            removed = self_install.remove_other_sets(data_dir(), series(), keep | {key})
            if removed:
                _logger.info("[Apps] removed unused Python package sets %s", removed)
            return None
        if not self_install.packages_installed(folder):
            if not self_install.pip_available():
                raise self_install.SelfInstallError(
                    _(
                        "This app needs Python packages (%(packages)s). Install pip for %(python)s and try again.",
                        packages=", ".join(f"{n}=={v}" for n, v, _r in union)[:200],
                        python=self_install.sys.executable,
                    )
                )
            stage = self_install.staging_dir(data_dir(), series())
            job = self_install.pip_job(stage, key)
            status, detail = self_install.pip_status(job)
            if status == "failed":
                shutil.rmtree(job, ignore_errors=True)
                raise self_install.SelfInstallError(
                    _("Python packages were not installed: %s", detail)
                )
            if status in ("none", "running"):
                if status == "none":
                    self_install.start_pip(union, job)
                    _logger.info("[Apps] pip installs the Python packages of %s", app)
                return _(
                    "Installing the Python packages of %s. This takes a few minutes.",
                    app,
                )
            self_install.finish_pip(job, folder, union)
            _logger.info("[Apps] the Python packages of %s are in %s", app, folder)
        if site_dir and not self_install.pth_applies(data_dir()):
            why = _(
                "Odoo was not started as odoo, odoo-bin or python -m odoo with data_dir %s",
                data_dir(),
            )
            site_dir = None
        if not site_dir:
            raise self_install.SelfInstallError(
                _(
                    "The Python packages of %(app)s are not loaded: %(why)s. Set PYTHONPATH=%(folder)s, restart Odoo and press %(button)s again.",
                    app=app,
                    why=why,
                    folder=folder,
                    button=_("Activate") if operation == "install" else _("Update"),
                )
            )
        self_install.write_pth(site_dir, series(), data_dir(), folder)
        if operation == "install":
            return _(
                "Restart Odoo to finish installing %s.",
                app,
            )
        return _(
            "Restart Odoo to finish updating %s.",
            app,
        )

    def _pan_python_wanted(self, exclude=None):
        """{app: (lock lines, installed)} of this database's apps with
        Python packages, installed or queued, but `exclude`. An installed
        app keeps the lines it was installed with (written down by
        `_pan_python_union`); a queued one has the catalog's."""
        dbname = self.env.cr.dbname
        before = dict(self_install.read_wanted(data_dir(), series())).get(dbname, {})
        queued = self._pan_queued()
        result = {}
        for record in self.sudo().search([("pan_store_key", "!=", False)]):
            if record.name == exclude:
                continue
            installed = record.state in ("installed", "to upgrade")
            if not installed and record.name not in queued:
                continue
            lines = None
            if installed and record.name not in queued:
                lines = before.get(record.name)
            if lines is None:
                lines, lock = self_install.python_for(record.pan_source, series())
                if not lock:
                    continue
            try:
                if not self_install.parse_lock(lines):
                    continue
            except self_install.SelfInstallError:
                continue
            result[record.name] = (
                lines,
                installed and record.name not in queued,
            )
        return result

    def _pan_python_union(self, parsed):
        """One set of packages for this server: this app's lock, then those
        of the apps installed here, then those the other databases of this
        server wrote down (the newest first; this app's own entry there is
        replaced, its code is shared), then the queued ones here. A package
        an installed app pins at another version refuses this app. Writes
        down what this database's apps need."""
        self.ensure_one()
        dbname = self.env.cr.dbname
        mine = self._pan_python_wanted(exclude=self.name)
        others, seen = [], {self.name}
        for name, (lines, firm) in mine.items():
            if firm:
                others.append((name, self_install.parse_lock(lines), True))
                seen.add(name)
        for database, apps in self_install.read_wanted(data_dir(), series()):
            if database == dbname:
                continue
            for name, lines in sorted(apps.items()):
                if name in seen:
                    continue
                try:
                    others.append((name, self_install.parse_lock(lines), True))
                except self_install.SelfInstallError:
                    continue
                seen.add(name)
        for name, (lines, firm) in mine.items():
            if not firm and name not in seen:
                others.append((name, self_install.parse_lock(lines), False))
        union = self_install.union_lock(self.shortdesc or self.name, parsed, others)
        wanted = {name: lines for name, (lines, _firm) in mine.items()}
        wanted[self.name] = [line for _n, _v, line in parsed]
        self_install.write_wanted(data_dir(), series(), dbname, wanted)
        return union

    @api.model
    def _pan_python_record(self):
        """Write down again what this database's apps with Python packages
        need, after an install or update ended. Never raises."""
        try:
            wanted = {
                name: lines
                for name, (lines, _firm) in self._pan_python_wanted().items()
            }
            self_install.write_wanted(data_dir(), series(), self.env.cr.dbname, wanted)
        except Exception:  # noqa: BLE001 - written again at the next install
            _logger.warning(
                "[Apps] could not write down the apps' Python packages", exc_info=True
            )

    def _pan_waiting(self, operation, message):
        """The card says why the install or update waits."""
        vals = {"pan_store_error": message[:500]}
        if operation == "install":
            vals["pan_store_state"] = "installing"
        else:
            vals.update({"pan_updating": True, "pan_update_available": False})
        self.sudo().write(vals)
        return PENDING

    def _pan_place(self, known):
        """Download the app's code and swap its folders in (with the lock
        held). Returns (swap, {module: manifest})."""
        self.ensure_one()
        source = self.pan_source
        stage = self_install.staging_dir(data_dir(), series())
        work = self_install.workdir(stage)
        try:
            modules = self_install.fetch(source, series(), self.name, work, known)
            place, kept = self_install.to_place(modules, addons_dir(), self.name)
            for name in kept:
                modules.pop(name)
            swap = self_install.Swap(addons_dir(), stage)
            try:
                swap.place(place, app=self.name, series=series())
            except OSError as error:
                swap.rollback()
                raise self_install.SelfInstallError(
                    _("The app's files were not copied: %s", error)
                ) from error
        finally:
            shutil.rmtree(work, ignore_errors=True)
        reload_code_caches(addons_dir())
        manifests = {name: entry[1] for name, entry in modules.items()}
        return swap, manifests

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
            cr.execute("LOCK ir_module_module IN EXCLUSIVE MODE")
            cr.execute("SELECT FROM ir_cron FOR UPDATE")
        except psycopg2.OperationalError as error:
            cr.rollback()
            raise Busy(_("Another task is running. Try again in a minute.")) from error
        cr.execute("SELECT name, state FROM ir_module_module")
        before = dict(cr.fetchall())
        function(self)
        self.env.flush_all()
        # What this operation marks, written down with the marks: a process
        # stopped in the registry build leaves them, and the next run puts
        # them back (`reset_interrupted`).
        cr.execute(
            "SELECT name FROM ir_module_module WHERE state IN %s",
            [INTERRUPTED_STATES],
        )
        marked = {
            name: before.get(name) or "uninstalled"
            for (name,) in cr.fetchall()
            if before.get(name) not in MODULE_OPERATIONS
        }
        set_operation(cr, marked)
        cr.commit()
        try:
            odoo.modules.registry.Registry.new(cr.dbname, update_module=True)
        finally:
            # Done or failed (Odoo put the states back): nothing to undo.
            set_operation(cr, None)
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
        message = " ".join(lines[:3])[:500] or _("Install failed.")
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
    def _pan_after_failure(self, swap, manifests, states, placed):
        """Put the old code back after a failed module operation, except
        what Odoo finished, and forget the Python of what was placed."""
        self._pan_undo_transaction()
        finished = self._pan_finished(manifests, states)
        swap.rollback(keep=finished)
        reload_code_caches(addons_dir())
        purge_python(placed)
        self._pan_record_db_commits(finished)

    def _pan_self_install(self):
        """Install this app from its code on GitHub, in the cron with the
        lock held. Never raises for the install itself: a failure is on the
        card. Returns PENDING while it waits for its Python packages."""
        self.ensure_one()
        self._pan_refuse_on_copy()
        self._pan_refuse_here()
        module_id, name, key = self.id, self.name, self.pan_store_key
        before = set(self.sudo().search([]).mapped("name"))
        try:
            waiting = self._pan_python_ready("install")
            if waiting:
                return self._pan_waiting("install", waiting)
            swap, manifests = self._pan_place(self._pan_known_for_install)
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
            self._pan_after_failure(swap, manifests, states, placed)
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
        failure is on the card, and the old code is back. Returns PENDING
        while it waits for its Python packages."""
        self.ensure_one()
        self._pan_refuse_on_copy()
        self._pan_refuse_here()
        module_id, name, key = self.id, self.name, self.pan_store_key
        params = self.env["ir.config_parameter"].sudo()
        failed_param = FAILED_UPDATE_PARAM % name
        target = self._pan_series_commit(self.pan_source)
        try:
            waiting = self._pan_python_ready("update")
            if waiting:
                return self._pan_waiting("update", waiting)
            swap, manifests = self._pan_place(self._pan_known_for_update)
        except Exception as error:  # noqa: BLE001 - shown on the card
            _logger.warning("[Apps] downloading %s failed: %s", name, error)
            params.set_param(failed_param, target or "")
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
            self._pan_after_failure(swap, manifests, states, placed)
            purge_python(names)
            params = self.env["ir.config_parameter"].sudo()
            params.set_param(failed_param, target or "")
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
        params.set_param(failed_param, False)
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
        """Automatic updates: bring up to date every app we installed here
        that has a newer commit, in the cron with the lock held. Once per
        commit: one that failed waits for the next commit, or for Update.
        Never raises."""
        if on_odoo_sh():
            return
        if not self._pan_self_path() or self.env["pan.apps.link"].is_copy():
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
                if module._pan_self_update() == PENDING:
                    # It waits for pip or a restart: the queue follows it up.
                    params.set_param(QUEUE_PARAM % module.name, "update")
            except Exception as error:  # noqa: BLE001 - shown on the card
                _logger.warning("[Apps] updating %s failed: %s", module.name, error)
                self._pan_undo_transaction()
                self._pan_fail(module.id, error)
            self._pan_commit()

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
