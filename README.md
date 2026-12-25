# Pantalytics App Store for Odoo

Install and update apps from Odoo's own Apps menu. The module `pan_apps`
adds the Pantalytics App Store to the Apps list, next to what is already
there. Install fetches the app's code onto the server and installs it in
one step. Updates arrive the same way, automatically unless you turn that
off in Apps settings.

On Odoo instances hosted by Pantalytics the server fetches the code and
pairing with your Pantalytics account happens when the instance is built.
It also runs on an Odoo you host yourself: see below.

Apps > Find More Apps searches the open store: OCA modules, apps from
apps.odoo.com and Pantalytics apps for your Odoo version, each with its
label (Pantalytics, Reviewed, OCA or Unreviewed), licence and price.
Modules already on this Odoo are marked Installed. On an Odoo hosted by
Pantalytics, Install there shows what the app takes (the repositories it
adds and the modules it installs) and installs it; an unreviewed app asks
you to confirm first. While the host adds the app, its row shows
Installing, also after a reload; if the install fails, the row says why
and offers Install again. Elsewhere, install from the Pantalytics panel (your
Odoo instance, Apps, Add app). It needs a connected Odoo.

Apps > Ideas is where your workspace proposes features for the apps every
Pantalytics customer shares, and spends its one vote a week. Each month
the three ideas with the most votes are built. Only administrators see it.

## Self-hosted Odoo

You can run the store on an Odoo you host yourself: Docker, a VPS or a
server of your own, on Odoo 18.0, 19.0 or 20.0.

**Get `pan_apps`.** Install it from apps.odoo.com, or download the zip of
the branch for your Odoo version from GitHub (`18.0`, `19.0` or `20.0`)
and put the `pan_apps` folder in your addons path. Then update the Apps
list and install Pantalytics Apps.

**Free apps need no account.** Apps > Pantalytics Apps lists our apps.
Activate on a free app (such as Open Style, or MCP Pro Governance on
Odoo 18) installs it in one step, without signing in.

**Paid apps connect once.** Activate on a paid app (such as Mail Pro)
first asks you to connect this Odoo to a Pantalytics account, for the
plan. After you approve, the install runs by itself. Later paid apps use
the same connection.

**Where the code goes.** `pan_apps` downloads each app from its public
GitHub repository, at the exact commit our catalog names, and refuses a
download that does not match. It unpacks the app into Odoo's own data
folder, `<data_dir>/addons/<version>` (in the official Docker image:
`/var/lib/odoo/addons/19.0` on Odoo 19). Odoo already has that folder on
its addons path. In Docker, keep `/var/lib/odoo` on a volume, so your apps survive a
restart and an image update.

**One database per data_dir.** Every Odoo with the same `data_dir` loads the
apps in that folder, before its own addons path. So `pan_apps` installs and
updates only when no other database uses the `data_dir`: no other folder in
`<data_dir>/filestore`, and no other Odoo database run by this Odoo
(`db_name`, or every database of its PostgreSQL user when that is not set).
Otherwise, or when it cannot tell, it changes nothing and says so; the Odoo
log names the databases. This is common where a server runs several instances
without a `data_dir` in their config, such as production next to its staging
copy. Apps that are already in a shared folder keep working, at the version
they have. A leftover filestore of a deleted database counts too: remove it.

To give a database a `data_dir` of its own, stop its Odoo, then:

1. Move `filestore/<database>` from the old `data_dir` to the new one.
2. Copy `addons` there when it has apps installed this way, and
   `pan_apps_python` for AI Pro.
3. Set `data_dir` and `db_name` in its config. For AI Pro also set
   `PYTHONPATH=<new data_dir>/pan_apps_python/<version>/<set>`.
4. Start Odoo.

The old folder stays first on the path of the Odoos that still use it: remove
an app there once none of them needs that copy. Not seen: a database that
another Odoo runs on this `data_dir` without any folder in `filestore`
(attachments kept elsewhere, restored without its filestore).

**Updates.** A new version is downloaded and installed by itself, within the
hour. When that failed, the app says why and shows Update.

