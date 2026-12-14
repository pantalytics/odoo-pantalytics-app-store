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

The platform side is `apps/pan_apps_store.py` in odoo-mcp-pro-admin.
"""

import re

from odoo import _, api, models
from odoo.exceptions import UserError

from . import platform
from .link import REFUSALS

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
            "missing": _texts(plan.get("missing")),
            "enterprise": _texts(plan.get("enterprise")),
            "conflicts": _texts(plan.get("conflicts")),
            "unverified": _texts(plan.get("unverified")),
            "note": _text(plan.get("note")),
        }
        adds = []
        for add in (answer.get("adds") or [])[:MAX_ITEMS]:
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
        Odoo installed it itself (the screen reloads), or
        {"installing": True, "message": ...} while the host installs it."""
        self._check_admin()
        module = self._store_module(module)
        link = self._store_link()
        answer = link.store_call(
            platform.STORE_INSTALL_PATH,
            {"module": module, "unreviewed_ok": unreviewed_ok is True},
            refusals=STORE_REFUSALS,
        )
        if answer.get("local") is True:
            return self._store_install_here(module)
        if answer.get("installing") is True:
            return {
                "installing": True,
                "message": _(
                    "Installing. Odoo restarts while the app is added, which "
                    "takes a few minutes. This page shows Installed when it is done."
                ),
            }
        raise UserError(_(UNREADABLE))

    @api.model
    def _store_install_here(self, module):
        """The code is on the addons path already: Update Apps List, then
        Odoo's own Install, as the administrator who pressed it."""
        Module = self.env["ir.module.module"]
        Module.update_list()
        record = Module.search([("name", "=", module)], limit=1)
        if not record:
            raise UserError(
                _(
                    "Odoo cannot find the module %s on this server. Mail support@pantalytics.com.",
                    module,
                )
            )
        if record.state == "installed":
            return {"type": "ir.actions.client", "tag": "reload"}
        if record.state == "uninstallable":
            raise UserError(
                _(
                    "Odoo says the module %s cannot be installed on this Odoo. "
                    "Mail support@pantalytics.com.",
                    module,
                )
            )
        return record.button_immediate_install()

    @api.model
    def store_module_state(self, module):
        """The state of `module` on this Odoo ("" when Odoo does not know
        it), for the screen to poll while the host installs it."""
        self._check_admin()
        return self._store_state(self._store_module(module))
