# The store on a self-hosted Odoo

Status: agreed (2026-12-11). The `pan_apps` side for 19.0 is built (19.0.1.6.0), and ported to 18.0 (18.0.1.6.0); platform and the 20.0 port are open.

On 18.0 the code differs where Odoo does: no `Manifest` class (`get_module_path`, `get_manifest` and `_get_manifest_cached`), `MetaModel.module_to_models`, and `ir.cron._process_job(db, cron_cr, job)` commits the job's cursor itself, so the store's work runs right after `super()` instead of in a post-commit hook.

## Goal

Anyone who runs Odoo themselves (Docker, a VPS, a server of their own) can
install `pan_apps` and then install and update our apps from Odoo's Apps,
the same as on our hosting. Free apps need no Pantalytics account. Paid apps
(Mail Pro) ask to connect once, for the plan.

Today `pan_apps` installs an app by asking the platform, which puts the code
on the server through the hosting provider (Cloudpepper, our own agent). A
self-hosted Odoo has no provider the platform can reach, so Activate has
nowhere to go.

## Done when

On the official `odoo:19.0` image with a data volume, no Pantalytics
account and only `pan_apps` added:

1. Apps > Pantalytics Apps shows the ready apps.
2. Activate on Open Style installs it in one step, without a sign-in.
3. Activate on Mail Pro asks to connect, then installs.
4. A newer release of Open Style arrives through Automatic updates, or
   through Update when that is off.
5. A download that is not the commit the catalog names is refused, and
   the refusal is shown on the card.
6. AI Pro installs its Python packages and then itself.
7. The same works on 18.0 and 20.0.

This is an end-to-end test in `tools/`, run in CI on every version branch.

## How

**Where the code goes.** Odoo always has a folder of its own on the
addons path: `<data_dir>/addons/<series>` (`tools.config.addons_data_dir`).
Odoo creates it, its user can write it, and in Docker it lives on the data
volume, so it survives a restart and an image update. `pan_apps` unpacks an
app there, refreshes the module list and installs it. No restart is needed
for a single server. Python is loaded from disk by each worker when the
registry reloads.

**Where the code comes from.** Straight from GitHub: all our app
repositories are public. The catalog names, per app and series, the
repository, the commit and the module folders, plus the OCA repositories
and modules the app needs. `pan_apps` downloads the archive of exactly
that commit over HTTPS (`codeload.github.com`) and checks the commit in
the archive. The platform only says which commit; it serves no code. Paid
apps are public code too: the plan is enforced by the signed entitlement,
not by hiding the code.

**Which path.** If the platform knows this Odoo as hosted by us or
Cloudpepper, the install goes the current way: the provider attaches the
repository. Once hosted, an Odoo stays on that path until the platform,
while connected, says `hosted: false` and no other addons path has our
apps. A link that exists but is no longer active (revoked, refused,
another database) installs nothing and asks to connect again; a connected
Odoo whose hosting is not known yet (the first read of the store failed)
waits on Installing while the cron reads the store again. Otherwise
`pan_apps` downloads the code itself, only from repositories of
`pantalytics` or `OCA`. On Odoo.sh it
shows how to add the repository as a git submodule instead: Odoo.sh
builds every branch (staging, dev) from the project's git repository in a
fresh container, so code put next to it is missing there and the build
fails on a module it cannot find.

**Python packages.** Only AI Pro needs packages Odoo does not ship
(`pydantic-ai-slim`, `markdown2`). The platform sends, per series, the full
hashed lock of them; `pan_apps` installs exactly it with `pip install
--target <data_dir>/pan_apps_python/<series> --no-deps --only-binary=:all:
--require-hashes -r <lock>`, a folder of its own that it puts at the front
of `sys.path`, at load and right after pip runs. The lock overrides Odoo's
own packages, and must: Debian's older `typing_extensions`, `cryptography`
and `pyOpenSSL` would shadow what `pydantic-ai-slim` needs. Odoo imports
those before any addon loads, so `pan_apps` also forgets every module the
folder provides that was imported from elsewhere (and its submodules), at
load and after pip: the next import takes ours. It refuses, with pip's last
error lines on the card, when pip is not there or fails.

**Counting.** An anonymous ping on install and update: a random id for
this database, the app and the version. No personal data, and an off
switch in Settings. Without it GitHub downloads cannot be counted.

**Several servers.** Not supported at the start: the code lands on the
disk of the server that handled the click, the others do not have it. The
README says so; most self-hosters run one server.

