# pan_apps as the base of every Pantalytics app

Status: agreed (2026-12-10), not built.

## Goal

`pan_apps` is the one module that connects an Odoo database to Pantalytics.
Every Pantalytics app depends on it, Mail Pro first. It does:

- **Sign-in**: pairing, the key, the copy check. Done once per database,
  not once per app.
- **Usage**: each installed app reports what it used. One heartbeat a day
  carries all of it.
- **Entitlement and billing**: the signed answer says per app what this
  database may do (plan, limits, valid until). The platform decides and
  bills. The app only reads the answer.
- **The app store**: Pantalytics apps are installed and updated from Odoo's
  own Apps menu, next to Odoo's apps. There is no separate store page and
  no install step on our website. Where Pantalytics hosts the server, Install
  fetches the code and installs it in one step. Elsewhere (Odoo.sh,
  self-hosted) the Apps entry says where the code comes from: the Odoo Apps
  store or the git repository. That is the one way to get an app, and every
  setup route starts there.

Done when Mail Pro has no pairing, heartbeat or entitlement code of its own,
reads its entitlement from `pan_apps`, and a database that was paired through
Mail Pro stays paired after the upgrade without anyone pressing Connect.

## Why one module

The pairing exists twice today: `pan_apps/models/link.py` and
`pan_mail_pro/models/pan_mail_license.py` (about 1,500 lines). Each new app
would add a third copy, and every copy pairs, heartbeats and bills on its
own. The heartbeat is also the one place that can report usage per database,
which billing needs.

## What changes

### In pan_apps

1. **It installs everywhere.** It must install on Odoo.sh, in the Odoo Apps
   store and self-hosted, not only on our servers. Install and update stay
   behind the platform's `not_hosted` answer. Nothing else in the module may
   assume we host the server.
2. **Licence LGPL-3, not AGPL-3.** Apps under another licence (Mail Pro is
   Elastic 2.0) must be able to depend on it, and the Odoo Apps store has to
   accept the dependency. We hold the copyright, so this is our call.
3. **A registry of apps.** An app registers with a code (`mail_pro`) and two
   hooks:
   - `_pan_usage()` returns what it used since the last heartbeat, as
     counts, with no addresses or names;
   - `_pan_report()` returns its error codes and setup state.
4. **One heartbeat, a section per app.** The body sends `apps: {code:
   {version, usage, report}}`. The signed answer returns `apps: {code:
   {plan, limits, valid_until, ...}}`. An app reads
   `env['pan.apps.link'].entitlement('mail_pro')`.
5. **Credentials encrypted at rest.** The key and device token are stored
   encrypted, with the same copy gate Mail Pro has (`decrypt_link_secret`).
   That moves from Mail Pro into `pan_apps`.
6. **Copy check in one place.** `is_copy()` (neutralized, or staging per
   the platform) becomes the one answer every app asks.

### In Mail Pro

- `depends` gains `pan_apps`.
- `pan.mail.license` shrinks to a reader: `sync_allowed()`, `mail_usage()`
  and the inbox gate read `pan_apps`' entitlement for `mail_pro`.
- The Pantalytics Account row in the settings card opens `pan_apps`'
  connection.
- **Migration**: the pre-migrate copies the key, the device token and the
  last entitlement from `pan_mail_license` into `pan_apps_link`, as
  ciphertext and without decrypting. The upgrade sends no new pairing and
  needs no clicks.

### On the platform (odoo-mcp-pro-admin)

- The heartbeat accepts the `apps` section and answers per app.
- One key per database, not per app. A Mail Pro key that already exists
  becomes the database's key.
- Usage per app lands in the place billing reads (Stripe metering).

## Order

1. Platform: heartbeat with `apps`, still accepting the old bodies.
2. pan_apps: LGPL, installs everywhere, registry, encryption, `entitlement()`.
   Tested on the community image with `--mode=module-only`.
3. Mail Pro: depends on pan_apps, migration, remove its own pairing. Test the
   upgrade from the last release on a paired database.
4. The next app is built on it from the start.

## Decisions (Rutger, 2026-12-10)

- pan_apps is both things at once: the base every app depends on, and the
  app store inside Odoo. Apps are installed from Odoo's Apps menu, not from
  a separate store.
- pan_apps is licensed LGPL-3.
- One key per database, not one per app.
- A database pays per app. The platform decides and bills, and the module
  only reads the answer.
- The name stays `pan_apps`.
