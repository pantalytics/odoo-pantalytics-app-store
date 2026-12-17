# SPDX-License-Identifier: LGPL-3.0-or-later
"""The Propose dialog of Apps > Ideas.

What the idea is about, a title and the problem in plain words. `about`
is what the platform files it under (apps/idea_about.py in
odoo-mcp-pro-admin): one of our apps by its store key, a new app, or Odoo
itself, and it refuses a proposal without one. The platform answers a title close
to an idea still open to votes with that idea and makes nothing: the dialog
then shows it and asks whether this one is different. Voting on the
existing idea is usually the better move, so that is said first.
"""

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from . import platform

NEW_APP, ODOO = "new_app", "odoo_community"


class PanAppsIdeaPropose(models.TransientModel):
    _name = "pan.apps.idea.propose"
    _description = "Propose an idea for a Pantalytics app"

    about = fields.Selection(selection="_about_choices", required=True)
    title = fields.Char(required=True)
    problem = fields.Text(required=True)
    similar_ids = fields.Many2many("pan.apps.idea", string="Similar ideas")
    asked = fields.Boolean()

    @api.model
    def _about_choices(self):
        """Our apps as Apps shows them, then a new app and Odoo itself."""
        modules = (
            self.env["ir.module.module"]
            .sudo()
            .search([("pan_store_key", "!=", False)], order="shortdesc")
        )
        apps = {}
        for module in modules:
            apps.setdefault(module.pan_store_key, module.shortdesc or module.name)
        return list(apps.items()) + [
            (NEW_APP, _("A new app")),
            (ODOO, _("Odoo itself")),
        ]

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
        Idea._pan_sync_quietly()
        new_id = (answer.get("idea") or {}).get("idea_id")
        if not answer.get("proposed"):
            # Odoo replays a request that met another tab's write: the first
            # try made the idea, and the second finds it as the only similar
            # one, this workspace's own, under the same title.
            similar = answer.get("similar") or []
            own = similar and Idea.search(
                [("idea_id", "=", similar[0].get("idea_id"))], limit=1
            )
            if (
                len(similar) == 1
                and own
                and own.proposed_here
                and own.state == "proposed"
                and (own.title or "").strip().casefold()
                == (self.title or "").strip().casefold()
            ):
                new_id = own.idea_id
                answer = {"proposed": True}
        if answer.get("proposed"):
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
            "name": _("Propose an Idea"),
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }
