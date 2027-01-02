# SPDX-License-Identifier: LGPL-3.0-or-later
"""Pantalytics apps in Odoo's own Apps.

The platform says which apps there are and what each is on this Odoo
(`/api/v1/apps/state`). Every app becomes a module record: the one Odoo
already has when its code is here, or a record of our own while it is not
(state `uninstalled`, the platform's name, summary and icon). Activate on
such a record asks the platform, which has the server attach the app's
repository and install the module. Odoo then knows the module the way it
knows any other, and its record is the one the install wrote.

`pan_store_state` is what the platform says: installing while the server is
at work, failed with `pan_store_error` when the install did not land (the
server leaves nothing half installed). An installed app updates by
itself; until then, or when that failed, it shows Update.

The store is read again every minute while something installs, else once an
hour (`_cron_sync`), and right after any button here.

An Odoo not connected yet still shows our apps, like a shop window: the
platform's public catalog (`/api/v1/apps/catalog`, no key) is read once an
hour instead. Install on one of them starts the connection; once the person
approves it, the install they asked for runs by itself (`_pan_after_connect`).

**Self-hosted.** The platform installs through a provider of ours only
when it says this Odoo is hosted (the state answer's `hosted`, kept in
`pan_apps.hosted`). An Odoo that installs our apps itself (see
`ir_module_module_self` for which one does) takes the commit the catalog
names (`source`): a free app at once, a paid one (`paid`) after
connecting. Activate and Update there only queue the work for the cron;
the card says Installing meanwhile. Odoo itself says what is installed,
and Update is shown when the commit installed here is not the catalog's.
"""

import logging
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.modules.db import create_categories
from odoo.modules.module import Manifest

from . import platform
from .ir_module_module_self import CONNECT_MESSAGE
from .link import (
    NO_PERSON,
    NOT_NOW,
    REFUSALS,
    UNREADABLE,
    StoreRefused,
    remember_notice,
)
from .link_sign_in import INSTALL_AFTER_CONNECT_PARAM

_logger = logging.getLogger(__name__)

STORE_STATES = [
    ("available", "Available"),
    ("installing", "Installing"),
    ("installed", "Installed"),
    ("failed", "Install failed"),
    ("broken", "Files missing"),
]
RESYNC_AFTER = timedelta(hours=1)
# When the public catalog was last read.
CATALOG_READ_PARAM = "pan_apps.catalog_read"
#: When a store read last failed: a refusal (a copy's 403 `staging`, a
#: host that is down) is tried again an hour later, not every minute.
SYNC_TRIED_PARAM = "pan_apps.sync_tried"
#: The sentence `last_error` still holds from before 19.0.1.24.0.
NOT_HOSTED_BEFORE = (
    "Pantalytics does not host this Odoo, so it cannot install apps here."
)
COPY_MESSAGE = "This is a staging database. Install apps on production."


def _is_url(icon):
    return (icon or "").startswith(("https://", "http://"))


#: Apps' header button Add from GitHub (views/ir_module_module_views.xml).
ADD_FROM_GITHUB = "//header/button[contains(@class, 'o_pan_apps_add_github')]"


def code_here(name):
    return bool(Manifest.for_addon(name, display_warning=False))


