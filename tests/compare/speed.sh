#!/usr/bin/env bash
# The same calls of supabase-js, answered by Oxarium and by self-hosted Supabase: two machines of the same size on
# this runner, each stopped while the other is measured. speed.py says which calls and what is counted.
#
#   tests/compare/speed.sh WORKDIR REPO_ROOT
#   env: DOMAIN, ADMIN_EMAIL, MAIL_DIR; ROUNDS, SECONDS_EACH, CALLS (speed.py)
#
# WORKDIR is Oxarium's machine with Oxarium installed (tests/one-server/gate.sh), WORKDIR/supabase the second
# one, still fresh (tests/one-server/vm.sh with MACHINE=2); both booted with DISK_CACHE=none, so that a commit of
# either waits for a disk.
set -euo pipefail
work=${1:?usage: speed.sh WORKDIR REPO_ROOT}
repo=${2:?usage: speed.sh WORKDIR REPO_ROOT}
cd "$work"
ssh_opts=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=20 -o ServerAliveInterval=15 -o ServerAliveCountMax=8)
# The commands are written here and run on the machine: expanding them on this side is meant.
# shellcheck disable=SC2029
vm() { ssh -i key -p 2222 "${ssh_opts[@]}" debian@127.0.0.1 "$@"; }
# shellcheck disable=SC2029
other() { ssh -i supabase/key -p 2223 "${ssh_opts[@]}" debian@127.0.0.1 "$@"; }

sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends wrk >/dev/null
EDGE=$("$repo/tests/one-server/card.sh" "$work")
export EDGE
"$repo/tests/one-server/site.sh" "$work" "$repo"

# https://supabase.com/docs/guides/self-hosting/docker, with its defaults. One thing is added: its sign-in service
# and PostgREST are reachable beside its gateway too, to see what the gateway costs.
other 'command -v curl >/dev/null || { sudo apt-get update -qq && sudo apt-get install -y -qq curl; }' >/dev/null
other 'curl -fsSL https://supabase.link/setup.sh | sh -s -- -y' > supabase/install.log 2>&1 || { tail -n 60 supabase/install.log >&2; exit 1; }
other 'cat > supabase-project/docker-compose.direct.yml' <<'YAML'
services:
  auth:
    ports: ["9999:9999"]
  rest:
    ports: ["3000:3000"]
YAML
other 'cd supabase-project && sh run.sh config add direct && sudo sh run.sh start' >> supabase/install.log 2>&1 ||
  { tail -n 60 supabase/install.log >&2; exit 1; }
(umask 077 && other 'cd supabase-project && grep -E "^(ANON_KEY|SERVICE_ROLE_KEY)=" .env' > supabase/keys)
card=$(other "grep -l 52:54:00:09:00:03 /sys/class/net/*/address" | cut -d/ -f5)
[[ "$card" =~ ^[a-z0-9]+$ ]] || { echo "the second machine has no second network card" >&2; exit 1; }
other "sudo ip addr add 10.9.1.2/24 dev $card && sudo ip link set $card up"
for _ in $(seq 1 20); do ping -c 1 -W 1 10.9.1.2 >/dev/null && break; done

# Each machine keeps its own time while it is stopped: a clock that jumps forward afterwards would end tokens
# and start timers in the middle of a measurement.
vm 'sudo systemctl stop systemd-timesyncd'
other 'sudo systemctl stop systemd-timesyncd'

mkdir -p speed
export CA="$work/ca.pem" SSH_KEY="$work/key" ADMIN_PASSWORD_FILE="$work/admin-password"
status=0
python3 -I -B "$repo/tests/compare/speed.py" run state.json supabase speed/speed.jsonl || status=$?
python3 -I -B "$repo/tests/compare/speed.py" report speed/speed.jsonl > speed/speed.md || true
{
  echo "Oxarium's machine:"; cat machine.txt; jq -c 'del(.images)' parts.json
  echo "CPU caps of its containers (none: max): $(vm 'cat /sys/fs/cgroup/oxarium/*/cpu.max | sort | uniq -c' | tr -s ' \n' ' ')"
  echo "Supabase's machine:"; cat supabase/machine.txt
  other 'sudo docker ps --format "{{.Image}}"' | sort
} > speed/machine.txt || true
if [ "$status" != 0 ]; then
  vm 'sudo sh -c "tail -n 80 /var/log/oxarium-node/*.log; journalctl --no-pager -n 120 -u oxarium-node;
    journalctl --no-pager -n 4000 -u oxarium-backend | grep -v \"request completed\" | tail -n 120"' > services.log 2>&1 || true
  other 'sudo docker logs --tail 80 supabase-rest; sudo docker logs --tail 80 supabase-db' > supabase/services.log 2>&1 || true
fi
exit "$status"
