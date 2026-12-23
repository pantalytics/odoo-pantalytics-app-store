# SPDX-License-Identifier: LGPL-3.0-or-later
"""Pantalytics apps always update by themselves: the switch is gone from
Settings, and with it the value it kept, which nothing reads any more."""


def migrate(cr, version):
    cr.execute("DELETE FROM ir_config_parameter WHERE key = 'pan_apps.auto_update'")
