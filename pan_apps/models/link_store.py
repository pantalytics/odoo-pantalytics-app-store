# SPDX-License-Identifier: LGPL-3.0-or-later
"""Install from Apps > Find more apps, on an Odoo Pantalytics hosts.

**The plan.** Before anything is installed the screen shows what it takes:
the repositories the host adds, the modules Odoo installs, and what stands
in the way (a module nobody offers, an Enterprise module on Community, a
conflict). `store_plan` asks the platform and sends back text only.

**The install.** `store_install` asks the platform. Either the host attaches
the code and installs the module itself (`installing`: Odoo restarts
meanwhile, which takes minutes; the screen polls `store_module_state`), or
the code is already on the addons path (`local`): then this Odoo installs it
here and now, as Apps would.

**Installing survives a reload.** While the host installs, the module is
kept in `PENDING_PARAM` with the time it was asked; the search marks it
Installing for `PENDING_MINUTES`, and a second Install of it is refused
here without asking the platform.

The platform side is `apps/pan_apps_store.py` in odoo-mcp-pro-admin.
"""

import json
import re
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from . import platform
from .link import REFUSALS, NoAnswerInTime, StoreRefused

#: An Odoo module name, as the platform checks it too.
MODULE_NAME = re.compile(r"^[a-z0-9_]{1,64}$", re.IGNORECASE)
#: At most this many entries of one list of the plan reach the screen.
MAX_ITEMS = 200

#: The store's refusals, as Find more apps says them. The rest is REFUSALS.
STORE_REFUSALS = {
    "store_gone": "This app is no longer in the store. Search again.",
    "store_confirm": "This app is unreviewed. Tick the box to confirm, then press Install.",
    "store_plan": "This app cannot be installed on this Odoo. Press Install again to see why.",
    "bad_request": "Pantalytics could not read the request. Reload the page and try again.",
    "limited": "Too many installs in the last hour. Try again later.",
    "busy": "An install is already under way on this Odoo. Wait for it to finish.",
}
UNREADABLE = "Pantalytics sent an answer this Odoo cannot read. Try again in a minute."
#: Refusals of the install that a fresh plan answers: the screen shows the
#: plan again instead of an error, with this sentence.
REPLAN = {
    "store_plan": "What this app needs has changed. Check it again, then press Install.",
    "store_confirm": "This app is unreviewed. Tick the box to confirm, then press Install.",
    "store_gone": "This app is no longer in the store. Search again.",
}
#: The modules the host is installing: {module: when it was asked, UTC}.
PENDING_PARAM = "pan_apps.store_installing"
#: How long a module stays Installing without becoming installed.
PENDING_MINUTES = 20
INSTALLING = (
    "Installing. Odoo restarts while the app is added, which takes a few "
    "minutes. This page shows Installed when it is done."
)
STILL_ADDING = (
    "Pantalytics is still adding the app. This page shows Installed when it is done."
)


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _texts(value):
    """A list of names as the screen shows them: strings, or the module or
    name of a row."""
    if not isinstance(value, list):
        return []
    names = []
    for item in value[:MAX_ITEMS]:
        if isinstance(item, dict):
            item = item.get("module") or item.get("name")
        name = _text(item)
        if name:
            names.append(name)
    return names


def _missing(value):
    """Modules no source offers: the module, and what needs it."""
    if not isinstance(value, list):
        return []
    names = []
    for item in value[:MAX_ITEMS]:
        if isinstance(item, dict):
            name = _text(item.get("module") or item.get("name"))
            needed_by = _text(item.get("needed_by"))
            if name and needed_by:
                name = f"{name} (needed by {needed_by})"
        else:
            name = _text(item)
        if name:
            names.append(name)
    return names


def _short_repo(url):
    url = _text(url)
    for prefix in ("https://github.com/", "http://github.com/"):
        if url.startswith(prefix):
            return url[len(prefix) :].removesuffix(".git")
    return url


