#!/usr/bin/env bash
# `install.sh uninstall --purge` on the measured machine, after everything else: nothing of
# Oxarium may run or be left afterwards. It starts while containerd rests, when the containers
# that are still running are easiest to forget.
#
#   tests/one-server/uninstall.sh WORKDIR
set -euo pipefail
work=${1:?usage: uninstall.sh WORKDIR}
cd "$work"
ssh_opts=(-i key -p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR)
vm() { ssh "${ssh_opts[@]}" debian@127.0.0.1 "$@"; }

if [ "$(cat idle-stop.txt)" != 0 ]; then
  for _ in $(seq 1 90); do
    [ "$(vm 'systemctl is-active containerd' || true)" != inactive ] || break
    sleep 4
  done
fi
echo "containerd is $(vm 'systemctl is-active containerd' || true); its containers: $(vm "pgrep -c -f 'containerd-shim|runsc-sandbox'" || true) processes"

vm 'sudo sh /root/one-server/install.sh uninstall --purge --yes' 2>&1 | tail -5

# Everything on the machine that would be ours. Each line printed is something left behind.
vm 'sudo sh -s' <<'LEFT' > left.txt
ps -eo comm=,args= | grep -E "oxarium|containerd|runsc|runc|garage|postgres:" | grep -v -E "one-server|grep" | sed "s/^/process: /"
systemctl list-unit-files --no-legend "oxarium*" "containerd*" | sed "s/^/unit: /"
for path in /opt/oxarium /etc/oxarium /etc/oxarium-node /etc/containerd /var/lib/oxarium /var/lib/oxarium-node \
  /var/lib/containerd /var/log/oxarium-node /run/oxarium-node /run/containerd /usr/local/bin/containerd /usr/local/bin/oxarium-node \
  /usr/local/sbin/oxarium-install /etc/postgresql/18/main/conf.d/oxarium.conf /etc/tmpfiles.d/oxarium.conf /etc/systemd/resolved.conf.d/oxarium.conf \
  /var/tmp/oxarium-install.* /run/oxarium-setup.* /run/oxarium-install.* /tmp/oxarium-setup.*; do
  [ ! -e "$path" ] || echo "path: $path"
done
findmnt -rno TARGET | grep -E "oxarium|containerd" | sed "s/^/mount: /"
ip -o link show | grep -E "oxa" | sed "s/^/link: /"
nft list tables | grep oxarium | sed "s/^/firewall: /"
getent passwd oxarium oxarium-garage oxarium-analytics | sed "s/^/user: /"
true
LEFT
if [ -s left.txt ]; then
  echo "::error::the uninstall left something behind"
  cat left.txt
  exit 1
fi
echo "nothing of Oxarium is left"