class IrModuleModule(models.Model):
    _inherit = "ir.module.module"

    pan_store_key = fields.Char("Pantalytics app", readonly=True, copy=False)
    pan_store_state = fields.Selection(STORE_STATES, readonly=True, copy=False)
    pan_store_error = fields.Char(readonly=True, copy=False)
    pan_update_available = fields.Boolean(readonly=True, copy=False)
    pan_updating = fields.Boolean(readonly=True, copy=False)
    # prefetch=False on every column added from here on, in this file and in
    # ir_module_module_listing.py: a database that missed its -u lacks it, and
    # every read of a module (Mail Pro reads installed_version, and so does
    # finishing that upgrade) would fail. test_behind.py holds the list.
    #: A newer version of an app placed by hand on an Odoo that installs our
    #: apps itself: its folder is not ours to replace, so the card links to
    #: the releases instead of offering Update.
    pan_newer_version = fields.Char(readonly=True, copy=False, prefetch=False)
    pan_releases_url = fields.Char(compute="_compute_pan_releases_url")
    # Where the app's code is, per series (the catalog's `source`), and
    # whether it needs a plan.
    pan_source = fields.Json(readonly=True, copy=False, prefetch=False)
    pan_paid = fields.Boolean(readonly=True, copy=False, prefetch=False)
    # Apps' side panel lists these under APPS; ours come first.
    module_type = fields.Selection(
        selection_add=[("pantalytics", "Pantalytics Apps"), ("official",)],
        ondelete={"pantalytics": "set default"},
    )

    # ---- Apps' Add from GitHub ------------------------------------------

    # The kanban's header button (views/ir_module_module_views.xml) is taken
    # out of the arch on an Odoo the platform does not let add a repository
    # (`repo_add`, link_github.py). Done here rather than with `invisible`:
    # a header button's `invisible` sees only the action's context, which
    # the web client caches, and a JS patch would hang on Odoo internals
    # that differ between 18, 19 and 20. Whether adding is on is part of
    # the view cache's key, so a change of state needs no invalidation:
    # the next get_views is built for it. The web client may show the arch
    # it cached once more; Add then refuses (repo_add.py).
    @api.model
    def _pan_repo_add_on(self):
        return self.env["pan.apps.link"].sudo().repo_add_state() == "on"

    @api.model
    def _get_view_cache_key(self, view_id=None, view_type="form", **options):
        key = super()._get_view_cache_key(view_id, view_type, **options)
        if view_type == "kanban":
            key += (("pan_apps_repo_add", self._pan_repo_add_on()),)
        return key

    @api.model
    def _get_view(self, view_id=None, view_type="form", **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        if view_type == "kanban" and not self._pan_repo_add_on():
            for button in arch.xpath(ADD_FROM_GITHUB):
                header = button.getparent()
                header.remove(button)
                if not len(header):
                    header.getparent().remove(header)
        return arch, view

    # ---- the store -----------------------------------------------------

    @api.model
    def _pan_link(self):
        link = self.env["pan.apps.link"].current()
        if not link.is_connected():
            raise UserError(_(CONNECT_MESSAGE))
        return link

    @api.model
    def _pan_connected(self):
        """The link when this Odoo is connected, else None."""
        link = self.env["pan.apps.link"].current()
        return link if link.is_connected() else None

    @api.model
    def _pan_sync(self):
        """Read the store and bring the module records in line with it."""
        link = self._pan_link()
        answer = link.store_call(platform.STATE_PATH, {}, quiet=("not_hosted",))
        if answer is not None and not isinstance(answer.get("apps"), list):
            # A 200 that is no state answer: change nothing.
            raise UserError(_(UNREADABLE))
        if answer is None:
            # An Odoo we do not host is connected all the same: its apps
            # come from the public catalog and its host installs them.
            self._pan_read_catalog()
            link._pan_keep_github(None)
            # Nor does the platform add a repository to it.
            link._pan_keep_repo_add({"repo_add": "not_hosted"})
            vals = {"last_sync": fields.Datetime.now()}
            if link.last_error in (REFUSALS["not_hosted"], NOT_HOSTED_BEFORE):
                vals["last_error"] = False
            link.sudo().write(vals)
            return
        if answer.get("auto_update") is False:
            self._pan_turn_updates_on(link)
        # The workspace's GitHub, and the acting administrator's own
        # account when the call named them (Preferences, tab Pantalytics).
        link._pan_keep_github(answer)
        link._pan_keep_repo_add(answer)
        link._pan_keep_person(answer)
        # Whether a provider of ours puts the code here. A platform that
        # does not say keeps the path it had.
        self._pan_set_hosted(
            answer.get("hosted"),
            [
                app.get("module")
                for app in answer.get("apps") or []
                if isinstance(app, dict)
            ],
        )
        if self._pan_path() == "hosted":
            self._pan_drop_shadowed_copies()
        self._pan_apply_store(answer)
        link.sudo().write({"last_sync": fields.Datetime.now()})

    @api.model
    def _pan_turn_updates_on(self, link):
        """Our apps always update by themselves. A server where that was
        switched off, when Settings still had a switch, is told so once; one
        that did not take it is told again at the next sync."""
        if link.is_copy():
            return
        try:
            link.store_call(platform.AUTO_UPDATE_PATH, {"enabled": True}, method="PUT")
        except UserError as error:
            _logger.warning("[Apps] could not turn updates on: %s", error)

    @api.model
    def _pan_read_catalog(self, timeout=platform.TIMEOUT):
        """Our apps for an Odoo that is not connected: the platform's public
        catalog. Every app is available there; one whose module is installed
        here says so."""
        try:
            code, answer = platform.call(
                platform.CATALOG_PATH, None, method="GET", timeout=timeout
            )
        except platform.PlatformError as error:
            raise UserError(str(error)) from error
        if code != 200:
            _logger.warning("[Apps] the catalog answered HTTP %s", code)
            raise UserError(_(NOT_NOW))
        if not isinstance(answer.get("apps"), list):
            raise UserError(_(UNREADABLE))
        self._pan_apply_store(answer, catalog=True)

    @api.model
    def _pan_apply_store(self, answer, catalog=False):
        """Bring the module records in line with the store's answer."""
        seen = set()
        Module = self.sudo()
        # On an Odoo that installs our apps itself the platform knows
        # nothing of what is here: only Odoo does.
        local = catalog or self._pan_self_path()
        queued = self._pan_queued()
        for app in answer.get("apps") or []:
            name, key = app.get("module"), app.get("key")
            if not name or not key:
                continue
            source = app.get("source")
            source = source if isinstance(source, dict) else False
            if local and source and not self._pan_series_commit(source):
                continue  # not offered on this series
            seen.add(key)
            record = Module.search([("name", "=", name)], limit=1)
            state = app.get("state") or "available"
            error = (app.get("error") or "")[:500] or False
            update = bool(app.get("update_available"))
            updating = bool(app.get("updating"))
            if local:
                installed = record.state in ("installed", "to upgrade")
                state = "installed" if installed else "available"
                error, updating = False, False
                update = bool(record) and record._pan_self_update_available(source)
                if record.pan_store_state == "failed" and record.pan_store_error:
                    # Our own install or update failed: the card says so
                    # until the next one goes through.
                    state, error = "failed", record.pan_store_error
            # Work queued for the cron shows until the cron did it, with the
            # reason it waits, if any.
            if queued.get(name) == "install":
                state, error = "installing", record.pan_store_error or False
            elif queued.get(name) == "update":
                updating, update = True, False
                error = record.pan_store_error or False
            vals = {
                "module_type": "pantalytics",
                "pan_store_key": key,
                "pan_store_state": state,
                "pan_store_error": error,
                "pan_update_available": update,
                "pan_updating": updating,
                "pan_source": source,
                "pan_newer_version": bool(local and record)
                and record._pan_newer_by_hand(app.get("version")),
                "pan_paid": bool(app.get("paid")),
                **self._pan_listing_vals(app.get("listing")),
                **self._pan_plan_vals(app),
            }
            if not record:
                record = Module.create(
                    {"name": name, "state": "uninstalled", **self._pan_shown(app)}
                )
            elif record.state == "uninstalled" and not code_here(name):
                vals.update(self._pan_shown(app))
            record._pan_write_changed(vals)
        stale = Module.search(
            [("pan_store_key", "!=", False), ("pan_store_key", "not in", list(seen))]
        )
        for record in stale:
            if record.state == "uninstalled" and not code_here(record.name):
                record.unlink()
            else:
                record.write(
                    {
                        "pan_store_key": False,
                        "pan_store_state": False,
                        "module_type": "official",
                    }
                )
        self._pan_apply_listings(answer.get("listings"))

    pan_icon_url = fields.Boolean(compute="_compute_pan_icon_url")

    @api.depends("icon")
    def _compute_pan_icon_url(self):
        for module in self:
            module.pan_icon_url = _is_url(module.icon)

    @api.depends("icon")
    def _get_icon_image(self):
        """Our apps' icons are the platform's URLs, which Odoo's own compute
        reads as a file on disk and fails on. Apps and the app's page show
        them by URL (`icon`, see `pan_icon_url`)."""
        web = self.filtered(
            lambda m: (m.icon or "").startswith(("https://", "http://"))
        )
        web.icon_image = False
        web.icon_flag = False
        return super(IrModuleModule, self - web)._get_icon_image()

    @api.model
    def _pan_shown(self, app):
        """How a module that is not here yet shows in Apps."""
        return {
            "shortdesc": app.get("name") or app["module"],
            "summary": app.get("summary") or "",
            "icon": app.get("icon") or False,
            "author": "Pantalytics",
            "website": "https://pantalytics.com",
            "application": True,
            "license": "Other proprietary",
            **self._pan_category(app.get("category")),
        }

    @api.model
    def _pan_category(self, path):
        """Where Apps files an app that is not here yet: the category Odoo
        itself makes of the manifest's path ("Services/Field Service") once
        the code is here. A platform that sends none leaves it where it is."""
        parts = path.split("/") if isinstance(path, str) else []
        parts = [part.strip()[:64] for part in parts[:3]]
        if not parts or not all(parts):
            return {}
        return {"category_id": create_categories(self.env.cr, parts)}

    @api.model
    def _pan_sync_guarded(self):
        """_pan_sync for a cron or a side step: a failure is recorded on the
        link, never raised. A server at work on this Odoo ("busy") is no
        failure: it is asked again at the next run."""
        link = self.env["pan.apps.link"].current()
        if not link.is_connected():
            return False
        try:
            with self.env.cr.savepoint():
                self._pan_sync()
        except Exception as error:  # noqa: BLE001 - recorded, never raised
            status = getattr(error, "status", "")
            if status in ("busy", "too_soon"):
                # Ours to ask again, at the next run. Busy says the server
                # is Pantalytics' own; too_soon says nothing of it.
                return status == "busy"
            _logger.warning("[Apps] store sync failed: %s", error)
            link._keep_refusal(error)
            link.sudo().write({"last_error": str(error)[:250]})
            self.env["ir.config_parameter"].sudo().set_param(
                SYNC_TRIED_PARAM, fields.Datetime.to_string(fields.Datetime.now())
            )
            return False
        return True

    @api.model
    def _pan_catalog_guarded(self, timeout=platform.TIMEOUT):
        """_pan_read_catalog for the cron: a failure is logged, and the next
        try is an hour later, like a success."""
        params = self.env["ir.config_parameter"].sudo()
        try:
            with self.env.cr.savepoint():
                self._pan_read_catalog(timeout=timeout)
        except Exception as error:  # noqa: BLE001 - logged, never raised
            _logger.warning("[Apps] reading the catalog failed: %s", error)
        params.set_param(
            CATALOG_READ_PARAM, fields.Datetime.to_string(fields.Datetime.now())
        )

    @api.model
    def _cron_sync(self):
        """Read the store (every minute while something installs, else once
        an hour), then do this Odoo's own work on our apps' code (see
        `_pan_self_work`): what is queued and catching up with another
        database at once, Automatic Updates after each hourly read. A
        cron's calls are made for nobody: no person header (NO_PERSON)."""
        return self.with_context(**{NO_PERSON: True})._pan_cron_sync()

    @api.model
    def _pan_cron_sync(self):
        link = self._pan_connected()
        busy = self.sudo().search_count(
            ["|", ("pan_store_state", "=", "installing"), ("pan_updating", "=", True)]
        )
        if not link:
            read = self.env["ir.config_parameter"].sudo().get_param(CATALOG_READ_PARAM)
            last = fields.Datetime.to_datetime(read) if read else None
            due = not last or last < fields.Datetime.now() - RESYNC_AFTER
            if busy or due:
                self._pan_catalog_guarded()
        else:
            tried = self.env["ir.config_parameter"].sudo().get_param(SYNC_TRIED_PARAM)
            last = max(
                filter(None, (link.last_sync, fields.Datetime.to_datetime(tried))),
                default=None,
            )
            due = not last or last < fields.Datetime.now() - RESYNC_AFTER
            if busy or due:
                self._pan_sync_guarded()
        self._pan_self_work_soon(auto_update=bool(busy or due))

    # ---- buttons -------------------------------------------------------

    def _pan_from_store(self):
        """The records of this set that only the platform can install: ours,
        and their code not here, or a module they need (OCA's, mostly) not:
        two apps of ours can share a repository, so the second one's code
        comes with the first one's, without what the second one needs."""
        return self.filtered(
            lambda m: (
                m.pan_store_key and (not code_here(m.name) or m._pan_needs_missing())
            )
        )

    def _pan_needs_missing(self):
        """Whether the platform hosts this Odoo and a module this app needs,
        at any depth, has no code here. Read from the manifests: Odoo's own
        records learn of new code only when the apps list is updated."""
        self.ensure_one()
        if self.state != "uninstalled" or self._pan_path() != "hosted":
            return False
        seen, todo = set(), [self.name]
        while todo:
            name = todo.pop()
            if name in seen:
                continue
            seen.add(name)
            manifest = Manifest.for_addon(name, display_warning=False)
            if not manifest:
                return True
            todo.extend(manifest["depends"])
        return False

    def _pan_check_admin(self):
        """Only an administrator adds or updates code on this server, as
        Odoo's own Install refuses anyone else (`assert_log_admin_access`).
        Asked before any path is chosen, so no work is queued first."""
        if not self.env.su and not self.env.user.has_group("base.group_system"):
            raise AccessError(_("Only administrators can install or update apps."))

    def _pan_refuse_on_copy(self):
        if self.env["pan.apps.link"].is_copy():
            raise UserError(_(COPY_MESSAGE))

    def _pan_installing(self):
        names = ", ".join(self.mapped("shortdesc"))
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Installing %s", names),
                "message": _("Odoo restarts once. This takes a few minutes."),
                "type": "info",
                "sticky": False,
                # Only the cards again: the search the person typed stays,
                # and so does the card they pressed.
                "next": {"type": "ir.actions.client", "tag": "soft_reload"},
            },
        }

    def _pan_may_install(self):
        """Raise where these apps cannot be installed; else the path."""
        self._pan_check_admin()
        self._pan_refuse_on_copy()
        path = self._pan_path()
        if path == "blocked":
            keys = ",".join(self.mapped("pan_store_key"))
            raise self.env["pan.apps.link"]._sign_in_first(keys)
        if path == "self":
            self._pan_refuse_here()
        return path

    def _pan_install(self):
        path = self._pan_may_install()
        keys = ",".join(self.mapped("pan_store_key"))
        if path == "self":
            if self._pan_connected() or not any(self.mapped("pan_paid")):
                # The cron installs them, one after the other.
                self._pan_queue("install")
                return self._pan_installing()
        if not self._pan_connected():
            # Connect first, then the install runs by itself once approved.
            # Back on this app's page after the approval, where it shows
            # Installing, unless the caller said where (Mail Pro's gate).
            back = self.env.context.get("pan_apps_back") or (
                f"/odoo/apps/{self.id}" if len(self) == 1 else "/odoo/apps"
            )
            Link = self.env["pan.apps.link"].with_context(pan_apps_back=back)
            action = Link.action_connect()
            self.env["ir.config_parameter"].sudo().set_param(
                INSTALL_AFTER_CONNECT_PARAM, keys
            )
            return action
        self._pan_install_hosted()
        return self._pan_installing()

    def _pan_install_hosted(self):
        """Ask the platform to install these apps through its provider. One
        whose turn it is not yet (the server works on another) waits in the
        queue. Returns the ones that wait."""
        waiting = self._pan_ask(platform.INSTALL_PATH, "install", {"auto_update": True})
        (self - waiting).sudo().write(
            {"pan_store_state": "installing", "pan_store_error": False}
        )
        if self - waiting:
            self.env.ref("pan_apps.cron_sync")._trigger()
        return waiting

    def _pan_ask(self, path, operation, extra=None):
        """Ask the platform for `operation` on each of these apps, and queue
        those it is too busy for: `cron_sync` asks again every minute.
        Returns the queued ones."""
        link = self._pan_link()
        waiting = self.browse()
        for module in self:
            try:
                link.store_call(path, {"app": module.pan_store_key, **(extra or {})})
            except StoreRefused as error:
                if error.status != "busy":
                    raise
                module._pan_queue(operation, wake=False)
                waiting |= module
        return waiting

    def button_immediate_install(self):
        ours = self._pan_from_store()
        if ours and ours == self:
            return ours._pan_install()
        if not ours:
            return super().button_immediate_install()
        # Both: Odoo's part first, in this request; ours restarts Odoo.
        ours._pan_may_install()
        done = super(IrModuleModule, self - ours).button_immediate_install()
        # Odoo committed and has a new registry: what is left, read again.
        ours = self.env["ir.module.module"].browse(ours.ids)._pan_from_store()
        if not ours:
            return done
        action = ours._pan_install()
        if action.get("tag") != "display_notification":
            return action  # to the approval page
        # Odoo's own next step reloads the screen, for the menus that came;
        # the line about ours is on the screen after it.
        remember_notice(action["params"]["title"], action["params"]["message"])
        return done

    def button_install(self):
        ours = self._pan_from_store()
        if ours:
            raise UserError(
                _(
                    "%s is installed through Pantalytics. Press Activate on it in Apps.",
                    ", ".join(ours.mapped("shortdesc")),
                )
            )
        return super().button_install()

    @api.model
    def _pan_after_connect(self, synced=True):
        """Start the install asked for before the Odoo was connected: queue
        it for the cron, or ask the platform. Nothing long runs here, in
        the transaction that accepts the key. A failure is recorded on the
        link, never raised: the connection itself went through.

        `synced` is whether the store's state was read just now. Without
        it this Odoo does not know yet whether Pantalytics hosts it, and a
        guess sends the install down the wrong path (#34): the state is
        asked once more, and when it still cannot be read the install does
        not start and the card says so."""
        params = self.env["ir.config_parameter"].sudo()
        keys = (params.get_param(INSTALL_AFTER_CONNECT_PARAM) or "").split(",")
        if not any(keys):
            return
        params.set_param(INSTALL_AFTER_CONNECT_PARAM, False)
        module = self.sudo().search([("pan_store_key", "in", keys)])._pan_from_store()
        if not module:
            return
        names = ", ".join(m.shortdesc or m.name for m in module)
        if not synced and not self._pan_sync_guarded():
            message = _(
                "%s was not installed: Pantalytics did not answer. Try again in a minute.",
                names,
            )
            link = self._pan_connected()
            if link:
                link.sudo().write({"last_error": message[:250]})
            remember_notice(
                _("%s did not start", names),
                message,
                "warning",
            )
            return
        try:
            with self.env.cr.savepoint():
                action = module._pan_install()
        except Exception as error:  # noqa: BLE001 - recorded, never raised
            _logger.warning("[Apps] install after connecting failed: %s", error)
            link = self._pan_connected()
            if link:
                link.sudo().write({"last_error": str(error)[:250]})
            remember_notice(
                _("%s did not start", names),
                str(error)[:250],
                "danger",
            )
            return
        # The approval ends in a redirect, which shows no notification: the
        # screen it lands on says it once (`ir.http.session_info`).
        params = (action or {}).get("params") or {}
        if params.get("title"):
            remember_notice(params["title"], params.get("message") or "")

    def action_pan_releases(self):
        self.ensure_one()
        return {"type": "ir.actions.act_url", "url": self.pan_releases_url}

    def action_pan_update(self):
        """Update now, not at the next automatic one: the server pulls the app's
        newest version, takes a backup and upgrades the module. On an Odoo
        that installs our apps itself, the cron does it (`_pan_self_update`)."""
        self._pan_check_admin()
        self._pan_refuse_on_copy()
        path = self._pan_path()
        if path == "blocked" or (path == "hosted" and not self._pan_connected()):
            raise self.env["pan.apps.link"]._sign_in_first()
        ours = self.filtered("pan_store_key")
        if path == "self":
            for module in ours:
                module._pan_refuse_here()
            ours._pan_queue("update")
            return {"type": "ir.actions.client", "tag": "soft_reload"}
        ours._pan_update_hosted()
        return {"type": "ir.actions.client", "tag": "soft_reload"}

    def _pan_update_hosted(self):
        """Ask the platform to update these apps."""
        waiting = self._pan_ask(platform.UPDATE_PATH, "update")
        (self - waiting).sudo().write(
            {"pan_updating": True, "pan_update_available": False}
        )
        if self - waiting:
            self.env.ref("pan_apps.cron_sync")._trigger()
        return waiting

    def action_pan_retry_sync(self):
        self._pan_check_admin()
        try:
            self._pan_sync()
        except UserError as error:
            notice = self.env["pan.apps.link"].current()._refused_notice(error)
            if notice is None:
                raise
            return notice
        return {"type": "ir.actions.client", "tag": "reload"}
