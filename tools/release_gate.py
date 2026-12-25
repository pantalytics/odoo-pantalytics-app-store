#!/usr/bin/env python3
"""The release gate every Pantalytics Odoo app shares (README, Release gate).

    python3 release_gate.py <base-ref>      # in the app's checkout

A host such as CloudPepper runs `-u` only for a higher manifest version, and
sometimes brings the code without running it at all. So a change must:

1. raise the version of every module it touches;
2. survive a database that missed the upgrade: a new column on a model that
   other modules read (res.partner, ir.module.module) is prefetch=False. Any
   read of that model fails on the missing column otherwise, and with it
   every page. A higher version does not help: CloudPepper then skips `-u`;
3. not fill a new column on such a model during the upgrade (a default, a
   stored compute): a cron writing the same rows aborts it. A pre-migrate
   creates the column instead.

It cannot see code that reads a new column on every page, a view that breaks
the upgrade or code that does not load: the app's own tests do that.

No database and no Odoo needed: it reads the source with ast.
"""

import ast
import os
import re
import subprocess
import sys

# Fields without a column of their own on the model's table.
NO_COLUMN = {"One2many", "Many2many"}
IN_ATTACHMENT = {"Binary", "Image"}
# On the field's first line: it redefines a field Odoo or another app already has.
EXISTING = "release-gate: existing column"


def git(*args):
    return subprocess.run(
        ["git", *args], capture_output=True, text=True, check=True
    ).stdout


def show(ref, path):
    done = subprocess.run(
        ["git", "show", f"{ref}:{path}"], capture_output=True, text=True
    )
    return done.stdout if done.returncode == 0 else None


def modules(ref):
    """Folders at the repository's root that hold a manifest."""
    names = git("ls-tree", "-r", "--name-only", ref).splitlines()
    return {
        n.split("/")[0]
        for n in names
        if n.count("/") == 1 and n.endswith("/__manifest__.py")
    }


def version(source):
    return tuple(int(part) for part in ast.literal_eval(source)["version"].split("."))


def literal(node):
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError):
        return None


def has_column(kind, call):
    options = {k.arg: literal(k.value) for k in call.keywords}
    names = set(options)
    if kind in NO_COLUMN or "selection_add" in names:
        return False
    if kind in IN_ATTACHMENT and options.get("attachment") is not False:
        return False
    if names & {"compute", "related"}:
        return options.get("store") is True
    return options.get("store") is not False


def field_kind(value, imported):
    """Char for fields.Char(...), and for Char(...) imported from odoo.fields."""
    if not isinstance(value, ast.Call):
        return None
    func = value.func
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        return func.attr if func.value.id == "fields" else None
    return imported.get(func.id) if isinstance(func, ast.Name) else None


