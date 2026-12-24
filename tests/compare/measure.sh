#!/usr/bin/env bash
# What a platform costs before anybody uses it: the fresh machine is looked at, the platform is installed
# as its own documentation says, then the machine is left alone and looked at again.
#
#   tests/compare/measure.sh PLATFORM WORKDIR REPO_ROOT
#
# PLATFORM: coolify | dokploy | caprover | supabase | oxarium. The machine is the one of
# tests/one-server/vm.sh, already running. Nothing is clicked or set after the install.
set -euo pipefail
platform=${1:?usage: measure.sh PLATFORM WORKDIR REPO_ROOT}
work=${2:?usage: measure.sh PLATFORM WORKDIR REPO_ROOT}
repo=${3:?usage: measure.sh PLATFORM WORKDIR REPO_ROOT}
cd "$work"
SETTLE=${SETTLE_SECONDS:-600}
WINDOW=${WINDOW_SECONDS:-600}
ssh_opts=(-i key -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ServerAliveInterval=30)
# The commands are written here and run on the machine: expanding them on this side is meant.
# shellcheck disable=SC2029
vm() { ssh "${ssh_opts[@]}" -p 2222 debian@127.0.0.1 "$@"; }
look() { vm 'sudo sync; sudo python3 -I /tmp/footprint.py'; }

# Until a page of the console answers (and says so, where a pattern is given).
answers() {
  local url=$1 pattern=${2:-.}
  for _ in $(seq 1 150); do
    if vm "curl -fsSL --max-time 10 '$url'" 2>/dev/null | grep -qiE "$pattern"; then return 0; fi
    sleep 4
  done
  echo "::error::$platform does not answer at $url" >&2
  return 1
}

# Each as its documentation says, with its defaults.
install_coolify() {   # https://coolify.io/docs/get-started/installation
  vm 'curl -fsSL https://cdn.coollabs.io/coolify/install.sh | sudo bash'
  answers http://localhost:8000/ coolify
}
install_dokploy() {   # https://docs.dokploy.com/docs/core/installation
  vm 'curl -sSL https://dokploy.com/install.sh | sudo sh'
  answers http://localhost:3000/ dokploy
}
install_caprover() {  # https://caprover.com/docs/get-started.html; this machine has no public address
  vm 'curl -fsSL https://get.docker.com | sudo sh'
  vm "sudo docker run -p 80:80 -p 443:443 -p 3000:3000 -e ACCEPTED_TERMS=true -e MAIN_NODE_IP_ADDRESS=127.0.0.1 \
    -v /var/run/docker.sock:/var/run/docker.sock -v /captain:/captain caprover/caprover"
  # While it installs, the same port answers with something else.
  answers http://localhost:3000/ '<title>[^<]*caprover'
}
install_supabase() {  # https://supabase.com/docs/guides/self-hosting/docker
  vm 'curl -fsSL https://supabase.link/setup.sh | sh -s -- -y'
  vm 'cd supabase-project && sudo sh run.sh start'
  answers http://localhost:8000/auth/v1/health '.' || vm 'cd supabase-project && sudo docker compose ps'
}
install_oxarium() {   # docs/install.md; the parts are this repository's release dry runs until there is a release
  GATE_S3='' "$repo/tests/one-server/gate.sh" "$work" "$repo"
}

scp -q "${ssh_opts[@]}" -P 2222 "$repo/tests/compare/footprint.py" debian@127.0.0.1:/tmp/footprint.py
# The tools the installs need on this side of the question are in every image of a hosting provider.
vm 'command -v curl >/dev/null || { sudo apt-get update -qq && sudo apt-get install -y -qq curl; }' >/dev/null
sleep 90
look > fresh.json
start=$(date +%s)
"install_$platform" > install.log 2>&1 || { status=$?; tail -n 80 install.log >&2; exit "$status"; }
seconds=$(($(date +%s) - start))
echo "$platform answers after $seconds s; now $SETTLE s of rest, then $WINDOW s are measured"

sleep "$SETTLE"
look > first.json
sleep "$WINDOW"
look > last.json
# A second look right after the first tells what a look itself costs.
look > again.json
jq -n --arg platform "$platform" --argjson seconds "$seconds" \
  --slurpfile fresh fresh.json --slurpfile first first.json --slurpfile last last.json --slurpfile again again.json \
  '{platform: $platform, install_seconds: $seconds, fresh: $fresh[0], first: $first[0], last: $last[0], again: $again[0]}' > result.json
vm 'free -m; sudo docker ps --format "table {{.Names}}\t{{.Image}}\t{{.Status}}" 2>/dev/null || true' | tee after.txt
