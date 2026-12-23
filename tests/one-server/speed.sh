#!/usr/bin/env bash
# Compares variants of the installed server by speed, in turns on this one machine. speed.py says
# what a comparison is and what is measured.
#
#   tests/one-server/speed.sh WORKDIR REPO_ROOT
#   env: COMPARE (the comparison, JSON), DOMAIN, ADMIN_EMAIL, MAIL_DIR, GH_TOKEN (read-only)
#
# A variant's control plane is the installed one unless it says otherwise, here with two keys that
# speed.py does not know: `backend_run` (a release dry run of oxarium/backend) and `profile`
# (`selfhost`, or `release`: the build of the same run for larger servers).
set -euo pipefail
work=${1:?usage: speed.sh WORKDIR REPO_ROOT}
repo=${2:?usage: speed.sh WORKDIR REPO_ROOT}
here="$repo/tests/one-server"
cd "$work"
ssh_opts=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR)
# shellcheck disable=SC2029
vm() { ssh -i key -p 2222 "${ssh_opts[@]}" debian@127.0.0.1 "$@"; }

sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends wrk >/dev/null
# The runner reaches the machine through its second network card (vm.sh, SPEED_NET), under the machine's
# own address: the node's firewall opens the edge there and nowhere else.
card=$(vm "grep -l 52:54:00:09:00:02 /sys/class/net/*/address" | cut -d/ -f5)
[[ "$card" =~ ^[a-z0-9]+$ ]] || { echo "the machine has no second network card" >&2; exit 1; }
vm "sudo ip addr add 10.9.0.2/24 dev $card && sudo ip link set $card up"
for _ in $(seq 1 20); do ping -c 1 -W 1 10.9.0.2 >/dev/null && break; done
ping -c 3 -q 10.9.0.2 | tail -n 1
EDGE=$(vm 'ip -4 route get 10.0.2.2' | sed -n 's/.* src \([0-9.]*\).*/\1/p')
[[ "$EDGE" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "the machine's own address is not known" >&2; exit 1; }
sudo ip route add "$EDGE/32" via 10.9.0.2
export EDGE
"$here/site.sh" "$work" "$repo"

# The variants' binaries, each once.
mkdir -p speed
jq -e '.variants | length > 0' <<<"$COMPARE" >/dev/null
jq '.variants[] |= (if .backend_run or .profile
      then .backend = ((.backend_run // "installed" | tostring) + "-" + (.profile // "selfhost")) else . end)' \
  <<<"$COMPARE" > speed/compare.json
vm 'sudo install -d -m 0755 /opt/oxarium-speed'
while read -r name; do
  [[ "$name" =~ ^([0-9]+|installed)-(selfhost|release)$ ]] || { echo "no such build: $name" >&2; exit 1; }
  run=${BASH_REMATCH[1]} profile=${BASH_REMATCH[2]} from=parts/backend
  if [ "$run" != installed ]; then
    from=speed/backend-$run
    [ -d "$from" ] || echo "oxarium/backend run $run: $("$here/dryrun.sh" backend "$run" "$from")"
  fi
  if [ "$profile" = release ]; then glob="$from/oxarium-backend-linux-amd64/oxarium-backend-*-linux-amd64"
  else glob="$from/oxarium-backend-selfhost-linux-amd64/oxarium-backend-selfhost-*-linux-amd64"; fi
  mapfile -t found < <(compgen -G "$glob" || true)
  [ "${#found[@]}" -eq 1 ] || { echo "expected one binary for $glob, found ${#found[@]}" >&2; exit 1; }
  scp -q -i key -P 2222 "${ssh_opts[@]}" "${found[0]}" debian@127.0.0.1:/tmp/variant
  vm "sudo install -D -m 0755 /tmp/variant /opt/oxarium-speed/$name/oxarium-backend && rm /tmp/variant"
  echo "$name: $(basename "${found[0]}"), $(stat -c %s "${found[0]}") bytes"
done < <(jq -r '.variants[].backend // empty' speed/compare.json | sort -u)

scp -q -i key -P 2222 "${ssh_opts[@]}" "$here/pss.py" debian@127.0.0.1:/tmp/pss.py
vm 'sudo install -m 0755 /tmp/pss.py /root/one-server/pss.py'
export CA="$work/ca.pem" SSH_KEY="$work/key" ADMIN_PASSWORD_FILE="$work/admin-password"
status=0
python3 -I -B "$here/speed.py" run state.json speed/compare.json speed/speed.jsonl || status=$?
python3 -I -B "$here/speed.py" report speed/compare.json speed/speed.jsonl > speed/speed.md || true
{ cat machine.txt; jq -c 'del(.images)' parts.json; } > speed/machine.txt
if [ "$status" != 0 ]; then
  vm 'sudo journalctl --no-pager -n 150 -u oxarium-backend; sudo journalctl --no-pager -k | tail -n 40' > services.log 2>&1 || true
fi
exit "$status"
