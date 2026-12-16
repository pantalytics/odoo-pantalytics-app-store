# SPDX-License-Identifier: LGPL-3.0-or-later
"""Preferences, tab Pantalytics: an administrator's own Pantalytics Account.
The company's connection and GitHub are in Settings, Pantalytics Apps.

**Sign In.** On an Odoo that is not paired yet, Sign In runs the pairing
(`pan.apps.link.action_connect`): its approval also signs in the person
who started it. On a paired Odoo it asks the platform for a person
(`person/start`, the same device flow as the pairing), opens the approval
page, and its way back (`/pan_apps/pantalytics/person/return`) collects the
person key (`person/poll`).

**The key** is that administrator's alone: stored on their user, readable
only by administrators (`groups`), never among the fields a user reads on
their own record. Every call made for them names them with it
(`pan.apps.link._person_key`). Sign Out revokes it at the platform and
forgets it here.
"""

import logging
import time

from lxml import etree

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.http import request

from . import platform
from .link import WAIT_ONCE, StoreRefused, _referer_path, remember_notice, safe_back

_logger = logging.getLogger(__name__)

#: Where Sign In was pressed, for the way back from the approval page.
PERSON_BACK_KEY = "pan_apps_person_back"
#: The longest person key, name or address kept.
MAX_KEY = 128
MAX_TEXT = 200
ADMIN = "base.group_system"
TAB_NAME = 'name="pan_apps"'


def _text(value):
    return value.strip()[:MAX_TEXT] if isinstance(value, str) else ""


