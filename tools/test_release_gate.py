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
        self.assertIn(
            "prefetch=False", self.errors(PARTNER + "    x_a = fields.Char()\n")[0]
        )
        self.assertIn(
            "prefetch=False",
            self.errors(PARTNER + "    x_a = fields.Char(compute='_c', store=True)\n")[
                0
            ],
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

    def test_own_model(self):
        self.assertEqual(
            self.errors(MODEL.format("_name = 'pan.x'") + "    a = fields.Char()\n"), []
        )


if __name__ == "__main__":
    unittest.main()
