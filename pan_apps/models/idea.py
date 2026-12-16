# SPDX-License-Identifier: LGPL-3.0-or-later
"""Apps > Ideas: ideas for the apps every Pantalytics workspace shares.

An idea is the platform's, shared across workspaces
(`mcp_server_odoo_admin/apps/ideas.py` and `apps/pan_apps_ideas.py` in
pantalytics/odoo-mcp-pro-admin). This model is what the screen shows: the
list as the platform last answered it, read again each time Ideas opens and
after every Propose and Vote. Nothing here is the truth; the platform is.

**Who acts.** The workspace this Odoo is paired to. It must be on a paid
plan, and it has one vote a week, whoever in this Odoo spends it. The
platform keeps the login of the user who pressed the button, as text, and
shows it to nobody. Only administrators see the menu, since a vote spent is
the workspace's.

A copy (staging) reads the list and never proposes or votes.
"""

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from . import platform

STATES = [
    ("proposed", "Proposed"),
    ("voting", "Voting"),
    ("planned", "Planned"),
    ("building", "Building"),
    ("testing", "Testing"),
    ("live", "Live"),
    ("declined", "Declined"),
]
ANSWERS = [("planned", "Planned"), ("later", "Later"), ("declined", "No")]
OPEN = ("proposed", "voting")

# What the platform's refusals mean on this screen. The store's own
# sentences (link.REFUSALS) cover the rest: the key, the database.
REFUSALS = {
    "title": "Give the idea a title of 5 to 120 characters.",
    "problem": "Describe the problem in plain words, in at most 4000 characters.",
    "login": "Pantalytics could not tell who you are in this Odoo. Log in again and retry.",
    "no_idea": "This idea is no longer there. Open Ideas again to see the list.",
    "closed": "Voting on this idea has closed.",
    "voted_this_week": "Your workspace already voted this week. The next vote opens on Monday.",
    "not_paying": "Only workspaces on a paid plan can propose ideas and vote. You can upgrade under Billing at Pantalytics.",
    "no_workspace": "This Odoo is not part of a Pantalytics workspace. Connect it again in Settings, Pantalytics Apps.",
    "staging": "This database is a copy. Propose and vote from the production database.",
    "about": "Choose what the idea is about.",
    "state": "Pantalytics could not read this list. Open Ideas again.",
    "steward_unconfigured": "Ideas are not open yet. Try again later.",
}
COPY_MESSAGE = REFUSALS["staging"]


class PanAppsIdea(models.Model):
    _name = "pan.apps.idea"
    _description = "Idea for a Pantalytics app"
    _order = "votes desc, idea_id"
    _rec_name = "title"

    idea_id = fields.Integer("Number", required=True, readonly=True, index=True)
    title = fields.Char(required=True, readonly=True)
    problem = fields.Text(readonly=True)
    state = fields.Selection(STATES, required=True, readonly=True)
    votes = fields.Integer(readonly=True)
    answer = fields.Selection(ANSWERS, readonly=True)
    answer_due = fields.Date("Answer by", readonly=True)
    spec = fields.Text("What will be built", readonly=True)
    decline_reason = fields.Text("Why not", readonly=True)
    proposed_at = fields.Date(readonly=True)
    proposed_here = fields.Boolean("Proposed by Your Workspace", readonly=True)
    voted_for = fields.Boolean("Your vote this week", readonly=True)
    can_vote = fields.Boolean(compute="_compute_can_vote")

    _idea_id_unique = models.Constraint("unique(idea_id)", "An idea is shown once.")

    @api.depends("state")
    def _compute_can_vote(self):
        for idea in self:
            idea.can_vote = idea.state in OPEN

    # ---- reading -------------------------------------------------------

    @api.model
    def _pan_link(self):
        """The link, for a button a person pressed: without one, Sign In."""
        link = self.env["ir.module.module"]._pan_connected()
        if not link:
            raise self.env["pan.apps.link"]._sign_in_first()
        return link

    @api.model
    def _pan_call(self, path, body):
        return self._pan_link().store_call(path, body, refusals=REFUSALS)

    @api.model
    def _pan_sync(self):
        """Bring the list in line with what the platform answers."""
        answer = self._pan_call(platform.IDEAS_LIST_PATH, {})
        voted = answer.get("voted_this_week_for")
        Idea = self.sudo()
        seen = set()
        states, answers = dict(STATES), dict(ANSWERS)
        for row in answer.get("ideas") or []:
            idea_id = row.get("idea_id")
            if not isinstance(idea_id, int) or row.get("state") not in states:
                continue
            seen.add(idea_id)
            vals = {
                "idea_id": idea_id,
                "title": row.get("title") or "",
                "problem": row.get("problem") or False,
                "state": row["state"],
                "votes": int(row.get("votes") or 0),
                "answer": row.get("answer") if row.get("answer") in answers else False,
                "answer_due": row.get("answer_due") or False,
                "spec": row.get("spec") or False,
                "decline_reason": row.get("decline_reason") or False,
                "proposed_at": row.get("proposed_at") or False,
                "proposed_here": bool(row.get("proposed_by_your_workspace")),
                "voted_for": voted == idea_id,
            }
            record = Idea.search([("idea_id", "=", idea_id)], limit=1)
            if record:
                record.write(vals)
            else:
                Idea.create(vals)
        Idea.search([("idea_id", "not in", list(seen))]).unlink()

    @api.model
    def action_open(self):
        """Apps > Ideas: read the list again, then show it."""
        self._pan_sync()
        return self.env["ir.actions.act_window"]._for_xml_id(
            "pan_apps.action_pan_apps_idea"
        )

    def action_refresh(self):
        self._pan_sync()
        return {"type": "ir.actions.client", "tag": "reload"}

    # ---- acting --------------------------------------------------------

    @api.model
    def _refuse_on_copy(self):
        if self.env["pan.apps.link"].is_copy():
            raise UserError(_(COPY_MESSAGE))

    def action_vote(self):
        """Spend the workspace's vote of this week on this idea."""
        self.ensure_one()
        self._refuse_on_copy()
        self._pan_call(
            platform.IDEAS_VOTE_PATH,
            {"idea_id": self.idea_id, "login": self.env.user.login},
        )
        title = self.title
        self._pan_sync()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Vote counted"),
                "message": _("Your workspace voted for %s this week.", title),
                "type": "success",
                "sticky": False,
                "next": {"type": "ir.actions.client", "tag": "soft_reload"},
            },
        }

    def action_propose(self):
        """The Propose button, a header button of the list: a dialog for
        what the idea is about, the title and the problem. Not an
        `api.model`: a button sends the (empty) selection as `ids`."""
        self._refuse_on_copy()
        self._pan_link()
        return {
            "type": "ir.actions.act_window",
            "name": _("Propose an Idea"),
            "res_model": "pan.apps.idea.propose",
            "view_mode": "form",
            "target": "new",
        }
