#!/usr/bin/env bash
# The store on a self-hosted Odoo, end to end (docs/plans/self-hosted.md,
# "Done when"). The official Odoo image for the manifest's series, a named
# data volume, only pan_apps added, no Pantalytics account. A stub platform
# (tools/e2e/stub_platform.py) serves the catalog with real commits of our
# public app repositories; pan_apps downloads them from GitHub.
#
# Steps run as `odoo shell` scripts (tools/e2e/steps). Exits non-zero on the
# first failure. Docker and git are all it needs. ODOO_IMAGE / PG_IMAGE
# override the images (e.g. a registry mirror), as in ci_test.sh.
# E2E_STOP_AFTER=<step script> stops after that step, e.g. catalog.py.
# E2E_ARCHIVES_FROM_GIT=1: for a sandbox whose proxy serves git reads of
# AI Pro but not its codeload archive, AI Pro's archive is built from a git
# clone of the same commit (`git archive`, the same top folder and commit
# comment GitHub's has). Everything else still comes from GitHub.
#
# Behind an HTTPS proxy on this machine's loopback (a sandbox), Odoo runs on
# the host network so it can reach the proxy; it then finds the database and
# the stub on ports published on 127.0.0.1.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
e2e="$here/tools/e2e"
series="$(python3 -c "import ast;print('.'.join(ast.literal_eval(open('$here/pan_apps/__manifest__.py').read())['version'].split('.')[:2]))")"
odoo_image="${ODOO_IMAGE:-odoo:$series}"
pg_image="${PG_IMAGE:-postgres:16}"
net="pan-apps-e2e-$$"
volume="$net-data"
work="$(mktemp -d)"
chmod 755 "$work"
db=e2e
results=()

free_port() { python3 -c "import socket;s=socket.socket();s.bind(('127.0.0.1',0));print(s.getsockname()[1])"; }

