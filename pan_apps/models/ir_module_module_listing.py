# SPDX-License-Identifier: AGPL-3.0-or-later
"""An app's page in Apps, the way an app store shows it.

Click an app and you see what it does, how it is rated, how often it was
installed, when it was last updated, its size and its screenshots. That is
its listing. The platform sends listings with the store's answer: for our
apps on each app (`listing`), for Odoo's own apps by module name
(`listings`, taken from odoo.com by the platform). A module without a
listing shows what its own code says, as Odoo does.

Ratings are only shown from MIN_RATINGS on; below that the page says so,
as the App Store does.
"""

import os
from html import escape

from odoo import api, fields, models
from odoo.modules.module import Manifest
from odoo.tools import format_date

MIN_RATINGS = 5
MAX_SCREENSHOTS = 8


def human_size(size):
    for unit in ("B", "KB", "MB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def human_count(count):
    if count >= 1_000_000:
        return f"{count / 1_000_000:.1f}M".replace(".0M", "M")
    if count >= 1000:
        return f"{count / 1000:.1f}K".replace(".0K", "K")
    return str(count)


def folder_size(path):
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                continue
    return total


def https(url):
    return isinstance(url, str) and url.startswith("https://")


class IrModuleModule(models.Model):
    _inherit = "ir.module.module"

    pan_rating = fields.Float("Rating", digits=(2, 1), readonly=True, copy=False)
    pan_rating_count = fields.Integer("Ratings", readonly=True, copy=False)
    pan_installs = fields.Integer("Installs", readonly=True, copy=False)
    pan_updated = fields.Date("Updated", readonly=True, copy=False)
    pan_listing_size = fields.Integer("Size in bytes", readonly=True, copy=False)
    pan_screenshots = fields.Json(readonly=True, copy=False)
    pan_listing_html = fields.Html("About", readonly=True, copy=False)
    pan_whats_new = fields.Text("What's new", readonly=True, copy=False)
    pan_page_html = fields.Html(
        compute="_compute_pan_page_html", sanitize=False, readonly=True
    )
    pan_card_line = fields.Char(compute="_compute_pan_card_line")

    # ---- from the store ------------------------------------------------

    @api.model
    def _pan_listing_vals(self, listing):
        """A listing as the platform sends it, as values of a module record.
        Anything it leaves out or sends wrong is left empty."""
        if not isinstance(listing, dict):
            return {}

        def number(key, kind):
            value = listing.get(key)
            return kind(value) if isinstance(value, int | float) and value >= 0 else 0

        shots = [u for u in (listing.get("screenshots") or []) if https(u)]
        updated = listing.get("updated")
        return {
            "pan_rating": min(number("rating", float), 5.0),
            "pan_rating_count": number("rating_count", int),
            "pan_installs": number("installs", int),
            "pan_updated": fields.Date.to_date(updated) if updated else False,
            "pan_listing_size": number("size", int),
            "pan_screenshots": shots[:MAX_SCREENSHOTS] or False,
            "pan_listing_html": listing.get("description_html") or False,
            "pan_whats_new": (listing.get("whats_new") or "")[:2000] or False,
        }

    @api.model
    def _pan_apply_listings(self, listings):
        """Odoo's own apps: their listings by module name."""
        if not isinstance(listings, dict):
            return
        Module = self.sudo()
        records = Module.search([("name", "in", list(listings))])
        for record in records:
            record.write(self._pan_listing_vals(listings[record.name]))

    # ---- the page --------------------------------------------------------

    def _pan_size(self):
        manifest = Manifest.for_addon(self.name, display_warning=False)
        if manifest:
            return folder_size(manifest.path)
        return self.pan_listing_size

    def _pan_stats(self):
        """The row under the name: (label, value, sub) per cell."""
        cells = []
        if self.pan_rating_count >= MIN_RATINGS:
            stars = "★" * round(self.pan_rating) + "☆" * (5 - round(self.pan_rating))
            cells.append(
                (
                    self.env._("%s ratings", human_count(self.pan_rating_count)),
                    f"{self.pan_rating:.1f}",
                    stars,
                )
            )
        else:
            cells.append((self.env._("Ratings"), "–", self.env._("Not enough ratings")))
        if self.pan_installs:
            cells.append(
                (
                    self.env._("Installs"),
                    human_count(self.pan_installs),
                    self.env._("on Odoo"),
                )
            )
        if self.pan_updated:
            cells.append(
                (
                    self.env._("Updated"),
                    format_date(self.env, self.pan_updated, date_format="d MMM"),
                    str(self.pan_updated.year),
                )
            )
        size = self._pan_size()
        if size:
            cells.append((self.env._("Size"), human_size(size), ""))
        if self.category_id:
            cells.append((self.env._("Category"), self.category_id.name, ""))
        cells.append((self.env._("Made by"), self.author or "–", self.license or ""))
        return cells

    @api.depends(
        "pan_rating",
        "pan_rating_count",
        "pan_installs",
        "pan_updated",
        "pan_screenshots",
        "pan_whats_new",
        "author",
        "category_id",
    )
    def _compute_pan_page_html(self):
        for module in self:
            stats = "".join(
                '<div class="pan_stat"><div class="pan_stat_label">%s</div>'
                '<div class="pan_stat_value">%s</div>'
                '<div class="pan_stat_sub">%s</div></div>'
                % (escape(label), escape(value), escape(sub))
                for label, value, sub in module._pan_stats()
            )
            html = f'<div class="pan_stats">{stats}</div>'
            shots = [u for u in (module.pan_screenshots or []) if https(u)]
            if shots:
                imgs = "".join(
                    f'<img src="{escape(u)}" alt="" loading="lazy"/>' for u in shots
                )
                html += f'<div class="pan_shots">{imgs}</div>'
            if module.pan_whats_new:
                html += '<div class="pan_whats_new"><h3>%s</h3><p>%s</p></div>' % (
                    escape(self.env._("What's New")),
                    escape(module.pan_whats_new).replace("\n", "<br/>"),
                )
            module.pan_page_html = html

    @api.depends("pan_rating", "pan_rating_count", "pan_installs")
    def _compute_pan_card_line(self):
        for module in self:
            parts = []
            if module.pan_rating_count >= MIN_RATINGS:
                parts.append(f"★ {module.pan_rating:.1f}")
            if module.pan_installs:
                parts.append(
                    self.env._("%s installs", human_count(module.pan_installs))
                )
            module.pan_card_line = " · ".join(parts) or False
