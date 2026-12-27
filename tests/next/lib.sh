# shellcheck shell=bash disable=SC2154
# What upgrade.sh, new-version.sh, commands.sh and numbers.sh share; sourced after tests/one-server/common.sh, in the work directory.
#
#   result NAME true|false [JSON]   a line of next/results.jsonl
#   check NAME COMMAND…             the same, by how the command ended
#   healthy                         until the console answers through the edge (three minutes at the most)
#   restart_backend                 the control plane reads backend.env again
#   image NAME DIR [ARG…]           builds an image into the run's registry; prints the reference that the machine pulls
#   release_with_site               the published release FROM_VERSION, by the line of its page, and the gate's site on it
#   this_build                      the release that is tried from now on: of dist/, served as GitHub serves one; or PUBLISHED, a
#                                   version that is out, from GitHub and GHCR. Sets version, site and url (common.sh)
#   upgrade                         to that release, by its command, or by the line of the published one's page
#   has_store VERSION               whether that release, which is on the server, has the app store
#   run, py WORD…                   a step of upgrade.py; `py` goes on when it has written down that something was wrong
#   while_visited NAME COMMAND…     the command, while somebody asks for every page of state.json all the time; with it
#                                   NAME.log, and what of the server went on as it was. `results` is the table's file
#   ended                           at the end, also after a mistake: what the services wrote, without a secret in it;
#                                   it ends well unless `failed` is 1
#
# `work` and `repo` are the scripts' own arguments, `gate` the folder of tests/one-server.

out="$work/next"
mkdir -p "$out"
: > "$out/results.jsonl"
failed=0
# A machine that restarts takes the connection and says nothing.
ssh_opts+=(-o ConnectTimeout=10)
export CA="$work/ca.pem" SSH_KEY="$work/key" ADMIN_PASSWORD_FILE="$work/admin-password"

result() { # name ok(true/false) [json of more]
  local more=${3:-}
  [ -n "$more" ] || more='{}'
  jq -nc --arg t "$1" --argjson ok "$2" --argjson more "$more" '{test: $t, ok: $ok} + $more' >> "$out/results.jsonl"
  if [ "$2" = true ]; then echo "ok   $1"; else echo "::error::$1"; failed=1; fi
}
check() { # name command...
  local what=$1
  shift
  if "$@"; then result "$what" true; else result "$what" false; fi
}

answers() { curl -fsS --max-time 5 --cacert ca.pem --resolve "$CONSOLE:443:127.0.0.1" "https://$CONSOLE/healthz" >/dev/null 2>&1; }
healthy() {
  for _ in $(seq 1 90); do ! answers || return 0; sleep 2; done
  answers
}
restart_backend() { vm 'sudo systemctl restart oxarium-backend' && healthy; }

image() { # name dir [docker build's arguments]
  local at=127.0.0.1:5000/one-server/$1 digest dir=$2
  shift 2
  docker build -q -t "$at:run" "$@" "$dir" >/dev/null
  docker push -q "$at:run" >/dev/null
  digest=$(docker inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$at:run" | sed -n "s|^$at@||p" | head -n 1)
  [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo "no digest for $at" >&2; return 1; }
  echo "10.0.2.2:5000/${at#*/}@$digest"
}

run() { python3 -I -B "$repo/tests/next/upgrade.py" "$@"; }
py() { run "$@" || failed=1; }   # it has written down what was wrong: the next step comes

# Somebody looks at the pages from before the command until the agent has replaced what it replaces, and a while more.
while_visited() { # name, command…
  local name=$1 visitor ok=true
  shift
  python3 -I -B "$repo/tests/next/upgrade.py" visitor state.json "$results" "$name" &   # not by `run`: the signal is for this one
  visitor=$!
  sleep 5
  py processes > "next/processes-$name.json"
  "$@" > "next/$name.log" 2>&1 || ok=false
  # A step of the installer that does not work, and that the rest can do without, is a warning: the command ends well.
  ! grep -F WARNING "next/$name.log" || ok=false
  tail -n 15 "next/$name.log"
  result "it ends as it should: $name" "$ok" "$(jq -nc --rawfile log "next/$name.log" '{said: ($log | split("\n") | map(select(. != "")) | .[-3:])}')"
  py settled "$results" "$name" "next/processes-$name.json"
  sleep 15
  kill -TERM "$visitor"
  wait "$visitor" || failed=1
  grep -qF "nobody who visits gets an error: $name" "$results" || result "the visitor writes down what they saw: $name" false
}

release_with_site() {
  new_password
  published "$FROM_VERSION"
  vm "curl -fsSL $site/releases/download/v$version/install.sh | sudo env OXARIUM_DOMAIN=$DOMAIN OXARIUM_TLS=self-signed \
    OXARIUM_ADMIN_EMAIL=$ADMIN_EMAIL OXARIUM_ADMIN_NAME='Site Owner' OXARIUM_WORKSPACE_NAME='Site' \
    OXARIUM_ADMIN_PASSWORD_FILE=/root/one-server/admin-password \
    sh -s -- --version $version --yes -- --insecure-registry 10.0.2.2:5000" > next/install.log 2>&1 ||
    { tail -n 60 next/install.log; result "$FROM_VERSION installs" false; exit 1; }
  vm 'sudo cat /etc/oxarium/tls/ca.pem' > ca.pem
  mail_to_files
  restart_backend
  vm "sudo sed -n 's/^containerd_idle_stop_seconds *= *\([0-9]*\)\$/\1/p' /etc/oxarium-node/config.toml" > idle-stop.txt || true
  [ -s idle-stop.txt ] || echo 0 > idle-stop.txt
  EDGE=$("$gate/card.sh" "$work")
  export EDGE
  "$gate/site.sh" "$work" "$repo"
  vm 'sudo tee /root/one-server/pss.py >/dev/null' < "$gate/pss.py"
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends wrk >/dev/null
}
this_build() { if [ -n "${PUBLISHED:-}" ]; then published "$PUBLISHED"; else serve_release "$repo"; fi; }
upgrade() {
  if [ -n "${PUBLISHED:-}" ]; then
    vm "curl -fsSL $site/releases/download/v$version/install.sh | sudo sh -s -- upgrade --version $version --yes"
  else
    vm "sudo env OXARIUM_RELEASES_URL=$url sh /root/one-server/install.sh upgrade --yes"
  fi
}
has_store() { vm "sudo grep -qs project_apps /opt/oxarium/releases/$1/oxarium-backend"; }

ended() {
  local status=$?
  trap - EXIT
  vm 'free -m; df -h /; sudo systemctl --no-pager --failed; sudo journalctl --no-pager -k | grep -iE "out of memory|oom" || true' \
    > "$out/machine.txt" 2>&1 || true
  server_log "$out/services.log"
  # A secret in it is replaced by its name, and makes the run red.
  python3 -I -B "$repo/tests/one-server/check.py" secrets "$out/services.log" "$out/results.jsonl" || failed=1
  python3 -I -B "$repo/tests/next/report.py" "$out" > "$out/summary.md" || failed=1
  [ "$status" = 0 ] || echo "The steps stopped early (exit $status)." >> "$out/summary.md"
  [ ! -s "$out/speed.md" ] || cat "$out/speed.md" >> "$out/summary.md"
  cat "$out/summary.md"
  [ -z "${GITHUB_STEP_SUMMARY:-}" ] || cat "$out/summary.md" >> "$GITHUB_STEP_SUMMARY"
  [ "$status" != 0 ] || status=$failed
  exit "$status"
}
