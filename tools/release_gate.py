#!/usr/bin/env python3
"""The release gate every Pantalytics Odoo app shares (README, Release gate).

    python3 release_gate.py <base-ref>      # in the app's checkout

A host such as CloudPepper runs `-u` only for a higher manifest version, and
sometimes brings the code without running it at all. So a change must:

1. raise the version of every module it touches, within the same Odoo series,
   and keep the module: a database cannot follow a rename or a removal;
2. survive a database that missed the upgrade: a new column on a model that
   other modules read (res.partner, ir.module.module) is prefetch=False. Any
   read of that model fails on the missing column otherwise, and with it
   every page. A higher version does not help: CloudPepper then skips `-u`;
3. not fill a new column on such a model during the upgrade (a default, a
   stored compute): a cron writing the same rows aborts it. A pre-migrate
   creates the column instead. The same holds for the app's own tables when the
   app has a cron;
4. leave running crons alone: a cron record outside noupdate="1" is rewritten
   by every upgrade, and Odoo refuses that while the cron runs;
5. put migrations in a folder this upgrade runs: above the old version, up to
   the new one;
6. keep the type of an existing field.

What only shows when it runs (code that does not load, a view that breaks the
upgrade, a column read at sign-in) is for release_run.py.

No database and no Odoo needed: it reads the source with ast.
"""

import ast
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ElementTree

# Fields without a column of their own on the model's table.
NO_COLUMN = {"One2many", "Many2many"}
IN_ATTACHMENT = {"Binary", "Image"}
# Options that give the column another type.
RETYPES = ("translate", "company_dependent")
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
    """(series or None, numbers). Odoo reads 2.15.5 as <its series>.2.15.5."""
    return split_version(ast.literal_eval(source)["version"])


def split_version(text):
    parts = tuple(int(part) for part in text.split("."))
    return (parts[:2], parts[2:]) if len(parts) > 3 else (None, parts)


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
    {field: (line, safe, filled, type)}, filled when an upgrade writes every row."""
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
                kind + "".join(f", {o}" for o in RETYPES if options.get(o)),
            )
        yield name or (inherit[0] if inherit else None), inherit, columns


def module_columns(ref, module):
    """{(model, field): (path, line, safe, filled, type)} for the columns a module
    adds to models it does not define, through its own mixins too, and the
    same for the models it does define."""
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
    own = {
        (model, field): at for model, all in mixins.items() for field, at in all.items()
    }
    return found, own


def migrations(ref, module):
    """[(path, version folder, file name)] of the module's migration scripts."""
    paths = git(
        "ls-tree", "-r", "--name-only", ref, "--", f"{module}/migrations/"
    ).splitlines()
    return [
        (path, *path.split("/")[2:])
        for path in paths
        if path.count("/") == 3 and path.endswith(".py")
    ]


def running_crons(ref, module, manifest):
    """[(path, xml id)] of cron records an upgrade rewrites, and whether the
    module has crons at all."""
    rewritten, any_cron = [], False
    for name in ast.literal_eval(manifest).get("data", []):
        if not name.endswith(".xml"):
            continue
        path = f"{module}/{name}"
        try:
            root = ElementTree.fromstring((show(ref, path) or "<odoo/>").encode())
        except ElementTree.ParseError:
            continue  # the trial run says so, with the line

        def walk(node, kept):
            nonlocal any_cron
            kept = node.get("noupdate", "1" if kept else "0") in ("1", "True", "true")
            if node.tag == "record" and node.get("model") == "ir.cron":
                any_cron = True
                if not kept:
                    rewritten.append((path, node.get("id")))
            for child in node:
                walk(child, kept)

        walk(root, False)
    return rewritten, any_cron


def check_module(base, head, module, before):
    manifest = f"{module}/__manifest__.py"
    after = show(head, manifest)
    (old_series, old), (new_series, new) = version(before), version(after)
    text = " -> ".join(ast.literal_eval(m)["version"] for m in (before, after))
    print(f"{module}: {text}")
    if old_series and new_series and old_series != new_series:
        yield (
            manifest,
            1,
            f"{module} moves to another Odoo series ({text}): Odoo ignores the module.",
        )
    elif new <= old:
        yield (
            manifest,
            1,
            f"{module} changed but its version did not go up ({text}). No host would upgrade it.",
        )
    rewritten, any_cron = running_crons(head, module, after)
    for path, xml_id in rewritten:
        yield (
            path,
            1,
            f'Cron {xml_id} is not in a noupdate="1" block. Every upgrade then rewrites it, and '
            f"fails when the cron is running at that moment.",
        )
    before_scripts = {path for path, *_ in migrations(base, module)}
    created = ""
    for path, folder, name in migrations(head, module):
        try:
            runs = old < split_version(folder)[1] <= new
        except ValueError:
            runs = False
        runs = runs or folder == "0.0.0"  # Odoo's folder for every upgrade
        if not runs and path not in before_scripts:
            yield (
                path,
                1,
                f"This migration never runs: {folder} is not above the old version and up to the new "
                f"one ({text}).",
            )
        if name.startswith("pre") and (runs or path in before_scripts):
            created += re.sub(r"(#|--).*", "", show(head, path) or "")
    known, known_own = module_columns(base, module)
    columns, own = module_columns(head, module)
    old_models = {model for model, _field in known_own}
    was = {**known_own, **known}
    for key, (path, line, *_rest, kind) in {**own, **columns}.items():
        if key in was and was[key][-1] != kind:
            yield (
                path,
                line,
                f"{key[1]} on {key[0]} changes from {was[key][-1]} to {kind}. The upgrade fails on the first "
                f"value that does not convert, and the new code cannot read the old column. Add a new field "
                f"and move the data in a migration.",
            )
    if any_cron:
        columns = {
            **{
                (model, field): (path, line, True, filled, kind)
                for (model, field), (path, line, _safe, filled, kind) in own.items()
                if model in old_models
            },
            **columns,
        }
    for (model, name), (path, line, safe, filled, _kind) in sorted(columns.items()):
        if (model, name) in was:
            continue
        if filled and not re.search(rf"\b{name}\b", created):
            yield (
                path,
                line,
                f"New column {name} on {model} is filled for every row during the upgrade. A cron that "
                f"writes {model} at that moment aborts the upgrade. Create the column in a pre-migrate: "
                f"ALTER TABLE ... ADD COLUMN IF NOT EXISTS {name} ... DEFAULT ... (Odoo then no longer "
                f"fills or computes it for existing rows).",
            )
        if not safe:
            yield (
                path,
                line,
                f"New column {name} on {model} needs prefetch=False: an Odoo that got this code "
                f"without its upgrade fails on every read of {model}. If the field already exists "
                f"there, end the line with '# {EXISTING}'.",
            )


def check(base, head="HEAD"):
    errors = []
    start = git("merge-base", base, head).strip()
    changed = git("diff", "--name-only", "--no-renames", "-z", start, head).split("\0")
    touched = {path.split("/")[0] for path in changed}
    here = modules(head)
    for module in sorted(modules(base) & touched - here):
        errors.append(
            (
                module,
                1,
                f"{module} is gone or renamed. A database that has it installed loses it at once, "
                f"and its crons with it. Uninstall it everywhere first.",
            )
        )
    for module in sorted(here & touched):
        before = show(base, f"{module}/__manifest__.py")
        if before is None:
            print(f"{module}: new module.")
        else:
            errors += check_module(base, head, module, before)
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
