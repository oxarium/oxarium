#!/usr/bin/env bash
# After the install, instead of the memory phases: many small projects on the machine (many.py), each
# with an app and a database, made one after the other and visited in turn.
#
#   tests/one-server/many.sh WORKDIR REPO_ROOT PROJECTS
#   env: DOMAIN, ADMIN_EMAIL, MAIL_DIR
set -euo pipefail
work=${1:?usage: many.sh WORKDIR REPO_ROOT PROJECTS}
repo=${2:?usage: many.sh WORKDIR REPO_ROOT PROJECTS}
projects=${3:?usage: many.sh WORKDIR REPO_ROOT PROJECTS}
here="$repo/tests/one-server"
cd "$work"
ssh_opts=(-i key -p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR)
vm() { ssh "${ssh_opts[@]}" debian@127.0.0.1 "$@"; }

"$here/site.sh" "$work" "$repo"
export CA="$work/ca.pem" SSH_KEY="$work/key" ADMIN_PASSWORD_FILE="$work/admin-password"
APP_IMAGE=$(sed -n 's/^site //p' images.txt | tail -n 1)
export APP_IMAGE

mkdir -p many
: > many/many.jsonl
# Once a second, the memory available (KiB): gate.sh's script for the install, once more.
vm "sudo systemd-run --quiet --unit one-server-available sh -c 'exec /root/one-server/install-mem.sh > /root/one-server/available.txt'"
status=0
{
  python3 -I -B "$here/many.py" up state.json "$projects" many/many.jsonl &&
    python3 -I -B "$here/many.py" visit state.json 3 many/many.jsonl
} || status=1
vm 'sudo systemctl stop one-server-available; sudo cat /root/one-server/available.txt' > many/available.txt
# What the agent did with the memory, for a run that ends red too.
vm 'sudo journalctl --no-pager -o cat -u oxarium-node | grep -iE "memory is short|asleep|sleeping|oom|woke|failed|error" | tail -n 400;
  sudo journalctl --no-pager -k | grep -iE "out of memory|oom" || true' > many/agent.log 2>&1 || true
python3 -I -B "$here/many.py" report many/many.jsonl many/available.txt "$projects" many/result.json | tee many/summary.md
exit "$status"
