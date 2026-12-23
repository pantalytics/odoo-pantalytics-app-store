# Per-person sign-in: your own Pantalytics Account and GitHub

Design: canvas "Pantalytics Apps: sign in from the avatar menu" (screens 3 and 4).
Platform side: `pantalytics/odoo-mcp-pro-admin`, same branch name.

## Goal

Every Odoo administrator signs in with their own Pantalytics Account, from
the avatar menu: Preferences, tab
Pantalytics. An implementation partner signs in with their partner account
and approves for the customer, so the work does not stop when one person
leaves (continuity).

## Decision (16 Dec)

GitHub is the company's: one connection per workspace (the GitHub
organization), so it keeps working when the administrator who connected it
leaves. Who connected it is recorded, it does not gate access. The
Pantalytics Account stays per person.

## Decision (16 Dec, later): where each row is

What is the company's is in Settings, what is the person's is under the
avatar. Settings, Pantalytics Apps has Pantalytics (this Odoo's connection)
and GitHub above its switches; Preferences, tab Pantalytics has only the
Pantalytics Account. This replaces the two rows under Done below.

The Pantalytics row names the workspace where a signed entitlement does
(Mail Pro's today). The platform does not send `workspace_name` in
`pan_apps`' own entitlement yet; until then the row says Connected.

## Done

- Preferences, tab Pantalytics (administrators only) shows two rows:
  Pantalytics Account (Not Signed In / the person's name) and GitHub
  (Not Connected / Connected). Odoo's own user menu is not changed.
- Signing in pairs this Odoo instance when it is not paired yet, and gives
  the person a personal key. A paired instance only adds the person.
- Settings, Pantalytics Apps keeps Anonymous Usage. (Automatic Updates: always on, no switch, since 1.21.0.)
  The workspace row and the GitHub row are gone.
- Add from GitHub: a public repository works for any administrator; a
  private one uses the GitHub that the signed-in person connected, and
  otherwise says "Connect GitHub in Preferences, tab Pantalytics" with a link.
- A partner administrator (workspace_links) can sign in and is admitted like
  the customer's own administrator.
- Tests on Odoo 18, 19 and 20 and in the platform; both sides merged and
  promoted.

## Contract (module and platform)

The installation key stays what it is: one per Odoo instance, the Bearer of
every call. A person adds a second header.

1. `POST /api/v1/apps/person/start` (Bearer installation key), body
   `{db_uuid, module_version}` -> `{status: "started", user_code, device_token,
   verify_url, verify_url_complete, expires_at, interval_seconds}`. Same
   device flow as `link/start`, 15-minute TTL.
2. The approval page (`/admin/person?code=...`): sign in, then allowed only
   for an administrator of the installation's workspace, partner
   administrators included (apps/owner.py rules). Approve mints a person key
   for (installation, sub).
3. `POST /api/v1/apps/person/poll` `{device_token}` -> `{status: "pending"}` or
   `{status: "approved", person_key, name, email}` once.
4. Pairing (`link/poll`) answers `person_key, name, email` too: the approver
   of a pairing is signed in at once.
5. Every later call may carry `X-Pantalytics-Person: <person_key>`. The
   platform admits the person only while they are still an administrator of
   the workspace (checked per call). An unknown or revoked person key is
   ignored, never a refusal of the call: the installation keeps working.
6. `/api/v1/apps/state` with a person: `person: {name, email}`,
   `github` and `github_url` for that person (GitHub installations they
   linked). Without a person: `person: null`, `github: "not_connected"`.
7. `/api/v1/apps/repo/add`: a private repository uses the installations the
   person linked (`github_installations.linked_by_sub`); without a person or
   without their GitHub, the refusal `github_not_connected` with its own
   sentence.
8. `POST /api/v1/apps/person/sign_out` revokes the person key.

## Open

- Which other approvals the partner should give from Odoo (paid apps from
  Find More Apps go through the platform's page today, where partner
  administrators already count as administrators).
