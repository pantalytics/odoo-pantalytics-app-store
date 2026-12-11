# SPDX-License-Identifier: AGPL-3.0-or-later
# Put in front of every step: `cat _prelude.py <step>.py | odoo shell -d e2e`.
# `env` is the shell's. A step ends with done(), which commits and prints
# the marker the script looks for; anything else is a failure.
import os
from pathlib import Path

from odoo.modules.module import Manifest
from odoo.tools import config

SERIES = os.environ["E2E_SERIES"]
DATA_ADDONS = Path(config.addons_data_dir)
STYLE, MAIL = "pan_style_pro", "pan_mail_pro"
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


def manifest_version(name):
    manifest = Manifest.for_addon(name, display_warning=False)
    return manifest and manifest.get("version")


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
        return Module._pan_auto_update()
    return record.action_pan_update()


def done(name):
    env.cr.commit()
    print(f"E2E-STEP-OK {name}")
