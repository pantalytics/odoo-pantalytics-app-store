# SPDX-License-Identifier: AGPL-3.0-or-later
"""The self-hosted columns exist before the new code reads them: the
store's cron writes ir_module_module every minute, also while -u runs."""

COLUMNS = {
    "pan_source": "jsonb",
    "pan_paid": "boolean",
}


def migrate(cr, version):
    for column, kind in COLUMNS.items():
        cr.execute(
            f"ALTER TABLE ir_module_module ADD COLUMN IF NOT EXISTS {column} {kind}"
        )
