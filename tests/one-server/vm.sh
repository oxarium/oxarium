#!/usr/bin/env bash
# Boots the measured machine: a real virtual machine with 1 GiB of memory and 2 vCPUs (MEMORY_MB,
# CPUS) on the runner's KVM, from an official cloud image (OS: debian13, the default and the one measured,
# debian12, ubuntu2404 or ubuntu2204; each pinned by its dated folder and the checksum its folder publishes),
# with a disk of 20 GB (DISK_GB) and no swap. A NoCloud seed adds the user debian with a throwaway SSH key and
# nothing else, on every system. NET_MTU gives its network card a smaller packet size, as some providers'
# networks have (1450, 1460).
#
#   tests/one-server/vm.sh WORKDIR
#
# The guest reaches the runner's loopback as 10.0.2.2 (QEMU user networking): that is where the
# image registry of this run listens. The runner reaches the guest's SSH on 127.0.0.1:2222 and its
# HTTPS edge (443, and 80) on the same ports of 127.0.0.1. The Postgres router is not forwarded:
# a server never publishes it, and the load reaches it through the app.
#
# PUBLIC_ADDRESS is where people reach the machine: the runner holds that address for it and forwards its
# 80 and 443 too. The machine has it itself, as on most providers, or with NAT=1 only a private one behind it
# (10.0.2.15), as on AWS. The runner stays 10.0.2.2 for the machine in both.
#
# DISK_CACHE=none lets what the machine flushes reach the runner's disk, as a server's does: for a measurement of
# writes. Otherwise a flush costs nothing (QEMU's `unsafe`), and the run is shorter.
#
# SECOND_DISK_GB gives it a second, empty disk of that size (/dev/disk/by-id/virtio-second), for a measurement that
# keeps something away from the first.
#
# MACHINE=2 boots a second machine beside the first on the same runner: its SSH is on 127.0.0.1:2223, its
# second network card on 10.9.1.0/24, and nothing else of it is forwarded.
# AGAIN=1 boots the disk that WORKDIR holds already (a machine that was killed comes back as it was).
set -euo pipefail
work=${1:?usage: vm.sh WORKDIR}
mkdir -p "$work"
cd "$work"
n=${MACHINE:-1}
[[ "$n" =~ ^[12]$ ]] || { echo "MACHINE is not 1 or 2" >&2; exit 1; }
ssh_port=$((2221 + n))
forwards=hostfwd=tcp:127.0.0.1:$ssh_port-:22
[ "$n" = 2 ] || forwards+=,hostfwd=tcp:127.0.0.1:443-:443,hostfwd=tcp:127.0.0.1:80-:80
net=""
if [ -n "${PUBLIC_ADDRESS:-}" ]; then
  [[ "$PUBLIC_ADDRESS" =~ ^203\.0\.113\.[0-9]+$ ]] || { echo "PUBLIC_ADDRESS is not one for documentation (203.0.113.x)" >&2; exit 1; }
  sudo ip addr replace "$PUBLIC_ADDRESS/32" dev lo
  forwards+=,hostfwd=tcp:$PUBLIC_ADDRESS:443-:443,hostfwd=tcp:$PUBLIC_ADDRESS:80-:80
  if [ -z "${NAT:-}" ]; then
    net=net=203.0.113.0/24,dhcpstart=$PUBLIC_ADDRESS,
    # In that network QEMU has no 10.0.2.2: it connects there as any program of the runner does.
    sudo ip addr replace 10.0.2.2/32 dev lo
    sudo iptables -t nat -A OUTPUT -p tcp -d 10.0.2.2 -j DNAT --to-destination 127.0.0.1
    # The runner would call the address from that same address, and the machine drops packets that claim to
    # come from itself. From 127.0.0.1 QEMU makes them the network's gateway's.
    sudo ip route replace local "$PUBLIC_ADDRESS/32" dev lo table local proto kernel scope host src 127.0.0.1
    [[ "$(ip -4 route get "$PUBLIC_ADDRESS")" == *" src 127.0.0.1 "* ]] ||
      { echo "calls to $PUBLIC_ADDRESS do not start at 127.0.0.1: $(ip -4 route get "$PUBLIC_ADDRESS")" >&2; exit 1; }
  fi
