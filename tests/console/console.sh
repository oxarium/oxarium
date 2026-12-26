#!/usr/bin/env bash
# The console in Chrome, against the control plane of a release dry run on this machine (README.md).
# Leaves pictures and result.json in WORKDIR/PART, and what the control plane wrote in WORKDIR/backend.log.
#
#   tests/console/console.sh WORKDIR PART        WORKDIR/parts has the two dry runs (one-server/dryrun.sh)
set -euo pipefail
work=${1:?usage: console.sh WORKDIR PART}
part=${2:?usage: console.sh WORKDIR PART}
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
[ -f "$here/$part.mjs" ] || { echo "no such part: $part" >&2; exit 1; }
cd "$work"

one() { # glob: exactly one file
  local found=()
  mapfile -t found < <(compgen -G "$1" || true)
  [ "${#found[@]}" -eq 1 ] || { echo "expected one file for $1, found ${#found[@]}" >&2; exit 1; }
  echo "${found[0]}"
}
mkdir -p dashboard "$part"
tar -C dashboard --no-same-owner -xzf "$(one 'parts/dashboard/*/oxarium-dashboard-*.tar.gz')"
install -m 0755 "$(one 'parts/backend/oxarium-backend-linux-amd64/oxarium-backend-*-linux-amd64')" backend
npm install --prefix browser --no-save --no-audit --no-fund --ignore-scripts --loglevel=error playwright-core@1.66.0 >/dev/null

# The same image as in the backend's own tests.
POSTGRES_IMAGE=postgres:18-alpine@sha256:160c9d77c84f677c94b26bd4756374f9e5a482a2d225b727776e4d8ad864bf58
docker run -d --name console-postgres -e POSTGRES_USER=oxarium -e POSTGRES_PASSWORD=console -p 127.0.0.1:5480:5432 \
  "$POSTGRES_IMAGE" >/dev/null
for _ in $(seq 60); do
  ! docker exec console-postgres pg_isready -q -h 127.0.0.1 -U oxarium || break
  sleep 1
done

export CONSOLE_URL=http://127.0.0.1:8480 RECEIVER=127.0.0.1:9480
SETUP_TOKEN=$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')
export SETUP_TOKEN
env -i PATH="$PATH" \
  DATABASE_URL=postgres://oxarium:console@127.0.0.1:5480/oxarium \
  ENCRYPTION_KEY="$(head -c 32 /dev/urandom | base64)" ENCRYPTION_KEY_ID=k1 SETUP_TOKEN="$SETUP_TOKEN" \
  BIND_ADDR=127.0.0.1:8480 AGENT_BIND_ADDR=127.0.0.1:8490 PUBLIC_DASHBOARD_URL="$CONSOLE_URL" \
  ALLOWED_ORIGINS="$CONSOLE_URL" COOKIE_SECURE=false REQUIRE_MFA=false DASHBOARD_DIR="$work/dashboard" \
  OUTBOUND_ALLOW_HOSTS="$RECEIVER" MAIL_DIR="$(mkdir -p mail && cd mail && pwd)" MAIL_FROM='Oxarium <login@example.com>' \
  LOG_FORMAT=json LOG_LEVEL=info ACCESS_LOG=true \
  ./backend serve > backend.log 2>&1 &
backend=$!
trap 'kill "$backend" 2>/dev/null || true; docker rm -f console-postgres >/dev/null 2>&1 || true' EXIT
for _ in $(seq 60); do
  ! curl -fsS -o /dev/null "$CONSOLE_URL/healthz" 2>/dev/null || break
  kill -0 "$backend" 2>/dev/null || { tail -n 20 backend.log >&2; exit 1; }
  sleep 1
done

status=0
BROWSER_DIR="$work/browser" LOG="$work/backend.log" node "$here/$part.mjs" "$work/$part" || status=$?
[ "$status" -eq 0 ] || grep -v '"INFO"' backend.log | tail -n 30 >&2 || true
exit "$status"
