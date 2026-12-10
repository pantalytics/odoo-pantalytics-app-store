# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Propose dialog of Apps > Ideas.

What the idea is about (an app installed from the store, something new,
or Odoo itself), a title and the problem in plain words. The platform answers a title close
to an idea still open to votes with that idea and makes nothing: the dialog
then shows it and asks whether this one is different. Voting on the
existing idea is usually the better move, so that is said first.
"""

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from . import platform
from .idea import COMMUNITY, NEW_APP


class PanAppsIdeaPropose(models.TransientModel):
    _name = "pan.apps.idea.propose"
    _description = "Propose an idea for a Pantalytics app"

    about = fields.Selection(
        "_about_selection",
        required=True,
        help="One of your apps, something no app does yet, or Odoo itself",
    )
    title = fields.Char(required=True)
    problem = fields.Text(required=True)
    similar_ids = fields.Many2many("pan.apps.idea", string="Similar ideas")
    asked = fields.Boolean()

    @api.model
    def _about_selection(self):
        """The Pantalytics apps installed here, as the store last said, then
        something new and Odoo itself."""
        apps = (
            self.env["ir.module.module"]
            .sudo()
            .search(
                [("pan_store_key", "!=", False), ("state", "=", "installed")],
                order="shortdesc",
            )
        )
        own = [(m.pan_store_key, m.shortdesc or m.name) for m in apps]
        return own + [(NEW_APP, _("Something new")), (COMMUNITY, _("Odoo itself"))]

    def action_propose(self):
        return self._propose(even_if_similar=False)

    def action_propose_anyway(self):
        return self._propose(even_if_similar=True)

    def _propose(self, even_if_similar):
        self.ensure_one()
        Idea = self.env["pan.apps.idea"]
        Idea._refuse_on_copy()
        answer = Idea._pan_call(
            platform.IDEAS_PROPOSE_PATH,
            {
                "about": self.about or "",
                "title": self.title or "",
                "problem": self.problem or "",
                "login": self.env.user.login,
                "even_if_similar": even_if_similar,
            },
        )
        Idea._pan_sync()
        if answer.get("proposed"):
            new_id = (answer.get("idea") or {}).get("idea_id")
            idea = Idea.search([("idea_id", "=", new_id)], limit=1)
            if not idea:
                raise UserError(_("The idea was sent. Open Ideas again to see it."))
            return {
                "type": "ir.actions.act_window",
                "res_model": "pan.apps.idea",
                "res_id": idea.id,
                "view_mode": "form",
                "target": "current",
            }
        ids = [s.get("idea_id") for s in answer.get("similar") or []]
        self.write(
            {
                "similar_ids": [(6, 0, Idea.search([("idea_id", "in", ids)]).ids)],
                "asked": True,
            }
        )
        return {
            "type": "ir.actions.act_window",
            "name": _("Propose an idea"),
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }
