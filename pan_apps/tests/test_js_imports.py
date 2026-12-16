# SPDX-License-Identifier: LGPL-3.0-or-later
"""Every name our JavaScript imports from Odoo exists in this Odoo. One that
moved between versions keeps the whole file from loading, which only a
browser shows: the tours skip where there is no Chrome, as in the official
image."""

import re
from pathlib import Path

from odoo.modules.module import get_module_path
from odoo.tests import TransactionCase, tagged

IMPORT = re.compile(r'^import\s+\{([^}]*)\}\s+from\s+"(@[\w-]+)/([^"]+)";', re.M)


def _source(addon, path):
    """What Odoo serves as `@addon/path`, or None."""
    root = Path(get_module_path(addon, display_warning=False) or "/none") / "static"
    if (addon, path) == ("odoo", "owl"):
        root = Path(get_module_path("web")) / "static"
        # Owl itself, and what Odoo adds to it.
        files = [*root.glob("lib/owl/owl.js"), *root.glob("src/owl2/*.js")]
    else:
        files = [
            file
            for file in (root / "src" / f"{path}.js", root / "src" / path / "index.js")
            if file.is_file()
        ]
    return "\n".join(file.read_text() for file in files) or None


def _exported(name, source):
    name = re.escape(name)
    return re.search(
        rf"^export (?:default )?(?:async )?(?:const|let|function\*?|class) {name}\b"
        rf"|^export \{{[^}}]*\b{name}\b"
        rf"|\b(?:exports|owl)\.{name} = |^\s+{name}: \(\) => ",
        source,
        re.M,
    )


@tagged("post_install", "-at_install")
class TestJsImports(TransactionCase):
    def test_what_we_import_from_odoo_is_there(self):
        src = Path(get_module_path("pan_apps")) / "static" / "src"
        owl = _source("odoo", "owl")
        checked = 0
        for file in sorted(src.rglob("*.js")):
            text = file.read_text()
            for names, addon, path in IMPORT.findall(text):
                where = f"{file.name}: {addon}/{path}"
                source = owl if path == "owl" else _source(addon[1:], path)
                self.assertTrue(source, f"{where} is not in this Odoo")
                for name in filter(None, (n.strip() for n in names.split(","))):
                    name = name.split(" as ")[0]
                    self.assertTrue(
                        _exported(name, source), f"{where} does not export {name}"
                    )
                    checked += 1
            if _exported("useProps", owl):
                # Owl 3 refuses a component with static props.
                self.assertNotRegex(text, r"static (props|defaultProps)\b")
        self.assertGreater(checked, 10)
