# SPDX-License-Identifier: AGPL-3.0-or-later
"""The listing columns exist before the new code reads them: the store's
cron writes ir_module_module every minute, also while -u runs."""

COLUMNS = {
    "pan_rating": "numeric",
    "pan_rating_count": "integer",
    "pan_installs": "integer",
    "pan_updated": "date",
    "pan_listing_size": "integer",
    "pan_screenshots": "jsonb",
    "pan_listing_html": "text",
    "pan_whats_new": "text",
    "pan_price": "varchar",
    "pan_plan": "varchar",
    "pan_usage": "varchar",
    "pan_manage_url": "varchar",
}


def migrate(cr, version):
    for column, kind in COLUMNS.items():
        cr.execute(
            f"ALTER TABLE ir_module_module ADD COLUMN IF NOT EXISTS {column} {kind}"
        )
