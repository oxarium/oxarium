#!/usr/bin/env bash
# Boots the measured machine: a real virtual machine with 1 GiB of memory and 2 vCPUs (MEMORY_MB,
# CPUS) on the runner's KVM, from the official Debian 13 cloud image (pinned by its dated folder and SHA-512),
# with a disk of 20 GB (DISK_GB) and no swap. A NoCloud seed adds a throwaway SSH key and nothing else.
#
#   tests/one-server/vm.sh WORKDIR
#
# The guest reaches the runner's loopback as 10.0.2.2 (QEMU user networking): that is where the
# image registry of this run listens. The runner reaches the guest's SSH on 127.0.0.1:2222 and its
# HTTPS edge (443, and 80) on the same ports of 127.0.0.1. The Postgres router is not forwarded:
# a server never publishes it, and the load reaches it through the app.
set -euo pipefail
work=${1:?usage: vm.sh WORKDIR}
mkdir -p "$work"
cd "$work"

IMAGE_DIR=20261217-2695
IMAGE=debian-13-genericcloud-amd64-$IMAGE_DIR.qcow2
IMAGE_SHA512=95353a3ba8480eb3560ccbb6cff82738d9d0fb066cc30fff9ce8d6978468f8cb82d5b935b8f150d3f481f33dba62be6b2236e7a79111e33569762269867a2e42

# GitHub's Linux runners have /dev/kvm, readable by root only until a udev rule opens it.
echo 'KERNEL=="kvm", GROUP="kvm", MODE="0666", OPTIONS+="static_node=kvm"' |
  sudo tee /etc/udev/rules.d/99-kvm.rules >/dev/null
sudo udevadm control --reload-rules
sudo udevadm trigger --name-match=kvm
# The rule is applied a moment after the trigger returns.
for _ in $(seq 1 40); do [ -w /dev/kvm ] && break; sleep 0.25; done
[ -w /dev/kvm ] || { echo "no usable /dev/kvm on this runner" >&2; exit 1; }

sudo apt-get update -qq
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
  qemu-system-x86 qemu-utils genisoimage >/dev/null

curl -fsSL --retry 3 -o "$IMAGE" "https://cloud.debian.org/images/cloud/trixie/$IMAGE_DIR/$IMAGE"
echo "$IMAGE_SHA512  $IMAGE" | sha512sum -c --quiet -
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
  sudo ip tuntap add dev oxa-speed mode tap user "$(id -un)"
  sudo ip addr add 10.9.0.1/24 dev oxa-speed
  sudo ip link set oxa-speed up
  second=(-netdev "tap,id=n1,ifname=oxa-speed,script=no,downscript=no,vhost=$vhost"
    -device "virtio-net-pci,netdev=n1,mac=52:54:00:09:00:02")
  echo "a second network card, vhost $vhost"
fi
# A comparison with a database larger than its memory reads the disk: then the runner must not keep it in its own.
cache=unsafe
if jq -e '(.database_scale // 0) > 10' <<<"${COMPARE:-null}" >/dev/null 2>&1; then cache=none; fi
qemu-system-x86_64 -name one-server -machine q35,accel=kvm -cpu host -smp "${CPUS:-2}" -m "${MEMORY_MB:-1024}" \
  -drive "file=disk.qcow2,if=virtio,cache=$cache" -drive file=seed.iso,if=virtio,media=cdrom \
  -netdev user,id=n0,hostfwd=tcp:127.0.0.1:2222-:22,hostfwd=tcp:127.0.0.1:443-:443,hostfwd=tcp:127.0.0.1:80-:80 \
  -device virtio-net-pci,netdev=n0 "${second[@]}" -display none -serial file:console.log -monitor none \
  -daemonize -pidfile qemu.pid

ssh_opts=(-i key -p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=5)
for _ in $(seq 1 60); do
  if ssh "${ssh_opts[@]}" debian@127.0.0.1 'cloud-init status --wait >/dev/null 2>&1; true'; then break; fi
  sleep 5
done
ssh "${ssh_opts[@]}" debian@127.0.0.1 true || { echo "the machine did not come up" >&2; tail -50 console.log >&2; exit 1; }

# What the machine is, for the report: no swap, its memory and CPUs.
ssh "${ssh_opts[@]}" debian@127.0.0.1 'sudo swapoff -a; grep -E "^(MemTotal|SwapTotal):" /proc/meminfo; nproc; . /etc/os-release; echo "$PRETTY_NAME"; uname -r' |
  tee machine.txt
