"""python3 tools/test_release_gate.py: the gate on small repositories."""

import os
import subprocess
import tempfile
import unittest

import release_gate

MANIFEST = "{{'name': 'x', 'version': '{}'}}"
MODEL = "from odoo import fields, models\n\n\nclass P(models.Model):\n    {}\n\n"
PARTNER = MODEL.format("_inherit = 'res.partner'")


class TestGate(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.chdir, os.getcwd())
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        os.chdir(folder.name)
        self.git("init", "-qb", "main")
        self.commit("19.0.1.0.0", PARTNER)
        self.git("branch", "base")

    def git(self, *args):
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
            check=True,
        )

    def commit(self, version, source):
        os.makedirs("pan_x", exist_ok=True)
        for name, text in (
            ("__manifest__.py", MANIFEST.format(version)),
            ("model.py", source),
        ):
            with open(f"pan_x/{name}", "w") as file:
                file.write(text)
        self.git("add", "-A")
        self.git("commit", "-qm", "c")

    def errors(self, source, version="19.0.1.0.1"):
        self.commit(version, source)
        return [message for _path, _line, message in release_gate.check("base")]

    def test_no_bump(self):
        self.assertIn(
            "did not go up", self.errors(PARTNER + "    a = 1\n", "19.0.1.0.0")[0]
        )

    def test_column_on_shared_model(self):
        for field in ("fields.Char()", "fields.Char(compute='_c', store=True)"):
            with self.subTest(field):
                self.assertIn(
                    "prefetch=False",
                    " ".join(self.errors(PARTNER + f"    x_a = {field}\n")),
                )

    def test_allowed(self):
        for field in (
            "x_a = fields.Char(prefetch=False)",
            "x_a = fields.Char(compute='_c')",
            "x_a = fields.One2many('a', 'b')",
            "x_a = fields.Binary()",
            "state = fields.Selection(selection_add=[('a', 'A')])",
            "name = fields.Char(tracking=True)  # release-gate: existing column",
        ):
            with self.subTest(field):
                self.assertEqual(self.errors(PARTNER + f"    {field}\n"), [])

    def test_other_spellings(self):
        for source in (
            PARTNER.replace(
                "import fields, models", "import models\nfrom odoo.fields import Char"
            )
            + "    x_a = Char()\n",
            PARTNER + "    x_a: object = fields.Char()\n",
            PARTNER.replace("\n\n\nclass", "\n\nM = 'res.partner'\n\n\nclass").replace(
                "_inherit = 'res.partner'", "_inherit = M"
            )
            + "    x_a = fields.Char()\n",
            MODEL.format("_name = 'x.mixin'")
            + "    x_a = fields.Char()\n\n\nclass R(models.Model):\n"
            "    _name = 'res.partner'\n    _inherit = ['res.partner', 'x.mixin']\n",
        ):
            with self.subTest(source):
                self.assertIn("prefetch=False", self.errors(source)[0])

    def test_filled_column(self):
        source = PARTNER + "    x_a = fields.Boolean(default=True, prefetch=False)\n"
        self.assertIn("pre-migrate", self.errors(source)[0])
        os.makedirs("pan_x/migrations/19.0.1.0.1")
        with open("pan_x/migrations/19.0.1.0.1/pre-migrate.py", "w") as file:
            file.write(
                "SQL = 'ALTER TABLE res_partner ADD COLUMN IF NOT EXISTS x_a boolean'\n"
            )
        self.assertEqual(self.errors(source, "19.0.1.0.2"), [])

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as file:
            file.write(text)

    def test_migration_that_never_runs(self):
        self.write("pan_x/migrations/19.0.1.0.0/pre-migrate.py", "x_a = 1\n")
        source = PARTNER + "    x_a = fields.Boolean(default=True, prefetch=False)\n"
        found = " ".join(self.errors(source))
        self.assertIn("never runs", found)
        self.assertIn("pre-migrate", found)

    def test_other_type(self):
        for source in (PARTNER, MODEL.format("_name = 'pan.x'")):
            with self.subTest(source):
                self.commit("19.0.1.0.0", source + "    x_a = fields.Char()\n")
                self.git("branch", "-f", "base")
                for field in ("Integer()", "Char(translate=True)"):
                    self.assertIn(
                        "changes from Char",
                        self.errors(source + f"    x_a = fields.{field}\n")[0],
                    )

    def test_series(self):
        self.assertIn("series", self.errors(PARTNER + "    a = 1\n", "18.0.1.0.1")[0])

    def test_short_version(self):
        self.commit("2.15.5", PARTNER)
        self.git("branch", "-f", "base")
        self.assertEqual(self.errors(PARTNER + "    a = 1\n", "2.16.0"), [])
        self.assertIn("go up", self.errors(PARTNER + "    a = 2\n", "2.14.9")[0])

    def test_module_gone(self):
        self.git("mv", "pan_x", "pan_y")
        self.git("commit", "-qm", "c")
        self.assertIn("gone or renamed", release_gate.check("base")[0][2])

    def cron(self, attribute, source, version):
        self.write(
            "pan_x/data/cron.xml",
            f"<odoo><data {attribute}><record id='c' model='ir.cron'/></data></odoo>",
        )
        manifest = "{'version': '%s', 'data': ['data/cron.xml']}" % version
        self.write("pan_x/__manifest__.py", manifest)
        self.write("pan_x/model.py", source)
        self.git("add", "-A")
        self.git("commit", "-qm", "c")
        return [message for _path, _line, message in release_gate.check("base")]

    def test_cron(self):
        found = self.cron("", PARTNER, "19.0.1.0.1")
        self.assertIn('noupdate="1"', found[0])
        self.assertEqual(self.cron("noupdate='1'", PARTNER, "19.0.1.0.2"), [])

    def test_own_table_with_cron(self):
        own = MODEL.format("_name = 'pan.x'") + "    a = fields.Char()\n"
        self.cron("noupdate='1'", own, "19.0.1.0.1")
        self.git("branch", "-f", "base")
        filled = own + "    b = fields.Boolean(default=True)\n"
        self.assertIn("pre-migrate", self.cron("noupdate='1'", filled, "19.0.1.0.2")[0])
        plain = own + "    b = fields.Boolean()\n"
        self.assertEqual(self.cron("noupdate='1'", plain, "19.0.1.0.3"), [])

    def test_own_model(self):
        self.assertEqual(
            self.errors(MODEL.format("_name = 'pan.x'") + "    a = fields.Char()\n"), []
        )


if __name__ == "__main__":
    unittest.main()
