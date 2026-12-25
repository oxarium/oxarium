#!/usr/bin/env bash
# Compares variants of the installed server by speed, in turns on this one machine. speed.py says
# what a comparison is and what is measured.
#
#   tests/one-server/speed.sh WORKDIR REPO_ROOT
#   env: COMPARE (the comparison, JSON), DOMAIN, ADMIN_EMAIL, MAIL_DIR, GH_TOKEN (read-only)
#
# A variant's control plane is the installed one unless it names another release dry run of
# oxarium/backend: `backend_run`, a key that speed.py does not know.
set -euo pipefail
work=${1:?usage: speed.sh WORKDIR REPO_ROOT}
repo=${2:?usage: speed.sh WORKDIR REPO_ROOT}
here="$repo/tests/one-server"
cd "$work"
ssh_opts=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR)
# shellcheck disable=SC2029
vm() { ssh -i key -p 2222 "${ssh_opts[@]}" debian@127.0.0.1 "$@"; }

sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends wrk >/dev/null
EDGE=$("$here/card.sh" "$work")
export EDGE
"$here/site.sh" "$work" "$repo"

# The variants' binaries, each once.
mkdir -p speed
jq -e '.variants | length > 0' <<<"$COMPARE" >/dev/null
jq '.variants[] |= (if .backend_run then .backend = (.backend_run | tostring) else . end)' <<<"$COMPARE" > speed/compare.json
vm 'sudo install -d -m 0755 /opt/oxarium-speed'
while read -r run; do
  [[ "$run" =~ ^[0-9]+$ ]] || { echo "no such run: $run" >&2; exit 1; }
  echo "oxarium/backend run $run: $("$here/dryrun.sh" backend "$run" "speed/backend-$run")"
  glob="speed/backend-$run/oxarium-backend-linux-amd64/oxarium-backend-*-linux-amd64"
  mapfile -t found < <(compgen -G "$glob" || true)
  [ "${#found[@]}" -eq 1 ] || { echo "expected one binary for $glob, found ${#found[@]}" >&2; exit 1; }
  scp -q -i key -P 2222 "${ssh_opts[@]}" "${found[0]}" debian@127.0.0.1:/tmp/variant
  # ssh reads its standard input, which is this loop's list: the next variant's run would be gone.
  vm "sudo install -D -m 0755 /tmp/variant /opt/oxarium-speed/$run/oxarium-backend && rm /tmp/variant" </dev/null
  echo "$run: $(basename "${found[0]}"), $(stat -c %s "${found[0]}") bytes"
done < <(jq -r '.variants[].backend // empty' speed/compare.json | sort -u)
for run in $(jq -r '.variants[].backend // empty' speed/compare.json); do
  vm "test -x /opt/oxarium-speed/$run/oxarium-backend" ||
    { echo "the machine has no program from run $run" >&2; exit 1; }
done

scp -q -i key -P 2222 "${ssh_opts[@]}" "$here/pss.py" debian@127.0.0.1:/tmp/pss.py
vm 'sudo install -m 0755 /tmp/pss.py /root/one-server/pss.py'
export CA="$work/ca.pem" SSH_KEY="$work/key" ADMIN_PASSWORD_FILE="$work/admin-password"
status=0
python3 -I -B "$here/speed.py" run state.json speed/compare.json speed/speed.jsonl || status=$?
python3 -I -B "$here/speed.py" report speed/compare.json speed/speed.jsonl > speed/speed.md || true
{ cat machine.txt; jq -c 'del(.images)' parts.json; } > speed/machine.txt
if [ "$status" != 0 ]; then
  vm 'sudo sh -c "tail -n 60 /var/log/oxarium-node/*.log; journalctl --no-pager -n 150 -u oxarium-node;
    journalctl --no-pager -n 4000 -u oxarium-backend | grep -v \"request completed\" | tail -n 150;
    ss -ltnp; for d in /sys/fs/cgroup/oxarium/*/; do echo \"\$d \$(cat \$d/cgroup.procs | tr \"\\n\" \" \")\"; done;
    nft list ruleset; journalctl --no-pager -k | grep -v nf_conntrack | tail -n 40"' > services.log 2>&1 || true
fi
exit "$status"
