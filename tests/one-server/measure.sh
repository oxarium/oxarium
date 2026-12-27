#!/usr/bin/env bash
# After the install: the small site (site.sh), then the three phases with the sampler running on the
# machine. The site's traffic goes through the machine's second network card (card.sh), from kernel to
# kernel: the forwarded ports go through QEMU's own TCP, which repeats a lost SYN only after 6 s, and a
# request that hangs or is cut there says nothing about the server. All names lead to one address (site.sh).
#
#   tests/one-server/measure.sh WORKDIR REPO_ROOT
#   env: DOMAIN, ADMIN_EMAIL, MAIL_DIR, QUIET_SECONDS, NORMAL_SECONDS, LOAD_SECONDS, AFTER_SECONDS,
#        WAKE_VISITS, DROP_CODE, PROFILE_FUNCTIONS (1: also what a visitor waits for, once)
set -euo pipefail
work=${1:?usage: measure.sh WORKDIR REPO_ROOT}
repo=${2:?usage: measure.sh WORKDIR REPO_ROOT}
here="$repo/tests/one-server"
cd "$work"
ssh_opts=(-i key -p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR)
# The commands are written here and run on the machine: expanding them on this side is meant.
# shellcheck disable=SC2029
vm() { ssh "${ssh_opts[@]}" debian@127.0.0.1 "$@"; }
CONSOLE=${CONSOLE:-console.$DOMAIN}

EDGE=$("$here/card.sh" "$work")
export EDGE
[ -z "${GITHUB_ENV:-}" ] || echo "EDGE=$EDGE" >> "$GITHUB_ENV"   # the steps after this one go there too
"$here/site.sh" "$work" "$repo"
export CA="$work/ca.pem" SSH_KEY="$work/key" ADMIN_PASSWORD_FILE="$work/admin-password"
CONTAINERD_IDLE_STOP=$(cat idle-stop.txt)   # what the machine is set to (gate.sh)
export CONTAINERD_IDLE_STOP

# A server's everyday state is the one after a restart: the machine restarts here, and the console, the
# site and its database come back by themselves within 90 s (from the restart command on). Every
# memory number below is from after it, with what the machine chose at its start ([madvise] for
# transparent huge pages).
boot=$(vm 'cat /proc/sys/kernel/random/boot_id')
vm 'sudo systemctl reboot' || true
start=$SECONDS
until [ -n "$(vm 'cat /proc/sys/kernel/random/boot_id' 2>/dev/null | grep -vx "$boot")" ]; do
  [ $((SECONDS - start)) -lt 300 ] || { echo "::error::the machine did not come back after its restart"; exit 1; }
  sleep 2
done
ssh_s=$((SECONDS - start))
vm 'sudo swapoff -a'
"$here/card.sh" "$work" >/dev/null &
card=$!
booted=$(vm "date -d \"\$(uptime -s)\" +%s")   # the machine's clock: its backups carry its times
until curl -fsS --max-time 5 --cacert ca.pem --resolve "$CONSOLE:443:127.0.0.1" "https://$CONSOLE/healthz" >/dev/null 2>&1; do
  [ $((SECONDS - start)) -lt 300 ] || break
  sleep 1
done
console_s=$((SECONDS - start))
wait "$card" || { echo "::error::the machine's second network card is not back after the restart"; exit 1; }
# The site's pages, / reading its database (drive.py check tries each for half a minute).
until python3 -I -B "$here/drive.py" check state.json >/dev/null 2>&1; do
  [ $((SECONDS - start)) -lt 300 ] || break
done
site_s=$((SECONDS - start))
thp=$(vm 'cat /sys/kernel/mm/transparent_hugepage/enabled')
jq -n --argjson ssh "$ssh_s" --argjson console "$console_s" --argjson site "$site_s" --arg thp "$thp" \
  '{ssh_s: $ssh, console_s: $console, site_s: $site, transparent_hugepage: $thp,
    ok: ($site <= 90 and $console <= 90 and ($thp | test("\\[madvise\\]")))}' > restart.json
echo "after the restart: ssh in $ssh_s s, the console in $console_s s, the site and its database in $site_s s; huge pages: $thp"
jq -e .ok restart.json >/dev/null || { echo "::error::the machine's restart: not back within 90 s, or huge pages not [madvise]"; exit 1; }
# Backups work after the restart, as a user would see it: the owner asks the console for a backup of the
# site's database, and it is listed with an end after the boot within 120 s (the server's own storage,
# which a connection starts, has to be back too).
if python3 -I -B "$here/drive.py" backup state.json "$booted" > backup-after-restart.json; then
  echo "a backup after the restart: $(jq -r '"\(.seconds) s, \(.backup), \(.size_bytes) bytes"' backup-after-restart.json)"
else
  echo "::error::no backup of the site's database within 120 s after the restart: $(jq -r .error backup-after-restart.json 2>/dev/null)"
  vm 'sudo journalctl --no-pager -b -u "oxarium-storage*" | tail -n 60; sudo ss -Hltnp | grep :3900' || true
  exit 1
fi

