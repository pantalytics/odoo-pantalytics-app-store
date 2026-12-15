#!/usr/bin/env bash
# The new customer route for Mail Pro, end to end, in a real browser:
# Apps, Pantalytics Apps in the side panel, Activate on Mail Pro, Approve on the
# platform's page, back in Odoo, Mail Pro downloaded from GitHub and
# installed, its Settings card, and the Email Provider row once its signed
# entitlement arrived through pan_apps' heartbeat.
#
# The official Odoo image for the manifest's series with only pan_apps on
# the addons path, its own cron threads (nothing is run by hand), and the
# stub platform (tools/e2e/stub_platform.py) with an approval page and a
# signing key of its own; Odoo checks the signatures against its public
# half (PAN_APPS_PUBLIC_KEY). The catalog names the head of pan_mail_pro's
# series branch, so the real download runs.
#
# The browser part is tools/e2e/mail_pro_activate.py (Playwright, on this
# machine): it times every step and keeps a screenshot of each in
# E2E_SHOTS (default ./e2e-shots). E2E_KEEP=1 leaves the containers up.
# Docker, git and python3 with playwright are all it needs.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
e2e="$here/tools/e2e"
series="$(python3 -c "import ast;print('.'.join(ast.literal_eval(open('$here/pan_apps/__manifest__.py').read())['version'].split('.')[:2]))")"
odoo_image="${ODOO_IMAGE:-odoo:$series}"
pg_image="${PG_IMAGE:-postgres:16}"
# E2E_NET names the containers, so two runs side by side do not collide.
net="${E2E_NET:-pan-apps-e2emp}"
volume="$net-data"
work="$(mktemp -d)"
chmod 755 "$work"
shots="${E2E_SHOTS:-$PWD/e2e-shots}"
db=e2e

free_port() { python3 -c "import socket;s=socket.socket();s.bind(('127.0.0.1',0));print(s.getsockname()[1])"; }

cleanup() {
  if [[ -n "${E2E_KEEP:-}" ]]; then
    echo "E2E_KEEP: containers $net-{db,stub,odoo} and $work stay"
    return
  fi
  docker rm -f "$net-odoo" "$net-stub" "$net-db" >/dev/null 2>&1 || true
  docker volume rm "$volume" >/dev/null 2>&1 || true
  docker network rm "$net" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT
# A run that was stopped half way left these: start clean.
docker rm -f "$net-odoo" "$net-stub" "$net-db" >/dev/null 2>&1 || true
docker volume rm "$volume" >/dev/null 2>&1 || true
docker network rm "$net" >/dev/null 2>&1 || true

head_of() { git ls-remote "$1" "refs/heads/$series" | cut -f1; }
free_repo=https://github.com/pantalytics/odoo-style-pro
free_app="style_pro,pan_style_pro,Open Style,$free_repo"
free_sha="$(head_of "$free_repo")"
mail_sha="${E2E_MAIL_SHA:-$(head_of https://github.com/pantalytics/pan_mail_pro)}"
[[ -n "$mail_sha" ]] || { echo "Mail Pro has no $series branch" >&2; exit 1; }
echo "Mail Pro $series: $mail_sha; $free_app at ${free_sha:-none}"
python3 "$e2e/catalog.py" "$work/catalog.json" "$series" "$free_app" "$free_sha" "$mail_sha" ""
: >"$work/calls.jsonl"

read -r private public < <(docker run --rm -v "$e2e:/e2e:ro" --entrypoint python3 "$odoo_image" /e2e/stub_platform.py keygen)

http_port="$(free_port)"
stub_port="$(free_port)"
docker network create "$net" >/dev/null
docker volume create "$volume" >/dev/null
docker run -d --name "$net-db" --network "$net" \
  -e POSTGRES_USER=odoo -e POSTGRES_PASSWORD=odoo -e POSTGRES_DB=postgres "$pg_image" >/dev/null
docker run -d --name "$net-stub" --network "$net" -p "127.0.0.1:$stub_port:8000" \
  --user "$(id -u):$(id -g)" -v "$e2e:/e2e:ro" -v "$work:/data" \
  -e "PAN_STUB_PRIVATE_KEY=$private" -e "STUB_PUBLIC_URL=http://localhost:$stub_port" \
  --entrypoint python3 "$odoo_image" /e2e/stub_platform.py /data 8000 >/dev/null
for _ in $(seq 1 30); do docker exec "$net-db" pg_isready -U odoo >/dev/null 2>&1 && break; sleep 1; done
# pan_apps takes plain http only from a local or private address: the IP.
stub_host="$(docker inspect -f "{{(index .NetworkSettings.Networks \"$net\").IPAddress}}" "$net-stub")"

env_args=(-e "PAN_APPS_SERVER_URL=http://$stub_host:8000" -e "PAN_APPS_PUBLIC_KEY=$public"
  -e "PAN_MAIL_PRO_LICENSE_PUBLIC_KEY=$public"
  -e "HOST=$net-db" -e PORT=5432 -e USER=odoo -e PASSWORD=odoo)
mount_args=(-v "$here/pan_apps:/mnt/extra-addons/pan_apps:ro" -v "$volume:/var/lib/odoo")
odoo_args=(-d "$db" --db-filter "^$db\$" --addons-path /mnt/extra-addons)

docker run --rm --network "$net" "${env_args[@]}" "${mount_args[@]}" "$odoo_image" \
  odoo "${odoo_args[@]}" -i pan_apps --stop-after-init >"$work/init.log" 2>&1 \
  || { tail -40 "$work/init.log"; echo "FAIL: pan_apps installs in a fresh database" >&2; exit 1; }
echo "pass: pan_apps installs in a fresh database"

# Odoo as a customer runs it: its own cron threads, nothing run by hand.
docker run -d --name "$net-odoo" --network "$net" -p "127.0.0.1:$http_port:8069" \
  "${env_args[@]}" "${mount_args[@]}" "$odoo_image" odoo "${odoo_args[@]}" >/dev/null
for _ in $(seq 1 90); do
  curl -fsS -o /dev/null "http://localhost:$http_port/web/login" 2>/dev/null && break
  sleep 1
done

mkdir -p "$shots"
status=0
python3 "$e2e/mail_pro_activate.py" --odoo "http://localhost:$http_port" --shots "$shots" \
  --calls "$work/calls.jsonl" || status=$?
docker logs "$net-odoo" >"$shots/odoo.log" 2>&1 || true
cp "$work/calls.jsonl" "$shots/calls.jsonl" 2>/dev/null || true
exit "$status"
