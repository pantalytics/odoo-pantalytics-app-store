# Pantalytics App Store for Odoo

Install and update apps from Odoo's own Apps menu. The module `pan_apps`
adds the Pantalytics App Store to the Apps list, next to what is already
there. Install fetches the app's code onto the server and installs it in
one step. Updates arrive the same way, automatically unless you turn that
off in Apps settings.

It runs on Odoo instances hosted by Pantalytics, where the server can fetch
code. Pairing with your Pantalytics account happens when the instance is
built.

Apps > Ideas is where your workspace proposes features for the apps every
Pantalytics customer shares, and spends its one vote a week. Each month
the three ideas with the most votes are built. Only administrators see it.

## Layout

| Path | What it is |
|---|---|
| `pan_apps/` | The Odoo module (technical name `pan_apps`) |
| `tools/ci_test.sh` | Installs the module on the official Odoo image and runs its tests. Docker only |
| `tools/ci_version_bump.sh` | Fails when the module changed and its version did not go up |

## Branches

`main` is the source. `19.0` is the release branch for Odoo 19 and is
what servers install from. A release is a PR from `main` into `19.0`.

The module also runs on Odoo 18 and 20, one branch per series as Odoo's
loader requires (a `19.0.x` manifest is not installable on 18 or 20). The
port carries the series' version and only what that series needs:
`_sql_constraints` and `groups_id` on 18, `ir.access.csv` and the typed
`ir.config_parameter` getters on 20, and an anchor or two in the Apps
kanban. `tools/ci_test.sh` takes the Odoo image from the manifest's series.

## License

LGPL-3.0. See `LICENSE`. LGPL rather than AGPL so that apps under another
licence can depend on `pan_apps` (decided 2026-12-10,
`docs/plans/pan-apps-as-base.md`).
