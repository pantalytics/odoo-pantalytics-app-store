# SPDX-License-Identifier: LGPL-3.0-or-later
"""Sign In where an administrator meets it: a button that needs the
connection to Pantalytics, pressed on an Odoo that has none.

The refusal is Odoo's own RedirectWarning, whose button starts the pairing
at once (`action_connect`); the approval ends on the screen the button was
pressed on, and the install that was asked for then runs by itself, as it
does on an Odoo that was never connected (`_pan_after_connect`). Only for a
button a person pressed: a cron has nobody to ask, and keeps the sentence
that names Settings (CONNECT_FIRST).
"""

from odoo import _, api, models
from odoo.exceptions import RedirectWarning

#: The app to install once connected; popped by `_pan_after_connect`.
INSTALL_AFTER_CONNECT_PARAM = "pan_apps.install_after_connect"
#: Context key: that app's store key, from the refused button.
INSTALL_KEY = "pan_apps_install"


class PanAppsLinkSignIn(models.Model):
    _inherit = "pan.apps.link"

    @api.model
    def _sign_in_first(self, install=None):
        """The exception to raise: what is needed, and the button for it."""
        return RedirectWarning(
            _("Not connected. Connect under Settings > Apps."),
            self.env.ref("pan_apps.action_pan_apps_sign_in").id,
            _("Connect"),
            {INSTALL_KEY: install} if install else None,
        )

    @api.model
    def action_sign_in(self):
        """That button: the approval page, in this tab."""
        action = self.action_connect()
        install = self.env.context.get(INSTALL_KEY)
        if isinstance(install, str) and install:
            self.env["ir.config_parameter"].sudo().set_param(
                INSTALL_AFTER_CONNECT_PARAM, install
            )
        return action
