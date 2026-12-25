"""Run in `odoo shell` by tools/ci_test.sh --mode=behind: this checkout's code
on the database of the release before it, without -u."""

# ruff: noqa: F821 - env is the shell's
import odoo.sql_db
from odoo.addons.pan_apps.models import ir_module_module_self as own

Module = env["ir.module.module"].sudo()
own.HOST_WAIT = 0
failed = []
execute = odoo.sql_db.Cursor.execute


def watched(self, query, *args, **kwargs):
    try:
        return execute(self, query, *args, **kwargs)
    except Exception as error:
        failed.append(str(error).splitlines()[0])
        raise


odoo.sql_db.Cursor.execute = watched

app = Module.search([("name", "=", "pan_apps")])
before = app.installed_version, app.latest_version
print("behind: code", before[0], "on a database at", before[1])
assert before[0] != before[1], "this checkout is the release: nothing to test"

# What Mail Pro and every other module does.
Module.search([]).mapped("state")
env["pan.apps.link"].sudo().current().status  # noqa: B018
assert not failed, failed

# The cron sees the new code, then finishes the upgrade itself.
for _run in range(2):
    Module._cron_sync()
    env.cr.commit()
print("behind: queries that failed on the way:", failed)
env.invalidate_all()
env.cr.execute("SELECT latest_version FROM ir_module_module WHERE name = 'pan_apps'")
after = env.cr.fetchone()[0]
assert after == before[0], f"the database is still at {after}"
print("behind: ok")
