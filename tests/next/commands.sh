#!/usr/bin/env bash
# Commands in running containers, and alerts, on a server with this build (README.md says what is looked at): with the
# released `oxa`, by the API, by the tool for agents, and with two processes of the console behind one address.
#
#   tests/next/commands.sh WORKDIR REPO_ROOT
#   env: DOMAIN, ADMIN_EMAIL, MAIL_DIR, QUIET_TERMINAL_SECONDS (600)
# WORKDIR holds the installed machine (tests/one-server: vm.sh with SPEED_NET, parts.sh, gate.sh). Writes WORKDIR/next/.
set -euo pipefail
work=${1:?usage: commands.sh WORKDIR REPO_ROOT}
repo=${2:?usage: commands.sh WORKDIR REPO_ROOT}
here="$repo/tests/next" gate="$repo/tests/one-server"
cd "$work"
umask 077
# shellcheck source=../one-server/common.sh
. "$gate/common.sh"
# shellcheck source=lib.sh
. "$here/lib.sh"
export DOMAIN CONSOLE
trap ended EXIT
results=next/results.jsonl
run() { python3 -I -B "$here/commands.py" "$@"; }
py() { run "$@" || failed=1; }   # it has written down what was wrong: the next step comes

OXA=$(find "$work/parts/cli" -type f -name 'oxa-*-x86_64-unknown-linux-musl' | head -n 1)
[ -n "$OXA" ] || { result "there is an oxa among the parts" false; exit 1; }
chmod 0755 "$OXA"
export OXA
EDGE=$("$gate/card.sh" "$work")
export EDGE
echo "$EDGE $CONSOLE" | sudo tee -a /etc/hosts >/dev/null
[ -f state.json ] || python3 -I -B "$repo/tests/apps/apps.py" account state.json

# Whoever is told of alerts listens on the machine itself: the operator allows the console that one address.
vm 'sudo tee /root/one-server/hook.py >/dev/null' < "$here/hook.py"
vm 'sudo systemd-run --quiet --unit one-server-hook python3 -I -B /root/one-server/hook.py 9999 /root/one-server/hook.jsonl'
vm "echo OUTBOUND_ALLOW_HOSTS=127.0.0.1:9999 | sudo tee -a /etc/oxarium/backend.env >/dev/null"
restart_backend

APP_GOOD=$(image next-app "$here/app")
APP_BROKEN=$(image next-broken "$here/app" --build-arg BROKEN=1)
mkdir -p bare
printf 'FROM traefik/whoami:v1.11\nCMD ["--port", "8080"]\n' > bare/Dockerfile   # a program and nothing else, no shell
APP_BARE=$(image next-bare bare)
export APP_GOOD APP_BROKEN APP_BARE
run setup state.json "$results"

run alerts state.json "$results" &
alerts=$!
py run state.json "$results"
py nextcloud state.json "$results"

# A second process of the console. The server's agent reaches one of them and the next time the other, and the person
# is always at the first: whoever gets the agent's end of a stream is not always the one that waits for it.
second() {
  vm 'sudo sh -s' <<'SECOND'
set -eu
sed -e '/^Requires=oxarium-api/d' -e '/^After=oxarium-api/d' -e '/^Sockets=/d' \
  -e 's/^RuntimeDirectory=.*/RuntimeDirectory=one-server-second/' \
  -e 's#^EnvironmentFile=/etc/oxarium/release.env#&\nEnvironmentFile=/etc/oxarium/second.env#' \
  /etc/systemd/system/oxarium-backend.service > /etc/systemd/system/one-server-second.service
cat > /etc/oxarium/second.env <<'ENV'
BIND_ADDR=127.0.0.1:18080
AGENT_BIND_ADDR=127.0.0.1:18443
AUTH_BIND_ADDR=127.0.0.1:18081
DATA_ADDR=127.0.0.1:18444
MAIL_DIR=/run/one-server-second/mail
ENV
chown --reference=/etc/oxarium/backend.env /etc/oxarium/second.env
chmod --reference=/etc/oxarium/backend.env /etc/oxarium/second.env
systemctl daemon-reload
systemctl start one-server-second
for _ in $(seq 1 60); do
  ! curl -fsS -m 3 -o /dev/null http://127.0.0.1:18080/healthz 2>/dev/null || break
  sleep 1
done
curl -fsS -m 3 -o /dev/null http://127.0.0.1:18080/healthz
nft -f - <<'RULES'
table ip one_server_second {
  chain out {
    type nat hook output priority -100; policy accept;
    ip daddr 127.0.0.1 tcp dport 8443 numgen inc mod 2 == 0 dnat to 127.0.0.1:18443
  }
}
RULES
SECOND
}
if second; then
  result "a second process of the console runs beside the first" true
  py consoles state.json "$results"
  vm 'sudo nft delete table ip one_server_second; sudo journalctl --no-pager -o short-iso-precise -u one-server-second' > next/second.log || true
  python3 -I -B "$gate/check.py" secrets next/second.log "$results" || failed=1
  vm 'sudo systemctl stop one-server-second' || true
else
  result "a second process of the console runs beside the first" false
  vm 'sudo journalctl --no-pager -n 60 -u one-server-second' || true
fi

# shellcheck disable=SC2034  # lib.sh reads it at the end
wait "$alerts" || failed=1
py traces state.json "$results"