**Python packages for AI Pro.** AI Pro needs Python packages Odoo does not
ship. `pan_apps` installs exactly the versions of the full lock our catalog
sends (every package and dependency pinned, with hashes) with pip, in a
process of its own, into a folder of its own,
`<data_dir>/pan_apps_python/<version>/<set>`. An app whose packages are not
such a lock is not installed. The apps of one `data_dir` share one set, the
union of what every app with packages needs (installs need a `data_dir` of
their own, see above); an app that needs a package at another version than an app
already installed is refused, and its card names the package. The pinned
versions replace some of Odoo's own (AI Pro needs a newer `cryptography`
and `pyOpenSSL`), so they must be loaded before Odoo starts importing:
`pan_apps` adds a `.pth` file, `pan_apps-<version>-<data_dir hash>.pth`,
and a small helper, `pan_apps_pth.py`, to the site-packages of the user
Odoo runs as (in the official Docker image
`/var/lib/odoo/.local/lib/python3.12/site-packages`, on the data volume).
When Python starts, they put the folder first on Python's path, but only
in an Odoo (`odoo`, `odoo-bin` or `python -m odoo`) whose data_dir is that
one (from `-D`, the config file of `-c`, `ODOO_RC` or `~/.odoorc`, or
Odoo's default); other Odoo instances and scripts of the same user are left
alone. AI Pro's card then says **Restart Odoo to finish installing AI
Pro**; after the restart the install finishes by itself within a minute.
A running Odoo never switches packages. This needs `pip` on the server;
without it, or when pip fails, the card says why. An Odoo that Pantalytics
hosts later removes the `.pth` and the folders again; restart it.

If Python does not read the user site-packages for Odoo (Odoo runs as
root, in a virtualenv, or with `PYTHONNOUSERSITE` set), or Odoo starts in a
way the `.pth` does not recognize, the card names the
folder: set `PYTHONPATH=<that folder>` for Odoo, restart it and press
Activate again.

**Odoo.sh.** Odoo.sh builds every branch from your git repository, so
code added next to it would be missing on the next build. On Odoo.sh,
add the app's repository as a git submodule of your project instead.
Activate there tells you which repository and branch to add.

**Several servers.** Not supported yet. The code lands on the disk of
the server that handled the click; other servers behind the same
database do not get it. Most self-hosted Odoos run on one server.

**Anonymous counting.** On each install and update `pan_apps` sends one
anonymous ping: a random id for this database, the app, its version and
your Odoo version. No names, no addresses, no data from your database.
It is how we count installs that come straight from GitHub. Turn off
Anonymous Usage in Settings, Pantalytics Apps.

**Moving your Odoo.** After a restore on another server or address, open
Settings, Apps and press Connect: the connection moves to the new address.
Until then the restored database is not connected, and the Odoo it came
from stays as it was. A restored database tells Pantalytics the address it
runs at, and so does Disconnect.

**An app you placed yourself.** `pan_apps` only updates folders it placed.
For another one the card links to the new version.

## Layout

| Path | What it is |
|---|---|
| `pan_apps/` | The Odoo module (technical name `pan_apps`) |
| `tools/ci_test.sh` | Installs the module on the official Odoo image and runs its tests. Docker only |
| `tools/ci_version_bump.sh` | Fails when the module changed and its version did not go up |
| `tools/e2e_self_hosted.sh` | The store on a self-hosted Odoo, end to end: the official image, a data volume, a stub platform and real downloads from GitHub. Docker and git |

## Branches

`main` is staging (Odoo 19 code). Work happens in feature branches with
a PR into `main`; staging instances follow `main`.

`18.0`, `19.0` and `20.0` are production, one per Odoo version, and are
what servers install from. `19.0` is updated only by promoting `main`;
`18.0` and `20.0` get the port of the same change. Nobody commits to a
version branch directly.

The module also runs on Odoo 18 and 20, one branch per series as Odoo's
loader requires (a `19.0.x` manifest is not installable on 18 or 20). The
port carries the series' version and only what that series needs:
`_sql_constraints` and `groups_id` on 18, `ir.access.csv` and the typed
`ir.config_parameter` getters on 20, and an anchor or two in the Apps
kanban. `tools/ci_test.sh` takes the Odoo image from the manifest's series.

## Release gate

Every Pantalytics Odoo app runs the same check on its pull requests, through
`.github/workflows/release-gate.yml`. A host can bring new code without
upgrading the database, and it upgrades next to a server that is in use. So
the check does two things.

**It reads the change** (`tools/release_gate.py`):

1. Raise the `version` of every module you touch, within the same Odoo series.
   Do not rename or remove a module that databases still have.
2. A new column on a model the module does not define (`res.partner`,
   `ir.module.module`) is `prefetch=False`, so an Odoo that missed the upgrade
   keeps working. A higher version does not replace this: with an ordinary
   column CloudPepper skips the upgrade, version or not. A field that already
   exists there: end its first line with `# release-gate: existing column`.
3. A new column with a default or a stored compute is created in a pre-migrate,
   on such a model, and on the module's own tables when it has a cron. Filling
   it during the upgrade fails as soon as a cron writes the same rows.
4. Cron records are in a `noupdate="1"` block. Rewriting a cron that is running
   aborts the upgrade. To change one, use a migration.
5. A migration is in a folder this upgrade runs: above the old version, up to
   the new one.
6. An existing field keeps its type. Add a new field and move the data.

**It tries the release** (`tools/release_run.sh`, Odoo Community in Docker):
the old version is installed, the new code starts on that database, and the
upgrade runs while contacts are written and the module's crons are busy. Then
it signs in and opens contacts, users, apps, settings and the module's own
records, and does the same in a real browser: a script that breaks leaves a
white screen while the server reports nothing. Sign-in and reading must work before the upgrade; everything must
work after it. What stops working only in between is a warning: prefer adding
a column in one release and using it in the next.

Not covered: modules that need Odoo Enterprise or an app from a private
repository (the check says so), screens other than the first one and
contacts, and data that only a customer has.

Each rule comes from an outage repeated on a test database (2026-12-25).

In another app's repository:

```yaml
name: Release gate
on: pull_request
permissions:
  contents: read
jobs:
  release-gate:
    uses: pantalytics/odoo-pantalytics-app-store/.github/workflows/release-gate.yml@main
```

A workflow that pushes a release branch itself, without a pull request, runs the
gate first and names that branch: `with: {base: '19.0'}`.

A change to the gate reaches every app as soon as it is on `main` here.

## License

LGPL-3.0. See `LICENSE`. LGPL rather than AGPL so that apps under another
licence can depend on `pan_apps` (decided 2026-12-10,
`docs/plans/pan-apps-as-base.md`).
