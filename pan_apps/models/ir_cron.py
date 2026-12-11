# SPDX-License-Identifier: AGPL-3.0-or-later
"""The store's work on our apps' code runs right after its cron job, once
the job's row is released (see `ir_module_module_self.run_after_job`), and
only when a cron worker ran the job: "Run manually" runs it in a web
request, whose time limit is the request's, so the work waits for the
next real run. On Odoo 18 "Run manually" runs the job's action without
`_process_job` and without `cron_id` in the context, so the store's job
itself sees `BY_HAND` (`_pan_self_work_soon`).

Before Odoo's cron checks that no module is marked to install or upgrade
(`_check_modules_state`, which otherwise stops every job of the database
for hours), the modules an interrupted install or update of ours left
marked are put back (`reset_interrupted_locked`)."""

import logging

from odoo import models
from odoo.addons.base.models.ir_cron import ir_cron as BaseCron

from . import ir_module_module_self
from .ir_module_module_self import BY_HAND, reset_interrupted_locked

_logger = logging.getLogger(__name__)

MARK = "_pan_apps_reset_first"


def run_by_hand():
    """The job runs in a web request or through "Run manually", not in a
    cron worker."""
    if getattr(BY_HAND, "on", False):
        return True
    try:
        from odoo.http import request  # noqa: PLC0415

        return bool(request)
    except Exception:  # noqa: BLE001 - no request machinery: not a request
        return False


def reset_first(original):
    """Odoo's `_check_modules_state` (a classmethod on 18), with ours put
    back first."""

    def check(cls, cr, jobs):
        try:
            reset_interrupted_locked(cr)
        except Exception:  # noqa: BLE001 - never in the way of Odoo's cron
            _logger.warning(
                "[Apps] could not check for an interrupted install", exc_info=True
            )
            cr.rollback()
        return original(cls, cr, jobs)

    setattr(check, MARK, True)
    check.__wrapped__ = original
    return check


def install_reset_first():
    """Wrap Odoo's check once in this process. Never raises."""
    try:
        current = BaseCron.__dict__["_check_modules_state"]
        function = current.__func__ if isinstance(current, classmethod) else current
        if getattr(function, MARK, False):
            return False
        BaseCron._check_modules_state = classmethod(reset_first(function))
        return True
    except Exception:  # noqa: BLE001 - never in the way of Odoo's start
        _logger.exception("[Apps] could not wrap the cron's module check")
        return False


install_reset_first()


class IrCron(models.Model):
    _inherit = "ir.cron"

    def method_direct_trigger(self):
        BY_HAND.on = True
        try:
            return super().method_direct_trigger()
        finally:
            BY_HAND.on = False

    @classmethod
    def _process_job(cls, db, cron_cr, job):
        # Odoo 18 commits cron_cr at the end of _process_job, which releases
        # the job's row: the work runs right after, on a cursor of its own.
        result = super()._process_job(db, cron_cr, job)
        auto_update = ir_module_module_self.AFTER_JOB.pop(cron_cr.dbname, None)
        if auto_update is not None:
            if run_by_hand():
                _logger.info(
                    "[Apps] run by hand: the work on the apps' code waits for the next cron run"
                )
            else:
                ir_module_module_self.run_after_job(cron_cr.dbname, auto_update)
        return result
