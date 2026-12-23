# One store in Odoo's own Apps

Status: direction set by Rutger 2026-12-10. Step 1 is built (this branch);
the rest is a proposal.

## Why

Odoo's way of handling apps has two flaws, and we have one need:

1. **Too many places.** You buy on apps.odoo.com, put code on the server
   somewhere else, and install in Odoo. One act, three places.
2. **Noise.** Apps lists every module Odoo knows: technical modules without
   an icon, Enterprise apps you cannot install on Community, modules that
   cannot be installed at all.
3. **Our own apps** need a place to be installed, updated and kept track of.

We reuse Odoo's Apps screen and make it better, not a store next to it.

## Goal

Apps works like the Apple App Store: one place to find, install, update and
pay for an app. It holds Odoo's standard apps and ours. Nothing else, unless
you turn on developer mode.

## Done when

- Outside developer mode Apps shows Odoo's standard apps and our apps only.
  Developer mode shows Odoo's full list. **Built**, see below.
- Each of our apps has an Install button in Apps; install is one click, no
  git, no server.
- Updates install by themselves, without a switch (removed in 19.0.1.21.0; a
  self-hosted Odoo where it was off keeps that, self-hosted.md); an app
  whose update failed shows why, and Update. **Built**.
- Usage and billing of a paid app are seen and changed in Odoo, on the app.
- 10 of our own customers installed one of our apps without help.

## Step 1, built: Apps without the noise

Outside developer mode, Apps lists an app when it is one of ours, or when it
is an application that can be installed here. Gone: modules that are not
applications, Enterprise apps on Community (`to_buy`), uninstallable
modules, and the menus Third-Party Apps and Theme Store that lead to
apps.odoo.com. Only the Apps screen is narrowed: installs, dependencies and
every other search of modules see everything.

Evidence, Odoo 19 Community with `pan_apps`: 34 apps outside developer mode
(screenshot `img/apps-curated.png`), 724 modules with developer mode on.
Tests: 25 passed, 0 failed (`tools/ci_test.sh`).

## Step 2, built: an app page like the App Store

People will mostly search for a solution, not browse, so the list stays
plain: icon, name, one line of what it does, and rating and installs when
known. A click on an app opens its page in Odoo, no longer odoo.com: a row
of facts (rating, installs, updated, size, category, maker and licence),
the screenshots, What's New, and the description. Ratings show from 5
ratings on; below that the page says "Not enough ratings".

Where the facts come from:
- **Size**: measured from the module's code on this server.
- **Description**: the module's own (Odoo ships one with each app); the
  listing's text only when the module has none, as for our apps before
  they are installed.
- **Rating, installs, updated, screenshots, What's New**: the platform
  sends them in the store answer, per app (`listing`) and for Odoo's own
  apps by module name (`listings`). Format: `pan_apps/models/ir_module_module_listing.py`.
- **Odoo's screenshots**: the platform reads odoo.com/app/<app> weekly (`apps/odoo_listings.py` in odoo-mcp-pro-admin, PR 778)
  (24 apps today; apps.odoo.com refuses scripts). Images stay on Odoo's CDN.

Evidence: `img/app-page.png` (CRM; rating and installs in it are sample
values, the screenshots are read from odoo.com). Tests: 29 passed.

Still to do, platform side (odoo-mcp-pro-admin): send `listing` and
`listings`, run the reader weekly, count installs over the Odoos we host,
and let people rate an app (one rating per database, from the app page).

## Step 3, built: price, plan and usage on our apps

Our app's page shows its price, plan and usage ("42 of 1000 mails today")
and, for administrators, Manage plan, which opens the plan on the platform.
Payment stays in Stripe; Odoo only shows and links. The card says Free or
Paid. The store answer carries `price`, `plan`, `usage` and `manage_url`
per app; nothing is shown that the platform does not send. Tests: 31 passed.

## Our apps, by kind

| Kind | Apps | Price |
|---|---|---|
| Open source: Community to Enterprise level | Open Style (now Style Pro), MCP Pro Governance; coming: Sign, Accounting, Helpdesk, Advanced manufacturing | Free |
| Paid | Mail Pro | Paid |
| Lovable for Odoo | Odoo Self Learning, with telemetry and feedback to us | Free |
| Later | Identity: Zitadel as single sign-on instead of Odoo's user list | Not now |

Kind becomes the app's category in Apps, so the side panel groups them.

## Next steps (proposal)

1. **Rename Style Pro to Open Style** in the catalog (`apps/catalog.py` in
   odoo-mcp-pro-admin) and in its manifest. The module name
   `pan_style_pro` stays, so installed databases keep working.
2. **Usage and billing on the app in Odoo.** The platform already knows plan
   and usage (Mail Pro: mails a day). The store answer carries plan, usage
   and a link to change the plan; the app's page in Apps shows them.
   Payment itself stays in Stripe Checkout, opened from Odoo.
3. **Categories** from the catalog, as in the table above.

## Decided (Rutger, 2026-12-10)

- **AI Pro**: the module is open source and free; the AI it uses is paid.
  Own OpenRouter key costs nothing, our credits are paid per use. Same rule
  as the store: installing is free, the connection is what you pay for.
- **MCP Pro Governance** stays in the store, under open source.
- **Odoo's screenshots** from odoo.com are shown on the app page, with a
  link to the page they come from.
- **Outside apps (OCA and others)**: not now. Only Odoo's and ours.

Written by Rutger's AI agent (Pantalytics), not reviewed by a human.
