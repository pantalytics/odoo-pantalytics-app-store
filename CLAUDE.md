# odoo-pantalytics-app-store

The Pantalytics App Store inside Odoo: the module `pan_apps`. Its platform
side (pairing, the store's catalog, install and update through the hosting
agent) lives in `pantalytics/odoo-mcp-pro-admin`: `apps/pan_apps.py`,
`apps/pan_apps_store.py` and `hosting_agent/`. A change to what the module
sends or expects is a change in both repositories.

## Branches

Release route as in our other app repos (vault `💻 Product/Infra/Release route per kind of project`):

- `main` is **staging** (Odoo 19 code). Work in feature branches, PRs go to `main`.
  Staging instances on Cloudpepper follow `main`.
- `18.0`, `19.0` and `20.0` are **production**, one per Odoo version. `19.0` is
  updated only by promoting `main`; `18.0` and `20.0` carry the port of the same
  change to that version. Never commit to a version branch directly.
- **18, 19 and 20 are released together, on the same `x.y.z`.** After a change
  is on `main`: port it, merge the ports to `18.0` and `20.0`, then promote
  `main` to `19.0` last. CI on that last PR fails while one of them is behind
  (`tools/ci_series_level.sh`).
- CI picks the Odoo image from the manifest's `version`, so the same
  `tools/ci_test.sh` tests every branch on its own Odoo.

## Checks

```bash
tools/ci_test.sh                                  # the module's tests in a real Odoo (odoo:<manifest series>)
BASE_REF=origin/main tools/ci_version_bump.sh     # version bump on a change
tools/ci_series_level.sh                          # 18.0 and 20.0 carry this version
pipx run ruff check . && pipx run ruff format --check .   # or any ruff
```

Behind a registry rate limit, point the images elsewhere:
`ODOO_IMAGE=mirror.gcr.io/library/odoo:19.0 PG_IMAGE=mirror.gcr.io/library/postgres:16`.

The ports to Odoo 18 and 20 are branches of their own (README, Branches):
the same script runs there and picks `odoo:18.0` or `odoo:20.0` from the
manifest.

The official image has no Chrome, so in CI the browser tours skip. Run a port
once on an image with Chrome (`ODOO_IMAGE=`) and run
`tools/e2e_mail_pro_activate.sh`: a renamed slot, icon or import on another
Odoo shows only there.

## Upgrades run next to live crons

- Bump `version` in `pan_apps/__manifest__.py` on every change to the module.
  Without a higher version no host runs `-u`.
- A new stored field with a default on a table a cron writes: create the
  column in a pre-migrate (`ALTER TABLE t ADD COLUMN IF NOT EXISTS c <type>
  DEFAULT <value>`).
- Crons live in `<data noupdate="1">`. CloudPepper runs `-u` next to the live
  crons; an upgrade that rewrites a cron which just ran fails with "could not
  serialize access", and CloudPepper restarts on the new code anyway. Change a
  cron in a migration script, not in the XML.

Full rule: vault `💻 Product/Odoo/Technical/Custom module conventies.md`.

## Conventions

- English for code, commits and docs. No em-dashes in user-facing text.
- Public repository: no customer names, addresses or other PII.