# The sampler runs as its own transient unit on the machine; it stops on SIGTERM.
scp -q -i key -P 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR \
  "$here/pss.py" debian@127.0.0.1:/tmp/pss.py
vm 'sudo install -m 0755 /tmp/pss.py /root/one-server/pss.py &&
  sudo systemd-run --quiet --unit one-server-pss python3 -I -B /root/one-server/pss.py /root/one-server/pss.jsonl'

# How often systemd has started each service again by itself: the phases must add nothing (report.py).
restarts() { vm "systemctl show --property=Id,NRestarts 'oxarium-*.service' 'postgresql@*.service'"; }
restarts > restarts-before.txt

# For the profile of which functions run: what comes before the traffic, the traffic of a normal day, and the
# rest each on their own.
mark() { [ -z "${PROFILE_FUNCTIONS:-}" ] || "$here/profile.sh" "$work" mark "$1"; }

: > phases.jsonl
mark setup
python3 -I -B "$here/drive.py" quiet state.json "${QUIET_SECONDS:-600}" phases.jsonl
python3 -I -B "$here/drive.py" normal state.json "${NORMAL_SECONDS:-900}" phases.jsonl
mark normal
python3 -I -B "$here/drive.py" load state.json "${LOAD_SECONDS:-180}" phases.jsonl
python3 -I -B "$here/drive.py" quiet state.json "${AFTER_SECONDS:-300}" phases.jsonl
# What the connections of the control-plane Postgres hold, by kind of memory, after all that traffic:
# Postgres writes it to its own log on request (pg_log_backend_memory_contexts). A report without it
# is still a report.
vm 'sudo sh -s' > pg-memory.raw <<'PG' || true
log=$(ls -t /var/log/postgresql/*.log | head -n 1)
from=$(($(wc -c < "$log") + 1))
ask() { runuser -u postgres -- psql -XqAt -d oxarium -c "$1"; }
who="FROM pg_stat_activity WHERE backend_type = 'client backend' AND pid <> pg_backend_pid()"
ask "SELECT json_build_object('pid', pid, 'role', usename, 'listens', query ILIKE 'LISTEN%', 'age_s', extract(epoch FROM now() - backend_start)::int) $who" |
  while read -r row; do
    pid=$(printf '%s' "$row" | sed -E 's/.*"pid" : ([0-9]+).*/\1/')
    anon=$(awk '/^Pss_Anon:/ {print $2}' "/proc/$pid/smaps_rollup")
    printf '%s\n' "$row" | sed -E "s/\}$/, \"anon_kib\" : ${anon:-0}}/"
  done
echo "== log"
ask "SELECT count(pg_log_backend_memory_contexts(pid)) $who" >/dev/null
sleep 2
tail -c "+$from" "$log"
PG
sed '/^== log$/,$d' pg-memory.raw > pg-activity.jsonl
sed '1,/^== log$/d' pg-memory.raw > pg-memory.log
python3 -I -B "$here/pg_memory.py" pg-memory.log pg-activity.jsonl > pg-memory.json || rm -f pg-memory.json

# How much of a service's program code does its work need? Dropped once, then the same traffic again.
# 2: and from then on only the pages that were needed are mapped, not those around them.
if [ "${DROP_CODE:-0}" != 0 ]; then
  exact=$([ "$DROP_CODE" = 2 ] && echo --exact || true)
  vm "sudo python3 -I -B /root/one-server/pss.py --page-out $exact" | tee page-out.jsonl
  python3 -I -B "$here/drive.py" normal state.json "${NORMAL_SECONDS:-900}" phases.jsonl
fi

if [ "${WAKE_VISITS:-0}" -gt 0 ]; then
  python3 -I -B "$here/drive.py" wake state.json "$WAKE_VISITS" phases.jsonl
  # What the node agent did, with its own times.
  vm 'sudo journalctl --no-pager -o short-iso-precise -u oxarium-node |
    grep -E "containerd (started|stopped)|woke instance|app instance (started|ready|is asleep)|postgres is sleeping"' > wakes.log || true
fi

# For the profile of which functions run (profile.sh), not for the measurement.
if [ -n "${PROFILE_FUNCTIONS:-}" ]; then
  python3 -I -B "$here/drive.py" visitor state.json
  # The platform's own backup, which its timer starts every ten minutes: once more, with all of the above in it.
  vm 'sudo systemctl start oxarium-platform-backup.service' || echo "::warning::the platform's own backup did not run"
fi

restarts > restarts-after.txt
vm 'sudo systemctl stop one-server-pss'
vm 'sudo cat /root/one-server/pss.jsonl' > pss.jsonl
vm 'sudo systemctl --no-pager --failed; sudo journalctl --no-pager -k | grep -i -E "out of memory|oom" || true' > machine-after.txt
# What the services said, for a run that is no measurement: the agent's own words, whole.
vm 'sudo sh -c "tail -n 400 /var/log/oxarium-node/*.log; journalctl --no-pager -o short-iso-precise -u oxarium-node;
  journalctl --no-pager -u oxarium-backend | grep -v \"request completed\" | tail -n 1000"' > services.log 2>&1 || true
