# Pantalytics App Store for Odoo

Install and update apps from Odoo's own Apps menu. The module `pan_apps`
adds the Pantalytics App Store to the Apps list, next to what is already
there. Install fetches the app's code onto the server and installs it in
one step. Updates arrive the same way, automatically unless you turn that
off in Apps settings.

On Odoo instances hosted by Pantalytics the server fetches the code and
pairing with your Pantalytics account happens when the instance is built.
It also runs on an Odoo you host yourself: see below.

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

**Updates.** With Automatic updates on (Apps settings) a new version is
downloaded and installed by the daily sync. With it off, the app shows
Update.

**Python packages for AI Pro.** AI Pro needs Python packages Odoo does not
ship. `pan_apps` installs the versions our catalog pins with pip, in a
process of its own, into a folder of its own,
`<data_dir>/pan_apps_python/<version>/<set>`. The pinned versions replace
some of Odoo's own (AI Pro needs a newer `cryptography` and `pyOpenSSL`),
so they must be loaded before Odoo starts importing: `pan_apps` adds a
`.pth` file to the site-packages of the user Odoo runs as (in the official
Docker image `/var/lib/odoo/.local/lib/python3.12/site-packages`, on the
data volume), which puts the folder first on Python's path when Python
starts. AI Pro's card then says **Restart Odoo to finish installing AI
Pro**; after the restart the install finishes by itself within a minute.
A running Odoo never switches packages. This needs `pip` on the server;
without it, or when pip fails, the card says why.

If Python does not read the user site-packages for Odoo (Odoo runs as
root, in a virtualenv, or with `PYTHONNOUSERSITE` set), the card names the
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
Anonymous usage in Settings, Pantalytics Apps.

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

## License

AGPL-3.0. See `LICENSE`.
