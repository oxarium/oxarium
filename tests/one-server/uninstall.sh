#!/usr/bin/env bash
# `install.sh uninstall --purge` on the measured machine, after everything else: nothing of
# Oxarium may run or be left afterwards. It starts while containerd rests, when the containers
# that are still running are easiest to forget.
#
#   tests/one-server/uninstall.sh WORKDIR
set -euo pipefail
work=${1:?usage: uninstall.sh WORKDIR}
cd "$work"
ssh_opts=(-i key -p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR
  -o ConnectTimeout=20 -o ServerAliveInterval=15 -o ServerAliveCountMax=8)
vm() { ssh "${ssh_opts[@]}" debian@127.0.0.1 "$@"; }

if [ "$(cat idle-stop.txt)" != 0 ]; then
  for _ in $(seq 1 90); do
    [ "$(vm 'systemctl is-active containerd' || true)" != inactive ] || break
    sleep 4
  done
fi
echo "containerd is $(vm 'systemctl is-active containerd' || true); its containers: $(vm "pgrep -c -f 'containerd-shim|runsc-sandbox'" || true) processes"

# It takes about ten seconds. One that hangs says here what it waits for.
started=$SECONDS code=0
timeout 600 ssh "${ssh_opts[@]}" debian@127.0.0.1 'sudo sh /root/one-server/install.sh uninstall --purge --yes' > uninstall.log 2>&1 || code=$?
tail -5 uninstall.log
echo "the uninstall ended with $code after $((SECONDS - started)) s"
if [ "$code" != 0 ]; then
  echo "::error::the uninstall failed, or did not end within ten minutes"
  cat uninstall.log
  timeout 60 ssh "${ssh_opts[@]}" debian@127.0.0.1 'ps -eo pid,ppid,etimes,stat,wchan:24,args --sort=-etimes | tail -n 40' || true
  tail -n 20 console.log || true
  exit 1
fi

# Everything on the machine that would be ours. Each line printed is something left behind.
vm 'sudo sh -s' <<'LEFT' > left.txt
ps -eo comm=,args= | grep -E "oxarium|containerd|runsc|runc|garage|postgres:" | grep -v -E "one-server|grep" | sed "s/^/process: /"
systemctl list-unit-files --no-legend "oxarium*" "containerd*" | sed "s/^/unit: /"
for path in /opt/oxarium /etc/oxarium* /var/lib/oxarium* /var/log/oxarium* /var/cache/oxarium* /run/oxarium* /var/tmp/oxarium* /tmp/oxarium* \
  /usr/local/bin/oxarium* /usr/local/sbin/oxarium* /usr/local/libexec/oxarium* /etc/containerd /var/lib/containerd /run/containerd \
  /usr/local/bin/containerd* /usr/local/bin/ctr /usr/local/bin/runsc /usr/local/bin/gvisor-bin \
  /etc/postgresql/18/main/conf.d/oxarium.conf /etc/tmpfiles.d/oxarium.conf /etc/systemd/resolved.conf.d/oxarium.conf; do
  [ ! -e "$path" ] || echo "path: $path"
done
findmnt -rno TARGET | grep -E "oxarium|containerd" | sed "s/^/mount: /"
ip -o link show | grep -E "oxa" | sed "s/^/link: /"
nft list tables | grep oxarium | sed "s/^/firewall: /"
getent passwd | grep "^oxarium" | sed "s/^/user: /"
true
LEFT
if [ -s left.txt ]; then
  echo "::error::the uninstall left something behind"
  cat left.txt
  exit 1
fi
echo "nothing of Oxarium is left"