**In the cron, one at a time.** Activate and Update only queue the work;
the card says Installing. Right after the store's cron job, in the cron
process (an install inside the job would wait on the job's own ir_cron
row), `pan_apps` downloads, runs pip, swaps the folders and installs or
upgrades, holding a lock file in the staging folder, and only when Odoo has
no other module operation pending and no scheduled action running. A swap
a killed process left half done is put back before the next one and when
`pan_apps` loads.

**Several databases, one folder.** The databases of a server share the
addons folder. Each keeps the commit it is at per module
(`pan_apps.db_commit.<module>`); when another database updated the code on
disk, the cron upgrades this one to it, whatever its Automatic updates
switch says. Every Odoo process clears Odoo's manifest cache and forgets
the Python of an updated module before it builds a registry, so workers
load the new code. A dependency another app placed is not replaced.

**Updates.** Same package, newer version. With Automatic updates on, the
daily sync downloads it, swaps the folder and runs the module upgrade. The
old folder is kept until the upgrade succeeds, and put back when it fails.

**How people get `pan_apps`.** A free listing on apps.odoo.com (for 18.0,
19.0 and 20.0), and the zip from GitHub. The listing is also our door for
people who look for Odoo apps there.

## Decisions (2026-12-11)

1. Code comes straight from GitHub, at the commit the catalog names.
2. Anonymous count by ping, off switch in Settings.
3. Odoo.sh: explain the git submodule, do not install.
4. Python packages: install pinned versions into a folder of our own.
5. Several servers: not supported at the start, said in the README.
6. `pan_apps` on apps.odoo.com: free, for 18.0, 19.0 and 20.0.

## Work

- `pan_apps`: download, check and unpack into the data folder; Python
  packages; install and update from there; Odoo.sh help; anonymous ping;
  card errors. All three branches.
- Platform (`odoo-mcp-pro-admin`): commit, module folders, OCA modules
  and pinned Python packages per app and series in the catalog; the
  hosted-or-not answer; the anonymous ping endpoint.
- An end-to-end test with Docker, and the README for self-hosters.
- The apps.odoo.com listing.

## Contract (pan_apps and platform)

The public catalog (`GET /api/v1/apps/catalog`) and the state answer
(`/api/v1/apps/state`) get, per app, a `source` and a `paid` flag:

```json
{
  "key": "style_pro", "module": "pan_style_pro", "paid": false,
  "source": {
    "repo": "https://github.com/pantalytics/odoo-style-pro",
    "commits": {"18.0": "<40-hex sha>", "19.0": "<sha>", "20.0": "<sha>"},
    "requires": [
      {"repo": "https://github.com/OCA/sign", "commits": {"19.0": "<sha>"}}
    ],
    "python": {"19.0": ["markdown2==2.5.3 --hash=sha256:<64 hex>"]},
    "python_lock": true
  }
}
```

- `commits` is the head of each version branch, read from GitHub and
  cached; a series without a branch is left out (the app is then not
  offered on that series).
- `requires`: OCA (or other) repositories the app's modules depend on.
  `pan_apps` takes from the app's archive and the required archives the
  app's module plus every module in its `depends` closure that Odoo does
  not have yet, and nothing else.
- `repo` and every `requires` repository: GitHub, owner `pantalytics` or
  `OCA`; anything else is refused.
- `python`: per series, the full lock of the app's Python packages, one
  `name==version --hash=sha256:<hex>` line per package (`{}` for most
  apps; a series not in it installs nothing). `python_lock: true` says the
  lines are the full lock: pip installs exactly them (`--no-deps
  --require-hashes`). A flat list of `name==version` pins without
  `python_lock` is still taken, with dependencies.
- `paid`: true when the app needs a plan (Mail Pro, AI Pro, Self
  Learning). Paid apps connect first, then install the same way.

The state answer also gets a top-level `"hosted": true|false`: true when the
platform can put code on this Odoo through a provider (our agent,
Cloudpepper). Then `pan_apps` keeps the current install path. Otherwise, and
for any Odoo that is not connected, `pan_apps` installs itself.

Anonymous count: `POST /api/v1/apps/ping`, no key,
`{"id": "<uuid4 per database>", "app": "<key>", "version": "<module
version>", "series": "19.0", "event": "install"|"update"}`, answers 204,
rate-limited per id, stores counts only.

On this Odoo: the code goes to `<addons_data_dir>/<module>` (one folder per
module), the installed commit in `<module>/.pan_commit`; Python packages to
`<data_dir>/pan_apps_python/<series>`, put on `sys.path` when `pan_apps`
loads. Where a module came from is in `<module>/.pan_source` (repository,
series, the app that placed it). Odoo.sh is known by the `ODOO_STAGE`
environment variable (dev, staging or production, per the Odoo community
forum; Odoo's documentation does not list it) or by its layout,
`/home/odoo/src/odoo` next to `/home/odoo/data`.
