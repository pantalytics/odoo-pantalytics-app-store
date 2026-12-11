# SPDX-License-Identifier: AGPL-3.0-or-later
# Put in front of every step: `cat _prelude.py <step>.py | odoo shell -d e2e`.
# `env` is the shell's. A step ends with done(), which commits and prints
# the marker the script looks for; anything else is a failure.
import os
from pathlib import Path

from odoo.modules import module as odoo_module
from odoo.tools import config

SERIES = os.environ["E2E_SERIES"]
DATA_ADDONS = Path(config.addons_data_dir)
# The free app the script picked for this series, and its store key.
FREE, FREE_KEY = os.environ["E2E_FREE"], os.environ["E2E_FREE_KEY"]
MAIL = "pan_mail_pro"
AI = os.environ.get("E2E_AI") or None  # pan_ai_pro, when it has this series

Module = env["ir.module.module"]


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print(f"  ok: {message}")


def module(name):
    record = Module.search([("name", "=", name)])
    check(len(record) == 1, f"{name} has one module record")
    return record


def pan_commit(name):
    path = DATA_ADDONS / name / ".pan_commit"
    return path.read_text().strip() if path.exists() else None


# Odoo 19 and later have Manifest; 18 has get_manifest / get_module_path.
def addon_dir(name):
    """The folder Odoo loads the module from, or None."""
    if hasattr(odoo_module, "Manifest"):
        manifest = odoo_module.Manifest.for_addon(name, display_warning=False)
        return Path(manifest.path) if manifest else None
    path = odoo_module.get_module_path(name, display_warning=False)
    return Path(path) if path else None


def manifest_version(name):
    if hasattr(odoo_module, "Manifest"):
        manifest = odoo_module.Manifest.for_addon(name, display_warning=False)
    else:
        manifest = odoo_module.get_manifest(name)
    return manifest and manifest.get("version")


def set_param(key, value):
    """Odoo 20 has set_str; 18 and 19 set_param."""
    params = env["ir.config_parameter"].sudo()
    if hasattr(params, "set_str"):
        return params.set_str(key, value)
    return params.set_param(key, value)


def not_connected():
    link = env["pan.apps.link"].current()
    return not link or link.status != "active"


def read_store():
    """What Apps does for an Odoo that is not connected: read the catalog."""
    Module._pan_read_catalog()


def update(record):
    """E2E_HOW=auto: what the store's cron does with Automatic updates on.
    E2E_HOW=button: Update on the app's card."""
    if os.environ.get("E2E_HOW") == "auto":
        return Module._pan_self_work(auto_update=True)
    return record.action_pan_update()


def settle(ready, rounds=5):
    """Until ready(): run pan_apps' scheduled actions, as Odoo's cron would.
    An install or update the store hands to a cron job lands this way; one
    that ran at once is ready already and runs nothing."""
    data = env["ir.model.data"].sudo()
    crons = (
        env["ir.cron"]
        .sudo()
        .browse(
            data.search(
                [("module", "=", "pan_apps"), ("model", "=", "ir.cron")]
            ).mapped("res_id")
        )
    )
    for _round in range(rounds):
        env.invalidate_all()
        if ready():
            return True
        for cron in crons.exists():
            print(f"  running the scheduled action {cron.cron_name}")
            cron.method_direct_trigger()
            env.cr.commit()
    env.invalidate_all()
    return ready()


def archives_from_git():
    """E2E_ARCHIVES_FROM_GIT: serve the codeload archives the script built
    with `git archive` (in /e2e-archives) instead of downloading them."""
    import io

    from odoo.addons.pan_apps.models import self_install

    folder = Path("/e2e-archives")
    real_get = self_install.requests.get
    if getattr(real_get, "e2e_from_git", False):
        return

    class Answer:
        def __init__(self, data):
            self.status_code, self.headers, self._data = 200, {}, data

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def iter_content(self, chunk_size):
            stream = io.BytesIO(self._data)
            while chunk := stream.read(chunk_size):
                yield chunk

    def get(url, *args, **kwargs):
        prefix = "https://codeload.github.com/"
        if url.startswith(prefix):
            _owner, repo, _zip, commit = url[len(prefix) :].split("/")
            path = folder / f"{repo}-{commit}.zip"
            if path.exists():
                print(f"  (archive of {repo} {commit[:12]} built from git)")
                return Answer(path.read_bytes())
        return real_get(url, *args, **kwargs)

    get.e2e_from_git = True
    self_install.requests.get = get


# The download runs in the store's cron, so in whichever step settles it.
if Path("/e2e-archives").is_dir():
    archives_from_git()


def done(name):
    env.cr.commit()
    print(f"E2E-STEP-OK {name}")
