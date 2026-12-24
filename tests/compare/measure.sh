#!/usr/bin/env bash
# What a platform costs before anybody uses it: the fresh machine is looked at, the platform is installed
# as its own documentation says, then the machine is left alone and looked at again, and once more after a restart
# of the machine, when nothing of the install itself is left in memory.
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
ssh_opts=(-i key -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=10
  -o ServerAliveInterval=15 -o ServerAliveCountMax=4)
# The commands are written here and run on the machine: expanding them on this side is meant.
# shellcheck disable=SC2029
vm() { ssh "${ssh_opts[@]}" -p 2222 debian@127.0.0.1 "$@"; }
look() { vm 'sudo sync; sudo python3 -I footprint.py'; }

# Until a page of the console answers and says whose it is.
answers() {
  local url=$1 pattern=$2 more=${3:-}
  for _ in $(seq 1 150); do
    if vm "curl -fsSL --max-time 10 $more '$url'" 2>/dev/null | grep -qiE "$pattern"; then return 0; fi
    sleep 4
  done
  echo "::error::$platform does not answer at $url" >&2
  return 1
}

# Each as its documentation says, with its defaults; `up_` waits until its console answers.
install_coolify() {   # https://coolify.io/docs/start-with-self-hosted
  vm 'curl -fsSL https://cdn.coollabs.io/coolify/install.sh | sudo bash'
}
up_coolify() { answers http://localhost:8000/ coolify; }
install_dokploy() {   # https://docs.dokploy.com/docs/core/installation
  vm 'curl -sSL https://dokploy.com/install.sh | sudo sh'
}
up_dokploy() { answers http://localhost:3000/ dokploy; }
# https://caprover.com/docs/installation/manual: its installer takes Ubuntu only. This machine has no public address.
install_caprover() {
  vm 'curl -fsSL https://get.docker.com | sudo sh'
  vm "sudo docker run -p 80:80 -p 443:443 -p 3000:3000 -e ACCEPTED_TERMS=true -e MAIN_NODE_IP_ADDRESS=127.0.0.1 \
    -v /var/run/docker.sock:/var/run/docker.sock -v /captain:/captain caprover/caprover"
}
# While it installs, the same port answers with something else.
up_caprover() { answers http://localhost:3000/ '<title>[^<]*caprover'; }
install_supabase() {  # https://supabase.com/docs/guides/self-hosting/docker
  vm 'curl -fsSL https://supabase.link/setup.sh | sh -s -- -y'
  vm 'cd supabase-project && sudo sh run.sh start'
}
# Its gateway wants the public key that the setup made; then the sign-in service answers with its name.
up_supabase() {
  # shellcheck disable=SC2016 # expanded on the machine
  answers http://localhost:8000/auth/v1/health gotrue '-H "apikey: $(sudo grep ^ANON_KEY= supabase-project/.env | cut -d= -f2-)"' \
    || { vm 'cd supabase-project && sudo docker compose ps' >&2; return 1; }
}
install_oxarium() {   # docs/install.md; the parts are this repository's release dry runs until there is a release
  GATE_S3='' "$repo/tests/one-server/gate.sh" "$work" "$repo"
}
up_oxarium() {
  for _ in $(seq 1 150); do
    if curl -fsS --max-time 10 --cacert ca.pem --resolve "console.$DOMAIN:443:127.0.0.1" "https://console.$DOMAIN/healthz" \
      >/dev/null 2>&1; then return 0; fi
    sleep 4
  done
  return 1
}

# Nobody touches it for a while, then two looks with a window between them; one more look right after the
# second tells what a look itself costs.
rest() {
  sleep "$SETTLE"
  look > "$1-first.json"
  sleep "$WINDOW"
  look > "$1-last.json"
  look > "$1-again.json"
}

scp -q "${ssh_opts[@]}" -P 2222 "$repo/tests/compare/footprint.py" debian@127.0.0.1:footprint.py
scp -q "${ssh_opts[@]}" -P 2222 "$repo/tests/compare/detail.py" debian@127.0.0.1:detail.py
detail() { { echo; echo "######## $1"; vm 'sudo python3 -I detail.py'; } | tee -a detail.txt; }
# The tools the installs need on this side of the question are in every image of a hosting provider.
vm 'command -v curl >/dev/null || { sudo apt-get update -qq && sudo apt-get install -y -qq curl; }' >/dev/null
sleep 90
look > fresh.json
start=$(date +%s)
# Not in an `||`: there `set -e` would not stop at a failed step of the install.
trap 'tail -n 80 install.log >&2' EXIT
"install_$platform" > install.log 2>&1
"up_$platform" >> install.log 2>&1
trap - EXIT
installed=$(($(date +%s) - start))
echo "$platform answers after $installed s; now $SETTLE s of rest, then $WINDOW s are measured"
sleep 60; detail "a minute after the install"
rest installed
detail "installed, after the rest"

start=$(date +%s)
boot=$(vm 'cat /proc/sys/kernel/random/boot_id')
vm 'sudo systemctl reboot' || true
for _ in $(seq 1 100); do
  now=$(vm 'cat /proc/sys/kernel/random/boot_id' 2>/dev/null) && [ "$now" != "$boot" ] && break
  sleep 3
done
"up_$platform" || { echo "::error::$platform did not come back after a restart of the machine" >&2; exit 1; }
restarted=$(($(date +%s) - start))
echo "$platform answers $restarted s after the restart; the same rest again"
sleep 45; detail "a minute after the restart"
rest restarted
detail "restarted, after the rest"

reboot_it() {
  local boot now
  boot=$(vm 'cat /proc/sys/kernel/random/boot_id')
  vm 'sudo systemctl reboot' || true
  for _ in $(seq 1 100); do
    now=$(vm 'cat /proc/sys/kernel/random/boot_id' 2>/dev/null) && [ "$now" != "$boot" ] && break
    sleep 3
  done
  "up_$platform"
}
# The same with the kernel's huge pages only for programs that ask for them.
vm "printf 'w /sys/kernel/mm/transparent_hugepage/enabled - - - - madvise\n' | sudo tee /etc/tmpfiles.d/thp.conf"
reboot_it
rest madvise
detail "restarted with madvise, after the rest"
# The same, and pages of 64 KiB for every program.
vm "printf 'w /sys/kernel/mm/transparent_hugepage/enabled - - - - madvise\nw /sys/kernel/mm/transparent_hugepage/hugepages-64kB/enabled - - - - always\n' | sudo tee /etc/tmpfiles.d/thp.conf"
reboot_it
rest always
detail "restarted with madvise and 64 KiB pages for all, after the rest"

files=()
for name in fresh installed-first installed-last installed-again restarted-first restarted-last restarted-again; do
  files+=(--slurpfile "${name//-/_}" "$name.json")
done
jq -n --arg platform "$platform" --argjson installed "$installed" --argjson restarted "$restarted" "${files[@]}" \
  '{platform: $platform, install_seconds: $installed, restart_seconds: $restarted, fresh: $fresh[0],
    installed: {first: $installed_first[0], last: $installed_last[0], again: $installed_again[0]},
    restarted: {first: $restarted_first[0], last: $restarted_last[0], again: $restarted_again[0]}}' > result.json
vm 'free -m; sudo docker ps --format "table {{.Names}}\t{{.Image}}\t{{.Status}}" 2>/dev/null || true' | tee after.txt
