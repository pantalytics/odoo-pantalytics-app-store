# SPDX-License-Identifier: LGPL-3.0-or-later
"""The database that is connected now, for a later restore of it to tell
itself apart (models/link_address.py `_database_id`). A row of its own: the
crons that run beside the upgrade write the link's."""


def migrate(cr, version):
    cr.execute(
        "SELECT oid, has_function_privilege('pg_control_system()', 'EXECUTE') "
        "FROM pg_database WHERE datname = current_database()"
    )
    number, tells = cr.fetchone()
    server = ""
    if tells:
        cr.execute("SELECT system_identifier FROM pg_control_system()")
        server = cr.fetchone()[0]
    cr.execute(
        "INSERT INTO ir_config_parameter (key, value) "
        "VALUES ('pan_apps.database_id', %s) ON CONFLICT (key) DO NOTHING",
        [f"{server}:{number}"],
    )
