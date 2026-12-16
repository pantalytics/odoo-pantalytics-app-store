#!/usr/bin/env bash
# 18, 19 and 20 are released together (CLAUDE.md, Branches): a release to
# 19.0 waits until 18.0 and 20.0 carry the same version. CI runs this on a
# pull request to 19.0; it fails while one of them is behind this checkout.
set -euo pipefail
cd "$(dirname "$0")/.."
number() { python3 -c "import ast,sys;print('.'.join(ast.literal_eval(sys.stdin.read())['version'].split('.')[2:]))"; }
want="$(number < pan_apps/__manifest__.py)"
behind=0
for series in 18.0 20.0; do
  git fetch -q --no-tags origin "$series"
  have="$(git show FETCH_HEAD:pan_apps/__manifest__.py | number)"
  if python3 -c "import sys;a,b=(tuple(map(int,v.split('.'))) for v in sys.argv[1:]);sys.exit(0 if a>=b else 1)" "$have" "$want"; then
    echo "$series is at $have."
  else
    echo "::error::$series is at $have, this release is $want. Merge its port, then run this job again."
    behind=1
  fi
done
exit "$behind"
