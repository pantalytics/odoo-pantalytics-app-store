#!/usr/bin/env bash
# A change to the module needs a higher manifest version, or no host runs
# -u and the change never reaches a database. BASE_REF: the branch to
# compare against (default origin/main).
set -euo pipefail
base="${BASE_REF:-origin/main}"
git diff --quiet "$base" -- pan_apps && { echo "pan_apps unchanged."; exit 0; }
ver() { python3 -c "import ast,sys;print(ast.literal_eval(sys.stdin.read())['version'])"; }
new="$(ver < pan_apps/__manifest__.py)"
old="$(git show "$base:pan_apps/__manifest__.py" 2>/dev/null | ver 2>/dev/null || echo none)"
[[ "$old" == none ]] && { echo "New module at $new."; exit 0; }
python3 -c "import sys;a,b=(tuple(map(int,v.split('.'))) for v in sys.argv[1:]);sys.exit(0 if b>a else 1)" "$old" "$new" \
  || { echo "pan_apps changed but its version did not go up ($old -> $new)."; exit 1; }
echo "Version $old -> $new."
