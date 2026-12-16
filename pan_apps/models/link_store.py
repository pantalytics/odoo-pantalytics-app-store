# SPDX-License-Identifier: LGPL-3.0-or-later
"""Install from Apps > Find More Apps, on an Odoo Pantalytics hosts.

**The plan.** Before anything is installed the screen shows what it takes:
the repositories the host adds, the modules Odoo installs, and what stands
in the way (a module nobody offers, an Enterprise module on Community, a
conflict). `store_plan` asks the platform and sends back text only.

**The install.** `store_install` asks the platform. Either the host attaches
the code and installs the module itself (`installing`: Odoo restarts
meanwhile, which takes minutes; the screen polls `store_module_state`), or
the code is already on the addons path (`local`): then this Odoo installs it
here and now, as Apps would.

**Installing survives a reload.** While the host installs, the module has
a row in `pan.apps.store.pending` (store_pending.py); the search marks it
Installing for `PENDING_MINUTES`. The row is for the screen only: Install
always asks the platform, whose `busy` refuses a second install. While a
module is Installing the poll asks the platform how the install goes, at
most every `STATUS_EVERY` seconds, and a failure ends Installing with the
platform's reason.

The platform side is `apps/pan_apps_store.py` in odoo-mcp-pro-admin.
"""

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

#: The store's refusals, as Find More Apps says them. The rest is REFUSALS.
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
#: While a module is Installing, ask the platform how it goes at most this
#: often (seconds).
STATUS_EVERY = 30
#: At most this much of the platform's reason of a failure reaches the screen.
MAX_REASON = 300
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
        try:
            answer = link.store_call(
                platform.STORE_INSTALL_PATH,
                {"module": module, "unreviewed_ok": unreviewed_ok is True},
                refusals=STORE_REFUSALS,
                timeout=platform.STORE_INSTALL_TIMEOUT,
            )
        except NoAnswerInTime:
            # The request went out: the host may be adding the app. Show
            # it Installing; a second Install meets the platform's busy.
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
        the administrator who pressed it, then back to Find More Apps.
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
    def _store_pending(self, modules=None):
        """{module: row} of the installs under way. Reads only."""
        return self.env["pan.apps.store.pending"]._fresh(modules)

    @api.model
    def _store_pending_add(self, module):
        """Mark `module` Installing, in a transaction of its own."""
        self._check_admin()
        self.env["pan.apps.store.pending"]._mark(module)

    @api.model
    def search_store(self, query="", sources=None):
        """The search, with the installs under way marked `installing`, and
        the reason of an install that failed in `failure`."""
        answer = super().search_store(query=query, sources=sources)
        rows = answer.get("results") or []
        pending = self._store_pending([row["module"] for row in rows]) if rows else {}
        for row in rows:
            asked = pending.get(row["module"])
            row["installing"] = (
                bool(asked and not asked.failure) and not row["installed"]
            )
            # The platform said the install failed: the row says why.
            row["failure"] = (asked.failure or "") if asked else ""
        return answer

    @api.model
    def store_install_state(self, module):
        """What the screen polls while the host installs `module`: its state
        on this Odoo, and whether an install of it is still under way here
        (asked, and not given up on). When the platform says the install
        failed: {"state": "failed", "pending": False, "message": ...}, and
        the module is no longer Installing, in every tab."""
        self._check_admin()
        module = self._store_module(module)
        state = self._store_state(module)
        row = self._store_pending([module]).get(module)
        if not row:
            return {"state": state, "pending": False}
        started = row.started
        failed = row.failure or self._store_failed(row)
        if failed:
            noted = (
                None
                if row.failure
                else self.env["pan.apps.store.pending"]._fail(module, failed, started)
            )
            if noted == 0:
                # Install was pressed again meanwhile, or another tab noted
                # the failure first.
                fresh = self._store_pending([module]).get(module)
                if fresh and fresh.failure:
                    failed = fresh.failure
                else:
                    return {"state": state, "pending": True}
            return {"state": "failed", "pending": False, "message": failed}
        return {"state": state, "pending": True}

    @api.model
    def _store_failed(self, row):
        """The sentence of the platform's failed install of `row.module`,
        or None: not failed, asked too recently, or no answer. An older
        platform without the status route, a refusal or no answer only
        means: keep waiting."""
        now = fields.Datetime.now()
        if row.status_asked and row.status_asked > now - timedelta(
            seconds=STATUS_EVERY
        ):
            return None
        link = self.current()
        key = link.sudo().key
        if link.status != "active" or not key or self.is_copy():
            return None
        if not self.env["pan.apps.store.pending"]._claim_ask(row.module, STATUS_EVERY):
            return None  # another tab asks right now
        try:
            code, answer = link._call(
                platform.STORE_STATUS_PATH,
                {"db_uuid": self._db_uuid(), "module": row.module},
                key=key,
                method="GET",
                timeout=platform.STORE_STATUS_TIMEOUT,
            )
        except UserError:
            return None
        if code != 200 or answer.get("state") != "failed":
            return None
        reason = _text(answer.get("reason"))[:MAX_REASON].rstrip(" .")
        if reason:
            return _(
                "The install did not finish: %s. Press Try again to start it again.",
                reason,
            )
        return _("The install did not finish. Press Try again to start it again.")

    @api.model
    def store_module_state(self, module):
        """The state of `module` on this Odoo ("" when Odoo does not know
        it), for the screen to poll while the host installs it."""
        self._check_admin()
        return self._store_state(self._store_module(module))
