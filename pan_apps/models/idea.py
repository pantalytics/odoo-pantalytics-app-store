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

import logging

import psycopg2

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from . import platform
from .link import UNREADABLE, StoreRefused

_logger = logging.getLogger(__name__)

#: How long opening Ideas waits for the platform before it shows the list
#: it already has.
OPEN_TIMEOUT = 5
#: The empty list, on an Odoo that is not connected.
NOT_CONNECTED_HELP = '<p class="o_view_nocontent_smiling_face">Not Connected</p><p>Connect under Settings > Apps.</p>'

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
    "title": "The title must have 5 to 120 characters.",
    "problem": "The problem must have 1 to 4000 characters.",
    "login": "Your login was not recognized. Log in again.",
    "no_idea": "This idea no longer exists. Refresh the list.",
    "closed": "Voting is closed.",
    "voted_this_week": "Already voted this week. The next vote opens on Monday.",
    "not_paying": "A paid plan is required. Upgrade under Billing in Pantalytics.",
    "no_workspace": "Not connected. Connect under Settings > Apps.",
    "staging": "This is a staging database. Propose and vote on production.",
    "about": "Fill in About.",
    "state": "Ideas were not loaded. Try again.",
    "steward_unconfigured": "Ideas are not available yet.",
}
COPY_MESSAGE = REFUSALS["staging"]


class PanAppsIdea(models.Model):
    _name = "pan.apps.idea"
    _description = "Idea"
    _order = "votes desc, idea_id"
    _rec_name = "title"

    idea_id = fields.Integer("Number", required=True, readonly=True, index=True)
    title = fields.Char(required=True, readonly=True)
    problem = fields.Text(readonly=True)
    state = fields.Selection(STATES, required=True, readonly=True)
    votes = fields.Integer(readonly=True)
    answer = fields.Selection(ANSWERS, readonly=True)
    answer_due = fields.Date("Answer by", readonly=True)
    spec = fields.Text("Specification", readonly=True)
    decline_reason = fields.Text("Reason", readonly=True)
    proposed_at = fields.Date(readonly=True)
    proposed_here = fields.Boolean("Proposed by Your Workspace", readonly=True)
    voted_for = fields.Boolean("Voted", readonly=True)
    can_vote = fields.Boolean(compute="_compute_can_vote")

    _sql_constraints = [
        ("idea_id_unique", "unique(idea_id)", "Duplicate idea."),
    ]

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
    def _pan_link_or_none(self):
        """The link row, connected or not (an empty recordset when none)."""
        return self.env["pan.apps.link"].current()

    @api.model
    def _pan_call(self, path, body, timeout=platform.TIMEOUT):
        return self._pan_link().store_call(
            path, body, refusals=REFUSALS, timeout=timeout
        )

    @api.model
    def _pan_sync(self, timeout=platform.TIMEOUT):
        """Bring the list in line with what the platform answers. Only what
        changed is written: two tabs reading the same list at once then
        do not get in each other's way."""
        answer = self._pan_call(platform.IDEAS_LIST_PATH, {}, timeout=timeout)
        if not isinstance(answer.get("ideas"), list):
            # A 200 that is no list of ideas: keep the rows as they are.
            raise UserError(_(UNREADABLE))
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
            if not record:
                try:
                    with self.env.cr.savepoint():
                        Idea.create(vals)
                except psycopg2.IntegrityError:
                    # Another tab or a double press wrote this idea a moment
                    # ago: its row stands, nothing to say.
                    _logger.info("[Apps] idea %s was written meanwhile", idea_id)
                continue
            fields_ = record._fields
            changed = {
                name: value
                for name, value in vals.items()
                if fields_[name].convert_to_cache(value, record)
                != fields_[name].convert_to_cache(record[name], record)
            }
            if changed:
                record.write(changed)
        gone = Idea.search([("idea_id", "not in", list(seen))])
        if gone:
            gone.unlink()
        return answer

    @api.model
    def _pan_sync_quietly(self, timeout=platform.TIMEOUT):
        """`_pan_sync` after something already went through, or before a
        list that can show what it has: a failure is logged and leaves
        the rows as they were. The sentence, or None."""
        try:
            with self.env.cr.savepoint():
                self._pan_sync(timeout=timeout)
        except UserError as error:
            _logger.warning("[Apps] reading Ideas failed: %s", error)
            self._pan_link_or_none()._keep_refusal(error)
            return str(error.args[0])
        return None

    @api.model
    def action_open(self):
        """Apps > Ideas: the list this Odoo has, read again first when the
        platform answers in time. Not connected, or no answer: the list
        anyway, with a line that says why it may be behind."""
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "pan_apps.action_pan_apps_idea"
        )
        if not self.env["ir.module.module"]._pan_connected():
            action["help"] = NOT_CONNECTED_HELP
            return action
        failed = self._pan_sync_quietly(timeout=OPEN_TIMEOUT)
        if not failed:
            return action
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Not Updated"),
                "message": failed,
                "type": "warning",
                "sticky": False,
                "next": action,
            },
        }

    def action_refresh(self):
        try:
            self._pan_sync()
        except UserError as error:
            notice = self._pan_link_or_none()._refused_notice(error)
            if notice is None:
                raise
            return notice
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
        idea_id, title = self.idea_id, self.title
        try:
            self._pan_call(
                platform.IDEAS_VOTE_PATH,
                {"idea_id": idea_id, "login": self.env.user.login},
            )
        except StoreRefused as error:
            # Odoo replays a request that met another tab's write: the vote
            # of the first try counted, and the list says so.
            if error.status != "voted_this_week" or self._voted_for() != idea_id:
                raise
        self._pan_sync_quietly()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Voted"),
                "message": _("%s", title),
                "type": "success",
                "sticky": False,
                "next": {"type": "ir.actions.client", "tag": "soft_reload"},
            },
        }

    @api.model
    def _voted_for(self):
        """The idea the workspace voted for this week, as the platform says
        now, or None."""
        try:
            with self.env.cr.savepoint():
                answer = self._pan_call(platform.IDEAS_LIST_PATH, {})
        except UserError:
            return None
        return answer.get("voted_this_week_for")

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
