# SPDX-License-Identifier: AGPL-3.0-or-later
"""The store's work on our apps' code runs right after its cron job, once
the job's row is released (see `ir_module_module_self.run_after_job`)."""

from odoo import models

from . import ir_module_module_self


class IrCron(models.Model):
    _inherit = "ir.cron"

    @classmethod
    def _process_job(cls, db, cron_cr, job):
        # Odoo 18 commits cron_cr at the end of _process_job, which releases
        # the job's row: the work runs right after, on a cursor of its own.
        result = super()._process_job(db, cron_cr, job)
        auto_update = ir_module_module_self.AFTER_JOB.pop(cron_cr.dbname, None)
        if auto_update is not None:
            ir_module_module_self.run_after_job(cron_cr.dbname, auto_update)
        return result