fi

case "${OS:-debian13}" in
  debian13)
    IMAGE=debian-13-genericcloud-amd64-20261217-2695.qcow2
    URL=https://cloud.debian.org/images/cloud/trixie/20261217-2695/$IMAGE
    SUM=sha512sum CHECKSUM=95353a3ba8480eb3560ccbb6cff82738d9d0fb066cc30fff9ce8d6978468f8cb82d5b935b8f150d3f481f33dba62be6b2236e7a79111e33569762269867a2e42
    ;;
  debian12)
    IMAGE=debian-12-genericcloud-amd64-20261217-2695.qcow2
    URL=https://cloud.debian.org/images/cloud/bookworm/20261217-2695/$IMAGE
    SUM=sha512sum CHECKSUM=13fdbdd402156a8ba32e985c5fdf25288d6be4e0adb24a99ae3201335d0ccc960cdb484dcb9378ed7706cf56f3294bba74a4e81e2def278f3e7881abbd16d368
    ;;
  ubuntu2404)
    IMAGE=ubuntu-24.04-server-cloudimg-amd64.img
    URL=https://cloud-images.ubuntu.com/releases/noble/release-20261213/$IMAGE
    SUM=sha256sum CHECKSUM=ce8aacfc51dca2628edf87901336f21d0443bb9961d8523e727f33d76c2c77e2
    ;;
  ubuntu2204)
    IMAGE=ubuntu-22.04-server-cloudimg-amd64.img
    URL=https://cloud-images.ubuntu.com/releases/jammy/release-20261213/$IMAGE
    SUM=sha256sum CHECKSUM=3b788f8261b332ecda073aae2d3eed458b54a824479c045a4902bc4861932143
    ;;
  *) echo "OS is not debian13, debian12, ubuntu2404 or ubuntu2204" >&2; exit 1 ;;
esac

# GitHub's Linux runners have /dev/kvm, readable by root only until a udev rule opens it.
echo 'KERNEL=="kvm", GROUP="kvm", MODE="0666", OPTIONS+="static_node=kvm"' |
  sudo tee /etc/udev/rules.d/99-kvm.rules >/dev/null
sudo udevadm control --reload-rules
sudo udevadm trigger --name-match=kvm
# The rule is applied a moment after the trigger returns.
for _ in $(seq 1 40); do [ -w /dev/kvm ] && break; sleep 0.25; done
[ -w /dev/kvm ] || { echo "no usable /dev/kvm on this runner" >&2; exit 1; }

if [ -n "${AGAIN:-}" ]; then
  [ -f disk.qcow2 ] && [ -f seed.iso ] && [ -f key ] || { echo "AGAIN: no machine in $work" >&2; exit 1; }
else
sudo apt-get update -qq
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
  qemu-system-x86 qemu-utils genisoimage >/dev/null

curl -fsSL --retry 3 -o "$IMAGE" "$URL"
echo "$CHECKSUM  $IMAGE" | "$SUM" -c --quiet -
qemu-img create -q -f qcow2 -F qcow2 -b "$IMAGE" disk.qcow2 "${DISK_GB:-20}G"

# The throwaway key exists only for this run.
ssh-keygen -q -t ed25519 -N '' -C one-server -f key
cat > user-data <<EOF
#cloud-config
users:
  - name: debian
    sudo: ALL=(ALL) NOPASSWD:ALL
    shell: /bin/bash
    ssh_authorized_keys:
      - $(cat key.pub)
ssh_pwauth: false
EOF
printf 'instance-id: one-server\nlocal-hostname: one-server\n' > meta-data
genisoimage -quiet -output seed.iso -volid cidata -joliet -rock user-data meta-data
fi

# The edge keeps its own port numbers (443, 80) on the runner's loopback.
sudo sysctl -q -w net.ipv4.ip_unprivileged_port_start=0

