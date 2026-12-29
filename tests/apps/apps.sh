#!/usr/bin/env bash
# After the install (tests/one-server/gate.sh): apps of the catalogue on the server, as a person installs them (apps.py).
#
#   tests/apps/apps.sh WORKDIR REPO_ROOT APP…       each of them alone, one after the other
#   tests/apps/apps.sh WORKDIR REPO_ROOT store      the store in Chrome: one click, and a file that is pasted (store.mjs)
#   tests/apps/apps.sh WORKDIR REPO_ROOT together   what stays on one server at the same time, over a restart of it, and
#                                                   containerd that rests beside all of it (rests.py)
#   tests/apps/apps.sh WORKDIR REPO_ROOT addons     what can be added to a project, used by a project's own code, over a restart
#                                                   of the server too (addons.py)
#   tests/apps/apps.sh WORKDIR REPO_ROOT backups [database|memory]
#                                                   backups of an app's disks, and of its database, while the server is nearly
#                                                   full, or only an app that takes all the memory (backups.py)
#   tests/apps/apps.sh WORKDIR REPO_ROOT git        projects from their Git repositories: a public one, and a private one in the
#                                                   server's own Forgejo, over a restart of the server too (from_git.py)
#   tests/apps/apps.sh WORKDIR REPO_ROOT frameworks NAME…
#                                                   projects of the usual frameworks with a Postgres of their own, from Git, each of
#                                                   them alone, one after the other (frameworks.sh makes them, frameworks.py)
#   tests/apps/apps.sh WORKDIR REPO_ROOT git compose
#                                                   a repository whose compose file builds its services: the voting app in Chrome
#                                                   (compose.mjs), and one whose build needs more memory than it gets at first
#   tests/apps/apps.sh WORKDIR REPO_ROOT git template
#                                                   the same with questions, tables and a restart: FastAPI's template
#                                                   (from_compose.py)
#   tests/apps/apps.sh WORKDIR REPO_ROOT size       the server is started again with 4 GB, and with as little as before once more
#                                                   (server_size.py)
#   tests/apps/apps.sh WORKDIR REPO_ROOT building [MILLIS …]
#                                                   two apps and the console while a project is built from Git, once for each
#                                                   MILLIS that the build may use of the processors (building.py)
#   tests/apps/apps.sh WORKDIR REPO_ROOT hungry [MIB|own …]
#                                                   two apps take all the memory that they can get, once for each MIB that is left
#                                                   to the server, or with the agent's own limit (hungry.py)
#   tests/apps/apps.sh WORKDIR REPO_ROOT sandboxes  code that nobody has read, run by a project's own code with the SDK, with
#                                                   `oxa` and by an agent, over a restart of the server too (sandboxes.py). The
#                                                   SDK is WORKDIR/sdk.tgz, `oxa` is among the parts
#   tests/apps/apps.sh WORKDIR REPO_ROOT realtime   the guide's examples of Realtime in pages of Chrome, over a restart of the
#                                                   server too (realtime.py)
#   env: DOMAIN, ADMIN_EMAIL, MAIL_DIR; for `size` also what vm.sh was started with
#
# The machine loads the images from the registries that the compose files name, as any server does. With a
# WORKDIR/catalogue/catalog.tar.gz it installs from that catalogue, and otherwise from the one that it brings.
set -euo pipefail
work=${1:?usage: apps.sh WORKDIR REPO_ROOT APP…}
repo=${2:?usage: apps.sh WORKDIR REPO_ROOT APP…}
shift 2
here="$repo/tests/apps" gate="$repo/tests/one-server"
cd "$work"
ssh_opts=(-i key -p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR)
# The commands are written here and run on the machine: expanding them on this side is meant.
# shellcheck disable=SC2029
vm() { ssh "${ssh_opts[@]}" debian@127.0.0.1 "$@"; }

EDGE=$("$gate/card.sh" "$work")
export EDGE CA="$work/ca.pem" SSH_KEY="$work/key" ADMIN_PASSWORD_FILE="$work/admin-password"
mkdir -p apps
if [ -f catalogue/catalog.tar.gz ]; then
  export CATALOGUE="$work/catalogue/catalog.tar.gz"
  if [ ! -f catalogue.log ]; then
    # Served here, as GitHub serves the published one. The console asks now, and not a day after its own was made.
    python3 -I -B -m http.server 8099 --bind 127.0.0.1 --directory catalogue > catalogue.log 2>&1 &
    vm 'sudo sh -eus' <<'ASK'