cleanup() {
  docker rm -fv "$net-odoo" "$net-stub" "$net-db" >/dev/null 2>&1 || true
  docker volume rm "$volume" >/dev/null 2>&1 || true
  docker network rm "$net" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT

summary() {
  echo
  echo "== e2e summary (Odoo $series, $odoo_image) =="
  for line in "${results[@]}"; do echo "  $line"; done
}

fail() {
  results+=("FAIL  $1")
  echo "FAIL: $1" >&2
  echo "--- last Odoo log ---" >&2
  docker logs --tail 80 "$net-odoo" 2>&1 | sed 's/^/  /' >&2 || true
  echo "--- calls to the stub platform ---" >&2
  sed 's/^/  /' "$work/calls.jsonl" >&2 2>/dev/null || true
  summary
  exit 1
}
pass() { results+=("pass  $1"); echo "pass: $1"; }

# ---- the commits the catalog names ---------------------------------------

# The free app: Open Style where it has a branch for this series, else MCP
# Pro Governance (free too, on every series we support).
head_of() { git ls-remote "$1" "refs/heads/$series" | cut -f1; }
free_repo=https://github.com/pantalytics/odoo-open-style
free_app="style_pro,pan_style_pro,Open Style,$free_repo"
free_new="$(head_of "$free_repo")"
if [[ -z "$free_new" ]]; then
  free_repo=https://github.com/pantalytics/odoo-mcp-pro-governance
  free_app="mcp_pro_governance,pan_mcp_pro_governance,MCP Pro Governance,$free_repo"
  free_new="$(head_of "$free_repo")"
fi
IFS=, read -r free_key free_module free_name _ <<<"$free_app"
mail_sha="$(head_of https://github.com/pantalytics/pan_mail_pro)"
ai_sha="$(head_of https://github.com/pantalytics/pan_ai_pro)"
[[ -n "$free_new" ]] || fail "no free app has a $series branch: nothing to install on this series"
[[ -n "$mail_sha" ]] || fail "Mail Pro has no $series branch"
# The update step needs an older real commit of the same branch.
git clone -q --bare --filter=blob:none --depth 2 --branch "$series" "$free_repo" "$work/free.git"
free_old="$(git -C "$work/free.git" rev-parse HEAD~1)"
bad_sha=0123456789abcdef0123456789abcdef01234567
echo "$free_name $series: $free_old (older), $free_new (head); Mail Pro: $mail_sha; AI Pro: ${ai_sha:-none}"
catalog() { python3 "$e2e/catalog.py" "$work/catalog.json" "$series" "$free_app" "$1" "$mail_sha" "$ai_sha"; }
catalog "$free_old"
mkdir -p "$work/archives"
if [[ -n "${E2E_ARCHIVES_FROM_GIT:-}" && -n "$ai_sha" ]]; then
  git clone -q --bare --filter=blob:none --depth 1 --branch "$series" \
    https://github.com/pantalytics/pan_ai_pro "$work/ai.git"
  git -C "$work/ai.git" archive --format=zip --prefix="pan_ai_pro-$ai_sha/" \
    -o "$work/archives/pan_ai_pro-$ai_sha.zip" "$ai_sha"
  echo "note: AI Pro's archive is built from git (E2E_ARCHIVES_FROM_GIT)"
fi
: >"$work/calls.jsonl"

# ---- network, database, stub ----------------------------------------------

proxy="${HTTPS_PROXY:-${https_proxy:-}}"
host_mode=
[[ "$proxy" =~ ://(127\.0\.0\.1|localhost|\[::1\])[:/] ]] && host_mode=1
# E2E_NETWORK=bridge|host overrides the guess.
case "${E2E_NETWORK:-}" in bridge) host_mode= ;; host) host_mode=1 ;; esac
pg_port="$(free_port)"
stub_port="$(free_port)"
http_port=8069
docker network create "$net" >/dev/null
docker volume create "$volume" >/dev/null
docker run -d --name "$net-db" --network "$net" -p "127.0.0.1:$pg_port:5432" \
  -e POSTGRES_USER=odoo -e POSTGRES_PASSWORD=odoo -e POSTGRES_DB=postgres "$pg_image" >/dev/null
docker run -d --name "$net-stub" --network "$net" -p "127.0.0.1:$stub_port:8000" \
  --user "$(id -u):$(id -g)" -v "$e2e:/e2e:ro" -v "$work:/data" \
  --entrypoint python3 "$odoo_image" /e2e/stub_platform.py /data 8000 >/dev/null
for _ in $(seq 1 30); do docker exec "$net-db" pg_isready -U odoo >/dev/null 2>&1 && break; sleep 1; done

if [[ -n "$host_mode" ]]; then
  http_port="$(free_port)"
  net_args=(--network host)
  db_host=127.0.0.1 db_port="$pg_port"
  stub_host=127.0.0.1
  stub_url="http://127.0.0.1:$stub_port"
else
  net_args=(--network "$net")
  db_host="$net-db" db_port=5432
  # pan_apps takes plain http only from a local or private address: the IP.
  stub_host="$(docker inspect -f "{{(index .NetworkSettings.Networks \"$net\").IPAddress}}" "$net-stub")"
  stub_url="http://$stub_host:8000"
fi

env_args=(-e "PAN_APPS_SERVER_URL=$stub_url" -e "E2E_SERIES=$series" -e "E2E_FREE=$free_module" -e "E2E_FREE_KEY=$free_key" -e "E2E_AI=${ai_sha:+pan_ai_pro}")
for name in HTTPS_PROXY https_proxy HTTP_PROXY http_proxy; do
  [[ -n "${!name:-}" ]] && env_args+=(-e "$name=${!name}")
done
no_proxy_list="${NO_PROXY:-${no_proxy:-}}"
no_proxy_list="localhost,127.0.0.1,$stub_host,$db_host${no_proxy_list:+,$no_proxy_list}"
env_args+=(-e "NO_PROXY=$no_proxy_list" -e "no_proxy=$no_proxy_list")
ca=/root/.ccr/ca-bundle.crt
mount_args=(-v "$here/pan_apps:/mnt/extra-addons/pan_apps:ro" -v "$volume:/var/lib/odoo"
  -v "$work/archives:/e2e-archives:ro")
if [[ -r "$ca" ]]; then
  mount_args+=(-v "$ca:/etc/ssl/e2e-ca.crt:ro")
  env_args+=(-e REQUESTS_CA_BUNDLE=/etc/ssl/e2e-ca.crt -e SSL_CERT_FILE=/etc/ssl/e2e-ca.crt -e PIP_CERT=/etc/ssl/e2e-ca.crt)
fi
db_args=(--db_host "$db_host" --db_port "$db_port" --db_user odoo --db_password odoo)
# The image's entrypoint takes the database from HOST / PORT / USER / PASSWORD
# (and overrides --db_host with them); `docker exec` skips the entrypoint.
env_args+=(-e "HOST=$db_host" -e "PORT=$db_port" -e USER=odoo -e PASSWORD=odoo)
odoo_args=(-d "$db" --db-filter "^$db\$" --addons-path /mnt/extra-addons
  --http-port "$http_port" --max-cron-threads 0)

# ---- Odoo ------------------------------------------------------------------

docker run --rm "${net_args[@]}" "${env_args[@]}" "${mount_args[@]}" "$odoo_image" \
  odoo "${odoo_args[@]}" -i pan_apps --stop-after-init >"$work/init.log" 2>&1 \
  || { tail -40 "$work/init.log"; fail "pan_apps installs in a fresh database"; }
pass "pan_apps installs in a fresh database"

start_odoo() {
  docker run -d --name "$net-odoo" "${net_args[@]}" "${env_args[@]}" "${mount_args[@]}" \
    "$odoo_image" odoo "${odoo_args[@]}" >/dev/null
  for _ in $(seq 1 90); do
    if docker exec "$net-odoo" python3 -c "import urllib.request as u;u.urlopen('http://127.0.0.1:$http_port/web/login',timeout=5)" >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done
  return 1
}

# step <name> <script> [VAR=value ...]: the script after the prelude, in an
# Odoo shell inside the running Odoo container.
step() {
  local label="$1" script="$2" out
  shift 2
  local extra=()
  for pair in "$@"; do extra+=(-e "$pair"); done
  echo "-- $label"
  out="$(cat "$e2e/steps/_prelude.py" "$e2e/steps/$script" \
    | docker exec -i "${extra[@]}" "$net-odoo" odoo shell "${db_args[@]}" -d "$db" \
      --addons-path /mnt/extra-addons --no-http --log-level warn 2>&1)" || true
  echo "$out" | sed 's/^/  /'
  grep -q "^E2E-STEP-OK ${script%.py}\$" <<<"$out" || fail "$label"
  pass "$label"
  if [[ "${E2E_STOP_AFTER:-}" == "$script" ]]; then
    summary
    echo "Stopped after $script (E2E_STOP_AFTER)."
    exit 0
  fi
}

start_odoo || fail "Odoo serves /web/login"
pass "Odoo serves /web/login"

step "Apps lists the Pantalytics apps from the catalog" catalog.py
step "Activate on $free_name (free) runs" install_free.py
step "$free_name is installed from GitHub without an account" verify_installed.py "E2E_EXPECT_SHA=$free_old"
step "Activate on Mail Pro (paid) asks to connect" install_paid.py
step "Mail Pro is not installed before connecting" verify_paid.py

catalog "$free_new"
step "A newer $free_name commit arrives through Automatic Updates" update.py E2E_HOW=auto
step "$free_name is updated to the newer commit" verify_installed.py "E2E_EXPECT_SHA=$free_new"

catalog "$bad_sha"
step "Update on a commit GitHub cannot give" update.py E2E_HOW=button
step "The refusal is on the card and the code is kept" verify_refused.py "E2E_EXPECT_SHA=$free_new"
catalog "$free_new"

# A new container on the same volume: a restart, or an image update.
restart() {
  docker rm -fv "$net-odoo" >/dev/null
  start_odoo || fail "Odoo starts again on the same data volume"
  pass "Odoo starts again on the same data volume"
}
restart
step "$free_name survives the restart and loads" after_restart.py "E2E_EXPECT_SHA=$free_new"

pings="$(python3 - "$work/calls.jsonl" "$free_key" <<'EOF'
import json, sys
calls = [json.loads(line) for line in open(sys.argv[1]) if line.strip()]
pings = [c["body"] for c in calls if c["path"] == "/api/v1/apps/ping" and c["method"] == "POST"]
good = [
    p for p in pings
    if isinstance(p, dict) and p.get("app") == sys.argv[2] and p.get("event") in ("install", "update")
    and p.get("id") and p.get("version") and p.get("series")
]
for p in pings:
    print("  ping:", json.dumps(p))
print(len(good))
EOF
)"
echo "$pings" | sed '$d'
[[ "$(echo "$pings" | tail -1)" -gt 0 ]] || fail "An anonymous ping reached the platform"
pass "An anonymous ping reached the platform"

# AI Pro: a paid app with pinned Python packages. Paid apps connect first;
# the step stands in for an approved pairing of an Odoo no provider of ours
# hosts, as the unit tests do. Last, as it leaves this Odoo connected.
if [[ -n "$ai_sha" ]]; then
  step "Activate on AI Pro, connected and not hosted by us" install_ai.py
  step "pip installs AI Pro's Python packages, then the card asks for a restart" verify_ai_restart.py
  restart
  step "After the restart AI Pro installs; Odoo runs on its packages from the start" verify_ai.py "E2E_EXPECT_SHA=$ai_sha"
  restart
  step "AI Pro loads after another restart, with its packages" after_restart_ai.py "E2E_EXPECT_SHA=$ai_sha"
else
  results+=("skip  AI Pro has no $series branch")
  echo "skip: AI Pro has no $series branch"
fi

summary
echo "All steps passed."
