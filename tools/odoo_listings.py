#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Listings of Odoo's own apps, read from their pages on odoo.com.

Odoo's Apps sends you to odoo.com for its own apps. This reads those pages
and writes one listing per module in the format the store sends to
`pan_apps` (`listings` in the state answer): a description with the page's
sections, and its screenshots. Images stay on Odoo's CDN; nothing is copied.

Run it now and then (a weekly job on the platform); it prints JSON:

    tools/odoo_listings.py > odoo_listings.json
    tools/odoo_listings.py crm stock      # only these modules

Ratings and installs are not on odoo.com; the platform adds its own.
"""

import json
import re
import sys
import urllib.request
from html import escape, unescape

# module -> page slug on odoo.com/app/<slug>
PAGES = {
    "crm": "crm",
    "sale_management": "sales",
    "account": "invoicing",
    "stock": "inventory",
    "purchase": "purchase",
    "point_of_sale": "point-of-sale-shop",
    "pos_restaurant": "point-of-sale-restaurant",
    "project": "project",
    "website": "website",
    "website_sale": "ecommerce",
    "mrp": "manufacturing",
    "mass_mailing": "email-marketing",
    "hr_expense": "expenses",
    "hr_holidays": "time-off",
    "hr_recruitment": "recruitment",
    "hr": "employees",
    "maintenance": "maintenance",
    "website_slides": "elearning",
    "event": "events",
    "mail": "discuss",
    "hr_timesheet": "timesheet",
    "fleet": "fleet",
    "survey": "surveys",
    "im_livechat": "live-chat",
}
BASE = "https://www.odoo.com/app/"
AGENT = "Mozilla/5.0 (compatible; listings-reader)"
MAX_SHOTS = 6


def text(fragment):
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def listing(html, slug):
    """One page as a listing: its sections as headings, its images."""
    shots = []
    for url in re.findall(r'src="(https://odoocdn\.com/[^"]+/apps/[^"]+)"', html):
        if url not in shots and re.search(r"\.(webp|png|jpe?g)$", url):
            shots.append(url)
    sections = [text(h) for h in re.findall(r"<h2[^>]*>(.*?)</h2>", html, re.S)]
    sections = [s for s in sections if s and "features" not in s.lower()]
    meta = re.search(r'<meta name="description" content="([^"]*)"', html)
    intro = unescape(meta.group(1)) if meta else ""
    body = f"<p>{escape(intro)}</p>" if intro else ""
    if sections:
        items = "".join(f"<li>{escape(s)}</li>" for s in sections)
        body += f"<ul>{items}</ul>"
    body += f'<p><a href="{BASE}{slug}" target="_blank">odoo.com/app/{slug}</a></p>'
    return {"screenshots": shots[:MAX_SHOTS], "description_html": body}


def fetch(slug):
    request = urllib.request.Request(BASE + slug, headers={"User-Agent": AGENT})
    with urllib.request.urlopen(request, timeout=30) as answer:
        return answer.read().decode("utf-8", "replace")


def main(modules):
    out, failed = {}, []
    for module in modules or PAGES:
        slug = PAGES.get(module)
        if not slug:
            failed.append(module)
            continue
        try:
            out[module] = listing(fetch(slug), slug)
        except OSError as error:
            failed.append(module)
            print(f"{module}: {error}", file=sys.stderr)
    json.dump(out, sys.stdout, indent=1, ensure_ascii=False)
    print()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