def _conflicts(value):
    """Modules more than one repository offers: the module, and where."""
    if not isinstance(value, list):
        return []
    names = []
    for item in value[:MAX_ITEMS]:
        if isinstance(item, dict):
            name = _text(item.get("module"))
            repos = item.get("repos") if isinstance(item.get("repos"), list) else []
            repos = [_short_repo(repo) for repo in repos[:10]]
            repos = [repo for repo in repos if repo]
            if name and repos:
                name = f"{name} (in {' and '.join(repos)})"
        else:
            name = _text(item)
        if name:
            names.append(name)
    return names


def _web(value):
    url = _text(value)
    return url if url.startswith(("https://", "http://")) else ""


class PanAppsLinkStore(models.Model):
    _inherit = "pan.apps.link"

    @api.model
    def _store_module(self, module):
        if not isinstance(module, str) or not MODULE_NAME.match(module):
            raise UserError(_("That is not the technical name of an Odoo module."))
        return module

    @api.model
    def _store_link(self):
        """The link a store call goes through, once this Odoo may install."""
        self._check_admin()
        if self.is_copy():
            raise UserError(_(REFUSALS["staging"]))
        link = self.current()
        if not link:
            raise UserError(
                _("Connect this Odoo to Pantalytics first: Settings, Pantalytics Apps.")
            )
        return link

    @api.model
    def _store_state(self, module):
        record = (
            self.env["ir.module.module"].sudo().search([("name", "=", module)], limit=1)
        )
        return record.state or ""

    @api.model
    def store_plan(self, module):
        """What installing `module` takes, as the Install dialog shows it."""
        self._check_admin()
        module = self._store_module(module)
        link = self._store_link()
        answer = link.store_call(
            platform.STORE_PLAN_PATH, {"module": module}, refusals=STORE_REFUSALS
        )
        plan = answer.get("plan")
        if not isinstance(plan, dict):
            raise UserError(_(UNREADABLE))
        result = answer.get("result")
        sanitized = {
            "ok": plan.get("ok") is True,
            "install": _texts(plan.get("install")),
            "missing": _missing(plan.get("missing")),
            "enterprise": _texts(plan.get("enterprise")),
            "conflicts": _conflicts(plan.get("conflicts")),
            "unverified": _texts(plan.get("unverified")),
            "note": _text(plan.get("note")),
        }
        adds = []
        raw_adds = answer.get("adds")
        for add in (raw_adds if isinstance(raw_adds, list) else [])[:MAX_ITEMS]:
            if not isinstance(add, dict):
                continue
            repo = _web(add.get("repo"))
            short = _text(add.get("short")) or repo
            if not short:
                continue
            adds.append(
                {
                    "repo": repo,
                    "branch": _text(add.get("branch")),
                    "modules": _texts(add.get("modules")),
                    "short": short,
                }
            )
        blocked = not sanitized["ok"] or bool(
            sanitized["missing"] or sanitized["enterprise"] or sanitized["conflicts"]
        )
        return {
            "module": module,
            "result": self._search_result(result) if isinstance(result, dict) else {},
            "plan": sanitized,
            "adds": adds,
            "edition": _text(answer.get("edition")),
            "unreviewed": answer.get("unreviewed") is True,
            "paid": answer.get("paid") is True,
            "can_install": answer.get("can_install") is True,
            "blocked": blocked,
            "state": self._store_state(module),
        }

    @api.model
    def store_install(self, module, unreviewed_ok=False):
        """Install `module` from the store. Returns Odoo's action when this
        Odoo installed it itself (the screen reloads),
        {"installing": True, "message": ...} while the host installs it, or
        {"replan": True, "status": ..., "message": ...} when the platform
        wants the plan looked at again."""
        self._check_admin()
        module = self._store_module(module)
        link = self._store_link()
        if module in self._store_pending():
            raise UserError(_(STILL_ADDING))
        try:
            answer = link.store_call(
                platform.STORE_INSTALL_PATH,
                {"module": module, "unreviewed_ok": unreviewed_ok is True},
                refusals=STORE_REFUSALS,
                timeout=platform.STORE_INSTALL_TIMEOUT,
            )
        except NoAnswerInTime:
            # The request went out: the host may be adding the app. Never
            # offer Install again for it meanwhile.
            self._store_pending_add(module)
            return {"installing": True, "message": _(STILL_ADDING)}
        except StoreRefused as error:
            if error.status not in REPLAN:
                raise
            return {
                "replan": True,
                "status": error.status,
                "message": _(REPLAN[error.status]),
            }
        if answer.get("local") is True:
            return self._store_install_here(module)
        if answer.get("installing") is True:
            self._store_pending_add(module)
            return {"installing": True, "message": _(INSTALLING)}
        raise UserError(_(UNREADABLE))

    @api.model
    def _store_install_here(self, module):
        """The code is on the addons path already: Odoo's own Install, as
        the administrator who pressed it, then back to Find more apps.
        Update Apps List only when Odoo does not know the module yet, or
        knew it before its code arrived."""
        Module = self.env["ir.module.module"]
        record = Module.search([("name", "=", module)], limit=1)
        if not record or record.state == "uninstallable":
            Module.update_list()
            record = Module.search([("name", "=", module)], limit=1)
        if not record:
            raise UserError(
                _(
                    "The app's code is still being added to this Odoo. Wait a "
                    "few minutes, then press Install again."
                )
            )
        if record.state == "uninstallable":
            raise UserError(
                _(
                    "Odoo says the module %s cannot be installed on this Odoo. "
                    "Mail support@pantalytics.com.",
                    module,
                )
            )
        if record.state != "installed":
            record.button_immediate_install()
        find_apps = self.env.ref(
            "pan_apps.action_pan_apps_store_search", raise_if_not_found=False
        )
        return {
            "type": "ir.actions.client",
            "tag": "reload",
            "params": {"action_id": find_apps.id} if find_apps else {},
        }

    # ---- installs under way ---------------------------------------------

    @api.model
    def _store_pending_raw(self):
        raw = self.env["ir.config_parameter"].sudo().get_param(PENDING_PARAM) or ""
        try:
            pending = json.loads(raw) if raw else {}
        except ValueError:
            return {}
        return pending if isinstance(pending, dict) else {}

    @api.model
    def _store_pending(self):
        """{module: asked at} of the installs under way: younger than
        PENDING_MINUTES and not installed yet. Drops the rest."""
        pending = self._store_pending_raw()
        if not pending:
            return {}
        since = fields.Datetime.now() - timedelta(minutes=PENDING_MINUTES)
        fresh = {}
        for module, asked in pending.items():
            try:
                when = fields.Datetime.to_datetime(asked)
            except (TypeError, ValueError):
                continue
            if when and when > since:
                fresh[module] = asked
        if fresh:
            installed = (
                self.env["ir.module.module"]
                .sudo()
                .search([("name", "in", list(fresh)), ("state", "=", "installed")])
                .mapped("name")
            )
            for module in installed:
                fresh.pop(module, None)
        if fresh != pending:
            self._store_pending_write(fresh)
        return fresh

    @api.model
    def _store_pending_add(self, module):
        self._check_admin()
        pending = self._store_pending()
        pending[module] = fields.Datetime.to_string(fields.Datetime.now())
        self._store_pending_write(pending)

    @api.model
    def _store_pending_write(self, pending):
        self.env["ir.config_parameter"].sudo().set_param(
            PENDING_PARAM, json.dumps(pending, sort_keys=True) if pending else False
        )

    @api.model
    def search_store(self, query="", sources=None):
        """The search, with the installs under way marked `installing`."""
        answer = super().search_store(query=query, sources=sources)
        rows = answer.get("results") or []
        pending = self._store_pending() if rows else {}
        for row in rows:
            row["installing"] = row["module"] in pending and not row["installed"]
        return answer

    @api.model
    def store_install_state(self, module):
        """What the screen polls while the host installs `module`: its state
        on this Odoo, and whether an install of it is still under way here
        (asked, and not given up on)."""
        self._check_admin()
        module = self._store_module(module)
        return {
            "state": self._store_state(module),
            "pending": module in self._store_pending(),
        }

    @api.model
    def store_module_state(self, module):
        """The state of `module` on this Odoo ("" when Odoo does not know
        it), for the screen to poll while the host installs it."""
        self._check_admin()
        return self._store_state(self._store_module(module))
