# SPDX-License-Identifier: LGPL-3.0-or-later
"""The address this Odoo runs at, once its database was restored elsewhere.

A dump of the database brings the key along. So at Connect the database
notes which database it is (`_database_id`: the PostgreSQL server's own id
and the database's number there, which no dump carries), and while that is
the same it says nothing about its address: the address Odoo keeps
(`web.base.url`) changes when an administrator signs in through another one.
Once it differs, every call with the key says where this Odoo runs
(`platform.ADDRESS_HEADER`). Pantalytics takes the address it knows, and
answers any other `wrong_database`: the screens then offer Connect, which
connects this Odoo at its new address. Disconnect always says it.
"""

from urllib.parse import urlsplit

from odoo import api, models
from odoo.http import request

#: Which database was connected (`_database_id`).
HOME_PARAM = "pan_apps.database_id"
#: The address an administrator last opened this Odoo at, kept once the
#: database was restored elsewhere: `web.base.url` may be frozen.
SEEN_PARAM = "pan_apps.address"


def _origin(url):
    """`scheme://host[:port]` of an address, or ""."""
    try:
        parts = urlsplit(url or "")
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return ""
    return f"{parts.scheme}://{parts.netloc}"


class PanAppsLink(models.Model):
    _inherit = "pan.apps.link"

    @api.model
    def _database_id(self):
        """This database on this PostgreSQL server. A server that does not
        tell its own id leaves the database's number."""
        cr = self.env.cr
        cr.execute(
            "SELECT oid, has_function_privilege('pg_control_system()', 'EXECUTE') "
            "FROM pg_database WHERE datname = current_database()"
        )
        number, tells = cr.fetchone()
        server = ""
        if tells:
            cr.execute("SELECT system_identifier FROM pg_control_system()")
            server = cr.fetchone()[0]
        return f"{server}:{number}"

    @api.model
    def _note_database(self):
        """This is the connected database, from now on."""
        params = self.env["ir.config_parameter"].sudo()
        params.set_param(HOME_PARAM, self._database_id())
        params.set_param(SEEN_PARAM, False)

    @api.model
    def _restored(self):
        """Was this database restored from the one that was connected."""
        home = self.env["ir.config_parameter"].sudo().get_param(HOME_PARAM)
        return bool(home) and home != self._database_id()

    @api.model
    def _address(self):
        """Where this Odoo runs. A button pressed here knows best: the
        browser names the address it is on."""
        if request:
            here = _origin(request.httprequest.headers.get("Origin"))
            if here:
                return here
        params = self.env["ir.config_parameter"].sudo()
        seen = params.get_param(SEEN_PARAM) if self._restored() else ""
        return seen or params.get_param("web.base.url", "")

    @api.model
    def _see_address(self):
        """An administrator opened this Odoo: keep where, once restored."""
        if not request or not self.env.user.has_group("base.group_system"):
            return
        here = _origin(request.httprequest.url_root)
        params = self.env["ir.config_parameter"].sudo()
        if here and self._restored() and params.get_param(SEEN_PARAM) != here:
            params.set_param(SEEN_PARAM, here)

    @api.model
    @api.private
    def address_header(self):
        """The address a call with this database's key says, "" for none.
        Mail Pro asks it for the calls with a key of its own."""
        return self._address() if self._restored() else ""

    @api.model
    def accept_key(self, key):
        # Before the first call with the new key.
        if isinstance(key, str) and key.startswith("mp_"):
            self._check_admin()
            self._note_database()
        return super().accept_key(key)
