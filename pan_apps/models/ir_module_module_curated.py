# SPDX-License-Identifier: AGPL-3.0-or-later
"""Apps shows apps, not every module.

Odoo's Apps lists every module it knows: technical modules without an icon,
Enterprise apps that cannot be installed on Community, modules that are not
installable at all. Outside developer mode, Apps here shows only what a
person can use: Odoo's own apps and the apps of our store. Developer mode
shows everything, as Odoo does.

The narrowing applies only to the Apps screen (the action carries
`pan_apps_store` in its context) and only to what the web client reads, so
installs, dependencies and every other search of modules are untouched.
"""

from odoo import api, models
from odoo.addons.base_import_module.models.ir_module import (
    _domain_asks_for_industries,
)
from odoo.http import request
from odoo.osv import expression

OURS = [("pan_store_key", "!=", False)]

# What Apps shows outside developer mode: our store's apps, and apps that
# can be installed here (Enterprise apps on Community are `to_buy`).
STORE_DOMAIN = expression.OR(
    [
        OURS,
        [
            ("application", "=", True),
            ("to_buy", "=", False),
            ("state", "!=", "uninstallable"),
        ],
    ]
)


def _asks_for_apps(leaf):
    return (
        expression.is_leaf(leaf)
        and leaf[0] == "application"
        and leaf[1] in ("=", "in")
        and leaf[2] in (True, (True,), [True], {True})
    )


def _ours_are_apps(domain):
    """Apps' own "Apps" filter asks for `application`. Our apps are apps
    there, also the ones whose code is here with a manifest that says
    otherwise."""
    domain = expression.distribute_not(expression.normalize_domain(domain))
    result = []
    for item in domain:
        if _asks_for_apps(item):
            result += expression.OR([[item], OURS])
        else:
            result.append(item)
    return result


class IrModuleModule(models.Model):
    _inherit = "ir.module.module"

    @api.model
    def _pan_curated(self):
        """True on the Apps screen outside developer mode."""
        if not self.env.context.get("pan_apps_store"):
            return False
        return not (request and request.session.debug)

    @api.model
    def _pan_narrow(self, domain):
        """The domain Apps searches with, as a list: Industries sends it on
        to Odoo's own app store as JSON, untouched."""
        if not self.env.context.get("pan_apps_store"):
            return domain
        if _domain_asks_for_industries(domain or []):
            return domain
        narrowed = _ours_are_apps(domain or [])
        if self._pan_curated():
            narrowed = expression.AND([narrowed, STORE_DOMAIN])
        return narrowed

    @api.model
    def web_search_read(self, domain, *args, **kwargs):
        return super().web_search_read(self._pan_narrow(domain), *args, **kwargs)

    @api.model
    def web_read_group(self, domain, *args, **kwargs):
        return super().web_read_group(self._pan_narrow(domain), *args, **kwargs)

    @api.model
    def search_panel_select_range(self, field_name, **kwargs):
        if self.env.context.get("pan_apps_store"):
            kwargs["search_domain"] = self._pan_narrow(kwargs.get("search_domain"))
        return super().search_panel_select_range(field_name, **kwargs)

    @api.model
    def search_panel_select_multi_range(self, field_name, **kwargs):
        if self.env.context.get("pan_apps_store"):
            kwargs["search_domain"] = self._pan_narrow(kwargs.get("search_domain"))
        return super().search_panel_select_multi_range(field_name, **kwargs)
