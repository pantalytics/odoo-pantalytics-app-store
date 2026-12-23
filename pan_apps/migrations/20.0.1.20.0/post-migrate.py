# SPDX-License-Identifier: LGPL-3.0-or-later
"""The version check moved from Self Learning to here: take over the push
URL it used, so the monitor gets its push from this release on without
anyone setting it again. A URL already set here wins."""

NEW = "pan_apps.monitor_push_url"
OLD = "pan_self_learning.monitor_push_url"


def migrate(cr, version):
    cr.execute(
        """
        INSERT INTO ir_config_parameter (key, value, create_uid, create_date,
                                         write_uid, write_date)
        SELECT %s, value, 1, now() at time zone 'UTC', 1, now() at time zone 'UTC'
          FROM ir_config_parameter
         WHERE key = %s AND coalesce(trim(value), '') != ''
           AND NOT EXISTS (SELECT 1 FROM ir_config_parameter WHERE key = %s)
        """,
        (NEW, OLD, NEW),
    )
