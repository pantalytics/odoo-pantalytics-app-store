#!/usr/bin/env bash
# The trial run (release_run.py) in the Odoo image, for a checkout and its base:
#
#   tools/release_run.sh origin/main [19.0 [--modules pan_apps]]
#
# Run it in the app's checkout. Needs Docker. Apps on Odoo Enterprise are
# skipped with a note: the image is Community.
set -euo pipefail
BASE=$1
SERIES=${2:-19.0}
shift $(($# < 2 ? $# : 2))
TOOLS=$(cd "$(dirname "$0")" && pwd)
WORK=$(mktemp -d)
NAME="release-run-$$"
cleanup() {
    docker rm -f "$NAME-db" >/dev/null 2>&1 || true
    docker network rm "$NAME" >/dev/null 2>&1 || true
    rm -rf "$WORK"
}
trap cleanup EXIT

mkdir "$WORK/old" "$WORK/new" "$WORK/apps"
git archive "$(git merge-base "$BASE" HEAD)" | tar -x -C "$WORK/old"
git archive HEAD | tar -x -C "$WORK/new"
if [ ! -d "$WORK/new/pan_apps" ]; then
    if [ "$SERIES" = 19.0 ]; then
        cp -r "$TOOLS/../pan_apps" "$WORK/apps/"
    else
        # Odoo skips a module made for another series: take pan_apps from its branch.
        git -C "$TOOLS" fetch -q --depth 1 origin "$SERIES"
        git -C "$TOOLS/.." archive FETCH_HEAD pan_apps | tar -x -C "$WORK/apps"
    fi
fi
chmod -R a+rX "$WORK"

docker network create "$NAME" >/dev/null
docker run -d --name "$NAME-db" --network "$NAME" --tmpfs /var/lib/postgresql/data \
    -e POSTGRES_USER=odoo -e POSTGRES_PASSWORD=odoo postgres:16 -c fsync=off >/dev/null
for _ in $(seq 30); do
    docker exec "$NAME-db" pg_isready -q -h 127.0.0.1 -U odoo && break
    sleep 1
done
docker run --rm --network "$NAME" --user root --entrypoint bash \
    -v "$WORK:/work:ro" -v "$TOOLS:/tools:ro" -e GITHUB_ACTIONS \
    -e PGHOST="$NAME-db" -e PGUSER=odoo -e PGPASSWORD=odoo -e PYTHONDONTWRITEBYTECODE=1 \
    -e LC_ALL=C.UTF-8 \
    "odoo:$SERIES" -c '
        ODOO=odoo
        if [ -f /work/new/requirements.txt ]; then
            # A venv over the packages of Debian: pip cannot replace those in place.
            python3 -m venv --without-pip --system-site-packages /opt/venv &&
                /opt/venv/bin/python -m pip install -q -r /work/new/requirements.txt || exit 1
            printf "#!/bin/sh\nexec /opt/venv/bin/python /usr/bin/odoo \"\$@\"\n" >/usr/local/bin/odoo-venv
            chmod +x /usr/local/bin/odoo-venv
            ODOO=odoo-venv
        fi
        pip3 install -q --break-system-packages --ignore-installed playwright==1.56.0
        playwright install --with-deps --only-shell chromium >/dev/null
        python3 /tools/release_run.py --odoo "$ODOO" --old /work/old --new /work/new --path /work/apps \
            --path /usr/lib/python3/dist-packages/odoo/addons "$@"' trial "$@"
