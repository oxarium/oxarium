#!/usr/bin/env bash
# What writing to a database costs with the WAL archive (wal.py says what is measured), on the server
# that gate.sh installed with its bucket beside it (Garage, --local-s3). With FAR=1 the bucket is as far
# as R2 from a VPS: Garage's answers to the databases wait 40 ms (netem on the databases' bridge, packets
# from port 3900 only), which is the 20 ms each way of a request and its answer.
#
#   tests/one-server/wal.sh WORKDIR REPO_ROOT PLAN.json
#   env: as speed.sh, FAR (1 = the far bucket), IDLE (1 = also the quiet databases, wal.py idle)
set -euo pipefail
work=${1:?usage: wal.sh WORKDIR REPO_ROOT PLAN.json}
repo=${2:?usage: wal.sh WORKDIR REPO_ROOT PLAN.json}
plan=$(realpath "${3:?usage: wal.sh WORKDIR REPO_ROOT PLAN.json}")
here="$repo/tests/one-server"
cd "$work"
ssh_opts=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR)
vm() { ssh -i key -p 2222 "${ssh_opts[@]}" debian@127.0.0.1 "$@"; }

EDGE=$("$here/card.sh" "$work")
export EDGE
"$here/site.sh" "$work" "$repo"
mkdir -p wal

# pgbench and psql of the machine's own Postgres (the control plane's) reach the databases through the router.
vm 'command -v nsenter >/dev/null && ls /usr/lib/postgresql/*/bin/pgbench >/dev/null'

if [ "${FAR:-}" = 1 ]; then
  vm 'sudo sh -eus' <<'FAR' | tee wal/far.txt
s3=$(sed -n '/^\[s3_api\]/,/^\[/s/^api_bind_addr *= *"\(.*\):3900"/\1/p' /etc/oxarium-garage/*.toml | head -n 1)
[ -n "$s3" ] || { echo "no S3 address in Garage's configuration" >&2; exit 1; }
dev=$(ip -o -4 addr | awk -v a="$s3" '$4 ~ "^"a"/" {print $2; exit}')
[ -n "$dev" ] || { echo "no device has $s3" >&2; exit 1; }
modprobe sch_netem 2>/dev/null || true
# Everything else keeps the first band whatever its priority; only Garage's answers go to the fourth.
tc qdisc replace dev "$dev" root handle 1: prio bands 4 priomap 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0
tc qdisc replace dev "$dev" parent 1:4 handle 40: netem delay 40ms limit 100000
tc filter replace dev "$dev" parent 1: protocol ip prio 1 u32 match ip src "$s3/32" match ip sport 3900 0xffff flowid 1:4
echo "Garage at $s3 on $dev: its answers wait 40 ms"
tc -s qdisc show dev "$dev"
FAR
fi

export CA="$work/ca.pem" SSH_KEY="$work/key" ADMIN_PASSWORD_FILE="$work/admin-password"
status=0
python3 -I -B "$here/wal.py" run state.json "$plan" wal/wal.jsonl || status=$?
if [ "$status" = 0 ] && [ "${IDLE:-}" = 1 ]; then
  python3 -I -B "$here/wal.py" idle state.json "$plan" wal/wal.jsonl || status=$?
fi
python3 -I -B "$here/wal.py" report "$plan" wal/wal.jsonl > wal/wal.md || true
{ cat machine.txt; jq -c 'del(.images)' parts.json; [ "${FAR:-}" = 1 ] && echo "bucket: 40 ms away" || echo "bucket: beside"; } > wal/machine.txt
if [ "${FAR:-}" = 1 ]; then vm 'sudo tc -s qdisc show' > wal/netem.txt 2>&1 || true; fi
if [ "$status" != 0 ]; then
  vm 'sudo sh -c "tail -n 80 /var/log/oxarium-node/*.log; journalctl --no-pager -n 200 -u oxarium-node;
    cat /etc/oxarium/bench-wal; journalctl --no-pager -n 60 -u oxarium-garage"' > wal/services.log 2>&1 || true
fi
exit "$status"
