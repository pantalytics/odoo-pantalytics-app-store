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


def run_crons():
    """pan_apps' scheduled actions, as a cron worker runs them: due now,
    then Odoo's own job loop with a cursor of its own (`_process_jobs`).
    "Run manually" would not do: the work after the store's job waits for
    a real cron run."""
    import time

    from odoo.addons.base.models import ir_cron as ir_cron_module

    # IrCron on 19 and later, ir_cron on 18; both take the database's name.
    BaseCron = getattr(ir_cron_module, "IrCron", None) or ir_cron_module.ir_cron

    data = env["ir.model.data"].sudo()
    ids = data.search([("module", "=", "pan_apps"), ("model", "=", "ir.cron")]).mapped(
        "res_id"
    )
    env.cr.execute(
        "UPDATE ir_cron SET nextcall = (now() at time zone 'UTC') - interval '1 second'"
        " WHERE id IN %s AND active",
        [tuple(ids)],
    )
    env.cr.commit()
    time.sleep(1)
    print("  running pan_apps' scheduled actions as a cron worker does")
    BaseCron._process_jobs(env.cr.dbname)


def settle(ready, rounds=5, pause=0):
    """Until ready(): run pan_apps' scheduled actions, as Odoo's cron would.
    An install or update the store hands to a cron job lands this way; one
    that ran at once is ready already and runs nothing. `pause`: seconds
    between rounds, for work outside Odoo (pip)."""
    import time

    for round_ in range(rounds):
        env.invalidate_all()
        if ready():
            return True
        if round_ and pause:
            time.sleep(pause)
        run_crons()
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


def python_folder():
    """The folder of the apps' Python packages the .pth names, or None."""
    import site

    pth = Path(site.getusersitepackages()) / f"pan_apps-{SERIES}.pth"
    if not pth.exists():
        return None
    line = pth.read_text()
    start = line.index("p = ") + 4
    import ast

    return Path(ast.literal_eval(line[start : line.index(";", start)]))


def loaded_from(name, folder):
    import importlib

    module = importlib.import_module(name)
    where = Path(module.__file__)
    print(f"  {name} {getattr(module, '__version__', '')} from {where}")
    return where.is_relative_to(folder)


def server_maps(folder):
    """Odoo's server process (pid 1 in the container) has files of the
    folder mapped: it loaded the packages' compiled code from there."""
    try:
        maps = Path("/proc/1/maps").read_text()
    except OSError as error:
        print("  cannot read the server's maps:", error)
        return False
    return str(folder) in maps


def done(name):
    env.cr.commit()
    print(f"E2E-STEP-OK {name}")
