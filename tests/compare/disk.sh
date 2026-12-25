#!/usr/bin/env bash
# Inserts on a server whose disk is slow, and what the archive of the write-ahead log costs them there: one machine
# with Oxarium on it, its disk held down by QEMU. disk.py says which states are compared and what is counted.
#
#   tests/compare/disk.sh WORKDIR REPO_ROOT
#   env: DOMAIN, ADMIN_EMAIL, MAIL_DIR; DISK, ROUNDS, SECONDS_EACH, STATES (disk.py)
#
# WORKDIR is the machine with Oxarium installed (tests/one-server/gate.sh), booted with DISK_CACHE=none and with a
# second disk (SECOND_DISK_GB), which nobody holds down.
set -euo pipefail
work=${1:?usage: disk.sh WORKDIR REPO_ROOT}
repo=${2:?usage: disk.sh WORKDIR REPO_ROOT}
cd "$work"
ssh_opts=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=20 -o ServerAliveInterval=15 -o ServerAliveCountMax=8)
# The commands are written here and run on the machine: expanding them on this side is meant.
# shellcheck disable=SC2029
vm() { ssh -i key -p 2222 "${ssh_opts[@]}" debian@127.0.0.1 "$@"; }

sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends wrk >/dev/null
EDGE=$("$repo/tests/one-server/card.sh" "$work")
export EDGE
"$repo/tests/one-server/site.sh" "$work" "$repo"

# What looks at the machine while it works, and the second disk with a place for the storage's files.
vm 'sudo sh -s' > guest.log 2>&1 <<'GUEST' || { tail -n 40 guest.log >&2; exit 1; }
set -eu
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends bpftrace strace
disk=/dev/disk/by-id/virtio-second
[ -b "$disk" ] || { echo "no second disk" >&2; exit 1; }
# The one that is held down and counted (disk.py).
case "$(findmnt -no SOURCE /)" in /dev/vda*) ;; *) echo "the machine did not start from its first disk" >&2; exit 1 ;; esac
mkfs.ext4 -q "$disk"
mkdir -p /mnt/second
mount "$disk" /mnt/second
for place in / /mnt/second; do findmnt -no SOURCE,FSTYPE,OPTIONS "$place"; done
bpftrace --version
GUEST
tail -n 4 guest.log
# The archive's program, to name what it computes.
vm 'sudo sh -c "cat /proc/$(pgrep -o -f /usr/lib/postgresql/18/bin/postgres)/root/usr/local/bin/wal-g"' > wal-g || true

mkdir -p slow
export CA="$work/ca.pem" SSH_KEY="$work/key" ADMIN_PASSWORD_FILE="$work/admin-password" CALLS="insert insert100"
status=0
python3 -I -B "$repo/tests/compare/disk.py" run state.json slow/disk.jsonl || status=$?
python3 -I -B "$repo/tests/compare/disk.py" report slow/disk.jsonl wal-g > slow/disk.md ||
  python3 -I -B "$repo/tests/compare/disk.py" report slow/disk.jsonl > slow/disk.md || true
{ cat machine.txt; jq -c 'del(.images)' parts.json; cat guest.log; } > slow/machine.txt || true
if [ "$status" != 0 ]; then
  vm 'sudo sh -c "tail -n 80 /var/log/oxarium-node/*.log; journalctl --no-pager -n 120 -u oxarium-storage;
    journalctl --no-pager -n 4000 -u oxarium-backend | grep -v \"request completed\" | tail -n 120"' > services.log 2>&1 || true
fi
exit "$status"
