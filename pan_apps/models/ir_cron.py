# SPDX-License-Identifier: AGPL-3.0-or-later
"""The store's work on our apps' code runs right after its cron job, once
the job's row is released (see `ir_module_module_self.run_after_job`)."""

import functools

from odoo import models

from .ir_module_module_self import AFTER_JOB, run_after_job


class IrCron(models.Model):
    _inherit = "ir.cron"

    @classmethod
    def _process_job(cls, cron_cr, job):
        result = super()._process_job(cron_cr, job)
        auto_update = AFTER_JOB.pop(cron_cr.dbname, None)
        if auto_update is not None:
            # Odoo commits cron_cr right after this, which releases the row.
            cron_cr.postcommit.add(
                functools.partial(run_after_job, cron_cr.dbname, auto_update)
            )
        return result