# For a speed comparison (speed.sh) a second network card, straight to the runner's kernel: the user
# network goes through QEMU's own TCP, and with 600 connections that is what would be measured. The port
# scan (ports.sh, SCAN_NET) uses it too: through it the runner is another machine on the server's network.
second=()
if [ -n "${SPEED_NET:-}${SCAN_NET:-}" ]; then
  # A rule as for kvm: a mode set by hand is lost when udev handles the module's device after it.
  echo 'KERNEL=="vhost-net", MODE="0666"' | sudo tee /etc/udev/rules.d/99-vhost-net.rules >/dev/null
  sudo udevadm control --reload-rules
  sudo modprobe vhost_net 2>/dev/null || true
  sudo udevadm trigger --name-match=vhost-net 2>/dev/null || true
  sudo udevadm settle --timeout=10 || true
  vhost=$([ -w /dev/vhost-net ] && echo on || echo off)
  tap=oxa-speed
  [ "$n" = 1 ] || tap+=$n
  sudo ip tuntap add dev "$tap" mode tap user "$(id -un)"
  sudo ip addr add "10.9.$((n - 1)).1/24" dev "$tap"
  sudo ip link set "$tap" up
  second=(-netdev "tap,id=n1,ifname=$tap,script=no,downscript=no,vhost=$vhost"
    -device "virtio-net-pci,netdev=n1,mac=52:54:00:09:00:0$((n + 1))")
  echo "a second network card, vhost $vhost"
fi
# A comparison with a database larger than its memory reads the disk: then the runner must not keep it in its own.
cache=${DISK_CACHE:-unsafe}
[[ "$cache" =~ ^(unsafe|none)$ ]] || { echo "DISK_CACHE is not none or unsafe" >&2; exit 1; }
if jq -e '(.database_scale // 0) > 10' <<<"${COMPARE:-null}" >/dev/null 2>&1; then cache=none; fi
disks=(-drive "file=disk.qcow2,if=virtio,cache=$cache" -drive file=seed.iso,if=virtio,media=cdrom)
if [ -n "${SECOND_DISK_GB:-}" ]; then
  [ -f second.qcow2 ] || qemu-img create -q -f qcow2 second.qcow2 "${SECOND_DISK_GB}G"
  # A disk with a serial number has to be a device of its own, and those come first on the bus: the machine would start
  # from the empty one. So here all are, the first with the name that QEMU gives it otherwise.
  disks=(-drive "file=disk.qcow2,if=none,id=virtio0,cache=$cache" -device virtio-blk-pci,drive=virtio0,bootindex=1
    -drive file=seed.iso,if=none,id=seed,media=cdrom,readonly=on -device virtio-blk-pci,drive=seed
    -drive "file=second.qcow2,if=none,id=second,cache=$cache" -device virtio-blk-pci,drive=second,serial=second)
fi
qemu-system-x86_64 -name one-server -machine q35,accel=kvm -cpu host -smp "${CPUS:-2}" -m "${MEMORY_MB:-1024}" \
  "${disks[@]}" \
  -netdev "user,id=n0,$net$forwards" \
  -device "virtio-net-pci,netdev=n0${NET_MTU:+,host_mtu=$NET_MTU}" "${second[@]}" -display none -serial file:console.log -monitor none \
  -qmp unix:qmp.sock,server=on,wait=off -daemonize -pidfile qemu.pid

ssh_opts=(-i key -p "$ssh_port" -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=5)
for _ in $(seq 1 60); do
  if ssh "${ssh_opts[@]}" debian@127.0.0.1 'cloud-init status --wait >/dev/null 2>&1; true'; then break; fi
  sleep 5
done
ssh "${ssh_opts[@]}" debian@127.0.0.1 true || { echo "the machine did not come up" >&2; tail -50 console.log >&2; exit 1; }

# What the machine is, for the report: no swap, its memory and CPUs.
ssh "${ssh_opts[@]}" debian@127.0.0.1 'sudo swapoff -a; grep -E "^(MemTotal|SwapTotal):" /proc/meminfo; nproc; . /etc/os-release; echo "$PRETTY_NAME"; uname -r' |
  tee "machine${AGAIN:+-again}.txt"
