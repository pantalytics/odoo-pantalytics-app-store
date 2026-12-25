#!/usr/bin/env bash
# Install pan_apps in a fresh database on the official Odoo image and run
# its tests. The same script runs in CI and on a laptop; Docker is all it
# needs. ODOO_IMAGE / PG_IMAGE override the images (e.g. a registry mirror).
#
# TEST_TAGS narrows the run (e.g. /pan_apps:TestContract) while working on
# one file; CI runs them all.
#
# --mode=upgrade installs the release a customer runs first (BASE_REF,
# default origin/<series>, the release branch), then upgrades it to this
# checkout with -u and runs the tests there: the migrations run somewhere
# before a customer's database.
#
# --mode=behind installs that release too, then runs this checkout on it
# WITHOUT -u: a host that brought the code and did not upgrade. The modules
# must stay readable and our cron must finish the upgrade (tools/behind.py).
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
mode=fresh
for arg in "$@"; do
  case "$arg" in
    --mode=fresh) mode=fresh ;;
    --mode=upgrade) mode=upgrade ;;
    --mode=behind) mode=behind ;;
    *) echo "usage: $0 [--mode=fresh|--mode=upgrade|--mode=behind]" >&2; exit 2 ;;
  esac
done
series="$(python3 -c "import ast;print('.'.join(ast.literal_eval(open('$here/pan_apps/__manifest__.py').read())['version'].split('.')[:2]))")"
odoo_image="${ODOO_IMAGE:-odoo:$series}"
pg_image="${PG_IMAGE:-postgres:16}"
net="pan-apps-ci-$$"
log="$(mktemp)"
cleanup() { docker rm -fv "$net-db" >/dev/null 2>&1 || true; docker network rm "$net" >/dev/null 2>&1 || true; }
trap cleanup EXIT

docker network create "$net" >/dev/null
docker run -d --name "$net-db" --network "$net" \
  -e POSTGRES_USER=odoo -e POSTGRES_PASSWORD=odoo -e POSTGRES_DB=postgres "$pg_image" >/dev/null
for _ in $(seq 1 30); do docker exec "$net-db" pg_isready -U odoo >/dev/null 2>&1 && break; sleep 1; done

# The platform's golden contracts, when its checkout is beside this one (or
# PLATFORM_CHECKOUT names it): test_contract.py checks our copies are
# byte-identical to its, and skips with the reason when they are not here.
platform_fixtures="${PLATFORM_CHECKOUT:-$here/../odoo-mcp-pro-admin}/tests/fixtures"
fixtures_mount=()
if [[ -d "$platform_fixtures" ]]; then
  fixtures_mount=(-v "$(cd "$platform_fixtures" && pwd):/mnt/platform-fixtures:ro"
    -e PAN_APPS_PLATFORM_FIXTURES=/mnt/platform-fixtures)
fi

# The image's entrypoint takes the database from HOST / USER / PASSWORD.
odoo_run() {
  local addons="$1"; shift
  docker run --rm --network "$net" -v "$addons:/mnt/extra-addons:ro" \
    "${fixtures_mount[@]}" \
    ${server_url:+-e PAN_APPS_SERVER_URL="$server_url"} \
    -e HOST="$net-db" -e USER=odoo -e PASSWORD=odoo "$odoo_image" \
    odoo -d ci \
    --addons-path=/usr/lib/python3/dist-packages/odoo/addons,/mnt/extra-addons "$@"
}

install="-i"
server_url=""
if [[ "$mode" != fresh ]]; then
  base_ref="${BASE_REF:-origin/$series}"
  if [[ "$mode" == behind ]] && git -C "$here" diff --quiet "$base_ref" -- pan_apps; then
    # Right after a release the app is the release: no code to run ahead of it.
    # Any change to the app without a new version still fails in behind.py.
    echo "behind: pan_apps is the same as on $base_ref, nothing to try"
    exit 0
  fi
  base="$(mktemp -d)"
  trap 'cleanup; rm -rf "$base"' EXIT
  git -C "$here" archive "$base_ref" pan_apps | tar -x -C "$base"
  chmod -R a+rX "$base"
  echo "Installing pan_apps as on $base_ref, then $mode with this checkout."
  # The install reads the catalog: never from production, nothing answers here.
  server_url="http://127.0.0.1:9"
  odoo_run "$base" -i pan_apps,hr --stop-after-init
  if [[ "$mode" == behind ]]; then
    docker run --rm -i --network "$net" -v "$here:/mnt/extra-addons:ro" \
      -e PAN_APPS_SERVER_URL="$server_url" \
      -e HOST="$net-db" -e USER=odoo -e PASSWORD=odoo "$odoo_image" \
      odoo shell -d ci --no-http \
      --addons-path=/usr/lib/python3/dist-packages/odoo/addons,/mnt/extra-addons \
      < "$here/tools/behind.py" 2>&1 | tee "$log"
    grep -q "^behind: ok" "$log"
    exit
  fi
  server_url=""
  install="-u"
fi
odoo_run "$here" "$install" pan_apps,hr \
  --test-enable --test-tags="${TEST_TAGS:-pan_apps}" --stop-after-init --log-level=test 2>&1 | tee "$log"

summary="$(grep -E "[0-9]+ failed, [0-9]+ error\(s\) of [0-9]+ tests" "$log" | tail -1 || true)"
echo "summary: ${summary:-none}"
[[ -n "$summary" ]] || { echo "No test summary: the tests did not run."; exit 1; }
[[ "$summary" =~ \ 0\ failed,\ 0\ error ]] || exit 1
[[ ! "$summary" =~ of\ 0\ tests ]] || { echo "Zero tests ran."; exit 1; }
