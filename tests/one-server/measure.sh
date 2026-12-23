#!/usr/bin/env bash
# After the install: the small site, then the three phases with the sampler running on the machine.
#
#   tests/one-server/measure.sh WORKDIR REPO_ROOT
#   env: DOMAIN, ADMIN_EMAIL, MAIL_DIR, QUIET_SECONDS, NORMAL_SECONDS, LOAD_SECONDS, AFTER_SECONDS,
#        WAKE_VISITS, DROP_CODE
set -euo pipefail
work=${1:?usage: measure.sh WORKDIR REPO_ROOT}
repo=${2:?usage: measure.sh WORKDIR REPO_ROOT}
here="$repo/tests/one-server"
cd "$work"
ssh_opts=(-i key -p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR)
# The commands are written here and run on the machine: expanding them on this side is meant.
# shellcheck disable=SC2029
vm() { ssh "${ssh_opts[@]}" debian@127.0.0.1 "$@"; }

# The site's web app, built here and pulled by the machine from the run's registry by digest.
docker build -q -t 127.0.0.1:5000/one-server/site:run "$here/site" >/dev/null
docker push -q 127.0.0.1:5000/one-server/site:run >/dev/null
digest=$(docker inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' 127.0.0.1:5000/one-server/site:run |
  sed -n 's|^127.0.0.1:5000/one-server/site@||p')
digest=${digest%%$'\n'*}
[[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo "no digest for the site's image" >&2; exit 1; }
export APP_IMAGE="10.0.2.2:5000/one-server/site@$digest"
echo "site $APP_IMAGE" >> images.txt

# The runner reaches the machine's names on its own loopback (forwarded to the machine).
echo "127.0.0.1 console.$DOMAIN" | sudo tee -a /etc/hosts >/dev/null
export CA="$work/ca.pem" SSH_KEY="$work/key" ADMIN_PASSWORD_FILE="$work/admin-password"
CONTAINERD_IDLE_STOP=$(cat idle-stop.txt)   # what the machine is set to (gate.sh)
export CONTAINERD_IDLE_STOP
python3 -I -B "$here/drive.py" setup state.json
ref=$(jq -r .ref state.json)
printf '127.0.0.1 web-%s.apps.%s\n127.0.0.1 %s.apps.%s\n' "$ref" "$DOMAIN" "$ref" "$DOMAIN" | sudo tee -a /etc/hosts >/dev/null

# A site that does not work measures nothing: the run ends here, with what the machine says about it.
if ! python3 -I -B "$here/drive.py" check state.json; then
  vm 'sudo sh -c "tail -n 40 /var/log/oxarium-node/*.log; journalctl --no-pager -n 120 -u oxarium-node;
    journalctl --no-pager -n 80 -u oxarium-backend; nft list ruleset"' > services.log 2>&1 || true
  exit 1
fi

# The sampler runs as its own transient unit on the machine; it stops on SIGTERM.
scp -q -i key -P 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR \
  "$here/pss.py" debian@127.0.0.1:/tmp/pss.py
vm 'sudo install -m 0755 /tmp/pss.py /root/one-server/pss.py &&
  sudo systemd-run --quiet --unit one-server-pss python3 -I -B /root/one-server/pss.py /root/one-server/pss.jsonl'

: > phases.jsonl
python3 -I -B "$here/drive.py" quiet state.json "${QUIET_SECONDS:-600}" phases.jsonl
python3 -I -B "$here/drive.py" normal state.json "${NORMAL_SECONDS:-900}" phases.jsonl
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

vm 'sudo systemctl stop one-server-pss'
vm 'sudo cat /root/one-server/pss.jsonl' > pss.jsonl
vm 'sudo systemctl --no-pager --failed; sudo journalctl --no-pager -k | grep -i -E "out of memory|oom" || true' > machine-after.txt