if grep -q '^OUTBOUND_ALLOW_HOSTS=' /etc/oxarium/backend.env; then echo "the console calls another host already" >&2; exit 1; fi
printf 'APPS_CATALOG_URL=http://10.0.2.2:8099/catalog.tar.gz\nOUTBOUND_ALLOW_HOSTS=10.0.2.2:8099\n' >> /etc/oxarium/backend.env
cd / && sudo -u postgres psql -XqAt -v ON_ERROR_STOP=1 -d oxarium -c \
  'INSERT INTO app_catalogue (ask_at) VALUES (now()) ON CONFLICT (singleton) DO UPDATE SET ask_at = now()' </dev/null
systemctl restart oxarium-backend </dev/null
ASK
    host=${CONSOLE:-console.$DOMAIN}
    for _ in $(seq 1 60); do
      ! curl -fsS --cacert ca.pem --resolve "$host:443:$EDGE" "https://$host/healthz" >/dev/null 2>&1 || break
      sleep 2
    done
  fi
fi
[ -f state.json ] || python3 -I -B "$here/apps.py" account state.json

# Memory available on the machine, once a second (KiB): gate.sh's script for the install, once more. The store and the
# five apps have the same machine one after the other.
vm "sudo systemctl stop one-server-available 2>/dev/null; sudo systemctl reset-failed one-server-available 2>/dev/null
  sudo systemd-run --quiet --unit one-server-available sh -c 'exec /root/one-server/install-mem.sh > /root/one-server/available.txt'"
restart_machine() {
  local boot now
  boot=$(vm 'cat /proc/sys/kernel/random/boot_id')
  vm 'sudo systemctl reboot' || true
  for _ in $(seq 1 150); do
    now=$(vm 'cat /proc/sys/kernel/random/boot_id' 2>/dev/null || true)
    [ -z "$now" ] || [ "$now" = "$boot" ] || break
    sleep 2
  done
  "$gate/card.sh" "$work" >/dev/null
}
# The machine is shut down, and started with other hardware, as its provider does it: so many MiB of memory, so many
# processors, and a disk of so many GB, which the system makes use of when it starts.
other_hardware() { # MIB CPUS [GB]
  local pid
  pid=$(cat qemu.pid)
  vm 'sudo systemctl poweroff' || true
  for _ in $(seq 1 90); do kill -0 "$pid" 2>/dev/null || break; sleep 2; done
  ! kill -0 "$pid" 2>/dev/null || { echo "the machine does not shut down" >&2; return 1; }
  [ -z "${3:-}" ] || qemu-img resize -q disk.qcow2 "${3}G" || return 1
  AGAIN=1 MEMORY_MB=$1 CPUS=$2 "$gate/vm.sh" "$work" > "apps/vm-$1.log" 2>&1 || { tail -n 30 "apps/vm-$1.log" >&2; return 1; }
  "$gate/card.sh" "$work" >/dev/null
}

# playwright-core: the version of the dashboard's own browser tests; it drives the Chrome that the runner has.
with_chrome() { # [PACKAGE…]
  [ -d browser/node_modules/playwright-core ] ||
    npm install --prefix browser --no-save --no-audit --no-fund --ignore-scripts --loglevel=error playwright-core@1.66.0 "$@" >/dev/null
  export BROWSER_DIR="$work/browser"
}
# Somebody in front of the console: store.mjs or compose.mjs, with a folder for its pictures.
in_chrome() {
  with_chrome
  node "$here/$1.mjs" state.json apps/results.jsonl "apps/$1"
}

