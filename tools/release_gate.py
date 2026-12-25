#!/usr/bin/env python3
"""The release gate every Pantalytics Odoo app shares (README, Release gate).

    python3 release_gate.py <base-ref>      # in the app's checkout

A host such as CloudPepper runs `-u` only for a higher manifest version, and
sometimes brings the code without running it at all. So a change must:

1. raise the version of every module it touches;
2. survive a database that missed the upgrade: a new column on a model that
   other modules read (res.partner, ir.module.module) is prefetch=False. Any
   read of that model fails on the missing column otherwise, and with it
   every page.

No database and no Odoo needed: it reads the source with ast.
"""

import ast
import os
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


def has_column(call):
    kind = call.func.attr
    options = {k.arg: literal(k.value) for k in call.keywords}
    names = set(options)
    if kind in NO_COLUMN or "selection_add" in names:
        return False
    if kind in IN_ATTACHMENT and options.get("attachment") is not False:
        return False
    if names & {"compute", "related"}:
        return options.get("store") is True
    return options.get("store") is not False


def shared_columns(source):
    """{(model, field): (line, safe)} for the columns this file adds to a
    model it does not define itself."""
    found = {}
    lines = source.splitlines()
    for cls in (n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.ClassDef)):
        if any(
            isinstance(b, ast.Attribute) and b.attr == "TransientModel"
            for b in cls.bases
        ):
            continue
        assigned = [
            (n.targets[0].id, n.value, n.lineno)
            for n in cls.body
            if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)
        ]
        values = {name: literal(value) for name, value, _line in assigned}
        inherit = values.get("_inherit")
        inherit = [inherit] if isinstance(inherit, str) else list(inherit or [])
        if not inherit:
            continue
        model = values.get("_name") or inherit[0]
        if model not in inherit:
            continue
        for name, value, line in assigned:
            if not (
                isinstance(value, ast.Call)
                and isinstance(value.func, ast.Attribute)
                and isinstance(value.func.value, ast.Name)
                and value.func.value.id == "fields"
                and has_column(value)
            ):
                continue
            safe = EXISTING in lines[line - 1] or any(
                k.arg == "prefetch" and literal(k.value) is False
                for k in value.keywords
            )
            found[model, name] = (line, safe)
    return found


def module_columns(ref, module):
    found = {}
    for path in git(
        "ls-tree", "-r", "--name-only", ref, "--", f"{module}/"
    ).splitlines():
        if (
            path.endswith(".py")
            and "/tests/" not in path
            and "/migrations/" not in path
        ):
            for key, (line, safe) in shared_columns(show(ref, path) or "").items():
                found[key] = (path, line, safe)
    return found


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
        for (model, name), (path, line, safe) in sorted(
            module_columns(head, module).items()
        ):
            if (model, name) not in known and not safe:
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
