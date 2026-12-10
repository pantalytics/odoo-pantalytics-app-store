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

## Share usage counts with Pantalytics

Off until an administrator turns it on in Settings, Pantalytics Apps. Once
a day this Odoo then sends one message with these keys and nothing else:

| Key | What it is |
|---|---|
| `schema` | Always `1` |
| `db_uuid` | This database's uuid, the one it is connected with |
| `odoo_version` | For example `19.0` |
| `edition` | `community` or `enterprise` |
| `country_code` | The main company's country, for example `NL`, or empty |
| `internal_users_bucket` | The number of internal users as a range |
| `modules` | Each installed module's technical name and version |
| `model_counts` | For each of these tables that exists here, its number of records as a range: `res.partner`, `crm.lead`, `sale.order`, `purchase.order`, `account.move`, `stock.picking`, `mrp.production`, `project.task`, `helpdesk.ticket`, `hr.employee`, `fsm.order`, `dms.file`, `sign.oca.request`, `pan.mail.mailbox`, `pan.mail.account`, `pan.fsm.photo` |

A range is one of `0`, `1-10`, `11-100`, `101-1000`, `1001-10000`,
`10000+`. It never sends names, logins or what is in a record.

Pantalytics keeps the latest message only. Turning the switch off deletes
it at once, and so does disconnecting the Odoo. The counts come back to
every customer as comparisons ("companies like yours on Odoo 19 Community
run these apps"), and a comparison never shows a group of fewer than 5
companies. A copy of the database (neutralized, or a staging copy) sends
nothing.

## Layout

| Path | What it is |
|---|---|
| `pan_apps/` | The Odoo module (technical name `pan_apps`) |
| `tools/ci_test.sh` | Installs the module on the official Odoo image and runs its tests. Docker only |
| `tools/ci_version_bump.sh` | Fails when the module changed and its version did not go up |

## Branches

`main` is the source. `19.0` is the release branch for Odoo 19 and is
what servers install from. A release is a PR from `main` into `19.0`.

## License

AGPL-3.0. See `LICENSE`.
