#!/usr/bin/env bash
# The runner reaches the machine through its second network card (vm.sh, SPEED_NET or SCAN_NET), under the
# machine's own address: the node's firewall opens the edge there and nowhere else. Prints the address that people
# reach it at from then on: that one, or PUBLIC_ADDRESS. After a restart of the machine once more: the card's
# address went with it.
#
#   tests/one-server/card.sh WORKDIR
#   env: MACHINE (1 or 2, as for vm.sh). Both machines have the same own address: the route goes to one of
#        them at a time. PUBLIC_ADDRESS, NET_MTU as for vm.sh: that address leads through the card too, and the
#        card has that packet size.
set -euo pipefail
cd "${1:?usage: card.sh WORKDIR}"
n=${MACHINE:-1}
[[ "$n" =~ ^[12]$ ]] || { echo "MACHINE is not 1 or 2" >&2; exit 1; }
ssh_opts=(-i key -p "$((2221 + n))" -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR)
# shellcheck disable=SC2029
vm() { ssh "${ssh_opts[@]}" debian@127.0.0.1 "$@"; }
card=$(vm "grep -l 52:54:00:09:00:0$((n + 1)) /sys/class/net/*/address" | cut -d/ -f5)
[[ "$card" =~ ^[a-z0-9]+$ ]] || { echo "the machine has no second network card" >&2; exit 1; }
addr=10.9.$((n - 1)).2
tap=oxa-speed
[ "$n" = 1 ] || tap+=$n
sudo ip link set "$tap" mtu "${NET_MTU:-1500}"
vm "{ ip -4 addr show dev $card | grep -qF ' $addr/' || sudo ip addr add $addr/24 dev $card; } &&
  sudo ip link set $card mtu ${NET_MTU:-1500} up"
for _ in $(seq 1 20); do ping -c 1 -W 1 "$addr" >/dev/null && break; done
ping -c 3 -q "$addr" | tail -n 1 >&2
edge=$(vm 'ip -4 route get 10.0.2.2' | sed -n 's/.* src \([0-9.]*\).*/\1/p')
[[ "$edge" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "the machine's own address is not known" >&2; exit 1; }
# An address that the runner held for the machine (vm.sh) is the machine's alone from here on.
if [ -n "${PUBLIC_ADDRESS:-}" ]; then
  sudo ip addr del "$PUBLIC_ADDRESS/32" dev lo 2>/dev/null || true
  sudo ip route del local "$PUBLIC_ADDRESS/32" dev lo table local 2>/dev/null || true
fi
sudo ip route replace "$edge/32" via "$addr"
# With NAT=1 the machine has only a private one behind it: the runner translates, as the provider does.
if [ -n "${PUBLIC_ADDRESS:-}" ] && [ "$PUBLIC_ADDRESS" != "$edge" ]; then
  sudo ip route replace "$PUBLIC_ADDRESS/32" via "$addr"
  nat=(OUTPUT -p tcp -d "$PUBLIC_ADDRESS" -j DNAT --to-destination "$edge")
  sudo iptables -t nat -C "${nat[@]}" 2>/dev/null || sudo iptables -t nat -A "${nat[@]}"
fi
# A client that opens a connection for each request would run out of ports: closed ones wait for a minute.
sudo sysctl -q -w net.ipv4.tcp_tw_reuse=1
echo "${PUBLIC_ADDRESS:-$edge}"
