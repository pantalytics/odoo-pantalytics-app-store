# SPDX-License-Identifier: AGPL-3.0-or-later
"""Our apps read before 18.0.1.4.0 list under Pantalytics Apps at once,
not only after the next read of the store."""


def migrate(cr, version):
    cr.execute(
        "UPDATE ir_module_module SET module_type = 'pantalytics'"
        " WHERE pan_store_key IS NOT NULL"
    )
