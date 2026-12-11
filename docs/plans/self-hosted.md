# The store on a self-hosted Odoo

Status: proposal (2026-12-11), not built.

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
5. A tampered package is refused, and the refusal is shown on the card.
6. The same works on 18.0 and 20.0.

This is an end-to-end test in `tools/`, run in CI on every version branch.

## How

**Where the code goes.** Odoo always has a folder of its own on the
addons path: `<data_dir>/addons/<series>` (`tools.config.addons_data_dir`).
Odoo creates it, its user can write it, and in Docker it lives on the data
volume, so it survives a restart and an image update. `pan_apps` unpacks an
app there, refreshes the module list and installs it. No restart is needed
for a single server. Python is loaded from disk by each worker when the
registry reloads.

**Where the code comes from.** The platform serves a package per app and
series: a zip of the module folder at the head of the version branch, plus
the app's dependencies from our catalog (the OCA repositories Open
Accounting needs). It also serves the zip's SHA-256, signed with the
Ed25519 key `pan_apps` already ships for the entitlement. `pan_apps`
installs only a package whose signature checks out. Free apps need no
key to download. Paid apps need the link's key.

**Which path.** If the platform knows this Odoo as hosted by us or
Cloudpepper, the install goes the current way: the provider attaches the
repository. Otherwise `pan_apps` downloads the package itself. Odoo.sh is
refused with an explanation: its builds wipe the data folder, so code
belongs in the project's git repository there.

**Updates.** Same package, newer version. With Automatic updates on, the
daily sync downloads it, swaps the folder and runs the module upgrade. The
old folder is kept until the upgrade succeeds, and put back when it fails.

**How people get `pan_apps`.** A free listing on apps.odoo.com (for 18.0,
19.0 and 20.0), and the zip from GitHub. The listing is also our door for
people who look for Odoo apps there.

## Open questions (default in bold)

1. Package source: **the platform serves signed zips** (it can count
   installs and sign), or straight from GitHub releases.
2. Anonymous installs of free apps: **count them by download, no personal
   data**, or not at all.
3. Odoo.sh: **refuse with an explanation**, or support through the
   project's git repository.
4. Apps that need extra Python packages: **refuse with the package name**,
   or try `pip install`.
5. Several Odoo servers behind one load balancer: **not supported at the
   start; say so in the README**.
6. `pan_apps` on apps.odoo.com: **yes, free, for 18.0, 19.0 and 20.0**.

## Work

- `pan_apps`: download, verify and unpack into the data folder; install and
  update from there; Odoo.sh check; card errors. All three branches.
- Platform (`odoo-mcp-pro-admin`): the package endpoint, signing, the
  catalog's dependencies per app, the hosted-or-not answer in the catalog.
- An end-to-end test with Docker, and the README for self-hosters.
- The apps.odoo.com listing.
