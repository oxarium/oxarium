#!/usr/bin/env bash
# The runner reaches the machine through its second network card (vm.sh, SPEED_NET), under the machine's own
# address: the node's firewall opens the edge there and nowhere else. Prints that address.
#
#   tests/one-server/card.sh WORKDIR
set -euo pipefail
cd "${1:?usage: card.sh WORKDIR}"
ssh_opts=(-i key -p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR)
# shellcheck disable=SC2029
vm() { ssh "${ssh_opts[@]}" debian@127.0.0.1 "$@"; }
card=$(vm "grep -l 52:54:00:09:00:02 /sys/class/net/*/address" | cut -d/ -f5)
[[ "$card" =~ ^[a-z0-9]+$ ]] || { echo "the machine has no second network card" >&2; exit 1; }
vm "sudo ip addr add 10.9.0.2/24 dev $card && sudo ip link set $card up"
for _ in $(seq 1 20); do ping -c 1 -W 1 10.9.0.2 >/dev/null && break; done
ping -c 3 -q 10.9.0.2 | tail -n 1 >&2
edge=$(vm 'ip -4 route get 10.0.2.2' | sed -n 's/.* src \([0-9.]*\).*/\1/p')
[[ "$edge" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "the machine's own address is not known" >&2; exit 1; }
sudo ip route add "$edge/32" via 10.9.0.2
echo "$edge"
