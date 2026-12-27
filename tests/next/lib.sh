# shellcheck shell=bash disable=SC2154
# What upgrade.sh and commands.sh share; sourced after tests/one-server/common.sh, in the work directory.
#
#   result NAME true|false [JSON]   a line of next/results.jsonl
#   check NAME COMMAND…             the same, by how the command ended
#   healthy                         until the console answers through the edge (three minutes at the most)
#   restart_backend                 the control plane reads backend.env again
#   image NAME DIR [ARG…]           builds an image into the run's registry; prints the reference that the machine pulls
#   ended                           at the end, also after a mistake: what the services wrote, without a secret in it;
#                                   it ends well unless `failed` is 1
#
# `work` and `repo` are the scripts' own arguments.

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
  cat "$out/summary.md"
  [ -z "${GITHUB_STEP_SUMMARY:-}" ] || cat "$out/summary.md" >> "$GITHUB_STEP_SUMMARY"
  [ "$status" != 0 ] || status=$failed
  exit "$status"
}
