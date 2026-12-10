# A curated store in Odoo's own Apps

Status: draft 2026-12-10, goal stated by Rutger, defaults below are
proposals until he answers the open questions.

## Goal

Odoo's Apps menu works like the Apple App Store: one place to find, install
and update every app. It holds Odoo's own apps and a small selection of other
apps that we checked. Few apps, all of them good.

## Done when

- A customer on our hosting finds an app by searching in Apps, opens a page
  with what it does, and installs it with one click. No git, no server.
- Every app that is not Odoo's own carries "Checked by Pantalytics" and
  passed the gate below, for the version that is offered.
- An update reaches a customer only after it passed the same gate.
- 10 of our own customers installed a checked app without help (the exit of
  phase A in the multiplayer plan).

## What exists today

- `pan_apps` puts our own 5 apps (Mail Pro, Governance, Style Pro, Self
  Learning, AI Pro) in Odoo's Apps; Install and Update go through the
  platform and the hosting agent.
- The catalog is a hardcoded list in `apps/catalog.py` of
  odoo-mcp-pro-admin. No other source, no review record, upstream head is
  what gets installed.
- Odoo's own apps are already in Apps, as Odoo shows them.

## Design (proposal)

**Three kinds of app, one list.**

| Kind | Example | Who checks | Updates |
|---|---|---|---|
| Odoo | CRM, Sales, Inventory | Odoo | With Odoo itself |
| Pantalytics | Mail Pro, Style Pro | We build it | Our release branch |
| Checked | OCA `helpdesk_mgmt`, `dms`, `auditlog` | Our gate | Pinned commit, we release |

**The gate** (an app and every update of it):
1. Licence is open source (AGPL, LGPL, MIT); the code is public.
2. Installs and its own tests pass on a clean Odoo 19 Community.
3. Upgrades cleanly on a staging copy of a real customer database.
4. Security scan passes: no undeclared outbound calls, no `sudo()` on
   user input, no `eval` of data.
5. Maintained: a commit in the last 12 months and a named maintainer.
6. Re-checked every year; one switch withdraws an app from every Odoo.

We pin each checked app to a commit. Upstream changes never reach a customer
on their own: the WordPress backdoors of 2024 and 2026 came in through
ordinary plugin updates.

**The selection.** Start with about 10 apps where demand is proven
(research note "Odoo app demand and willingness to pay", 2026-12-10):
helpdesk, document management, access rights and audit, financial reports,
dashboards. Each one gets a page: what it does, screenshots, who made it,
"Checked by Pantalytics".

**In Odoo's Apps.** A filter "Checked by Pantalytics" next to Odoo's own
filters, the badge on the card, a featured row on top. Search stays Odoo's.

## Phases

1. Gate as a script plus a review record per app version, in the platform.
2. Catalog moves from code to data (app, repo, pinned commit, review).
3. First 10 checked apps, OCA only.
4. Store pages and the filter in `pan_apps`.

## Open questions (default in brackets)

1. Outside apps: OCA only at first, or other vendors too? (OCA only)
2. Odoo's own apps: show all, or hide some? (Show all, as Odoo does)
3. Paid outside apps and a revenue share? (Later, phase C of the
   multiplayer plan)
4. Where this plan lives? (odoo-mcp-pro-admin `docs/plans/`, next to
   `app-store.md`; this file moves there)

Written by Rutger's AI agent (Pantalytics), not reviewed by a human.
