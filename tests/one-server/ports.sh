#!/usr/bin/env bash
# What listens where (self-host.md), after registry.sh, with an app, its database and the registry in use:
# the machine's listening sockets; every TCP port of the machine's addresses scanned from the runner, where
# only 22, 80 and 443 may be open, and its UDP sockets on wide addresses, none of ours open; from inside the
# app's sandbox, only its database's router, web.internal and the edge's 80 and 443 may answer, and those
# must. Results in ports/.
#
#   tests/one-server/ports.sh WORKDIR REPO_ROOT
#   env: DOMAIN; the machine's second network card (vm.sh, SCAN_NET): the runner reaches the machine's
#        own addresses through it, as another machine on its network would
set -euo pipefail
work=${1:?usage: ports.sh WORKDIR REPO_ROOT}
repo=${2:?usage: ports.sh WORKDIR REPO_ROOT}
here="$repo/tests/one-server"
cd "$work"
ssh_opts=(-i key -p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR)
# The commands are written here and run on the machine: expanding them on this side is meant.
# shellcheck disable=SC2029
vm() { ssh "${ssh_opts[@]}" debian@127.0.0.1 "$@"; }
mkdir -p ports
ref=$(jq -r .ref registry-secrets.json)
status=0

echo "== listening sockets of the machine"
# The registry runs while it is used: a request wakes it for the listing.
curl -s -o /dev/null --cacert ca.pem "https://${CONSOLE:-console.$DOMAIN}/v2/" || true
vm 'sudo ss -Hltnup' > ports/listeners.txt
sed 's/^/    /' ports/listeners.txt

echo "== from outside: every TCP port"
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends nmap >/dev/null
card=$(vm "grep -l 52:54:00:09:00:02 /sys/class/net/*/address" | cut -d/ -f5)
[[ "$card" =~ ^[a-z0-9]+$ ]] || { echo "the machine has no second network card (SCAN_NET)" >&2; exit 1; }
vm "ip -4 addr show $card | grep -q 10.9.0.2/ || { sudo ip addr add 10.9.0.2/24 dev $card && sudo ip link set $card up; }"
for _ in $(seq 1 20); do ping -c 1 -W 1 10.9.0.2 >/dev/null && break; done
edge=$(vm 'ip -4 route get 10.0.2.2' | sed -n 's/.* src \([0-9.]*\).*/\1/p')
[[ "$edge" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "the machine's own address is not known" >&2; exit 1; }
# An address that the runner held for the machine (vm.sh, PUBLIC_ADDRESS) is the machine's alone from here on.
sudo ip addr del "$edge/32" dev lo 2>/dev/null || true
sudo ip route del local "$edge/32" dev lo table local 2>/dev/null || true
[ -n "$(ip route show "$edge/32")" ] || sudo ip route add "$edge/32" via 10.9.0.2
# UDP: the ports that ss lists on wide addresses (a scan of all 65,535 would take hours, as closed UDP
# ports answer slowly); open|filtered is what a silent socket, WireGuard's too, looks like.
udp=$(python3 -I -B "$here/ports.py" udp-ports ports/listeners.txt)
scans=() udp_scans=()
for target in "$edge" 10.9.0.2; do
  sudo nmap -Pn -n -sS -p- --min-rate 2000 --max-retries 2 -oG "ports/scan-$target.txt" "$target" >/dev/null
  scans+=("ports/scan-$target.txt")
  if [ -n "$udp" ]; then
    sudo nmap -Pn -n -sU -p "$udp" --max-retries 2 -oG "ports/scan-udp-$target.txt" "$target" >/dev/null
    udp_scans+=("ports/scan-udp-$target.txt")
  fi
done
# IPv6: the machine's link-local address on the card, and its global ones routed through it.
vm "sudo ip link set $card up"
local6=$(vm "ip -6 -o addr show dev $card scope link" | awk '{print $4}' | cut -d/ -f1 | head -n 1)
if [ -n "$local6" ]; then
  sudo nmap -6 -Pn -n -sS -p- --min-rate 2000 --max-retries 2 -e oxa-speed -oG ports/scan-v6-link.txt "$local6%oxa-speed" >/dev/null
  scans+=(ports/scan-v6-link.txt)
  if [ -n "$udp" ]; then
    sudo nmap -6 -Pn -n -sU -p "$udp" --max-retries 2 -e oxa-speed -oG ports/scan-udp-v6-link.txt "$local6%oxa-speed" >/dev/null
    udp_scans+=(ports/scan-udp-v6-link.txt)
  fi
  for global in $(vm "ip -6 -o addr show scope global" | awk '{print $4}' | cut -d/ -f1); do
    sudo ip -6 route replace "$global/128" via "$local6" dev oxa-speed
    sudo nmap -6 -Pn -n -sS -p- --min-rate 2000 --max-retries 2 -oG "ports/scan-v6-$global.txt" "$global" >/dev/null
    scans+=("ports/scan-v6-$global.txt")
    if [ -n "$udp" ]; then
      sudo nmap -6 -Pn -n -sU -p "$udp" --max-retries 2 -oG "ports/scan-udp-v6-$global.txt" "$global" >/dev/null
      udp_scans+=("ports/scan-udp-v6-$global.txt")
    fi
  done
fi
python3 -I -B "$here/ports.py" scan "${scans[@]}" --edge "$edge" | tee ports/scan.txt || status=1
if [ "${#udp_scans[@]}" -gt 0 ]; then
  python3 -I -B "$here/ports.py" udp ports/listeners.txt "${udp_scans[@]}" | tee -a ports/scan.txt || status=1
fi
python3 -I -B "$here/ports.py" wide ports/listeners.txt "${scans[@]}" "${udp_scans[@]}" | tee ports/wide.md

echo "== from inside the app's sandbox"
targets=$(python3 -I -B "$here/ports.py" targets ports/listeners.txt "$edge")
curl -fsS --max-time 300 --cacert ca.pem --get --data-urlencode "t=$targets" \
  "https://web-$ref.apps.$DOMAIN/probe" > ports/probes.json
python3 -I -B "$here/ports.py" probes ports/probes.json "$edge" | tee ports/probes.txt || status=1
exit "$status"