def classes(source):
    """(name, inherit, columns) per model class; columns is
    {field: (line, safe, filled)}, filled when an upgrade writes every row."""
    tree = ast.parse(source)
    lines = source.splitlines()
    constants, imported = {}, {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            constants[node.targets[0].id] = literal(node.value)
        elif isinstance(node, ast.ImportFrom) and node.module == "odoo.fields":
            imported.update({a.asname or a.name: a.name for a in node.names})

    def value_of(node):
        if isinstance(node, ast.Name):
            return constants.get(node.id)
        if isinstance(node, (ast.List, ast.Tuple)):
            return [value_of(item) for item in node.elts]
        return literal(node)

    for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
        if any(
            isinstance(b, ast.Attribute) and b.attr == "TransientModel"
            for b in cls.bases
        ):
            continue
        assigned = {}
        for node in cls.body:
            target = (
                node.targets[0]
                if isinstance(node, ast.Assign)
                else node.target
                if isinstance(node, ast.AnnAssign)
                else None
            )
            if isinstance(target, ast.Name) and node.value:
                assigned[target.id] = node
        inherit = "_inherit" in assigned and value_of(assigned["_inherit"].value)
        inherit = [inherit] if isinstance(inherit, str) else list(inherit or [])
        name = "_name" in assigned and value_of(assigned["_name"].value)
        columns = {}
        for field, node in assigned.items():
            kind = field_kind(node.value, imported)
            if not kind or not has_column(kind, node.value):
                continue
            options = {k.arg: literal(k.value) for k in node.value.keywords}
            existing = EXISTING in lines[node.lineno - 1]
            columns[field] = (
                node.lineno,
                existing or options.get("prefetch", True) is False,
                not existing and bool(set(options) & {"default", "compute", "related"}),
            )
        yield name or (inherit[0] if inherit else None), inherit, columns


def module_columns(ref, module):
    """{(model, field): (path, line, safe, filled)} for the columns a module
    adds to models it does not define, through its own mixins too."""
    found, mixins, joined = {}, {}, []
    for path in git(
        "ls-tree", "-r", "--name-only", ref, "--", f"{module}/"
    ).splitlines():
        if not path.endswith(".py") or "/tests/" in path or "/migrations/" in path:
            continue
        for model, inherit, columns in classes(show(ref, path) or ""):
            placed = {field: (path, *rest) for field, rest in columns.items()}
            if model in inherit:
                found.update({(model, field): at for field, at in placed.items()})
                joined += [(model, parent) for parent in inherit if parent != model]
            else:
                mixins.setdefault(model, {}).update(placed)
    for model, parent in joined:
        for field, at in mixins.get(parent, {}).items():
            found.setdefault((model, field), at)
    return found


def premigrated(ref, module):
    """The text of the module's pre-migration scripts."""
    return "\n".join(
        show(ref, path) or ""
        for path in git(
            "ls-tree", "-r", "--name-only", ref, "--", f"{module}/migrations/"
        ).splitlines()
        if path.split("/")[-1].startswith("pre") and path.endswith(".py")
    )


def check(base, head="HEAD"):
    errors = []
    start = git("merge-base", base, head).strip()
    changed = git("diff", "--name-only", start, head).splitlines()
    for module in sorted(modules(head) & {path.split("/")[0] for path in changed}):
        manifest = f"{module}/__manifest__.py"
        new = version(show(head, manifest))
        before = show(base, manifest)
        if before is None:
            print(f"{module}: new module.")
            continue
        old = version(before)
        text = f"{'.'.join(map(str, old))} -> {'.'.join(map(str, new))}"
        if old[:2] != new[:2]:
            print(f"{module}: another Odoo series ({text}), version not compared.")
        elif new <= old:
            errors.append(
                (
                    manifest,
                    1,
                    f"{module} changed but its version did not go up ({text}). No host would upgrade it.",
                )
            )
        known = module_columns(base, module)
        created = premigrated(head, module)
        for (model, name), (path, line, safe, filled) in sorted(
            module_columns(head, module).items()
        ):
            if (model, name) in known:
                continue
            if filled and not re.search(rf"\b{name}\b", created):
                errors.append(
                    (
                        path,
                        line,
                        f"New column {name} on {model} is filled for every row during the upgrade. A cron that "
                        f"writes {model} at that moment aborts the upgrade. Create the column in a pre-migrate: "
                        f"ALTER TABLE ... ADD COLUMN IF NOT EXISTS {name} ... DEFAULT ... (Odoo then no longer "
                        f"fills or computes it for existing rows).",
                    )
                )
            if not safe:
                errors.append(
                    (
                        path,
                        line,
                        f"New column {name} on {model} needs prefetch=False: an Odoo that got this code "
                        f"without its upgrade fails on every read of {model}. If the field already exists "
                        f"there, end the line with '# {EXISTING}'.",
                    )
                )
        print(f"{module}: {text}")
    return errors


def main():
    if len(sys.argv) != 2:
        sys.exit("usage: release_gate.py <base-ref>")
    errors = check(sys.argv[1])
    for path, line, message in errors:
        prefix = (
            f"::error file={path},line={line}::"
            if os.environ.get("GITHUB_ACTIONS")
            else f"{path}:{line}: "
        )
        print(f"{prefix}{message}")
    if errors:
        sys.exit(1)
    print("release gate: ok")


if __name__ == "__main__":
    main()
