# SPDX-License-Identifier: LGPL-3.0-or-later
"""The per-person columns exist before the new code reads them: the
heartbeat cron writes pan_apps_link and the store's cron reads the acting
user's person key, also while -u runs. No defaults: a quick ALTER."""

COLUMNS = {
    "res_users": {
        "pan_apps_person_key": "varchar",
        "pan_apps_person_name": "varchar",
        "pan_apps_person_email": "varchar",
        "pan_apps_github": "varchar",
        "pan_apps_github_url": "varchar",
        "pan_apps_person_token": "varchar",
    },
    "pan_apps_link": {"person_user_id": "integer"},
}


def migrate(cr, version):
    for table, columns in COLUMNS.items():
        for column, kind in columns.items():
            cr.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {kind}")