class ResUsers(models.Model):
    _inherit = "res.users"

    pan_apps_person_key = fields.Char(
        "Pantalytics Person Key", groups=ADMIN, copy=False
    )
    pan_apps_person_name = fields.Char(
        "Pantalytics Account Name", groups=ADMIN, copy=False
    )
    pan_apps_person_email = fields.Char(
        "Pantalytics Account Email", groups=ADMIN, copy=False
    )
    #: The sign-in under way: the device token its poll collects with.
    pan_apps_person_token = fields.Char(groups=ADMIN, copy=False)
    #: Its approval page, and until when the platform said it can be
    #: approved: Sign In pressed again opens that page, not a new one.
    pan_apps_person_url = fields.Char(groups=ADMIN, copy=False)
    pan_apps_person_expires = fields.Datetime(groups=ADMIN, copy=False)

    # What the tab shows: read only, the key itself never.
    pan_apps_signed_in = fields.Boolean(
        compute="_compute_pan_apps_account", groups=ADMIN
    )
    pan_apps_account_status = fields.Char(
        "Pantalytics Account", compute="_compute_pan_apps_account", groups=ADMIN
    )

    def _compute_pan_apps_account(self):
        for user in self:
            data = user.sudo()
            signed_in = bool(data.pan_apps_person_key)
            user.pan_apps_signed_in = signed_in
            user.pan_apps_account_status = (
                (
                    data.pan_apps_person_name
                    or data.pan_apps_person_email
                    or _("Signed In")
                )
                if signed_in
                else _("Not Signed In")
            )

    # ---- who may ------------------------------------------------------------

    def _pan_apps_check_self(self):
        """Only an administrator, and only for their own account."""
        self.ensure_one()
        if self != self.env.user or not self.env.user.has_group(ADMIN):
            raise AccessError(
                _("Only an administrator signs in, with their own Pantalytics Account.")
            )

    # ---- the tab is an administrator's ---------------------------------------

    # `groups` on the page is not enough: with Employees installed, Odoo 18
    # and 19 build Preferences as the superuser (hr's get_view), so the page
    # stays for everyone, while its fields stay unknown to a non-administrator's
    # browser and the whole form fails to open. Here, in get_views, the
    # user is still the one who asked, whichever module loads first.
    @api.model
    def get_views(self, views, options=None):
        result = super().get_views(views, options)
        form = result["views"].get("form")
        if form and TAB_NAME in form["arch"] and not self.env.user.has_group(ADMIN):
            arch = etree.fromstring(form["arch"])
            for page in arch.xpath("//page[@name='pan_apps']"):
                page.getparent().remove(page)
            form["arch"] = etree.tostring(arch, encoding="unicode")
        return result

    # ---- the tab's rows -----------------------------------------------------

    def action_pan_apps_sign_in(self):
        """The Pantalytics Account row: pair this Odoo, or add the person."""
        self._pan_apps_check_self()
        Link = self.env["pan.apps.link"]
        link = Link.current()
        if not link.is_connected():
            return Link.action_connect()
        if self._pan_apps_person_poll():
            return {"type": "ir.actions.client", "tag": "reload"}
        mine = self.sudo()
        if (
            mine.pan_apps_person_token
            and mine.pan_apps_person_url
            and mine.pan_apps_person_expires
            and mine.pan_apps_person_expires > fields.Datetime.now()
        ):
            self._pan_apps_remember_back()
            return {
                "type": "ir.actions.act_url",
                "url": mine.pan_apps_person_url,
                "target": "self",
            }
        answer = link.store_call(
            platform.PERSON_START_PATH,
            {"module_version": Link._module_version()},
            person=False,
        )
        token = answer.get("device_token") if isinstance(answer, dict) else None
        url = answer.get("verify_url_complete") or answer.get("verify_url")
        if (
            answer.get("status") != "started"
            or not isinstance(token, str)
            or not isinstance(url, str)
            or not url.startswith(("https://", "http://"))
        ):
            raise UserError(
                _(
                    "Pantalytics sent an answer this Odoo cannot read. Try again in a minute."
                )
            )
        self.sudo().write(
            {
                "pan_apps_person_token": token,
                "pan_apps_person_url": url,
                "pan_apps_person_expires": platform.expires(answer),
            }
        )
        self._pan_apps_remember_back()
        return {"type": "ir.actions.act_url", "url": url, "target": "self"}

    def _pan_apps_remember_back(self):
        if request:
            request.session[PERSON_BACK_KEY] = (
                self.env.context.get("pan_apps_back") or _referer_path() or False
            )

    def action_pan_apps_sign_out(self):
        """Revoke the person key at the platform and forget it here. Signed
        out here even when the platform could not be told."""
        self._pan_apps_check_self()
        key = self.sudo().pan_apps_person_key
        link = self.env["pan.apps.link"].current()
        if key and link and link.status == "active":
            try:
                with self.env.cr.savepoint():
                    link.store_call(platform.PERSON_SIGN_OUT_PATH, {}, person=key)
            except UserError as error:
                _logger.warning(
                    "[Apps] the platform was not told of a sign-out: %s", error
                )
        self.sudo()._pan_apps_forget_person()
        return {"type": "ir.actions.client", "tag": "reload"}

    @api.model
    def action_pan_apps_preferences(self):
        """Preferences, on the tab Pantalytics."""
        if not self.env.user.has_group(ADMIN):
            raise AccessError(_("Only an administrator has a tab Pantalytics."))
        action = self.env.user.action_get()
        view = self.env.ref("pan_apps.view_users_form_pan_apps")
        action.update(
            {
                "res_id": self.env.uid,
                "view_mode": "form",
                "views": [(view.id, "form")],
                "view_id": view.id,
            }
        )
        return action

    # ---- the person ---------------------------------------------------------

    def _pan_apps_person_poll(self):
        """Collect the person key of the sign-in under way. True once
        signed in; False while it waits, or when there is none (any other
        answer ends it)."""
        self.ensure_one()
        token = self.sudo().pan_apps_person_token
        link = self.env["pan.apps.link"].current()
        if not token or not link.is_connected():
            return False
        try:
            answer = self._pan_apps_person_ask(link, token)
            if answer == "too_soon" and self.env.context.get(WAIT_ONCE):
                # The way back from the approval page, within the
                # platform's floor of another look: wait it out once.
                time.sleep(platform.POLL_FLOOR_SECONDS)
                answer = self._pan_apps_person_ask(link, token)
        except UserError as error:
            _logger.info("[Apps] the sign-in ended: %s", error)
            self.sudo().pan_apps_person_token = False
            return False
        status = answer.get("status") if isinstance(answer, dict) else "pending"
        if status in (None, "pending", "too_soon"):
            return False
        self.sudo().pan_apps_person_token = False
        if status == "approved" and answer.get("person_key"):
            return self._pan_apps_signed_in_as(answer)
        return False

    def _pan_apps_person_ask(self, link, token):
        """One poll: the answer, None while pending, or "too_soon"."""
        try:
            with self.env.cr.savepoint():
                return link.store_call(
                    platform.PERSON_POLL_PATH,
                    {"device_token": token},
                    person=False,
                    quiet=("pending",),
                )
        except StoreRefused as error:
            if error.status == "too_soon":
                return "too_soon"
            raise

    def _pan_apps_signed_in_as(self, answer, sync=True, notice=True):
        """Keep the person key the platform handed this administrator, with
        their name and address, then read the store for them (their
        GitHub). Only for an administrator."""
        self.ensure_one()
        key = answer.get("person_key")
        if (
            not isinstance(key, str)
            or not key.strip()
            or len(key) > MAX_KEY
            or not self.has_group(ADMIN)
        ):
            return False
        self.sudo().write(
            {
                "pan_apps_person_key": key.strip(),
                "pan_apps_person_name": _text(answer.get("name")) or False,
                "pan_apps_person_email": _text(answer.get("email")) or False,
                "pan_apps_person_token": False,
            }
        )
        name = self.sudo().pan_apps_person_name or self.sudo().pan_apps_person_email
        if notice:
            remember_notice(
                _("Signed In"),
                _("Signed in to Pantalytics as %s.", name)
                if name
                else _("Signed in to Pantalytics."),
                "success",
            )
        if sync:
            self.env["ir.module.module"].with_user(self)._pan_sync_guarded()
        return True

    def _pan_apps_forget_person(self):
        self.sudo().write(
            {
                "pan_apps_person_key": False,
                "pan_apps_person_name": False,
                "pan_apps_person_email": False,
                "pan_apps_person_token": False,
            }
        )


def person_back():
    """Where the way back from the person's approval lands: popped once."""
    back = request.session.pop(PERSON_BACK_KEY, None) if request else None
    return safe_back(back)
