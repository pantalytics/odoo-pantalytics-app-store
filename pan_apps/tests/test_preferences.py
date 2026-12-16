# SPDX-License-Identifier: LGPL-3.0-or-later
"""Preferences as the web client opens it: every field in the form is one
the browser was told about, or the form does not open at all.

With Employees installed (tools/ci_test.sh installs it) Odoo 18 and 19 build
that form as the superuser, so `groups` on our tab takes nothing out."""

from lxml import etree

from odoo.tests import TransactionCase, new_test_user, tagged

TAB = {"pan_apps_signed_in", "pan_apps_account_status", "pan_apps_github_status"}


@tagged("post_install", "-at_install")
class TestPreferencesOpen(TransactionCase):
    def _preferences(self, login, groups, employee):
        """(fields in the form, fields the browser knows, the form)"""
        user = new_test_user(self.env, login=login, groups=groups)
        if employee:
            self.env["hr.employee"].create({"name": login, "user_id": user.id})
        Users = self.env["res.users"].with_user(user)
        action = Users.action_get()
        if employee:
            self.assertEqual(action["xml_id"], "hr.res_users_action_my")
        answer = Users.get_views([list(view) for view in action["views"]])
        form = etree.fromstring(answer["views"]["form"]["arch"])
        # a list inside the form has fields of its own model
        shown = {
            node.get("name")
            for node in form.iter("field")
            if not any(parent.tag == "field" for parent in node.iterancestors())
        }
        return shown, set(answer["models"]["res.users"]["fields"]), form

    def _check(self, employee):
        shown, known, form = self._preferences("pan.plain", "base.group_user", employee)
        self.assertFalse({name for name in shown if name.startswith("pan_apps")})
        self.assertFalse(shown - known)
        self.assertFalse(form.xpath("//page[@name='pan_apps']"))
        self.assertTrue(form.xpath("//notebook/page"), "Odoo's own tabs stay")

        shown, known, form = self._preferences(
            "pan.admin", "base.group_user,base.group_system", employee
        )
        self.assertLessEqual(TAB, shown & known)
        self.assertEqual(len(form.xpath("//page[@name='pan_apps']")), 1)

    def test_without_an_employee(self):
        self._check(employee=False)

    def test_with_an_employee(self):
        if "hr.employee" not in self.env:
            self.skipTest("Employees is not installed")
        self._check(employee=True)
