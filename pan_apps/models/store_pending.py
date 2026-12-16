# SPDX-License-Identifier: LGPL-3.0-or-later
"""The installs the host is doing, as Find More Apps shows them: one row per
module, while the screen says Installing, or, once the platform said the
install failed, the sentence that says so (every open tab shows it, until
the next Install).

The row is for the screen only: it never stops an Install (the platform's
busy does). It is written and deleted in a transaction of its own,
committed at once, never in the request that waits on the platform: that
request holds its snapshot for up to a minute and a half, and a write of a
row another tab or poll changed meanwhile would fail and make Odoo repeat
the whole request, the platform's install included.
"""

import logging
from datetime import timedelta

import psycopg2
from psycopg2 import errors, pool

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

#: How long a module stays Installing without becoming installed.
PENDING_MINUTES = 20
#: Two writers of one row at once: the second tries again this often.
TRIES = 3
#: What two writers of one row at once raise: the second tries again.
CLASHES = (errors.SerializationFailure, errors.UniqueViolation, errors.DeadlockDetected)


class PanAppsStorePending(models.Model):
    _name = "pan.apps.store.pending"
    _description = "Pantalytics store install under way"
    _order = "started desc"

    module = fields.Char(required=True, readonly=True)
    started = fields.Datetime(required=True, readonly=True)
    #: When the poll last asked the platform how the install goes.
    status_asked = fields.Datetime(readonly=True)
    #: The platform said the install failed: what the screen says.
    failure = fields.Char(readonly=True)

    _sql_constraints = [
        ("module_unique", "UNIQUE(module)", "One row per module."),
    ]

    @api.model
    def _fresh(self, modules=None):
        """{module: row} of the installs asked: younger than
        PENDING_MINUTES and not installed yet; under way unless `failure`.
        Reads only."""
        since = fields.Datetime.now() - timedelta(minutes=PENDING_MINUTES)
        domain = [("started", ">", since)]
        if modules is not None:
            domain.append(("module", "in", list(modules)))
        rows = self.sudo().search(domain)
        if not rows:
            return {}
        installed = set(
            self.env["ir.module.module"]
            .sudo()
            .search(
                [("name", "in", rows.mapped("module")), ("state", "=", "installed")]
            )
            .mapped("name")
        )
        return {row.module: row for row in rows if row.module not in installed}

    @api.model
    def _apart(self, what, statements):
        """Run `statements` [(sql, params)] in a cursor of their own and
        commit at once. Returns the row count of the last one, or None when
        the write failed. Two writers of the same row: the second tries
        again. The row only drives the screen: a write that still fails is
        logged, never raised."""
        for attempt in range(TRIES):
            try:
                with self.env.registry.cursor() as cr:
                    for sql, params in statements:
                        cr.execute(sql, params)
                    count = cr.rowcount
            except CLASHES as error:
                if attempt + 1 < TRIES:
                    continue
                _logger.warning("[Apps] could not %s: %s", what, error)
                return None
            except (psycopg2.Error, pool.PoolError) as error:
                _logger.warning("[Apps] could not %s: %s", what, error)
                return None
            self.invalidate_model()
            return count
        return None

    @api.model
    def _mark(self, module):
        """Installing `module`, from now. Clears the old and the finished
        rows on the way: only a write does. The platform is first asked how
        it goes STATUS_EVERY seconds from now, so an earlier attempt's
        failure is not taken for this one's."""
        now = fields.Datetime.now()
        since = now - timedelta(minutes=PENDING_MINUTES)
        return self._apart(
            f"mark {module} as installing",
            [
                (
                    """DELETE FROM pan_apps_store_pending p
                        WHERE p.module != %s
                          AND (p.started <= %s OR EXISTS (
                                SELECT 1 FROM ir_module_module m
                                 WHERE m.name = p.module
                                   AND m.state = 'installed'))""",
                    [module, since],
                ),
                (
                    """INSERT INTO pan_apps_store_pending
                              (module, started, status_asked, create_uid,
                               create_date, write_uid, write_date)
                       VALUES (%s, %s, %s, %s, %s, %s, %s)
                  ON CONFLICT (module) DO UPDATE
                          SET started = EXCLUDED.started,
                              status_asked = EXCLUDED.status_asked,
                              failure = NULL,
                              write_uid = EXCLUDED.write_uid,
                              write_date = EXCLUDED.write_date""",
                    [module, now, now, self.env.uid, now, self.env.uid, now],
                ),
            ],
        )

    @api.model
    def _claim_ask(self, module, every):
        """True when this request may ask the platform about `module` now:
        nobody asked in the last `every` seconds. One request wins: the
        others see its time."""
        now = fields.Datetime.now()
        count = self._apart(
            f"note the status asked of {module}",
            [
                (
                    """UPDATE pan_apps_store_pending SET status_asked = %s
                        WHERE module = %s AND failure IS NULL
                          AND (status_asked IS NULL OR status_asked <= %s)""",
                    [now, module, now - timedelta(seconds=every)],
                )
            ],
        )
        return bool(count)

    @api.model
    def _fail(self, module, sentence, started):
        """The install of `module` that began at `started` failed: no longer
        Installing, and every tab says why. Truthy when noted; falsy when
        an Install pressed since began a new attempt, which this failure
        is not about, or another request noted it first."""
        return self._apart(
            f"note the failed install of {module}",
            [
                (
                    """UPDATE pan_apps_store_pending SET failure = %s
                        WHERE module = %s AND started = %s AND failure IS NULL""",
                    [sentence, module, started],
                )
            ],
        )