# A project's own code, built here and loaded by the machine from this run's registry by its digest (as in site.sh).
own_code() { # FOLDER
  local name=${1##*/} digest
  docker build -q -t "127.0.0.1:5000/one-server/$name:run" "$1" >/dev/null
  docker push -q "127.0.0.1:5000/one-server/$name:run" >/dev/null
  digest=$(docker inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "127.0.0.1:5000/one-server/$name:run" |
    sed -n "s|^127.0.0.1:5000/one-server/$name@||p")
  digest=${digest%%$'\n'*}
  [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo "no digest for the project's image" >&2; exit 1; }
  export CLIENT_IMAGE="10.0.2.2:5000/one-server/$name@$digest"
}

status=0
if [ "$*" = store ]; then
  in_chrome store || status=1
elif [ "$*" = together ]; then
  python3 -I -B "$here/apps.py" together state.json apps/results.jsonl || status=1
  restart_machine
  python3 -I -B "$here/apps.py" after state.json apps/results.jsonl || status=1
  python3 -I -B "$here/rests.py" state.json apps/results.jsonl || status=1
elif [ "$*" = addons ]; then
  own_code "$here/client"
  python3 -I -B "$here/addons.py" run state.json apps/results.jsonl || status=1
  restart_machine
  python3 -I -B "$here/addons.py" after state.json apps/results.jsonl || status=1
elif [ "$*" = sandboxes ]; then
  cp -R "$here/sandbox-app" sandbox-app
  cp sdk.tgz ca.pem sandbox-app/
  own_code "$work/sandbox-app"
  OXA=$(find "$work/parts/cli" -type f -name 'oxa-*-x86_64-unknown-linux-musl' | head -n 1)
  [ -n "$OXA" ] || { echo "no oxa in parts/cli" >&2; exit 1; }
  chmod +x "$OXA"
  export OXA
  python3 -I -B "$here/sandboxes.py" run state.json apps/results.jsonl || status=1
  restart_machine
  python3 -I -B "$here/sandboxes.py" after state.json apps/results.jsonl || status=1
elif [ "$*" = realtime ]; then
  # supabase-js: the version of the gate's own test (console.sh).
  with_chrome @supabase/supabase-js@2.121.0
  python3 -I -B "$here/realtime.py" run state.json apps/results.jsonl || status=1
  restart_machine
  python3 -I -B "$here/realtime.py" after state.json apps/results.jsonl || status=1
elif [ "$*" = git ]; then
  python3 -I -B "$here/from_git.py" run state.json apps/results.jsonl || status=1
  if [ -d notes ]; then
    restart_machine
    python3 -I -B "$here/from_git.py" after state.json apps/results.jsonl || status=1
  fi
elif [ "$1" = frameworks ]; then
  # The samples of the builder that is tested.
  "$here/frameworks.sh" projects "$(jq -er .node.commit parts.json)" "${@:2}"
  python3 -I -B "$here/frameworks.py" state.json apps/results.jsonl projects "${@:2}" || status=1
elif [ "$*" = "git compose" ]; then
  in_chrome compose || status=1
  python3 -I -B "$here/from_compose.py" small state.json apps/results.jsonl || status=1
elif [ "$*" = "git template" ]; then
  python3 -I -B "$here/from_compose.py" run state.json apps/results.jsonl || status=1
  if [ -d template ]; then
    restart_machine
    python3 -I -B "$here/from_compose.py" after state.json apps/results.jsonl || status=1
  fi
elif [ "$*" = size ]; then
  python3 -I -B "$here/server_size.py" small state.json apps/results.jsonl || status=1
  if other_hardware 4096 4 "$((${DISK_GB:-20} + 20))"; then
    python3 -I -B "$here/server_size.py" larger state.json apps/results.jsonl || status=1
  else status=1; fi
  if other_hardware "${MEMORY_MB:-1024}" "${CPUS:-2}"; then
    python3 -I -B "$here/server_size.py" again state.json apps/results.jsonl || status=1
  else status=1; fi
elif [ "$1" = backups ] || [ "$1" = building ] || [ "$1" = hungry ]; then
  vm 'sudo tee /root/one-server/watch_memory.py >/dev/null' < "$here/watch_memory.py"
  vm 'sudo systemd-run --quiet --unit one-server-memory python3 -I -B /root/one-server/watch_memory.py /root/one-server/memory.jsonl'
  # Who has what before anything is installed.
  vm 'sudo tee /root/one-server/pss.py >/dev/null' < "$gate/pss.py"
  vm 'sudo python3 -I -B /root/one-server/pss.py --once' > apps/before.json || true
  python3 -I -B "$here/$1.py" state.json apps/results.jsonl "apps/$1.json" "${@:2}" || status=1
  vm 'sudo cat /root/one-server/memory.jsonl' | gzip > apps/memory.jsonl.gz || true
  [ ! -s "apps/$1.json" ] || python3 -I -B "$here/$1.py" report "apps/$1.json" | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
else
  python3 -I -B "$here/apps.py" run state.json apps/results.jsonl "$@" || status=1
fi
vm 'grep -m1 "model name" /proc/cpuinfo; free -m; df -h /; sudo systemctl --no-pager --failed; sudo journalctl --no-pager -k | grep -iE "out of memory|oom" || true' > apps/machine.txt 2>&1 || true
if [ "$status" -ne 0 ] || [ "$1" = hungry ] || grep -q '"ok": false' apps/results.jsonl; then
  # What the services said, for whoever reads a red run, or whom the agent has chosen and when.
  # shellcheck source=../one-server/common.sh
  . "$gate/common.sh"
  server_log apps/services.log
  python3 -I -B "$gate/check.py" secrets apps/services.log apps/log.jsonl || true   # a secret in it is replaced by its name
fi
exit "$status"
